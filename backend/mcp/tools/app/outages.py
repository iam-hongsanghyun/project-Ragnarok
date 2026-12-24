"""Outage tools: the placement and the schedule of planned outages, and partial outages.
Thin wrappers over ``/api/chain/*``; nothing here imports ``backend.app``.

* ``get_maintenance_plan`` - read-only: where the placement would put every outage, the schedule and the limits.
* ``place_maintenance``  - WRITE: put those dates into the project.
* ``get_partial_outages`` / ``set_partial_outages`` - units that can be partly out (READ / WRITE).
* ``set_maintenance_schedule`` - WRITE: the user's own dates, and the limits of the placement.
"""
from __future__ import annotations

from typing import Any

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import _EDIT, _RO, _needs_confirm, _preview, get_client, mcp


async def _post(path: str, body: dict[str, Any]) -> Any:
    client = get_client()
    return await client._post(path, {"sessionId": client.session_id, **body})


@mcp.tool(annotations=_RO, description=(
    "Where planned outages would go, without changing anything: per unit its class (schedule: own dates; series: the outage is in p_max_pu; place; "
    "none) with the reason and its outages, the daily peak net load before and after (MW), and the schedule and limits now in the project. A unit "
    "states its need with set_maintenance (maintenance_duration, maintenance_events, maintenance_pu). When something does not fit, the error names "
    "the units and the limits. settings: placeMethod, placeSeconds, zeroRunHours, pasaReserve for this call. With pasaReserve on, the peaks include the operating reserve; reserve says so."))
async def get_maintenance_plan(settings: dict[str, Any] | None = None) -> Any:
    client = get_client()
    sheets = await client._get("/api/chain/maintenance", {"session_id": client.session_id})
    return {**sheets, **await _post("/api/chain/maintenance/place", {"settings": settings or {}, "apply": False})}


@mcp.tool(annotations=_EDIT, description=(
    "Place planned outages on the days with most room and write them into the project (sheet RAGNAROK_MaintenanceSchedule). The user's own rows "
    "stay; earlier placements are made anew. Every later run obeys the dates, and rolling runs become possible. See get_maintenance_plan first. A "
    "chain does this for its own run by itself."))
async def place_maintenance(settings: dict[str, Any] | None = None, confirm: bool = False) -> Any:
    if _needs_confirm(cheap=True) and not confirm:
        return _preview("Write these outages into the project.", await get_maintenance_plan(settings))
    return await _post("/api/chain/maintenance/place", {"settings": settings or {}, "apply": True})


@mcp.tool(annotations=_EDIT, description=(
    "Replace the maintenance schedule, the placement limits, or both (a part left out stays; [] empties it). schedule: [{component: generators | "
    "links | processes, name, start, end (YYYY-MM-DD, last day included), share_out (0 to 1, blank = 1, all of it), source (user = kept, the default here; placed = made anew by place_maintenance)}]. rules: [{rule: group | crew (max_units and / or "
    "max_mw out at once) | gap (min_days between two outages of a unit) | allowed | excluded (start, end as MM-DD or YYYY-MM-DD), column and values "
    "(which units: a column such as name, carrier, owner, bus and its values, comma separated; blank = all), per (one limit for each value of this "
    "column)}]. Read both with get_maintenance_plan."))
async def set_maintenance_schedule(
    schedule: list[dict[str, Any]] | None = None, rules: list[dict[str, Any]] | None = None, confirm: bool = False,
) -> Any:
    body = {"schedule": schedule, "rules": rules}
    if _needs_confirm(cheap=True) and not confirm:
        return _preview("Replace these maintenance sheets of the project.", {k: v for k, v in body.items() if v is not None})
    return await _post("/api/chain/maintenance", body)


@mcp.tool(annotations=_RO, description=(
    "The units that can be partly out, and problem: what a run would refuse (null = nothing). Rows as in set_partial_outages. preview_chain "
    "lists every unit that can fail with its rates."))
async def get_partial_outages() -> Any:
    client = get_client()
    return await client._get("/api/chain/partial-outages", {"session_id": client.session_id})


@mcp.tool(annotations=_EDIT, description=(
    "Give units a third outage state, partly out, next to up and out. rows replaces the whole list ([] = no unit has one): [{component: generators | "
    "links, name, partial_outage_rate (share of time, 0 to below 1; below 1 together with forced_outage_rate; 0 = off), partial_outage_capacity_pu "
    "(share of the capacity that is left, above 0 and below 1), partial_outage_repair_hours (mean length in h; null = mean_time_to_repair)}]. Used wherever outages "
    "are sampled: chain settings outages and adequacyLoop, and the studies outageMcConfig, elccConfig and convergenceConfig (generators only). Wind and "
    "solar have no forced outages. Stored as columns of the sheets generators and links; a value that cannot be used stops the run."))
async def set_partial_outages(rows: list[dict[str, Any]], confirm: bool = False) -> Any:
    if _needs_confirm(cheap=True) and not confirm:
        return _preview("Replace the partial outages of the project.", await _post("/api/chain/partial-outages", {"rows": rows, "apply": False}))
    return await _post("/api/chain/partial-outages", {"rows": rows})


# Tool areas (see catalogue.py).
declare_areas({
    "get_maintenance_plan": "time_ops",
    "place_maintenance": "time_ops",
    "set_maintenance_schedule": "time_ops",
    "get_partial_outages": "time_ops",
    "set_partial_outages": "time_ops",
})
