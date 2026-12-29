"""Demand-response module tools.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.

* ``get_demand_response``         - read-only: the ``dr_*`` rows the demand-response module would write, and those it wrote.
* ``list_flex_demand``            - read-only: the flexible demand resources of the project (``RAGNAROK_FlexDemand``).
* ``set_flex_demand``             - WRITE (gated): add or replace one resource.
* ``remove_flex_demand``          - WRITE (gated): remove one resource.
* ``preview_flex_demand``         - read-only: the PyPSA components a run would add for them.
* ``apply_demand_response``       - WRITE (gated, confirm=true): write those rows into the workbook (a disabled config removes them).
"""
from __future__ import annotations

from typing import Any

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import _MUT, _RO, _needs_confirm, _preview, get_client, mcp


async def _post(path: str, body: dict[str, Any]) -> dict[str, Any]:
    client = get_client()
    return await client._post(path, {"sessionId": client.session_id, **body})


_DR_CONFIG = (
    "config = options.demandResponseConfig: {enabled, shiftFraction (0-1 of each load's peak), maxShiftHours, elasticEnabled, elasticFraction, wtpMax, "
    "elasticTiers (steps of the demand curve; blank = the setting of a new project), loads (names; empty = all)}. enabled needs shiftFraction and maxShiftHours, "
    "elasticEnabled needs elasticFraction and wtpMax: a missing one is an error with its name. "
)


@mcp.tool(annotations=_RO, description=(
    "Demand response as workbook rows: what the module would write for a config (shiftable load: bus dr_<load>, link drlink_<load> from the parent bus with "
    "p_nom = peak + buffer, cyclic store drstore_<load> with e_nom = buffer x hours, the load moved onto dr_<load>; price-elastic: generators "
    "load_shedding_elastic_<load>_<k> with a stepped willingness to pay) and the dr_* rows the workbook already has. " + _DR_CONFIG + "Read-only."))
async def get_demand_response(config: dict[str, Any] | None = None, pathway_config: dict[str, Any] | None = None) -> Any:
    return await _post("/api/demand-response/preview", {"config": config, "pathwayConfig": pathway_config})


@mcp.tool(annotations=_MUT, description=(
    "Write the demand-response module's rows into the working model (buses / links / stores / loads / generators / carriers), replacing its previous dr_* "
    "rows; the run then builds what the workbook holds. A config with enabled and elasticEnabled false removes the rows (loads back on their bus). "
    + _DR_CONFIG + "Without confirm=true it returns the preview."))
async def apply_demand_response(config: dict[str, Any] | None = None, pathway_config: dict[str, Any] | None = None, confirm: bool = False) -> Any:
    body = {"config": config, "pathwayConfig": pathway_config}
    if _needs_confirm(cheap=False) and not confirm:
        prev = await _post("/api/demand-response/preview", body)
        return _preview("Write the demand-response rows into the model.", prev)
    return await _post("/api/demand-response/apply", body)


_FLEX = (
    "A resource is one flexible demand: kind 'shift' (a load is served in full, its draw from the grid moves in time), 'reduce' (part of a load is not served, "
    "e.g. lifts off, slower inference; several rows on one load make a stepped curve), 'serve' (work at a bus that needs an amount of energy by a deadline, e.g. a training job) or "
    "'site' (one place where a load or a serve resource may draw; the sites of one demand share it in every hour, e.g. a cluster of data centres, EVs that charge in several places). "
)


@mcp.tool(annotations=_RO, description=(
    "List the flexible demand resources of the project (sheet RAGNAROK_FlexDemand), with the loads and buses a resource can name. " + _FLEX +
    "problem is the reason a run would stop, or null. The older shift and elastic settings are read with get_demand_response. Read-only."))
async def list_flex_demand() -> Any:
    client = get_client()
    return await client._get("/api/flex-demand", params={"session_id": client.session_id})


@mcp.tool(annotations=_MUT, description=(
    "Add a flexible demand resource to the project, or replace the one of the same name. " + _FLEX +
    "p_min_mw / p_max_mw: limits in MW of the draw from the grid (shift, serve, site) or of the reduction (reduce); p_max_mw is needed, as a number or as p_max_series. "
    "energy_mwh: shift = most energy ahead or behind (needed), serve = energy the work needs (needed), reduce = most reduced (blank = no limit). "
    "per: the energy counts in each day, week, month, year or number of hours such as 36h (production pace, daily quota); for shift what moved is settled at the end of each; blank = the whole run. "
    "start / end: first and last snapshot it may act in, end is the deadline (blank = the whole run). ramp_mw_per_h: largest change of power, both ways. "
    "cost per MWh: reduce = of a reduced MWh (needed), serve = of a MWh not served by the deadline (blank = all must be served), shift = of a MWh moved (blank = free), site = of a MWh drawn there (blank = 0). "
    "site: load = the load or serve resource it draws for, bus = where it draws, factor = MWh drawn per MWh served (loss, overhead; blank = 1), no energy_mwh or per; "
    "the sites replace the demand's own bus, so list that bus as a site too if it may draw there. "
    "Limits on calls, reduce only (a call = a stretch of hours with a reduction): max_calls (in the run, or in each per), min_call_h / max_call_h = shortest / longest call in hours, "
    "rest_h = least hours between two calls, levels = the only reductions it can make, '10, 20' in MW or '10%, 20%' of the load (slow-down steps; p_max_mw may then stay blank). They need p_min_mw above 0 "
    "(the least while a call lasts) or levels, and use on/off variables, so the run is slower and has no reliable prices; LT and MT of a chain and Force LP relax them. "
    "p_min_series / p_max_series: MW by hour, one number per snapshot in order; [] removes them, omitted keeps them. The run builds the resource by itself, there is no apply step."))
async def set_flex_demand(
    name: str, kind: str, load: str | None = None, bus: str | None = None, p_min_mw: float | None = None, p_max_mw: float | None = None,
    energy_mwh: float | None = None, per: str | None = None, start: str | None = None, end: str | None = None, ramp_mw_per_h: float | None = None, cost: float | None = None,
    factor: float | None = None, max_calls: int | None = None, min_call_h: float | None = None, max_call_h: float | None = None, rest_h: float | None = None,
    levels: str | None = None, p_min_series: list[float | None] | None = None, p_max_series: list[float | None] | None = None, confirm: bool = False,
) -> Any:
    row = {"name": name, "kind": kind, "load": load, "bus": bus, "p_min_mw": p_min_mw, "p_max_mw": p_max_mw, "energy_mwh": energy_mwh,
           "per": per, "start": start, "end": end, "ramp_mw_per_h": ramp_mw_per_h, "cost": cost, "factor": factor,
           "max_calls": max_calls, "min_call_h": min_call_h, "max_call_h": max_call_h, "rest_h": rest_h, "levels": levels}
    row = {k: v for k, v in row.items() if v is not None}
    if _needs_confirm(cheap=True) and not confirm:
        return _preview("Add or replace this flexible demand resource.", {
            "resource": row, "hourlyMinValues": None if p_min_series is None else len(p_min_series),
            "hourlyMaxValues": None if p_max_series is None else len(p_max_series)})
    return await _post("/api/flex-demand/set", {"resource": row, "pMinSeries": p_min_series, "pMaxSeries": p_max_series})


@mcp.tool(annotations=_MUT, description=(
    "Remove a flexible demand resource from the project by name, with its hourly limits. The load itself stays."))
async def remove_flex_demand(name: str, confirm: bool = False) -> Any:
    if _needs_confirm(cheap=True) and not confirm:
        return _preview("Remove this flexible demand resource.", {"name": name})
    return await _post("/api/flex-demand/remove", {"name": name})


@mcp.tool(annotations=_RO, description=(
    "Preview what a run would add to the network for the flexible demand resources: the buses, links, stores and priced generators with their sizes, over all "
    "snapshots of the model. It checks the limits, windows and energy against the loads like a run and answers with the reason when a resource cannot work. Read-only."))
async def preview_flex_demand(pathway_config: dict[str, Any] | None = None) -> Any:
    return await _post("/api/flex-demand/preview", {"pathwayConfig": pathway_config})


# Tool areas (see catalogue.py).
declare_areas({
    "get_demand_response": "policy",
    "apply_demand_response": "policy",
    "list_flex_demand": "policy",
    "set_flex_demand": "policy",
    "remove_flex_demand": "policy",
    "preview_flex_demand": "policy",
})
