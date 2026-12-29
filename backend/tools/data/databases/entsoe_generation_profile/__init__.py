"""ENTSO-E Transparency — measured hourly renewable profiles (BYOK).

The empirical complement to the weather-modelled renewable importers
(Open-Meteo / PVGIS / NASA POWER): instead of deriving capacity factors from
reanalysis irradiance/wind, this reads the *actual* hourly generation a country
recorded and divides it by installed capacity to get a real, observed
``p_max_pu`` per variable-renewable carrier.

Two ENTSO-E requests, same free ``entsoe_key`` token as the sibling datasets:

    documentType = A75, processType = A16, in_Domain = <EIC>   (16.1.B&C —
        Actual Generation per Production Type, hourly)
    documentType = A68, processType = A33, in_Domain = <EIC>   (14.1.A —
        Installed Capacity per Production Type, for the same year)

Capacity factor = clip(hourly_generation / installed_capacity, 0, 1). A
carrier with generation, no published capacity and none stated by the user is
left out, and the preview says so.

Lands one aggregate Generator per variable-renewable carrier
(``gen_<iso>_<carrier>``, matching the installed-capacity dataset so the two
attach cleanly) on the shared national bus, plus its ``generators-p_max_pu``.
"""
from __future__ import annotations

import dataclasses
import json
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from typing import Any

from backend.tools.data.context import ImportContext
from backend.tools.data.entries import OWN_CAPACITY, RESOLUTION_FILTER, by_step, capacities, check, pairs, step_note
from backend.tools.data.protocol import (
    ConvertOptions,
    Database,
    DatabaseMeta,
    FetchResult,
    Filter,
    PreviewSummary,
    Provenance,
    Region,
    WorkbookFragment,
)

from ..entsoe_capacity import _parse_capacity_xml
from ..entsoe_load import (
    _API_URL,
    ENTSOE_COVERAGE,
    ENTSOE_SOURCE_ID,
    ENTSOE_SOURCE_LABEL,
    PSRTYPE_CARRIER,
    ZONE_FILTER,
    _children,
    _first_reason_text,
    _local,
    _period_points,
    _slug,
    _to_period,
    national_bus_name,
    national_bus_row,
    zone_of,
)


def _parse_generation_xml(xml_text: str) -> dict[str, list[tuple[datetime, float]]]:
    """Extract ``{psrType: [(timestamp_utc, MW)]}`` from an A75 GL_MarketDocument.

    Each TimeSeries carries one ``MktPSRType/psrType`` and Period/Points like the
    load document. Series reporting *consumption* (an ``outBiddingZone_Domain``,
    e.g. pumped-storage charging) are skipped — we want generation only.
    """
    root = ET.fromstring(xml_text)
    if _local(root.tag) == "Acknowledgement_MarketDocument":
        raise RuntimeError(_first_reason_text(root) or "ENTSO-E returned no generation for that range")

    out: dict[str, list[tuple[datetime, float]]] = {}
    for ts in (e for e in root.iter() if _local(e.tag) == "TimeSeries"):
        if _children(ts, "outBiddingZone_Domain.mRID"):
            continue  # consumption leg of a storage type — not generation
        psr = ""
        for el in ts.iter():
            if _local(el.tag) == "psrType":
                psr = (el.text or "").strip()
                break
        if not psr:
            continue
        bucket = out.setdefault(psr, [])
        for period in _children(ts, "Period"):
            bucket.extend(_period_points(ts, period, "quantity"))
    return out


META = DatabaseMeta(
    id="entsoe_generation_profile",
    name="ENTSO-E — measured hourly renewable profiles (Actual Generation ÷ capacity)",
    short_name="Measured profiles",
    source_id=ENTSOE_SOURCE_ID,
    source_label=ENTSOE_SOURCE_LABEL,
    depends_on=["entsoe_load"],
    category="generation",
    subcategory="Hourly profiles",
    license="ENTSO-E Transparency (free, attribution)",
    homepage="https://transparency.entsoe.eu/",
    version_hint="Transparency RESTful API",
    description=(
        "Real observed hourly wind/solar capacity factors for a European country "
        "— actual generation per production type (16.1.B&C, A75) divided by "
        "installed capacity (14.1.A, A68). The empirical complement to the "
        "weather-modelled Open-Meteo/PVGIS/NASA profiles. Lands one aggregate "
        "renewable generator per carrier on the national bus + its "
        "generators-p_max_pu. Needs a free ENTSO-E API token (Settings → API keys)."
    ),
    targets=["buses", "carriers", "generators", "generators-p_max_pu"],
    country_coverage=ENTSOE_COVERAGE,
    requires_secrets=["entsoe_key"],
    filters=[
        Filter(id="date_from", label="From", kind="date", required=True,
               description="Start of the hourly window (inclusive, UTC)."),
        Filter(id="date_to", label="To", kind="date", required=True,
               description="End of the hourly window (inclusive, UTC). Keep it short — "
                           "hourly generation is large; ENTSO-E caps a request at one year."),
        Filter(id="profile_types", label="Production types", kind="multiselect", required=True,
               options=[{"value": code, "label": name.replace("_", " ")} for code, name in PSRTYPE_CARRIER.items()],
               description="The types whose measured generation becomes a profile."),
        dataclasses.replace(OWN_CAPACITY, required=False,
                            description="Carrier = MW, such as onwind = 58000. Without an entry the published capacity of the first year of the window counts; "
                                        "a type with neither is left out."),
        Filter(id="above_one", label="Keep values above 1", kind="toggle", default=False,
               description="Generation above the capacity gives a value above 1. Off: it is cut to 1, and the note says how often."),
        ZONE_FILTER,
        RESOLUTION_FILTER,
    ],
)


class EntsoeGenerationProfile:
    meta = META

    async def _get(self, ctx: ImportContext, params: dict[str, str], what: str) -> str:
        try:
            return await ctx.http.get_text(_API_URL, params=params)
        except RuntimeError as exc:
            msg = str(exc)
            if "401" in msg or "403" in msg:
                raise PermissionError(
                    "ENTSO-E rejected the API token. Check 'entsoe_key' in "
                    "Settings → API keys and that API access is enabled."
                ) from None
            raise RuntimeError(f"ENTSO-E {what} request failed ({msg}).") from None

    async def fetch(self, region: Region, filters: dict[str, Any], ctx: ImportContext) -> FetchResult:
        check(META, filters)
        token = ctx.require_secret("entsoe_key")
        eic, zone_name = zone_of(region.country_iso, filters)
        types = filters["profile_types"]
        date_from, date_to = str(filters["date_from"]), str(filters["date_to"])
        year = int(date_from[:4])

        gen_xml = await self._get(ctx, {
            "securityToken": token, "documentType": "A75", "processType": "A16",
            "in_Domain": eic,
            "periodStart": _to_period(date_from, end=False),
            "periodEnd": _to_period(date_to, end=True),
        }, "generation")
        # Installed capacity for the same year normalises generation → CF. A
        # missing/failed capacity call leaves the capacities the user states.
        capacity: dict[str, float] = {}
        try:
            cap_xml = await self._get(ctx, {
                "securityToken": token, "documentType": "A68", "processType": "A33",
                "in_Domain": eic,
                "periodStart": f"{year}01010000", "periodEnd": f"{year + 1}01010000",
            }, "capacity")
            capacity = _parse_capacity_xml(cap_xml)
        except (RuntimeError, PermissionError):
            capacity = {}

        raw = _parse_generation_xml(gen_xml)
        gen_hourly = {
            psr: by_step(pts, filters)
            for psr, pts in raw.items()
            if psr in types and pts
        }
        return FetchResult(
            META.id, region, dict(filters),
            {"iso": region.country_iso, "eic": eic, "zone_name": zone_name,
             "date_from": date_from, "date_to": date_to,
             "gen_hourly": gen_hourly, "capacity": capacity},
        )

    def _profiles(self, result: FetchResult) -> tuple[list[dict], list[str], list[dict], list[str]]:
        """Return (generator rows, snapshots, p_max_pu rows, notes)."""
        iso = result.payload["iso"]
        bus = national_bus_name(iso)
        capacity = result.payload["capacity"]
        own = pairs(result.filters, "own_capacity")
        above = bool(result.filters.get("above_one"))
        gen_hourly: dict[str, list[tuple[str, float]]] = result.payload["gen_hourly"]

        snapshots: list[str] = sorted({s for series in gen_hourly.values() for s, _ in series})
        cf_by_gen: dict[str, dict[str, float]] = {}
        gen_rows: list[dict] = []
        name_of = {psr: PSRTYPE_CARRIER.get(psr, psr) for psr in gen_hourly}
        found, notes = capacities(META, result.filters, list(name_of.values()), {c: float(capacity.get(psr) or 0.0) for psr, c in name_of.items()})
        for psr, series in gen_hourly.items():
            carrier = name_of[psr]
            if carrier not in found:
                continue
            denom = found[carrier]
            name = _slug(f"gen_{iso}_{carrier}", f"gen_{iso}_{psr}")
            cf_by_gen[name] = {s: max(0.0, mw / denom if above else min(1.0, mw / denom)) for s, mw in series}
            over, under = sum(mw > denom for _, mw in series), sum(mw < 0 for _, mw in series)
            gen_rows.append({
                "name": name, "bus": bus, "carrier": carrier,
                "p_nom": denom,
                "source": f"ENTSO-E A75/A68 ({result.payload['date_from']}→{result.payload['date_to']})",
            })
            basis = "the capacity you state" if carrier in own else "installed capacity"
            mean_cf = sum(cf_by_gen[name].values()) / len(cf_by_gen[name]) if cf_by_gen[name] else 0.0
            notes.append(f"{carrier}: mean CF ≈ {mean_cf:.2f} (÷ {basis}).")
            if over:
                notes.append(f"{carrier}: {over} value(s) above the capacity of {denom:g} MW, {'kept above 1' if above else 'cut to 1'}.")
            if under:
                notes.append(f"{carrier}: {under} value(s) below 0 count as 0.")

        p_max_pu_rows: list[dict] = []
        for snap in snapshots:
            row: dict[str, Any] = {"snapshot": snap}
            for name, cf in cf_by_gen.items():
                if snap in cf:
                    row[name] = round(cf[snap], 4)
            p_max_pu_rows.append(row)
        return gen_rows, snapshots, p_max_pu_rows, notes

    def preview(self, result: FetchResult) -> PreviewSummary:
        gen_rows, snapshots, _rows, notes = self._profiles(result)
        head = (
            f"{result.payload['zone_name']} ({result.payload['eic']}): "
            f"{len(gen_rows)} renewable carrier(s), {len(snapshots)} points (UTC)."
        )
        return PreviewSummary(
            counts={"generators": len(gen_rows), "hours": len(snapshots)},
            samples={"generators": [{"name": g["name"], "carrier": g["carrier"], "p_nom": g["p_nom"]} for g in gen_rows]},
            notes=[head, *notes, *step_note(snapshots)],
        )

    def to_sheets(self, result: FetchResult, options: ConvertOptions) -> WorkbookFragment:
        gen_rows, snapshots, p_max_pu_rows, _notes = self._profiles(result)
        frag = WorkbookFragment()
        if gen_rows and snapshots:
            frag.sheets["carriers"] = [{"name": "AC"}] + [
                {"name": c} for c in sorted({g["carrier"] for g in gen_rows})
            ]
            frag.sheets["buses"] = [national_bus_row(result.region)]
            frag.sheets["generators"] = gen_rows
            frag.sheets["generators-p_max_pu"] = p_max_pu_rows
            frag.snapshots = snapshots
        row_counts = {s: len(r) for s, r in frag.sheets.items()}
        frag.provenance = Provenance(
            META.id, result.region.country_iso, result.region.country_name,
            json.dumps(result.filters, sort_keys=True, default=str),
            json.dumps(options.__dict__, sort_keys=True, default=str),
            datetime.now(UTC).isoformat(timespec="seconds"),
            json.dumps(row_counts, sort_keys=True),
        )
        return frag


def build() -> Database:
    return EntsoeGenerationProfile()
