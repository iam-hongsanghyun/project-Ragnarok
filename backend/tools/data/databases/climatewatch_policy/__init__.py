"""Climate Watch — emissions-target snapshot → a CO₂ cap global constraint (I8).

Turns a country's climate target into a PyPSA ``global_constraints`` row so a
capacity-expansion run can be bound against an emissions path, instead of the
user hand-typing a tonnage. The **data-grounded** half — the baseline emissions
level — is fetched live from Climate Watch's keyless API (historical emissions,
CC-BY); the **policy** half (target year + % reduction vs the base year, e.g. a
net-zero pledge) is a filter, with defaults set to a net-zero-by-2050 headline.

Lands one ``primary_energy`` / ``co2_emissions`` constraint:

    constant [tCO₂] = baseline_emissions(base_year) × (1 − reduction% / 100)

Baseline is Climate Watch CO₂ for the chosen sector (Electricity/Heat by default,
so the cap matches a power-system model's scope), converted MtCO₂ → tCO₂.
"""
from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from backend.tools.data.context import ImportContext
from backend.tools.data.entries import number, pairs, text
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
_HOURS_PER_YEAR = 8760.0


def _pick_series(records: list[dict], sector_label: str) -> tuple[dict[int, float], str]:
    """Return ``({year: MtCO₂}, gas_used)`` for the sector, preferring CO₂ then
    falling back to All GHG."""
    for gas in ("CO2", "All GHG"):
        for r in records:
            if r.get("sector") == sector_label and r.get("gas") == gas:
                pts: dict[int, float] = {}
                for p in r.get("emissions") or []:
                    yr, val = p.get("year"), p.get("value")
                    if isinstance(yr, int) and isinstance(val, (int, float)):
                        pts[yr] = float(val)
                if pts:
                    return pts, gas
    return {}, ""


META = DatabaseMeta(
    id="climatewatch_policy",
    name="Climate Watch — emissions target → CO₂ cap",
    short_name="Emissions target",
    source_id="climatewatch",
    source_label="Climate Watch (policy)",
    category="policy",
    subcategory="Constraints",
    license="Climate Watch (CC-BY 4.0)",
    homepage="https://www.climatewatchdata.org/",
    version_hint="Climate Watch historical emissions API",
    description=(
        "Bound a run against a country's climate target: a CO₂ emission cap "
        "global constraint whose baseline is Climate Watch's historical emissions "
        "(keyless, CC-BY) and whose trajectory (target year + % reduction) you "
        "set. Defaults to net-zero by 2050 on the Electricity/Heat sector."
    ),
    targets=["global_constraints"],
    country_coverage="global",
    requires_secrets=[],
    filters=[
        Filter(id="sector", label="Sector", kind="select", default="electricity",
               options=[{"value": "electricity", "label": "Electricity & heat"},
                        {"value": "energy", "label": "Energy (all)"},
                        {"value": "total", "label": "Economy-wide (excl. LULUCF)"}],
               description="Which emissions to use as the cap baseline. Electricity/Heat "
                           "matches a power-system model's scope."),
        Filter(id="other_sector", label="Another sector", kind="text", default="",
               description="A sector as Climate Watch names it (for example Transportation or Industrial Processes); used in place of the one above."),
        Filter(id="base_year", label="Baseline year", kind="number", default=2022, step=1,
               description="Year whose emissions set the baseline (nearest available is used)."),
        Filter(id="target_year", label="Target year", kind="number", default=2050, step=1,
               description="Year the cap applies to."),
        Filter(id="window_hours", label="Modelled hours", kind="number", default=8760, step=1, unit="h",
               description="Hours the model's snapshots cover (sum of snapshot weightings). "
                           "The cap is an annual tonnage, so it is scaled by hours/8760; "
                           "leave 8760 only for a full-year model."),
        Filter(id="reduction_pct", label="Reduction vs baseline (%)", kind="number",
               default=100.0, step=5.0,
               description="Cut vs the baseline year. 100 = net zero (cap 0); below 0 lets emissions grow, above 100 asks for net removal."),
        Filter(id="by_period", label="Reductions by investment period (%)", kind="text", default="",
               description="Year and cut, such as 2030: 40, 2040: 70, 2050: 100. One cap for each investment period of a pathway run, in place of the one target above."),
    ],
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


class ClimateWatchPolicy:
    meta = META

    async def fetch(self, region: Region, filters: dict[str, Any], ctx: ImportContext) -> FetchResult:
        iso = (region.country_iso or "").strip().upper()
        if not iso:
            raise RuntimeError("Climate Watch: no country selected.")
        records = await _fetch_records(ctx, iso)
        sector_key = text(filters, "sector", "electricity")
        sector_label = text(filters, "other_sector", _SECTORS.get(sector_key, sector_key))
        series, gas = _pick_series(records, sector_label)
        there = sorted({str(r.get("sector")) for r in records if r.get("sector")})
        if records and sector_label not in there:
            raise ValueError(f"Climate Watch has no sector {sector_label!r} for {iso}. It has: {', '.join(there)}.")
        return FetchResult(META.id, region, dict(filters),
                           {"iso": iso, "series": series, "gas": gas, "sector_label": sector_label})

    def _caps(self, result: FetchResult) -> list[dict[str, Any]]:
        """One cap, or one for each year of ``by_period`` with its ``investment_period``."""
        steps = pairs(result.filters, "by_period", ":")
        if not steps:
            return [self._cap(result)]
        out = []
        for year in steps:
            said = {"target_year": year, "reduction_pct": steps[year].rstrip("%")}
            cap = self._cap(FetchResult(result.database_id, result.region, {**result.filters, **said}, result.payload))
            out.append({**cap, "investment_period": cap.get("target_year")})
        return out

    def _cap(self, result: FetchResult) -> dict[str, Any]:
        """The cap of one target year.

        Algorithm:
            $$ C = E_b \\cdot 10^6 \\left(1 - \\frac{r}{100}\\right) \\frac{H}{8760} $$
            ASCII: C = E_b * 1e6 * (1 - r/100) * H / 8760

            C: cap (t); E_b: emissions of the baseline year (Mt/yr); r: reduction (%); H: hours the snapshots stand for (h).
        """
        f = result.filters
        series: dict[int, float] = result.payload["series"]
        base_year = int(number(f, "base_year", 2022))
        target_year = int(number(f, "target_year", 2050))
        reduction = number(f, "reduction_pct", 100.0)
        if not series:
            return {"ok": False, "reason": "No CO₂ emissions published for this country/sector."}
        # Nearest available year ≤ base_year, else the closest year overall.
        years = sorted(series)
        chosen = max([y for y in years if y <= base_year], default=None) or min(years, key=lambda y: abs(y - base_year))
        baseline_mt = series[chosen]
        annual_t = baseline_mt * _MT_TO_T * (1.0 - reduction / 100.0)
        window_h = number(f, "window_hours", _HOURS_PER_YEAR)
        if not window_h > 0:
            raise ValueError(f"Modelled hours: {window_h:g} h is no time to emit in; state the hours the snapshots stand for.")
        # PyPSA's primary_energy constant bounds the emissions summed over the
        # modelled (weighted) snapshots, so an annual tonnage must be pro-rated.
        constant_t = round(annual_t * window_h / _HOURS_PER_YEAR, 1)
        return {
            "ok": True, "base_year_used": chosen, "baseline_mt": baseline_mt,
            "target_year": target_year, "reduction": reduction, "constant_t": constant_t,
            "annual_t": round(annual_t, 1), "window_hours": window_h,
        }

    def preview(self, result: FetchResult) -> PreviewSummary:
        caps = self._caps(result)
        cap = caps[0]
        if not cap["ok"]:
            return PreviewSummary(counts={}, samples={}, notes=[cap["reason"]])
        extra: list[str] = []
        asked = int(number(result.filters, "base_year", 2022))
        if cap["base_year_used"] != asked:
            extra.append(f"No emissions published for {asked}: the baseline is {cap['base_year_used']}.")
        extra += [f"Cap for {c['target_year']}: {c['constant_t'] / _MT_TO_T:.4f} MtCO₂ ({c['reduction']:g}% below baseline)." for c in caps[1:]]
        if len(caps) > 1 or "investment_period" in cap:
            extra.append("Each cap holds in its investment period; the run needs these years as periods.")
        if any(c["constant_t"] < 0 for c in caps):
            extra.append("A cap below 0 has a solution only where the model can remove CO₂.")
        if result.payload["gas"] != "CO2":
            extra.append("WARNING: no CO₂-only series published; baseline is All GHG "
                         "(CO₂e), which overstates a CO₂ cap.")
        if cap["window_hours"] == _HOURS_PER_YEAR:
            extra.append("Cap is an annual tonnage (window = 8760 h); set 'Modelled hours' "
                         "if the model covers fewer hours.")
        return PreviewSummary(
            counts={"global_constraints": len(caps), "cap_MtCO2": round(cap["constant_t"] / _MT_TO_T, 2)},
            samples={"constraint": [{"target_year": c["target_year"], "cap_tCO2": c["constant_t"]} for c in caps]},
            notes=[
                f"{result.payload['iso']} {result.payload['sector_label']} baseline "
                f"{cap['baseline_mt']:.1f} MtCO₂ ({cap['base_year_used']}, gas {result.payload['gas']}).",
                f"Cap {cap['reduction']:.0f}% below baseline by {cap['target_year']} "
                f"→ {cap['annual_t'] / _MT_TO_T:.2f} MtCO₂/yr, {cap['constant_t'] / _MT_TO_T:.4f} "
                f"MtCO₂ over {cap['window_hours']:.0f} h.",
                *extra,
            ],
        )

    def to_sheets(self, result: FetchResult, options: ConvertOptions) -> WorkbookFragment:
        caps = [c for c in self._caps(result) if c["ok"]]
        frag = WorkbookFragment()
        if caps:
            frag.sheets["global_constraints"] = [{
                "name": f"co2_limit_{cap['target_year']}",
                "type": "primary_energy",
                "carrier_attribute": "co2_emissions",
                "sense": "<=",
                "constant": cap["constant_t"],
                "source": (f"Climate Watch {result.payload['sector_label']} baseline "
                           f"{cap['baseline_mt']:.1f} MtCO₂ ({cap['base_year_used']}), "
                           f"−{cap['reduction']:.0f}% by {cap['target_year']}; annual "
                           f"{cap['annual_t']:.0f} t scaled to {cap['window_hours']:.0f} h"
                           + ("" if result.payload["gas"] == "CO2"
                              else "; gas = All GHG (CO2e), not CO2")),
                **({"investment_period": cap["investment_period"]} if "investment_period" in cap else {}),
            } for cap in caps]
        frag.provenance = Provenance(
            META.id, result.region.country_iso, result.region.country_name,
            json.dumps(result.filters, sort_keys=True, default=str),
            json.dumps(options.__dict__, sort_keys=True, default=str),
            datetime.now(UTC).isoformat(timespec="seconds"),
            json.dumps({s: len(r) for s, r in frag.sheets.items()}, sort_keys=True),
        )
        return frag


def build() -> Database:
    return ClimateWatchPolicy()
