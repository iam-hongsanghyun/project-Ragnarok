"""Carbon-pricing module tools.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.

* ``get_carbon_price``   - read-only: the module's per-generator adder for a price / schedule on the working model.
* ``set_carbon_price``   - WRITE (cheap, gated by autonomy): the scenario preset's carbonPrice / carbonPriceSchedule.
"""
from __future__ import annotations

from typing import Any

from ...catalogue import declare_areas
from ...server import _EDIT, _RO, _needs_confirm, _preview, get_client, mcp


async def _post(path: str, body: dict[str, Any]) -> dict[str, Any]:
    client = get_client()
    return await client._post(path, {"sessionId": client.session_id, **body})


@mcp.tool(annotations=_RO, description=(
    "What the carbon-pricing module sends PyPSA for a price: per emitting generator the carbon cost per MWh (price x co2_emissions / efficiency), "
    "added to the OBJECTIVE (marginal_cost is not changed). price = flat currency/tCO2; schedule = [{year, price}]."))
async def get_carbon_price(price: float = 0.0, schedule: list[dict[str, Any]] | None = None) -> Any:
    return await _post("/api/carbon-price/preview", {"carbonPrice": price, "carbonPriceSchedule": schedule})


@mcp.tool(annotations=_EDIT, description=(
    "Set the carbon price (탄소 가격, CO2 price / tax, currency per tCO2) of a saved scenario preset (the module's input): price (currency/tCO2) and optionally a year -> price schedule that supersedes it. "
    "Runs read it on submit_scenario / submit_solve."))
async def set_carbon_price(scenario_id: str, price: float, schedule: list[dict[str, Any]] | None = None, confirm: bool = False) -> Any:
    fields: dict[str, Any] = {"carbonPrice": price}
    if schedule is not None:
        fields["carbonPriceSchedule"] = schedule
    if _needs_confirm(cheap=True) and not confirm:
        return _preview(f"Set the carbon price of scenario {scenario_id!r}.", {"scenario_id": scenario_id, "fields": fields})
    return await get_client().save_scenario(scenario_id, fields, activate=False)


# Tool areas (see catalogue.py).
declare_areas({
    "get_carbon_price": "policy",
    "set_carbon_price": "policy",
})
