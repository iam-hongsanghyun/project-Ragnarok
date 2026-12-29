"""Outage tools: outages and maintenance by part of the system, the placement and the schedule of planned outages, and partial outages.
Thin wrappers over ``/api/outages`` and ``/api/chain/*``; nothing here imports ``backend.app``. ``part`` is network, generation, renewables or storage;
without it a tool acts on the whole system.

* ``get_outages`` / ``set_outages`` - the assets of a part, what can be set for each, and its outage and maintenance columns (READ / WRITE).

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


async def _get(path: str, part: str | None) -> Any:
    client = get_client()
    return await client._get(path, {"session_id": client.session_id, **_part(part)})


def _part(part: str | None) -> dict[str, str]:
    """Sent only when the call names one, so a call without it is the call of before."""
    return {} if part is None else {"part": part}


@mcp.tool(annotations=_RO, description=(
    "Outages and maintenance by part of the system: network, generation, renewables, storage (part blank = all four, and withoutPart: the assets that "
    "belong to none, as an electrolyser). Per part: note (what can and cannot be set there), settings (the chain settings that act on it, each one value for the whole "
    "system: change them with set_chain_settings) and assets: component, name, carrier, fails (default: a dispatchable generator, which a chain fails only when it states an outage rate and a repair time and for which a study after a solve needs them; "
    "stated: only when it states one; never), columns (what set_outages may set for it), values, schedule (its dates)."))
async def get_outages(part: str | None = None) -> Any:
    return await _get("/api/outages", part)


@mcp.tool(annotations=_EDIT, description=(
    "Set outage and maintenance columns of assets of one part (network | generation | renewables | storage). rows: [{component, name, <column>: value}]; a column "
    "that is left out stays, null clears it. Which columns an asset has: get_outages. forced_outage_rate and partial_outage_rate: share of time, 0 to "
    "below 1; mean_time_to_repair and partial_outage_repair_hours: h; outage_unit_mw: MW of one unit of a row that stands for several; partial_outage_capacity_pu: share left; "
    "maintainable: true or false; maintenance_duration: h; maintenance_events: count; maintenance_pu: share out; maintenance_source: how a run reads the series of the asset. "
    "An asset of another part, or a value that a run would refuse, changes nothing. Dates: set_maintenance_schedule."))
async def set_outages(part: str, rows: list[dict[str, Any]], confirm: bool = False) -> Any:
    if _needs_confirm(cheap=True) and not confirm:
        return _preview(f"Write these outage columns of {part} into the project.", await _post("/api/outages", {"part": part, "rows": rows, "apply": False}))
    return await _post("/api/outages", {"part": part, "rows": rows, "apply": True})


@mcp.tool(annotations=_RO, description=(
    "Where planned outages would go, without changing anything: per unit its class (schedule: own dates; series: the outage is in p_max_pu; place; "
    "none) with the reason and its outages, the daily peak net load before and after (MW), and the schedule and limits now in the project. A unit "
    "states its need with set_maintenance (maintenance_duration, maintenance_events, maintenance_pu). When something does not fit, the error names "
    "the units and the limits. settings: placeMethod, placeSeconds, zeroRunHours, pasaReserve for this call. With pasaReserve on, the peaks include the operating reserve; reserve says so. "
    "part (network | generation | renewables | storage): list only its units; the dates are still found for all parts together."))
async def get_maintenance_plan(settings: dict[str, Any] | None = None, part: str | None = None) -> Any:
    sheets = await _get("/api/chain/maintenance", part)
    return {**sheets, **await _post("/api/chain/maintenance/place", {"settings": settings or {}, "apply": False, **_part(part)})}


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
    "column)}]. Read both with get_maintenance_plan. part (network | generation | renewables | storage): schedule replaces only the dates of its units; "
    "rules count every unit, so send them without a part."))
async def set_maintenance_schedule(
    schedule: list[dict[str, Any]] | None = None, rules: list[dict[str, Any]] | None = None, confirm: bool = False, part: str | None = None,
) -> Any:
    body = {"schedule": schedule, "rules": rules, **_part(part)}
    if _needs_confirm(cheap=True) and not confirm:
        return _preview("Replace these maintenance sheets of the project.", {k: v for k, v in body.items() if v is not None})
    return await _post("/api/chain/maintenance", body)


@mcp.tool(annotations=_RO, description=(
    "The units that can be partly out, and problem: what a run would refuse (null = nothing). Rows as in set_partial_outages. preview_chain "
    "lists every unit that can fail with its rates. part (network | generation | renewables | storage): only its units."))
async def get_partial_outages(part: str | None = None) -> Any:
    return await _get("/api/chain/partial-outages", part)


@mcp.tool(annotations=_EDIT, description=(
    "Give units a third outage state, partly out, next to up and out. rows replaces the whole list ([] = no unit has one): [{component: generators | "
    "links, name, partial_outage_rate (share of time, 0 to below 1; below 1 together with forced_outage_rate; 0 = off), partial_outage_capacity_pu "
    "(share of the capacity that is left, above 0 and below 1), partial_outage_repair_hours (mean length in h; null = mean_time_to_repair)}]. Used wherever outages "
    "are sampled: chain settings outages and adequacyLoop, and the studies outageMcConfig, elccConfig and convergenceConfig (generators only). Wind and "
    "solar have no forced outages. Stored as columns of the sheets generators and links; a value that cannot be used stops the run. "
    "part (network | generation | renewables | storage): rows replaces only the list of its units."))
async def set_partial_outages(rows: list[dict[str, Any]], confirm: bool = False, part: str | None = None) -> Any:
    if _needs_confirm(cheap=True) and not confirm:
        return _preview("Replace the partial outages of the project.", await _post("/api/chain/partial-outages", {"rows": rows, "apply": False, **_part(part)}))
    return await _post("/api/chain/partial-outages", {"rows": rows, **_part(part)})


# Tool areas (see catalogue.py).
declare_areas({
    "get_outages": "time_ops",
    "set_outages": "time_ops",
    "get_maintenance_plan": "time_ops",
    "place_maintenance": "time_ops",
    "set_maintenance_schedule": "time_ops",
    "get_partial_outages": "time_ops",
    "set_partial_outages": "time_ops",
})
