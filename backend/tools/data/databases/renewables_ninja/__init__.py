"""Renewables.ninja — validated wind/solar capacity factors (BYOK).

renewables.ninja serves hourly, bias-corrected wind & solar capacity factors for
any coordinate (Pfenninger & Staffell's MERRA-2 / ERA5 model). It's the
validated complement to the first-order Open-Meteo/PVGIS/NASA conversions.

Two requests per fetch (PV + wind) at the region centroid, each with
``capacity=1`` so ``electricity`` is the capacity factor (0–1). Auth is an
``Authorization: Token <key>`` header (BYOK — ``renewables_ninja_key``).

Licence + rate limits: the ninja terms forbid **redistribution / bulk caching**
of the series, so — unlike the keyless weather sources — this NEVER touches the
on-disk weather cache; every fetch goes live under the user's own token (free
tier: 6 requests/min, 50/hour). Get a token at renewables.ninja → Profile.
"""
from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from typing import Any

from backend.tools.data.context import ImportContext
from backend.tools.data.entries import check, number, require, stated, text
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

from ..openmeteo_renewable import NO_CAPACITY

_PV_URL = "https://www.renewables.ninja/api/data/pv"
_WIND_URL = "https://www.renewables.ninja/api/data/wind"
_SECRET = "renewables_ninja_key"
_TECHS = [{"value": "solar", "label": "Solar PV"}, {"value": "wind", "label": "Wind"}]


def _iso(region: Region) -> str:
    return (region.country_iso or "REG").strip().upper() or "REG"


def _techs(filters: dict[str, Any]) -> list[str]:
    raw = filters.get("technologies")
    if isinstance(raw, str):
        raw = [raw]
    picked = [t for t in (raw or ["solar", "wind"]) if t in ("solar", "wind")]
    return picked or ["solar", "wind"]


def _stamp(key: Any) -> str:
    """Epoch-ms / epoch-s key → UTC ``YYYY-MM-DD HH:MM``; ISO keys pass through."""
    k = str(key).strip()
    if k.isdigit() and len(k) >= 10:
        secs = int(k) / 1000.0 if len(k) >= 13 else float(int(k))
        return datetime.fromtimestamp(secs, tz=UTC).strftime("%Y-%m-%dT%H:%M:%S")
    return k[:16].replace("T", " ")


def _series(body: Any) -> list[tuple[str, float]]:
    """Parse a ninja ``format=json`` body → sorted ``[(snapshot, cf)]``.

    ``data`` maps a timestamp to ``{"electricity": <cf>}`` (capacity=1 → the
    value is the capacity factor). The API keys the series by **epoch
    milliseconds (UTC)** (``"1546300800000"``); an ISO ``YYYY-MM-DD[ T]HH:MM``
    key is accepted too. Snapshots are UTC ``YYYY-MM-DD HH:MM``.
    """
    data = (body or {}).get("data") or {}
    out: list[tuple[str, float]] = []
    for ts, rec in data.items():
        val = rec.get("electricity") if isinstance(rec, dict) else rec
        if val is None:
            continue
        try:
            out.append((_stamp(ts), float(val)))
        except (TypeError, ValueError, OverflowError, OSError):
            continue
    out.sort()
    return out


META = DatabaseMeta(
    id="renewables_ninja",
    name="Renewables.ninja — validated wind & solar capacity factors (BYOK)",
    short_name="Renewables.ninja",
    source_id="renewables_ninja",
    source_label="Renewables.ninja (BYOK)",
    category="generation",
    subcategory="Hourly profiles",
    license="Renewables.ninja (CC-BY-NC; no redistribution / bulk caching)",
    homepage="https://www.renewables.ninja/",
    version_hint="ninja API (MERRA-2 / ERA5)",
    description=(
        "Validated, bias-corrected hourly wind & solar capacity factors for the "
        "region centroid from renewables.ninja (Pfenninger & Staffell). The "
        "validated complement to the keyless Open-Meteo/PVGIS/NASA profiles. "
        "Lands p_max_pu profiles, and with the capacity you state a bus + solar/wind generator(s). Needs a free "
        "renewables.ninja token (Settings → API keys); fetched live per request "
        "(the licence forbids caching)."
    ),
    targets=["carriers", "buses", "generators", "generators-p_max_pu"],
    country_coverage="global",
    requires_secrets=[_SECRET],
    filters=[
        Filter(id="date_from", label="From", kind="date", required=True,
               description="Window start. MERRA-2 covers 2000–2019 (ERA5 to ~2023); a "
                           "single request must stay within one calendar year."),
        Filter(id="date_to", label="To", kind="date", required=True,
               description="Window end (same calendar year as From)."),
        Filter(id="technologies", label="Technologies", kind="multiselect",
               options=_TECHS, description="None picked: both."),
        Filter(id="dataset", label="Reanalysis", kind="select", required=True,
               options=[{"value": "merra2", "label": "MERRA-2 (2000–2019)"},
                        {"value": "era5", "label": "ERA5 (2000–2023)"}]),
        Filter(id="capacity_mw", label="Capacity per generator (MW)", kind="number",
               min=0.0, step=10.0, unit="MW",
               description="Needed to add plants. Empty: only the profiles are written, no bus and no generator."),
        Filter(id="system_loss", label="Solar system loss", kind="number", min=0.0, max=1.0, step=0.01,
               description="Part of the solar output that is lost (0.1 = 10 %). Empty: 0, no loss."),
        Filter(id="tilt", label="Solar tilt", kind="number", min=0.0, max=90.0, step=1.0, unit="°",
               description="Angle of the panels to the ground. Needed for solar, except with two-axis tracking."),
        Filter(id="azimuth", label="Solar azimuth", kind="number", min=0.0, max=360.0, step=1.0, unit="°",
               description="Direction the panels face: 180 = south, 0 = north. Needed for solar, except with two-axis tracking."),
        Filter(id="tracking", label="Solar tracking", kind="select", default="0",
               options=[{"value": "0", "label": "None (fixed)"}, {"value": "1", "label": "One axis"}, {"value": "2", "label": "Two axes"}]),
        Filter(id="hub_height", label="Hub height", kind="number", min=0.0, step=10.0, unit="m", description="Needed for wind."),
        Filter(id="turbine", label="Wind turbine", kind="text",
               description="Turbine model as Renewables.ninja names it, such as Vestas V90 2000. Needed for wind."),
    ],
)


class RenewablesNinja:
    meta = META

    async def _fetch_cf(self, ctx: ImportContext, url: str, params: dict[str, Any]) -> list[tuple[str, float]]:
        token = ctx.require_secret(_SECRET)
        try:
            body = await ctx.http.get_json(url, params=params, headers={"Authorization": f"Token {token}"})
        except RuntimeError as exc:
            msg = str(exc)
            if "401" in msg or "403" in msg:
                raise PermissionError(
                    f"Renewables.ninja rejected the token. Check '{_SECRET}' in "
                    f"Settings → API keys."
                ) from None
            if "429" in msg:
                raise RuntimeError(
                    "Renewables.ninja rate limit hit (free tier: 6/min, 50/hour). "
                    "Wait a minute and retry."
                ) from None
            raise RuntimeError(f"Renewables.ninja request failed ({msg}).") from None
        return _series(body)

    async def fetch(self, region: Region, filters: dict[str, Any], ctx: ImportContext) -> FetchResult:
        c = region.polygon.centroid
        lat, lon = round(float(c.y), 4), round(float(c.x), 4)
        check(META, filters)
        techs = _techs(filters)
        tracking = int(number(filters, "tracking", 0))
        require(META, filters, *(["tilt", "azimuth"] if "solar" in techs and tracking < 2 else []), *(["hub_height", "turbine"] if "wind" in techs else []),
                why="Pick one technology to leave the other out.")
        date_from, date_to = str(filters["date_from"]), str(filters["date_to"])
        dataset = str(filters["dataset"])
        common = {"lat": lat, "lon": lon, "date_from": date_from, "date_to": date_to,
                  "dataset": dataset, "capacity": 1, "format": "json", "metadata": "false", "header": "false"}

        tasks = {}
        if "solar" in techs:
            tasks["solar"] = self._fetch_cf(ctx, _PV_URL, {**common, "system_loss": number(filters, "system_loss", 0.0), "tracking": tracking,
                                                  # with two axes the panels follow the sun, and the source takes no notice of these
                                                  "tilt": number(filters, "tilt", 0.0), "azim": number(filters, "azimuth", 0.0)})
        if "wind" in techs:
            tasks["wind"] = self._fetch_cf(ctx, _WIND_URL, {**common, "height": number(filters, "hub_height", 0.0), "turbine": text(filters, "turbine")})
        results = await asyncio.gather(*tasks.values())
        cf_by_tech = dict(zip(tasks.keys(), results))
        return FetchResult(META.id, region, dict(filters),
                           {"iso": _iso(region), "lat": lat, "lon": lon, "cf": cf_by_tech})

    def preview(self, result: FetchResult) -> PreviewSummary:
        cf = result.payload["cf"]
        hours = max((len(s) for s in cf.values()), default=0)
        notes = [f"Centroid ({result.payload['lat']}, {result.payload['lon']}): {hours} hourly points."]
        for tech, series in cf.items():
            if series:
                notes.append(f"{tech} mean CF ≈ {sum(v for _, v in series) / len(series):.2f}.")
        plants = stated(result.filters, "capacity_mw") is not None
        if not plants:
            notes.append(NO_CAPACITY)
        return PreviewSummary(
            counts={"generators" if plants else "profiles": len([t for t, s in cf.items() if s]), "hours": hours},
            samples={"site": [{"lat": result.payload["lat"], "lon": result.payload["lon"]}]},
            notes=notes,
        )

    def to_sheets(self, result: FetchResult, options: ConvertOptions) -> WorkbookFragment:
        cf: dict[str, list[tuple[str, float]]] = result.payload["cf"]
        iso = result.payload["iso"]
        lat, lon = result.payload["lat"], result.payload["lon"]
        capacity = stated(result.filters, "capacity_mw")
        bus = f"re_ninja_{iso}"

        snaps = sorted({s for series in cf.values() for s, _ in series})
        gen_rows: list[dict] = []
        cf_by_gen: dict[str, dict[str, float]] = {}
        carriers = [{"name": "AC"}]
        for tech, series in cf.items():
            if not series:
                continue
            name = f"{tech}_ninja_{iso}"
            cf_by_gen[name] = {s: max(0.0, min(1.0, v)) for s, v in series}
            gen_rows.append({"name": name, "bus": bus, "carrier": tech,
                             "p_nom": capacity, "x": lon, "y": lat})
            carriers.append({"name": tech})

        frag = WorkbookFragment()
        if gen_rows and snaps:
            if capacity is not None:
                frag.sheets["carriers"] = carriers
                frag.sheets["buses"] = [{"name": bus, "carrier": "AC", "x": lon, "y": lat}]
                frag.sheets["generators"] = gen_rows
            frag.sheets["generators-p_max_pu"] = [
                {"snapshot": s, **{n: round(cf_by_gen[n][s], 4) for n in cf_by_gen if s in cf_by_gen[n]}}
                for s in snaps
            ]
            frag.snapshots = snaps
        frag.provenance = Provenance(
            META.id, result.region.country_iso, result.region.country_name,
            json.dumps(result.filters, sort_keys=True, default=str),
            json.dumps(options.__dict__, sort_keys=True, default=str),
            datetime.now(UTC).isoformat(timespec="seconds"),
            json.dumps({s: len(r) for s, r in frag.sheets.items()}, sort_keys=True),
        )
        return frag


def build() -> Database:
    return RenewablesNinja()
