"""EV-demand tool: EV movement between regions in the demand series.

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
    description="Reshape per-region demand from an EV fleet's daily movement (charging at home and at work). With vehicles these are required: kwh_per_vehicle_day (charging energy of a vehicle in a day), home_charging_share (0 to 1), home_profile (24 weights by hour of day) unless that share is 0, work_profile (24 weights) unless it is 1; a missing one is an error with its name. home_shares / work_shares are {load_column: share} maps giving where the fleet sleeps vs works — that inter-region shift is the point of the tool, so pass them to move energy between regions (omit and the reshape only redistributes within each region by time of day). snapshot_weight is hours per snapshot (set it on 3-hourly / typical-day models, else the added GWh is mis-scaled). Applies to the demand series sheet. Computed from the original demand: mode 'replace' (default) takes the place of the charging load that is applied already, 'add' adds another fleet. fleet_size 0 takes it out.",
)
async def ev_reshape_demand(
    fleet_size: float,
    kwh_per_vehicle_day: float | None = None,
    home_charging_share: float | None = None,
    home_shares: dict[str, float] | None = None,
    work_shares: dict[str, float] | None = None,
    snapshot_weight: float | None = None,
    sheet: str = "loads-p_set",
    confirm: bool = False,
    mode: str = "replace",
    home_profile: list[float] | None = None,
    work_profile: list[float] | None = None,
) -> Any:
    client = get_client()
    args = {
        "kwhPerVehicleDay": kwh_per_vehicle_day,
        "homeChargingShare": home_charging_share,
        "homeShares": home_shares,
        "workShares": work_shares,
        "snapshotWeight": snapshot_weight,
        "sheet": sheet,
        "mode": mode,
        "homeProfile": home_profile,
        "workProfile": work_profile,
    }
    if _needs_confirm(cheap=False) and not confirm:
        return _preview(
            f"Reshape {sheet!r} for an EV fleet of {fleet_size:g}.",
            {"fleetSize": fleet_size, **args},
        )
    return await client.ev_reshape_demand(fleet_size, **args)


# Tool areas (see catalogue.py).
declare_areas({
    "ev_reshape_demand": "transforms",
})
