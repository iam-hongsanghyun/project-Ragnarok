"""Fuel-costs module tools: fuel prices and variable O&M.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.

* ``get_fuel_costs``     - read-only: the fuel-costs module's per-unit marginal-cost series (fuel / efficiency + VOM) with the fuel / VOM / carbon split.
* ``get_fuel_inputs``    - read-only: what the module will read (prices per carrier, VOM rows, scenario price rows).
* ``set_fuel_price`` / ``set_vom`` / ``set_fuel_price_scenario`` - WRITE (cheap, gated by autonomy): set or remove one input of the fuel-costs module.
"""
from __future__ import annotations

from typing import Any

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import _EDIT, _RO, _needs_confirm, _preview, get_client, mcp


async def _post(path: str, body: dict[str, Any]) -> dict[str, Any]:
    client = get_client()
    return await client._post(path, {"sessionId": client.session_id, **body})


@mcp.tool(annotations=_RO, description=(
    "What the fuel-costs module would send PyPSA, without solving: per Generator / Link the marginal-cost series fuel price / efficiency + VOM "
    "(fuel prices: sheet RAGNAROK_FuelPrices, one currency/MWh_thermal column per carrier, or carriers.fuel_cost_thermal as a constant; VOM: sheet RAGNAROK_VariableOM, "
    "currency/MWh_el), with the fuel / VOM / carbon split per MWh_el. A Link burning a fuel with a priced supply Generator on bus0 carries VOM x efficiency; the fuel is priced on the supplier. "
    "Carbon is an objective term, not in marginal_cost: pass price (currency/tCO2) to see it in the breakdown. A priced unit with no efficiency counts as 1 (notes names it); one with efficiency 0 is a 400. "
    "The system marginal price is an output of the solve, not an input. stochastic_config (options.stochasticConfig) adds each scenario's own series: scenario fuel prices from "
    "RAGNAROK_FuelPriceScenarios or override rows (sheet carriers, attribute fuel_price), efficiency overrides honoured, marginal_cost overrides of priced units refused."))
async def get_fuel_costs(price: float = 0.0, schedule: list[dict[str, Any]] | None = None, stochastic_config: dict[str, Any] | None = None) -> Any:
    return await _post("/api/fuel-costs/preview", {"carbonPrice": price, "carbonPriceSchedule": schedule, "stochasticConfig": stochastic_config})


@mcp.tool(annotations=_RO, description=(
    "Check the fuel price inputs: what the fuel-costs module will read from the working model, without computing anything: per carrier its fuel price (a series: count / first / last / min / max / mean of RAGNAROK_FuelPrices, "
    "currency/MWh_thermal; or a flat carriers.fuel_cost_thermal), the VOM rows (RAGNAROK_VariableOM, currency/MWh_el), the per-scenario price rows (RAGNAROK_FuelPriceScenarios) and each fuel's native price unit "
    "(gas MMBtu, coal / biomass tonne, oil bbl). Read this before set_fuel_price / set_vom / set_fuel_price_scenario; get_fuel_costs shows the resulting marginal costs. Every row, unless the run setting limitResultRows is set (notes says so)."))
async def get_fuel_inputs() -> Any:
    client = get_client()
    return await client._get("/api/fuel-costs/inputs", {"session_id": client.session_id})


_SERIES_POINTS_SHOWN = 3


def _series_digest(series: list[dict[str, Any]]) -> dict[str, Any]:
    """A series in a preview: the count and the first points, never the whole 8760."""
    return {"points": len(series), "first": series[:_SERIES_POINTS_SHOWN], "last": series[-1:] if len(series) > _SERIES_POINTS_SHOWN else []}


@mcp.tool(annotations=_EDIT, description=(
    "Set (or remove) a carrier's fuel price (one value or a time series; gas / coal / oil / biomass price) for the fuel-costs module: at run time each unit's marginal_cost becomes fuel price / efficiency + VOM. "
    "Give exactly one of price (a constant, written to carriers.fuel_cost_thermal) or series = [{snapshot, price}] (one price per snapshot, written to a column of the temporal sheet RAGNAROK_FuelPrices; "
    "snapshots must be on the model's axis, e.g. '2030-01-01 00:00'). unit is needed with a price or series: 'MWh_th' (currency per MWh of fuel heat) or the fuel's native unit converted with the fuel-price importer's factors "
    "(gas 'MMBtu' x3.412142, coal / biomass 'tonne', oil 'bbl'; get_fuel_inputs lists them), or the unit the carriers sheet states: columns fuel_unit and fuel_unit_mwh (MWh of heat in one unit). series replaces the carrier's column (snapshots not given = no price); merge=true overwrites only the given snapshots. "
    "A series beats a constant, so a constant for a carrier that has a series is refused: remove=true first. remove=true deletes the carrier's price (column and constant). "
    "Needs a carrier that exists in the model; a priced unit with a blank efficiency counts as 1 and is named in the notes of get_fuel_costs and of the run. carriers.is_electricity (true / false) says whether a bus carrier is electricity where its name does not. Check with get_fuel_costs."))
async def set_fuel_price(
    carrier: str,
    price: float | None = None,
    series: list[dict[str, Any]] | None = None,
    unit: str | None = None,
    merge: bool = False,
    remove: bool = False,
    confirm: bool = False,
) -> Any:
    if remove:
        body: dict[str, Any] = {"carrier": carrier}
        path, effect = "/api/fuel-costs/price/remove", f"Remove the fuel price of carrier {carrier!r}."
        shown: dict[str, Any] = body
    else:
        if (price is None) == (series is None):
            return {"error": "give exactly one of price (a constant) or series (a list of {snapshot, price}), or remove=true."}
        if not unit:
            return {"error": "give unit: what the price is per (MWh_th = MWh of fuel heat, or the fuel's own unit; get_fuel_inputs lists them)."}
        body = {"carrier": carrier, "unit": unit, "merge": merge, **({"price": price} if price is not None else {"series": series})}
        path = "/api/fuel-costs/price/set"
        effect = f"Set the fuel price of carrier {carrier!r}" + (f" to {price:g} per {unit}." if price is not None else f" from a series of {len(series or [])} points.")
        shown = {**body, "series": _series_digest(series)} if series is not None else body
    if _needs_confirm(cheap=True) and not confirm:
        return _preview(effect, shown)
    return await _post(path, body)


@mcp.tool(annotations=_EDIT, description=(
    "Set (or remove) one variable O&M row (VOM, currency per MWh of ELECTRIC output, of a StorageUnit per MWh discharged; below 0 = income) of the fuel-costs module, sheet RAGNAROK_VariableOM. component Generator | Link | StorageUnit; give name (one unit) OR carrier "
    "(every unit of that carrier, a name row beats a carrier row), not both. A Link burning a fuel with a priced supply Generator on bus0 carries VOM x efficiency. remove=true deletes the row. "
    "The unit / carrier must exist in the model. Check with get_fuel_costs."))
async def set_vom(
    component: str,
    vom: float | None = None,
    name: str | None = None,
    carrier: str | None = None,
    remove: bool = False,
    confirm: bool = False,
) -> Any:
    target = {"component": component, **({"name": name} if name else {}), **({"carrier": carrier} if carrier else {})}
    if not remove and vom is None:
        return {"error": "give vom (currency per MWh of electric output), or remove=true."}
    body = target if remove else {**target, "vom": vom}
    if _needs_confirm(cheap=True) and not confirm:
        return _preview(f"{'Remove' if remove else 'Set'} the VOM of {component} {name or carrier!r}" + ("." if remove else f" to {vom:g}."), body)
    return await _post(f"/api/fuel-costs/vom/{'remove' if remove else 'set'}", body)


@mcp.tool(annotations=_EDIT, description=(
    "Set (or remove) how a STOCHASTIC scenario changes a carrier's fuel price (high / low gas), one row of RAGNAROK_FuelPriceScenarios: scenario (the name used in options.stochasticConfig), carrier, "
    "optional snapshot (blank = every snapshot), and price (replaces the price, in unit, needed with it: MWh_th or the fuel's native unit) and / or multiplier (scales it; 1.3 = +30 %; price applies first). "
    "One row per (scenario, carrier, snapshot): setting it again replaces it; remove=true deletes it. Runs read it when options.stochasticConfig is enabled; get_fuel_costs(stochastic_config=...) previews each scenario."))
async def set_fuel_price_scenario(
    scenario: str,
    carrier: str,
    price: float | None = None,
    multiplier: float | None = None,
    snapshot: str | None = None,
    unit: str | None = None,
    remove: bool = False,
    confirm: bool = False,
) -> Any:
    target = {"scenario": scenario, "carrier": carrier, **({"snapshot": snapshot} if snapshot else {})}
    if not remove and price is None and multiplier is None:
        return {"error": "give a price (replaces the carrier's price in that scenario) or a multiplier (scales it), or both; or remove=true."}
    body = target if remove else {**target, "unit": unit, **({"price": price} if price is not None else {}), **({"multiplier": multiplier} if multiplier is not None else {})}
    if _needs_confirm(cheap=True) and not confirm:
        return _preview(f"{'Remove' if remove else 'Set'} the fuel price row of scenario {scenario!r}, carrier {carrier!r}.", body)
    return await _post(f"/api/fuel-costs/scenario-price/{'remove' if remove else 'set'}", body)


@mcp.tool(annotations=_RO, description=(
    "Fuel contracts of the working model (LNG long-term contract, take-or-pay): the rows of sheet RAGNAROK_FuelContracts, problem = what is wrong with them, and "
    "quantities = the most and the take-or-pay quantity in MWh of fuel for the hours the model has in each year (a yearly quantity x hours / 8760). "
    "Results of a run: get_study_result(study='fuel-contracts')."))
async def get_fuel_contracts() -> Any:
    client = get_client()
    return await client._get("/api/fuel-costs/contracts", {"session_id": client.session_id, "effective": "true"})


@mcp.tool(annotations=_EDIT, description=(
    "Set fuel contracts: a yearly quantity at a contract price, and a quantity that is paid for even when it is not used. A row changes the one with the same "
    "key (fields marked *) and keeps the fields it does not name, remove: true deletes it, replace=true makes the list the whole sheet.\n"
    "contracts: {name*, from_year* (leave out = always), to_year, carrier (the fuel; it needs a market price, see set_fuel_price), price (currency per MWh of fuel, may be below 0), transport (currency per MWh of fuel), "
    "quantity (the most per year, MWh of fuel), take_or_pay (MWh of fuel per year), unused_price (currency per unused MWh; leave out = price), beyond: 'spot' (more fuel at the market price, default) or 'none'}.\n"
    "Several contracts of one fuel state a price by quantity: the cheapest is used first. Quantities and prices come from the user; never invent one. A contradictory row is refused with the reason and nothing is written. "
    "A chain divides the yearly quantities between its windows by itself (submit_chain)."))
async def set_fuel_contracts(contracts: list[dict[str, Any]], replace: bool = False, confirm: bool = False) -> Any:
    body = {"contracts": contracts, "replace": replace}
    if _needs_confirm(cheap=True) and not confirm:
        return _preview("Replace the fuel contracts." if replace else "Change rows of the fuel contracts.", body)
    return await _post("/api/fuel-costs/contracts/set", body)


# Tool areas (see catalogue.py).
declare_areas({
    "get_fuel_costs": "fuel_costs",
    "get_fuel_inputs": "fuel_costs",
    "set_fuel_price": "fuel_costs",
    "set_vom": "fuel_costs",
    "set_fuel_price_scenario": "fuel_costs",
    "get_fuel_contracts": "fuel_costs",
    "set_fuel_contracts": "fuel_costs",
})
