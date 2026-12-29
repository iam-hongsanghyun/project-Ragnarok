"""Climate Watch: historical emissions as data, and a CO₂ limit from a reduction the user states (I8).

Two datasets of one source (keyless API, CC-BY):

* ``climatewatch_policy`` brings what the source publishes, every sector, gas and year of the country, as the information sheet ``emission_history``.
  It writes no limit.
* ``climatewatch_co2_limit`` is the separate step: one ``primary_energy`` / ``co2_emissions`` row in ``global_constraints`` for a sector, a baseline
  year, a target year and a reduction the user states.

    constant [tCO₂] = baseline_emissions(base_year) × (1 − reduction% / 100)
"""
from __future__ import annotations

import calendar
import json
from datetime import UTC, datetime
from typing import Any

from backend.tools.data.context import ImportContext
from backend.tools.data.entries import check, empty, need, pairs, require, stated, text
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

_API = "https://www.climatewatchdata.org/api/v1/data/historical_emissions"

# Filter value → the exact Climate Watch ``sector`` label (the API ignores the
# ``sectors`` query param, so we match client-side).
_SECTORS = {
    "electricity": "Electricity/Heat",
    "energy": "Energy",
    "total": "Total excluding LULUCF",
}
_MT_TO_T = 1_000_000.0


def _pick_series(records: list[dict], sector_label: str, gas: str = "CO2") -> dict[int, float]:
    """``{year: Mt}`` of one sector and one gas."""
    for r in records:
        if r.get("sector") == sector_label and r.get("gas") == gas:
            pts = _points(r)
            if pts:
                return pts
    return {}


def _points(record: dict) -> dict[int, float]:
    return {
        p["year"]: float(p["value"]) for p in record.get("emissions") or []
        if isinstance(p.get("year"), int) and isinstance(p.get("value"), (int, float))
    }


_COMMON: dict[str, Any] = {
    "source_id": "climatewatch",
    "source_label": "Climate Watch (policy)",
    "category": "policy",
    "license": "Climate Watch (CC-BY 4.0)",
    "homepage": "https://www.climatewatchdata.org/",
    "version_hint": "Climate Watch historical emissions API",
    "country_coverage": "global",
}

META = DatabaseMeta(
    id="climatewatch_policy",
    name="Climate Watch — historical emissions",
    short_name="Emission history",
    subcategory="Emissions",
    description=(
        "What Climate Watch publishes for the country: emissions by year, sector and gas (keyless, CC-BY), as the sheet emission_history. "
        "It writes no limit; the dataset CO₂ limit makes one from a reduction you state."
    ),
    targets=["emission_history"],
    **_COMMON,
)

LIMIT_META = DatabaseMeta(
    id="climatewatch_co2_limit",
    name="Climate Watch — CO₂ limit from a reduction you state",
    short_name="CO₂ limit",
    subcategory="Constraints",
    description=(
        "One CO₂ emission limit (global constraint): the emissions Climate Watch publishes for the sector and the baseline year, "
        "cut by the reduction you state for the target year."
    ),
    targets=["global_constraints"],
    filters=[
        Filter(id="sector", label="Sector", kind="select",
               options=[{"value": "electricity", "label": "Electricity & heat"},
                        {"value": "energy", "label": "Energy (all)"},
                        {"value": "total", "label": "Economy-wide (excl. LULUCF)"}],
               description="Which emissions the reduction is taken from. Electricity & heat has the scope of a power-system model."),
        Filter(id="other_sector", label="Another sector", kind="text", default="",
               description="A sector as Climate Watch names it (for example Transportation or Industrial Processes); used in place of the one above."),
        Filter(id="gas", label="Gas", kind="text", default="CO2",
               description="The gas as Climate Watch names it. The limit counts CO₂; another entry, such as All GHG, takes a baseline in CO₂ equivalents."),
        Filter(id="base_year", label="Baseline year", kind="number", step=1, required=True,
               description="Year whose published emissions are the baseline."),
        Filter(id="target_year", label="Target year", kind="number", step=1,
               description="Year the limit applies to. Needed unless reductions by investment period are given."),
        Filter(id="reduction_pct", label="Reduction vs baseline (%)", kind="number", step=5.0,
               description="Cut vs the baseline year. 100 = net zero (limit 0); below 0 lets emissions grow, above 100 asks for net removal. "
                           "Needed unless reductions by investment period are given."),
        Filter(id="by_period", label="Reductions by investment period (%)", kind="text", default="",
               description="Year and cut, such as 2030: 40, 2040: 70. One limit for each investment period of a pathway run, in place of the one target above."),
        Filter(id="window_hours", label="Modelled hours", kind="number", step=1, unit="h",
               description="Hours the snapshots of the model stand for (sum of the weightings). The yearly tonnage is scaled by them over the hours of "
                           "the target year. Empty = the tonnage of the whole year."),
    ],
    **_COMMON,
)


_PER_PAGE = 200


async def _fetch_records(ctx: ImportContext, iso: str) -> list[dict]:
    """All historical-emissions records for ``iso``, following pagination.

    The API returns the records in pages; the sector/gas we want can sit beyond
    page 1. Follows ``meta.next_page`` (or ``meta.total_pages``) when present;
    an unpaginated body simply ends after the first request.
    """
    records: list[dict] = []
    page = 1
    while True:
        try:
            body = await ctx.http.get_json(_API, params={
                "regions": iso, "source": "Climate Watch",
                "page": page, "per_page": _PER_PAGE,
            })
        except RuntimeError as exc:
            raise RuntimeError(f"Climate Watch request failed ({exc}).") from None
        data = (body or {}).get("data") or []
        records.extend(data)
        if not data:
            break
        meta = (body or {}).get("meta") or {}
        pag = meta.get("pagination") if isinstance(meta.get("pagination"), dict) else meta
        nxt = pag.get("next_page")
        total_pages = pag.get("total_pages")
        if isinstance(nxt, int) and nxt > page:
            page = nxt
        elif isinstance(total_pages, int) and page < total_pages:
            page += 1
        else:
            break
    return records


async def _records(region: Region, ctx: ImportContext) -> tuple[str, list[dict]]:
    iso = (region.country_iso or "").strip().upper()
    if not iso:
        raise RuntimeError("Climate Watch: no country selected.")
    return iso, await _fetch_records(ctx, iso)


def _provenance(meta: DatabaseMeta, result: FetchResult, options: ConvertOptions, sheets: dict[str, list[dict[str, Any]]]) -> Provenance:
    return Provenance(
        meta.id, result.region.country_iso, result.region.country_name,
        json.dumps(result.filters, sort_keys=True, default=str),
        json.dumps(options.__dict__, sort_keys=True, default=str),
        datetime.now(UTC).isoformat(timespec="seconds"),
        json.dumps({s: len(r) for s, r in sheets.items()}, sort_keys=True),
    )


class ClimateWatchPolicy:
    """The published emissions of a country, as data."""

    meta = META

    async def fetch(self, region: Region, filters: dict[str, Any], ctx: ImportContext) -> FetchResult:
        iso, records = await _records(region, ctx)
        rows = [
            {"year": year, "sector": str(r.get("sector") or ""), "gas": str(r.get("gas") or ""), "emissions_mt": value, "source": "Climate Watch"}
            for r in records for year, value in sorted(_points(r).items())
        ]
        return FetchResult(META.id, region, dict(filters), {"iso": iso, "rows": rows})

    def preview(self, result: FetchResult) -> PreviewSummary:
        rows = result.payload["rows"]
        if not rows:
            return PreviewSummary(notes=[f"Climate Watch publishes no emissions for {result.payload['iso']}."])
        years = [r["year"] for r in rows]
        return PreviewSummary(
            counts={"emission_history": len(rows), "sectors": len({r["sector"] for r in rows}), "gases": len({r["gas"] for r in rows})},
            samples={"emission_history": rows[:24]},
            notes=[f"{result.payload['iso']}: emissions of {min(years)} to {max(years)} in Mt a year. No limit is written; the dataset CO₂ limit makes one."],
        )

    def to_sheets(self, result: FetchResult, options: ConvertOptions) -> WorkbookFragment:
        frag = WorkbookFragment()
        if result.payload["rows"]:
            frag.sheets["emission_history"] = result.payload["rows"]
        frag.provenance = _provenance(META, result, options, frag.sheets)
        return frag


class ClimateWatchLimit:
    """A CO₂ limit from the published baseline and a reduction the user states."""

    meta = LIMIT_META

    async def fetch(self, region: Region, filters: dict[str, Any], ctx: ImportContext) -> FetchResult:
        if empty(filters, "by_period"):
            require(LIMIT_META, filters, *(["sector"] if empty(filters, "other_sector") else []), "base_year", "target_year", "reduction_pct")
        else:
            require(LIMIT_META, filters, *(["sector"] if empty(filters, "other_sector") else []), "base_year")
        check(LIMIT_META, filters)
        iso, records = await _records(region, ctx)
        sector_key = text(filters, "sector")
        sector_label = text(filters, "other_sector", _SECTORS.get(sector_key, sector_key))
        gas = text(filters, "gas", "CO2")
        there = sorted({str(r.get("sector")) for r in records if r.get("sector")})
        if sector_label not in there:
            raise ValueError(f"Climate Watch has no sector {sector_label!r} for {iso}. It has: {', '.join(there) or 'none'}.")
        series = _pick_series(records, sector_label, gas)
        if not series:
            gases = sorted({str(r.get("gas")) for r in records if r.get("sector") == sector_label and _points(r)})
            raise ValueError(f"Climate Watch has no {gas} series for {sector_label!r} of {iso}. It has: {', '.join(gases) or 'none'}. State one as Gas [gas].")
        base_year = int(need(LIMIT_META, filters, "base_year"))
        if base_year not in series:
            raise ValueError(f"Climate Watch has no emissions of {base_year} for {sector_label!r} of {iso}. Years: {min(series)} to {max(series)}.")
        return FetchResult(LIMIT_META.id, region, dict(filters),
                           {"iso": iso, "series": series, "gas": gas, "sector_label": sector_label})

    def _caps(self, result: FetchResult) -> list[dict[str, Any]]:
        """One limit, or one for each year of ``by_period`` with its ``investment_period``."""
        steps = pairs(result.filters, "by_period", ":")
        if not steps:
            return [self._cap(result)]
        out = []
        for year in steps:
            said = {"target_year": year, "reduction_pct": steps[year].rstrip("%")}
            cap = self._cap(FetchResult(result.database_id, result.region, {**result.filters, **said}, result.payload))
            out.append({**cap, "investment_period": cap["target_year"]})
        return out

    def _cap(self, result: FetchResult) -> dict[str, Any]:
        """The limit of one target year.

        Algorithm:
            $$ C = E_b \\cdot 10^6 \\left(1 - \\frac{r}{100}\\right) \\frac{H}{H_y} $$
            ASCII: C = E_b * 1e6 * (1 - r/100) * H / H_y

            C: limit (t); E_b: emissions of the baseline year (Mt/yr); r: reduction (%); H: hours the snapshots stand for (h), H_y when not given;
            H_y: hours of the target year (h).
        """
        f = result.filters
        base_year = int(need(LIMIT_META, f, "base_year"))
        target_year = int(need(LIMIT_META, f, "target_year"))
        reduction = need(LIMIT_META, f, "reduction_pct")
        baseline_mt = result.payload["series"][base_year]
        annual_t = baseline_mt * _MT_TO_T * (1.0 - reduction / 100.0)
        window_h = stated(f, "window_hours")
        if window_h is not None and not window_h > 0:
            raise ValueError(f"Modelled hours: {window_h:g} h is no time to emit in; state the hours the snapshots stand for.")
        # PyPSA's primary_energy constant bounds the emissions summed over the
        # modelled (weighted) snapshots, so a yearly tonnage is pro-rated to them.
        year_h = 8784.0 if calendar.isleap(target_year) else 8760.0
        constant_t = annual_t if window_h is None else annual_t * window_h / year_h
        return {
            "base_year": base_year, "baseline_mt": baseline_mt, "target_year": target_year, "reduction": reduction,
            "constant_t": round(constant_t, 1), "annual_t": round(annual_t, 1), "window_hours": window_h,
        }

    def preview(self, result: FetchResult) -> PreviewSummary:
        caps = self._caps(result)
        cap = caps[0]
        extra = [f"Limit for {c['target_year']}: {c['constant_t'] / _MT_TO_T:.4f} MtCO₂ ({c['reduction']:g}% below baseline)." for c in caps[1:]]
        if "investment_period" in cap:
            extra.append("Each limit holds in its investment period; the run needs these years as periods.")
        if any(c["constant_t"] < 0 for c in caps):
            extra.append("A limit below 0 has a solution only where the model can remove CO₂.")
        if result.payload["gas"] != "CO2":
            extra.append(f"The baseline is {result.payload['gas']} (CO₂ equivalents); the limit counts CO₂ alone.")
        if cap["window_hours"] is None:
            extra.append("The limit is the tonnage of a whole year; state 'Modelled hours' if the snapshots stand for less.")
        return PreviewSummary(
            counts={"global_constraints": len(caps), "cap_MtCO2": round(cap["constant_t"] / _MT_TO_T, 2)},
            samples={"constraint": [{"target_year": c["target_year"], "cap_tCO2": c["constant_t"]} for c in caps]},
            notes=[
                f"{result.payload['iso']} {result.payload['sector_label']} baseline "
                f"{cap['baseline_mt']:.1f} MtCO₂ ({cap['base_year']}, gas {result.payload['gas']}).",
                f"Limit {cap['reduction']:g}% below baseline by {cap['target_year']}: {cap['annual_t'] / _MT_TO_T:.2f} MtCO₂ a year"
                + ("." if cap["window_hours"] is None else f", {cap['constant_t'] / _MT_TO_T:.4f} MtCO₂ over {cap['window_hours']:.0f} h."),
                *extra,
            ],
        )

    def to_sheets(self, result: FetchResult, options: ConvertOptions) -> WorkbookFragment:
        frag = WorkbookFragment()
        gas = result.payload["gas"]
        frag.sheets["global_constraints"] = [{
            "name": f"co2_limit_{cap['target_year']}",
            "type": "primary_energy",
            "carrier_attribute": "co2_emissions",
            "sense": "<=",
            "constant": cap["constant_t"],
            "source": (f"Climate Watch {result.payload['sector_label']} baseline {cap['baseline_mt']:.1f} MtCO₂ ({cap['base_year']}, gas {gas}), "
                       f"−{cap['reduction']:g}% by {cap['target_year']}; {cap['annual_t']:.0f} t a year"
                       + ("" if cap["window_hours"] is None else f" scaled to {cap['window_hours']:.0f} h")),
            **({"investment_period": cap["investment_period"]} if "investment_period" in cap else {}),
        } for cap in self._caps(result)]
        frag.provenance = _provenance(LIMIT_META, result, options, frag.sheets)
        return frag


def build() -> Database:
    return ClimateWatchPolicy()


def build_limit() -> Database:
    return ClimateWatchLimit()
