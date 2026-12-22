"""Emissions module tools: pollutants other than CO2 (SOx, NOx, dust ...).

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.

* ``get_pollutants`` - read-only: the rows, and what a run would make of them per generator.
* ``set_pollutants`` - WRITE (cheap): add, change, remove or replace rows. The results are ``get_study_result(study_id="pollutants")``.
"""
from __future__ import annotations

from typing import Any

from ...catalogue import declare_areas
from ...server import _EDIT, _RO, _needs_confirm, _preview, get_client, mcp


async def _post(path: str, body: dict[str, Any]) -> dict[str, Any]:
    client = get_client()
    return await client._post(path, {"sessionId": client.session_id, **body})


@mcp.tool(annotations=_RO, description=(
    "SOx, NOx, dust and other pollutants of the working model (대기오염물질): the rows of its three sheets (pollutants: price per tonne and limit in tonnes per year; "
    "factors: emission per MWh with its unit; abatement: equipment), the factor units, and effective = what a run would use: per generator kg per MWh of electricity "
    "after abatement, the generators NOT counted because no factor is given, and each limit in tonnes of the model's horizon. problem / effective.error say what is "
    "wrong with the rows. CO2 is not here: see get_carbon_price. Results of a run: get_study_result(study_id='pollutants')."))
async def get_pollutants(pathway_config: dict[str, Any] | None = None) -> Any:
    client = get_client()
    out = await client._get("/api/pollutants", {"session_id": client.session_id})
    if out.get("problem"):
        return {**out, "effective": None}
    return {**out, "effective": await _post("/api/pollutants/preview", {"pathwayConfig": pathway_config})}


@mcp.tool(annotations=_EDIT, description=(
    "Set the emission factors, price, yearly limit and abatement equipment of SOx, NOx, dust ... (배출계수, 배출 가격, 배출 상한, 저감설비). Each list holds rows; a row changes "
    "the one with the same key (the fields marked *) and keeps the fields it does not name, remove: true deletes it, replace=true makes the given lists the whole sheets.\n"
    "pollutants: {name*, year* (holds from this year on; leave out = always), price (currency per tonne), limit (tonnes per year, all generators together)}.\n"
    "factors: {pollutant*, carrier* or generator* (one of the two; a generator's value replaces its carrier's), factor (before abatement), unit: g | kg | t per MWh_fuel "
    "or MWh_electric, e.g. 'kg/MWh_fuel'}. Never guess a factor: leave it out and the results name the generator as not counted.\n"
    "abatement: {equipment*, carrier* or generator*, pollutant*, removal (0 to 1), variable_cost (currency per MWh of electricity), efficiency_loss (part of the output "
    "the equipment uses, 0 to 1)}.\n"
    "A wrong or contradictory row is refused with the reason and nothing is written."))
async def set_pollutants(
    pollutants: list[dict[str, Any]] | None = None, factors: list[dict[str, Any]] | None = None,
    abatement: list[dict[str, Any]] | None = None, replace: bool = False, confirm: bool = False,
) -> Any:
    lists = {"pollutants": pollutants, "factors": factors, "abatement": abatement}
    body = {**{k: v for k, v in lists.items() if v is not None}, "replace": replace}
    if len(body) == 1:
        return {"error": "Give at least one of pollutants, factors, abatement."}
    if _needs_confirm(cheap=True) and not confirm:
        return _preview("Replace the pollutant sheets." if replace else "Change rows of the pollutant sheets.", body)
    return await _post("/api/pollutants/set", body)


# Tool areas (see catalogue.py).
declare_areas({
    "get_pollutants": "policy",
    "set_pollutants": "policy",
})
