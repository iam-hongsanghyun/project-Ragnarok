"""Demand-forecast tools: growth and drivers.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.
"""
from __future__ import annotations

from typing import Any

from mcp.types import ToolAnnotations

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import _needs_confirm, _preview, get_client, mcp


@mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=True, openWorldHint=False
    ),
    description="Forecast demand growth to a future year (load projection). method: cagr|linear (apply growth_pct, % per year, which they need) or regression|arima|prophet (fit trend, needs ≥3y history). arima_order = [p, d, q] is required for arima. grow_sheets defaults to demand; a load without a series, with one number in the loads sheet, grows by the same factor. Computed from the original demand: mode 'replace' (default) takes the place of the forecast that is applied already, also one of the other forecast tool, 'add' goes on from it. The answer names the year it started from, the factor and the log entry; remove_log_entry or go_back_in_log takes it back.",
)
async def forecast_demand(
    from_year: int,
    to_year: int,
    growth_pct: float | None = None,
    method: str = "cagr",
    grow_sheets: list[str] | None = None,
    confirm: bool = False,
    mode: str = "replace",
    arima_order: list[int] | None = None,
) -> Any:
    client = get_client()
    if _needs_confirm(cheap=False) and not confirm:
        return _preview(
            f"Forecast demand {from_year}→{to_year} ({method}, {growth_pct}%).",
            {
                "fromYear": from_year,
                "toYear": to_year,
                "growthPct": growth_pct,
                "method": method,
                "growSheets": grow_sheets,
                "mode": mode,
                "arimaOrder": arima_order,
            },
        )
    return await client.forecast_demand(
        from_year, to_year, growthPct=growth_pct, method=method, growSheets=grow_sheets, mode=mode, arimaOrder=arima_order
    )


@mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=True, openWorldHint=False
    ),
    description="Driver-based demand forecast — evolves the hourly SHAPE, not just the level, from population/GDP growth + electrified heat/EV additions. Nothing is assumed: gdp_growth_pct needs gdp_elasticity; heat_added_gwh needs heat_profile (24 weights by hour of day) and heat_peak_month (1-12, a cosine season around it) or heat_months (12 weights); ev_added_gwh needs ev_profile (24 weights by hour of day). A missing one is an error with its name. grow_sheets lists the demand series sheets to evolve (default ['loads-p_set'] only — pass more for a multi-sheet demand model). snapshot_weight is hours per snapshot; set it on 3-hourly / typical-day models or the added heat/EV GWh is mis-scaled. A load without a series, with one number in the loads sheet, grows with population and GDP; heat and EV load goes to the loads with a series. Computed from the original demand: mode 'replace' (default) takes the place of the forecast that is applied already, also one of the other forecast tool, 'add' goes on from it. The answer names the year it started from, the factor and the log entry; remove_log_entry or go_back_in_log takes it back.",
)
async def driver_forecast(
    from_year: int,
    to_year: int,
    pop_growth_pct: float = 0.0,
    gdp_growth_pct: float = 0.0,
    gdp_elasticity: float | None = None,
    heat_added_gwh: float = 0.0,
    ev_added_gwh: float = 0.0,
    grow_sheets: list[str] | None = None,
    snapshot_weight: float | None = None,
    confirm: bool = False,
    mode: str = "replace",
    heat_peak_month: int | None = None,
    heat_months: list[float] | None = None,
    heat_profile: list[float] | None = None,
    ev_profile: list[float] | None = None,
) -> Any:
    client = get_client()
    args = {
        "heatPeakMonth": heat_peak_month,
        "heatMonths": heat_months,
        "heatProfile": heat_profile,
        "evProfile": ev_profile,
        "popGrowthPct": pop_growth_pct,
        "gdpGrowthPct": gdp_growth_pct,
        "gdpElasticity": gdp_elasticity,
        "heatAddedGWh": heat_added_gwh,
        "evAddedGWh": ev_added_gwh,
        "growSheets": grow_sheets,
        "snapshotWeight": snapshot_weight,
        "mode": mode,
    }
    if _needs_confirm(cheap=False) and not confirm:
        return _preview(
            f"Driver forecast {from_year}→{to_year}.",
            {"fromYear": from_year, "toYear": to_year, **args},
        )
    return await client.driver_forecast(from_year, to_year, **args)


# Tool areas (see catalogue.py).
declare_areas({
    "forecast_demand": "transforms",
    "driver_forecast": "transforms",
})
