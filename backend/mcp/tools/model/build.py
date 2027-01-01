"""Build tools: snap to buses, conversion templates, merge of another model.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.

The maths lives in ``backend/model/build/snap.py``, ``conversions.py``, so the UI and these tools return the same numbers.

* ``snap_to_buses``    - WRITE/GATE: connect components with x/y to their nearest bus.
* ``list_conversions`` - read-only: the sector-coupling conversion templates.
* ``add_conversion``   - WRITE/GATE: add a conversion technology (Link + carrier bus + carriers + fuel supply).
* ``merge_models``     - WRITE/GATE: merge another model in.
"""
from __future__ import annotations

from typing import Any

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import _MUT, _RO, _apply_model, _gated_preview, _needs_confirm, _outcome, get_client, mcp

from ..run.run_settings import project_setting


@mcp.tool(
    annotations=_RO,
    description=(
        "The sector-coupling conversion templates (CCGT, OCGT, CHP, electrolyser, fuel cell, heat pump, resistive "
        "heater, gas boiler, methanation): what each connects, without numbers, plus the default "
        "anchor bus of the working model. capacityBasis says what a MW is counted by, for the size and the capital cost: electricity (CCGT, OCGT, CHP, fuel cell) or input (the others). Use with add_conversion."
    ),
)
async def list_conversions() -> Any:
    return await get_client().list_conversions()


@mcp.tool(
    annotations=_MUT,
    description=(
        "Forge spatial snap: set bus / bus0 / bus1 of every row on 'sheet' that carries x/y (x0/y0, x1/y1 for "
        "branches) to its nearest bus within 'buffer_km' (great-circle; needed, no default: left out it is refused with the place to enter it). Components beyond the buffer are left "
        "unchanged and listed under 'outside'. Without confirm=true returns the dry-run result (assigned, "
        "outside, noCoords) without writing; confirm=true writes the sheet."
    ),
)
async def snap_to_buses(sheet: str, buffer_km: float | None = None, confirm: bool = False) -> Any:
    client = get_client()
    gated = _needs_confirm(cheap=False) and not confirm
    res = await client.forge_snap(sheet=sheet, bufferKm=buffer_km, apply=not gated)
    if gated:
        res.pop("rows", None)  # the preview is the counts, not the whole sheet
        return _gated_preview(res)
    res.pop("rows", None)
    return res


@mcp.tool(
    annotations=_MUT,
    description=(
        "Add a heat pump, electric boiler, CHP, fuel cell, methanation or simple gas turbine conversion link to the working model - the Link plus any missing carrier bus, carriers "
        "and (for gas-fed templates) a fuel-supply generator, reusing existing ones. 'template_id' from "
        "list_conversions; 'anchor_bus' is the electricity bus (default: first electricity bus); p_nom is MW of ELECTRICITY for CCGT, OCGT and CHP "
        "(the Link gets p_nom / efficiency) and MW of input for the others, unless extendable=true (the solver sizes it: the row carries PyPSA's overnight_cost, "
        "fom_cost, lifetime and discount_rate, capital_cost blank; discount_rate, default the project's). CCGT and OCGT are built as composite plants, the same as add_plant builds from the same inputs: name is then the plant id (letters, digits, underscores), and edit_plant and remove_plant work on them. Only new builds count by electricity: a conversion that is already in a project or template (built per MW of fuel before 2026-12-24) is not rewritten. Without confirm=true "
        "returns the fragment that would be merged. 'values' states the numbers, the templates hold none: efficiency (blank = 1), efficiency2 (needed by CHP), capitalCost (needed when extendable and by CCGT / OCGT), "
        "lifetime (blank = without end), fuelCost (needed by CCGT / OCGT and where the model has no supply of the fuel), co2, marginalCost, fomPct (blank = 0); p_nom is needed unless extendable; 'carrier_buses' {carrier: bus} picks the gas, hydrogen or heat bus; fuel_supply=false adds no supply of the fuel and needs no fuelCost, for a site that buys its gas under a tariff or an offer (procurement)."
    ),
)
async def add_conversion(
    template_id: str,
    anchor_bus: str | None = None,
    name: str | None = None,
    p_nom: float | None = None,
    extendable: bool = False,
    discount_rate: float | None = None,
    confirm: bool = False,
    values: dict[str, float] | None = None,
    carrier_buses: dict[str, str] | None = None,
    fuel_supply: bool = True,
) -> Any:
    gated = _needs_confirm(cheap=False) and not confirm
    if discount_rate is None:
        discount_rate = await project_setting("discountRate")
    res = await get_client().build_conversion(
        templateId=template_id, anchorBus=anchor_bus, name=name, pNom=p_nom,
        extendable=extendable, discountRate=discount_rate, values=values or {}, carrierBuses=carrier_buses or {}, fuelSupply=fuel_supply, apply=not gated,
    )
    return _gated_preview(res) if gated else res


@mcp.tool(
    annotations=_MUT,
    description="Merge another model into the working model with n.merge: give other_run (a stored run name) OR other_session_id. Component names must be unique across the two, but for carriers: one that both have is kept once, and refused when the two state different values for it (e.g. co2_emissions). components_to_skip lists PyPSA component classes of the other model to leave out, e.g. ['Carrier', 'Load'], not single names. Without confirm=true it returns the counts before and after; nothing is written.",
)
async def merge_models(other_run: str | None = None, other_session_id: str | None = None, components_to_skip: list[str] | None = None, with_time: bool = True, confirm: bool = False) -> Any:
    args = {"otherRun": other_run, "otherSessionId": other_session_id, "componentsToSkip": components_to_skip, "withTime": with_time}
    resp = await get_client().merge_network(**{k: v for k, v in args.items() if v is not None})
    if _needs_confirm(cheap=False) and not confirm:
        return _outcome("Merge another model into the working model.", args, resp)
    return await _apply_model(get_client(), resp)


# Tool areas (see catalogue.py).
declare_areas({
    "list_conversions": "composites",
    "snap_to_buses": "build",
    "add_conversion": "composites",
    "merge_models": "transforms",
})
