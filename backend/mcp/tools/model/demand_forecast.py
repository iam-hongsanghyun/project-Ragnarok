"""Demand-forecast tools: growth, drivers and EV movement between regions.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.
"""
from __future__ import annotations

from typing import Any

from mcp.types import ToolAnnotations

from ...catalogue import declare_areas
from ...server import _needs_confirm, _preview, get_client, mcp


@mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=True, openWorldHint=False
    ),
    description="Forecast demand growth to a future year (load projection). method: cagr|linear (apply growth_pct) or regression|arima|prophet (fit trend, needs ≥3y history). grow_sheets defaults to demand.",
)
async def forecast_demand(
    from_year: int,
    to_year: int,
    growth_pct: float = 0.0,
    method: str = "cagr",
    grow_sheets: list[str] | None = None,
    confirm: bool = False,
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
            },
        )
    return await client.forecast_demand(
        from_year, to_year, growthPct=growth_pct, method=method, growSheets=grow_sheets
    )


@mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=True, openWorldHint=False
    ),
    description="Driver-based demand forecast — evolves the hourly SHAPE, not just the level, from population/GDP growth + electrified heat/EV additions. grow_sheets lists the demand series sheets to evolve (default ['loads-p_set'] only — pass more for a multi-sheet demand model). snapshot_weight is hours per snapshot; set it on 3-hourly / typical-day models or the added heat/EV GWh is mis-scaled.",
)
async def driver_forecast(
    from_year: int,
    to_year: int,
    pop_growth_pct: float = 0.0,
    gdp_growth_pct: float = 0.0,
    gdp_elasticity: float = 0.5,
    heat_added_gwh: float = 0.0,
    ev_added_gwh: float = 0.0,
    grow_sheets: list[str] | None = None,
    snapshot_weight: float | None = None,
    confirm: bool = False,
) -> Any:
    client = get_client()
    args = {
        "popGrowthPct": pop_growth_pct,
        "gdpGrowthPct": gdp_growth_pct,
        "gdpElasticity": gdp_elasticity,
        "heatAddedGWh": heat_added_gwh,
        "evAddedGWh": ev_added_gwh,
        "growSheets": grow_sheets,
        "snapshotWeight": snapshot_weight,
    }
    if _needs_confirm(cheap=False) and not confirm:
        return _preview(
            f"Driver forecast {from_year}→{to_year}.",
            {"fromYear": from_year, "toYear": to_year, **args},
        )
    return await client.driver_forecast(from_year, to_year, **args)


@mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=True, openWorldHint=False
    ),
    description="Reshape per-region demand from an EV fleet's daily movement (home overnight, work daytime). home_shares / work_shares are {load_column: share} maps giving where the fleet sleeps vs works — that inter-region shift is the point of the tool, so pass them to move energy between regions (omit and the reshape only redistributes within each region by time of day). snapshot_weight is hours per snapshot (set it on 3-hourly / typical-day models, else the added GWh is mis-scaled). Applies to the demand series sheet.",
)
async def ev_reshape_demand(
    fleet_size: float,
    kwh_per_vehicle_day: float = 7.0,
    home_charging_share: float = 0.7,
    home_shares: dict[str, float] | None = None,
    work_shares: dict[str, float] | None = None,
    snapshot_weight: float | None = None,
    sheet: str = "loads-p_set",
    confirm: bool = False,
) -> Any:
    client = get_client()
    args = {
        "kwhPerVehicleDay": kwh_per_vehicle_day,
        "homeChargingShare": home_charging_share,
        "homeShares": home_shares,
        "workShares": work_shares,
        "snapshotWeight": snapshot_weight,
        "sheet": sheet,
    }
    if _needs_confirm(cheap=False) and not confirm:
        return _preview(
            f"Reshape {sheet!r} for an EV fleet of {fleet_size:g}.",
            {"fleetSize": fleet_size, **args},
        )
    return await client.ev_reshape_demand(fleet_size, **args)


# Tool areas (see catalogue.py).
declare_areas({
    "forecast_demand": "transforms",
    "driver_forecast": "transforms",
    "ev_reshape_demand": "transforms",
})
