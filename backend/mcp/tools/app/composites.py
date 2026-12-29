"""Build plant tools: a plant-type catalogue, add / edit / remove one plant as a unit, and results grouped by plant.

Registered on the shared ``mcp`` object from :mod:`backend.mcp.server`. Thin
wrappers over ``/api/build/plant*`` through the :class:`RagnarokClient`; nothing here imports ``backend.app``.

Tools:

* ``list_plant_types`` - read-only: the plant types (generator, bess, ccgt, ocgt, cofiring_simple, cofiring_network, p2x,
  hydro_cascade),
  their fields with units and what a blank one means.
* ``load_plant_technology_data`` - the example values of the technology file as inputs: returned, or WRITTEN into a plant (gated, confirm=true).
* ``list_plants``      - read-only: the plants in the working model (one card each: id, type, bus, capacity, components).
* ``add_plant``        - WRITE (gated, confirm=true): build a plant (bus + capacity + a few fields) into the working model.
* ``edit_plant``       - WRITE (gated, confirm=true): re-derive a plant's components from its stored spec plus a patch.
* ``remove_plant``     - WRITE (gated, confirm=true): delete all of a plant's components and nothing else.
* ``place_composite`` / ``detach_composite`` / ``sync_composites`` / ``save_composite_template`` / ``delete_composite_template`` - WRITE (gated);
  ``list_composite_templates`` - read-only.
* ``get_plant_results``- read-only: results of a stored run grouped by plant (generation, capacity factor, fuel, H2 share, avoided CO2, starts; water balance per dam).

The H2 blend-share limits of the fuel-network plants are a run option (``options.cofiringConfig``): pass it to ``submit_solve``;
``describe_run_options(key="options.cofiringConfig")`` documents every field. ``add_conversion`` builds its CCGT and OCGT through the same builder.
"""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import quote

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import _MUT, _RO, _needs_confirm, _preview, get_client, mcp

from ..run.run_settings import project_setting


async def _post(path: str, body: dict[str, Any]) -> dict[str, Any]:
    client = get_client()
    return await client._post(path, {"sessionId": client.session_id, **body})


def _trim(res: dict[str, Any]) -> dict[str, Any]:
    keep = ("applied", "plantId", "type", "rowCounts", "removed", "kept", "summary", "warnings", "spec")
    out = {k: res.get(k) for k in keep if k in res}
    # What was worked out from the inputs, as the form shows it: part-load line, start costs, dams, operating configurations.
    derived = {k: v for k, v in (res.get("registry") or {}).items() if k in ("partLoad", "startCosts", "hydro", "configurations") and v}
    return {**out, "derived": derived} if derived else out


async def _with_project_rate(type: str, spec: dict[str, Any] | None) -> dict[str, Any]:
    """``spec`` with the project's discount rate where it states none, as the form fills it in."""
    spec = dict(spec or {})
    if type != "hydro_cascade" and spec.get("discountRate") in (None, ""):
        rate = await project_setting("discountRate")
        if rate is not None:
            spec["discountRate"] = rate
    return spec


@mcp.tool(
    annotations=_RO,
    description=(
        "List the plant types add_plant accepts (CCGT, OCGT gas turbine, BESS battery, pumped hydro, generator, gas + hydrogen co-firing, P2X, hydro cascade) with fields and units. Plant types Build can add as ONE unit: generator, bess (battery StorageUnit), pumped_hydro (StorageUnit with a pump and a turbine; state pNom, pumpPower, maxHours and cyclicSoc, and overnightCost with lifetime when the solver sizes it), ccgt, ocgt (gas turbines with cost, "
        "efficiency, minimum load, start-up cost and unit commitment when committable, plus opt-in advanced fields for a committable unit of fixed size: minLoadEfficiency (part-load efficiency: no-load fuel + incremental heat rate), startCostHot / startCostWarm / startCostCold with startWarmAfterHours / startColdAfterHours (start cost by offline time, run through a plants-module constraint) and startUpMinutes / shutDownMinutes (PyPSA ramp_limit_start_up / _shut_down); the ramp rate (per minute) and the minimum up / down times (hours) are written to RAGNAROK_TimeUnits and converted for the run's snapshot weights at solve time, see get_time_units), cofiring_simple (one generator burning a fixed gas / H2 blend: "
        "cost and CO2 factor from the share), cofiring_network (gas bus + H2 bus -> fuel bus -> turbine, blend limited by options.cofiringConfig or the plant's "
        "blendMin / blendMax), p2x (electrolyser chain) and hydro_cascade (several dams on one river: reservoir and run-of-river, the water a dam releases reaches the dam below after a travel time; its `dams` field is a table and lists its columns with units; head is constant per dam; needs no pNom). ccgt and cofiring_network also take operating configurations (1 GT open cycle, 1 GT + ST, 2 GT + ST ...): the tables `configurations` and `transitions` with their columns and units, startConfiguration, availabilityBasis and configurationReserve. Each entry lists its fields (key, label, unit, blank = what leaving it out means); the entries of `params` are the technology values, given as spec.params = {key: value}. Every plant needs a bus and a "
        "capacity (pNom MW, or extendable=true). No number is filled in: a blank efficiency is 1, a blank lifetime has no end, a blank option is off, and a cost or price the build needs is refused by name. Ask the user for the values, or offer load_plant_technology_data (types with loadable=true). part = generation | storage | demand returns only the types of that part."
    ),
)
async def list_plant_types(include_technologies: bool = False, part: str | None = None) -> Any:
    client = get_client()
    out = await client._get("/api/build/plant/types", {"part": part})
    if include_technologies:
        out["technologies"] = await client._get("/api/build/plant/technologies")
    return out


@mcp.tool(
    annotations=_MUT,
    description=(
        "Load technology data for a plant: the example values of the technology file (efficiency, cost, lifetime, fuel price, ... with sources, costs in EUR) as inputs of a plant type. Nothing reads that file by itself: "
        "call this only when the user asks for it. Give type (list_plant_types, loadable=true) to get `spec`, to edit and pass to add_plant with bus and capacity; or plant_id to write the values into a plant of the model "
        "(without confirm=true the preview). choices = the plant's choices that decide which values it takes, e.g. {'turbine': 'ccgt'} or {'product': 'NH3', 'electrolyserTech': 'aec'}. "
        "currency_per_eur = the project's currency for 1 EUR, required unless the project is in EUR."
    ),
)
async def load_plant_technology_data(type: str | None = None, plant_id: str | None = None, choices: dict[str, Any] | None = None, currency_per_eur: float | None = None, confirm: bool = False) -> Any:
    client = get_client()
    if (type is None) == (plant_id is None):
        return {"error": "Give type (to get the values) or plant_id (to write them into that plant)."}
    chosen = dict(choices or {})
    if plant_id is not None:
        cards = (await client._get("/api/build/plants", {"session_id": client.session_id})).get("plants") or []
        card = next((p for p in cards if p.get("plantId") == plant_id), None)
        if card is None or not card.get("type"):
            return {"error": f"No plant {plant_id!r} with a type in the working model.", "options": [p.get("plantId") for p in cards]}
        type = str(card["type"])
        chosen = {**{k: v for k, v in (card.get("spec") or {}).items() if isinstance(v, (str, bool))}, **chosen}
    found = await client._get("/api/build/plant/technologies", {"type": type, "choices": json.dumps(chosen), "currency_per_eur": currency_per_eur, "session_id": client.session_id})
    if plant_id is None:
        return {k: found.get(k) for k in ("type", "spec", "basis", "file")}
    return await edit_plant(plant_id, {**dict(choices or {}), **found["spec"]}, confirm=confirm)


_PLANT_LIST_CAP = 50


@mcp.tool(
    annotations=_RO,
    description=(
        "List of the power plants in the working model (which plants are in it): one card each with plantId, type (ccgt, ocgt, bess, generator, cofiring_*, p2x), label, bus, capacityMwEl, extendable, editable and a component count. "
        "Use the plantId with edit_plant, remove_plant, detach_composite, save_composite_template and get_plant_results; list_plant_types is the catalogue of what add_plant can build. "
        "plant_type filters by type and part (generation | storage | demand) by the part of the power system a type belongs to; include_spec=true adds each plant's stored spec and include_components=true the component rows it owns (large). At most `limit` plants (default 50) are returned, "
        "with a truncation notice that says how to narrow."
    ),
)
async def list_plants(plant_type: str | None = None, include_spec: bool = False, include_components: bool = False, limit: int = _PLANT_LIST_CAP, part: str | None = None) -> Any:
    client = get_client()
    res = await client._get("/api/build/plants", {"session_id": client.session_id, "part": part})
    plants = [p for p in res.get("plants") or [] if not plant_type or p.get("type") == plant_type]
    shown = plants[: max(1, int(limit))]
    cards = []
    for p in shown:
        card = {k: v for k, v in p.items() if k not in ("spec", "components")}
        card["componentCount"] = len(p.get("components") or [])
        if include_spec:
            card["spec"] = p.get("spec")
        if include_components:
            card["components"] = p.get("components")
        cards.append(card)
    out: dict[str, Any] = {"plants": cards, "total": len(plants), "returned": len(cards)}
    if len(cards) < len(plants):
        out["truncated"] = f"Showing {len(cards)} of {len(plants)} plants; narrow with plant_type, or raise limit."
    return out


@mcp.tool(
    annotations=_MUT,
    description=(
        "Add a plant: put a CCGT, OCGT gas turbine, BESS battery, plain generator, gas + hydrogen co-firing, P2X plant or hydro cascade (dams on one river) on a bus of the model as one unit, with part-load, ramp and start-up characteristics. type (see list_plant_types), bus, capacity and the type's fields in a flat spec, e.g. "
        "{'plantId': 'unit1', 'bus': 'grid', 'pNom': 400, 'efficiency': E, 'gasPrice': P} for a ccgt, or additionally {'committable': true, 'params': {'ccgt.min_load': L}, 'minLoadEfficiency': 0.52, 'startCostHot': 60, 'startCostWarm': 90, 'startWarmAfterHours': 8, 'startCostCold': 130, 'startColdAfterHours': 48} for a ccgt with part-load efficiency and hot / warm / cold start costs (the preview lists the derived values), or {'turbine': 'ccgt', 'h2Share': 0.3, 'h2ShareUnit': 'vol'} for cofiring_simple, "
        "or {'turbine': 'ccgt', 'blendMax': 0.3, 'blendUnit': 'vol', 'blendScope': 'hourly'} for cofiring_network, or {'plantId': 'river1', 'bus': 'grid', 'dams': [{'name': 'upper', 'downstream': 'lower', 'turbineMw': T1, 'headM': H1, 'reservoirM3': V1, 'inflowM3s': Q1, 'travelTimeH': H}, {'name': 'lower', 'turbineMw': T2, 'energyPerWaterKwhM3': K2}]} for hydro_cascade (one entry per dam, the user's own numbers; inflowM3s is a number in m3/s, a list with one value per snapshot, or {'sheet': time-series sheet, 'column': name} holding m3/s; ask the user for missing dam data, do not invent it), or a ccgt that switches between operating configurations: {'configurations': [{'name': '1 GT', 'minMw': A, 'maxMw': B, 'efficiency': E1}, {'name': '1 GT + ST', 'minMw': C, 'maxMw': D, 'heatRateGjPerMwh': H, 'minUpHours': U}], 'transitions': [{'from': 'off', 'to': '1 GT', 'cost': K}, {'from': '1 GT', 'to': '1 GT + ST', 'cost': K2, 'fuelMwhTh': F, 'hours': T}, {'from': '1 GT + ST', 'to': '1 GT'}, {'from': '1 GT', 'to': 'off'}], 'startConfiguration': 'off'} (any number of each; only stated transitions can happen, a start goes from off and a shutdown to off; the capacity is the largest maxMw; ask the user for the numbers, do not invent them). The preview is the check: a table that cannot work is refused with the reason, and `warnings` names what was filled in or cannot be reached. No value is filled in: a missing one that the build needs is refused by name; ask the user, or offer load_plant_technology_data. Every component it creates carries the plant id in its "
        "`plant` column. discountRate is the project's unless the spec states one. `derived` holds the values worked out from the inputs. part (generation | storage | demand) refuses a type of another part. Without confirm=true it returns the preview of what would be merged."
    ),
)
async def add_plant(type: str, spec: dict[str, Any] | None = None, confirm: bool = False, part: str | None = None) -> Any:
    spec = await _with_project_rate(type, spec)
    if _needs_confirm(cheap=False) and not confirm:
        prev = await _post("/api/build/plant", {"type": type, "spec": spec, "part": part, "apply": False})
        return _preview(f"Add a {type} plant to the working model.", _trim(prev))
    return _trim(await _post("/api/build/plant", {"type": type, "spec": spec, "part": part, "apply": True}))


@mcp.tool(
    annotations=_MUT,
    description=(
        "Edit a CCGT / OCGT / BESS battery / co-firing plant or hydro cascade (change capacity, bus, efficiency, hydrogen share, dams). 'spec' is a patch laid over the plant's stored spec, and ALL its components are re-derived (old rows removed, new ones merged); buses and "
        "carriers other components use are kept. For a hydro_cascade, 'dams' may be a mapping by dam name: {'dams': {'upper': {'turbineMw': 60}}} changes only that field of that dam, a new name adds a dam and null removes one; a list replaces the whole table. 'configurations' and 'transitions' of a ccgt or cofiring_network plant take the same form, by configuration name and by 'from -> to': {'configurations': {'1 GT': {'maxMw': 65}}, 'transitions': {'1 GT -> 1 GT + ST': {'cost': 200}, 'off -> 1 GT + ST': null}}; transitions follow a configuration renamed this way, and configurations = [] makes it a plain plant again. A plant imported without a registry row cannot be edited (remove it and add it again). Without confirm=true it "
        "returns the preview."
    ),
)
async def edit_plant(plant_id: str, spec: dict[str, Any], confirm: bool = False) -> Any:
    if _needs_confirm(cheap=False) and not confirm:
        prev = await _post("/api/build/plant/edit", {"plantId": plant_id, "spec": spec, "apply": False})
        return _preview(f"Re-derive plant {plant_id!r} with the given changes.", _trim(prev))
    return _trim(await _post("/api/build/plant/edit", {"plantId": plant_id, "spec": spec, "apply": True}))


@mcp.tool(
    annotations=_MUT,
    description=(
        "Remove a CCGT / OCGT / BESS battery / co-firing plant or hydro cascade. Deletes every component carrying its plant id (generators, links, processes, stores, loads, inflow series, the registry row and the buses / carriers only "
        "it uses) and nothing else; a bus or carrier another component still references is kept and released from the plant. Without confirm=true it returns the preview."
    ),
)
async def remove_plant(plant_id: str, confirm: bool = False) -> Any:
    if _needs_confirm(cheap=False) and not confirm:
        prev = await _post("/api/build/plant/delete", {"plantId": plant_id, "apply": False})
        return _preview(f"Remove plant {plant_id!r} and its components.", _trim(prev))
    return _trim(await _post("/api/build/plant/delete", {"plantId": plant_id, "apply": True}))


@mcp.tool(
    annotations=_RO,
    description=(
        "Results of a stored run grouped by plant id (server-side groupby): per plant the generation, capacity factor, full-load hours, starts (solved for committable units), "
        "operating / fixed / total cost (plus startCosts: starts by hot / warm / cold and what they cost, and standByCost, for a plant that uses those fields). totalCost includes the cost of starts ONLY for a plant with warm / cold start costs or with operating configurations; for every other plant the start-up and shut-down cost is left out, and `totalCostNote` says how many starts / stops at what cost are missing. Also revenue at the bus price and, for gas turbines and co-firing, the gas and H2 fuel use, the H2 share per hour (energy % and vol % "
        "equivalent), the CO2 emitted and the CO2 avoided against the same dispatch on 100 % gas; BESS charge / discharge and cycles; P2X LCOH; for a hydro cascade `dams`: per dam generation, water inflow, arrivals from upstream, turbined, spilled, start / end volume (m3), the balance error, release range (m3/s) and the water value; for a plant with operating configurations `configurations`: hours, output, fuel, mean efficiency and variable O&M of each configuration, count, cost and fuel of each transition, hours off, and with include_series the configuration of every snapshot. plant_id narrows to one, part (generation | storage | demand) to the plants of that part. "
        "Per-snapshot series are omitted unless include_series=true."
    ),
)
async def get_plant_results(run_name: str, plant_id: str | None = None, period: int | None = None, include_series: bool = False, part: str | None = None) -> Any:
    res = await get_client()._get(
        f"/api/build/plant/results/{quote(run_name, safe='')}", {"plant": plant_id, "period": period, "include_series": str(bool(include_series)).lower(), "part": part})
    if not include_series and isinstance(res, dict):
        res["seriesHint"] = "Per-snapshot series omitted; call with include_series=true to get them."
    return res


_KEEP_COMPOSITE = ("applied", "plantId", "plantIds", "instances", "template", "replaced", "rowCounts", "patches", "added", "warnings")


def _trim_composite(res: dict[str, Any]) -> dict[str, Any]:
    out = {k: res.get(k) for k in _KEEP_COMPOSITE if k in res}
    if "warnings" not in out and (found := (res.get("change") or {}).get("warnings")):      # a detach has them in its change
        out["warnings"] = found
    return out


@mcp.tool(
    annotations=_MUT,
    description=(
        "Place a composite (CCGT, OCGT, BESS, co-firing plant, P2X chain; not a hydro cascade, which belongs to one river) on several buses at once (copy-paste a plant onto N buses): one independent instance per bus, named <prefix>_<bus>, each a row of RAGNAROK_Composites. "
        "Give exactly ONE source: type + spec (as add_plant), from_plant (copy an existing composite's stored spec) or template (a saved template name, see list_composite_templates). "
        "buses = electricity bus names, each once, all in the model. share_ports=false (default) gives every instance its own fuel / H2 / product buses; true makes them share one set. "
        "A bad bus, a name clash or an unknown source returns an error sentence naming the valid choices. part (generation | storage | demand) refuses a source of another part. Without confirm=true it returns the preview of the instances."
    ),
)
async def place_composite(buses: list[str], type: str | None = None, spec: dict[str, Any] | None = None, from_plant: str | None = None,
                          template: str | None = None, prefix: str | None = None, share_ports: bool = False, confirm: bool = False, part: str | None = None) -> Any:
    if type:
        spec = await _with_project_rate(type, spec)
    body = {"type": type, "spec": spec or {}, "fromPlant": from_plant, "template": template, "buses": buses, "prefix": prefix, "sharePorts": share_ports, "part": part}
    if _needs_confirm(cheap=False) and not confirm:
        prev = await _post("/api/build/plant/place", {**body, "apply": False})
        return _preview(f"Place a composite on {len(buses)} bus(es) as independent instances.", _trim_composite(prev))
    return _trim_composite(await _post("/api/build/plant/place", {**body, "apply": True}))


@mcp.tool(
    annotations=_MUT,
    description=(
        "Detach a composite into ordinary rows: its generators, links, stores and buses stay with every value but are no longer one asset (the plant tag, the registry row and the RAGNAROK_Composites row are removed), "
        "so edit_plant / remove_plant and editing the sheet row no longer apply to them. Cannot be undone by a tool (re-add the plant to rebuild it). Without confirm=true it returns the preview of the rows released."
    ),
)
async def detach_composite(plant_id: str, confirm: bool = False) -> Any:
    if _needs_confirm(cheap=False) and not confirm:
        prev = await _post("/api/build/plant/detach", {"plantId": plant_id, "apply": False})
        change = prev.get("change") or {}
        return _preview(f"Detach composite {plant_id!r} into plain rows.", {"plantId": plant_id, "released": len(change.get("release") or []), "removed": {s: len(n) for s, n in (change.get("remove") or {}).items()}, "warnings": change.get("warnings") or []})
    return _trim_composite(await _post("/api/build/plant/detach", {"plantId": plant_id, "apply": True}))


@mcp.tool(
    annotations=_RO,
    description=(
        "List the saved composite templates (RAGNAROK_CompositeTemplates): name, plant type and the stored spec of each. Templates are what place_composite(template=...) places on several buses; "
        "save_composite_template creates one from an existing composite. part = generation | storage | demand returns only the templates of that part's types."
    ),
)
async def list_composite_templates(part: str | None = None) -> Any:
    client = get_client()
    return await client._get("/api/build/plant/templates", {"session_id": client.session_id, "part": part})


@mcp.tool(
    annotations=_MUT,
    description=(
        "Save an existing composite as a reusable template (its spec without plantId and bus) in RAGNAROK_CompositeTemplates. name defaults to <plant_id>_template; an existing template of that name is replaced. "
        "The composite must have been built by add_plant / the GUI (an imported plant has no stored spec). Without confirm=true it returns the preview."
    ),
)
async def save_composite_template(plant_id: str, name: str | None = None, confirm: bool = False) -> Any:
    body = {"plantId": plant_id, "name": name}
    if _needs_confirm(cheap=False) and not confirm:
        prev = await _post("/api/build/plant/template/save", {**body, "apply": False})
        return _preview(f"Save composite {plant_id!r} as template {prev.get('template')!r}.", _trim_composite(prev))
    return _trim_composite(await _post("/api/build/plant/template/save", {**body, "apply": True}))


@mcp.tool(
    annotations=_MUT,
    description=(
        "Delete a saved composite template by name (see list_composite_templates). Composites already placed from it are untouched. An unknown name returns an error listing the saved templates. Without confirm=true it returns the preview."
    ),
)
async def delete_composite_template(name: str, confirm: bool = False) -> Any:
    if _needs_confirm(cheap=False) and not confirm:
        prev = await _post("/api/build/plant/template/delete", {"name": name, "apply": False})
        return _preview(f"Delete composite template {name!r}.", {"template": prev.get("template")})
    return _trim_composite(await _post("/api/build/plant/template/delete", {"name": name, "apply": True}))


@mcp.tool(
    annotations=_MUT,
    description=(
        "Sync composites with their sheet rows: after RAGNAROK_Composites cells (bus, p_nom, build_year, lifetime, ports ...) were edited, re-expand every composite whose row differs from its stored spec so all its child rows follow; "
        "a composite whose row was added by hand is built too. Nothing to do returns an empty plantIds list. Without confirm=true it returns the preview (which composites change, with the cell patches)."
    ),
)
async def sync_composites(confirm: bool = False) -> Any:
    if _needs_confirm(cheap=False) and not confirm:
        prev = await _post("/api/build/composite/sync", {"apply": False})
        return _preview("Re-expand composites whose RAGNAROK_Composites row was edited.", _trim_composite(prev))
    return _trim_composite(await _post("/api/build/composite/sync", {"apply": True}))


# Tool areas (see catalogue.py).
declare_areas({
    "list_plants": "composites",
    "load_plant_technology_data": "composites",
    "list_plant_types": "composites",
    "add_plant": "composites",
    "edit_plant": "composites",
    "remove_plant": "composites",
    "get_plant_results": "composites",
    "place_composite": "composites",
    "detach_composite": "composites",
    "list_composite_templates": "composites",
    "save_composite_template": "composites",
    "delete_composite_template": "composites",
    "sync_composites": "composites",
})
