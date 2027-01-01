"""Carbon-pricing module tools.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.

* ``get_carbon_price``   - read-only: the module's per-generator adder for a price / schedule on the working model.
* ``set_carbon_price``   - WRITE (cheap, gated by autonomy): the scenario preset's carbonPrice / carbonPriceSchedule.
* ``set_carbon_schedule`` / ``delete_carbon_schedule`` - WRITE: the named curves of the project's carbon-schedule library.
"""
from __future__ import annotations

import json
from typing import Any

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import _EDIT, _MUT, _RO, _needs_confirm, _preview, get_client, mcp


async def _post(path: str, body: dict[str, Any]) -> dict[str, Any]:
    client = get_client()
    return await client._post(path, {"sessionId": client.session_id, **body})


@mcp.tool(annotations=_RO, description=(
    "What the carbon-pricing module sends PyPSA for a price: per emitting generator the carbon cost per MWh (price x co2_emissions / efficiency), "
    "added to the OBJECTIVE (marginal_cost is not changed). price = flat currency/tCO2; schedule = [{year, price}]."))
async def get_carbon_price(price: float = 0.0, schedule: list[dict[str, Any]] | None = None) -> Any:
    return await _post("/api/carbon-price/preview", {"carbonPrice": price, "carbonPriceSchedule": schedule})


@mcp.tool(annotations=_EDIT, description=(
    "Set the carbon price (CO2 price / tax, currency per tCO2) of a saved scenario preset, a new scenario_id adds one (the module's input): price (currency/tCO2, e.g. 50) and optionally a year -> price schedule that supersedes it. "
    "submit_scenario runs it; submit_solve and the screen use the live carbon price instead: set_active_scenario(load=true) moves the scenario there, "
    "set_run_settings({carbonPrice}) sets the flat price alone."))
async def set_carbon_price(scenario_id: str, price: float, schedule: list[dict[str, Any]] | None = None, confirm: bool = False) -> Any:
    fields: dict[str, Any] = {"carbonPrice": price}
    if schedule is not None:
        fields["carbonPriceSchedule"] = schedule
    if _needs_confirm(cheap=True) and not confirm:
        return _preview(f"Set the carbon price of scenario {scenario_id!r}.", {"scenario_id": scenario_id, "fields": fields})
    client = get_client()
    there = {r.get("id") for r in (await client.list_scenarios()).get("scenarios") or []}
    before = (await client.get_scenario(scenario_id))["scenario"] if scenario_id in there else {}
    saved = await client.save_scenario(scenario_id, fields, activate=False)
    notes = [f"Saved in the scenario {scenario_id!r} only: submit_scenario runs it. submit_solve and the screen use the live carbon price, which this does not change; "
             "set_run_settings with carbonPrice sets that one."]
    if before and all(before.get(k) == saved["scenario"].get(k) for k in fields):
        notes.insert(0, f"The scenario {scenario_id!r} has this carbon price already, so nothing changes.")
    return {**saved, "notes": notes}


LIBRARY_SHEET = "RAGNAROK_CarbonSchedules"


async def _library() -> list[dict[str, Any]]:
    return list((await get_client().list_carbon_schedules()).get("schedules") or [])


async def _write_library(profiles: list[dict[str, Any]]) -> None:
    rows = [{"id": p["id"], "name": p["name"], "json": json.dumps(p["schedule"])} for p in profiles]
    await get_client().set_static_sheets({LIBRARY_SHEET: rows})


@mcp.tool(annotations=_EDIT, description=(
    "Save a named carbon-price curve in the project's carbon-schedule library, the list on the screen's Carbon card: schedule = [{year, month (1-12, leave out = January), price}] in "
    "currency per tCO2 (each price holds from its year and month until the next one). schedule_id: an id from list_scenarios carbonSchedules to change that curve, or a new id to "
    "add one; name: its label (default: the present name, or the id). A run uses it with submit_scenario(carbon_schedule_id=...), or after set_carbon_price(schedule=...)."))
async def set_carbon_schedule(
    schedule_id: str, schedule: list[dict[str, Any]] | None = None, name: str | None = None, confirm: bool = False
) -> Any:
    profiles = await _library()
    present = next((p for p in profiles if p["id"] == schedule_id), None)
    if present is None and not schedule:
        return {"error": f"there is no curve {schedule_id!r}; give schedule=[{{year, price}}] to add it.", "known": [p["id"] for p in profiles]}
    if schedule:
        await _post("/api/carbon-price/preview", {"carbonPriceSchedule": schedule})  # refuses a row that a run would refuse
    rows = sorted(
        ({"year": int(float(r["year"])), **({"month": int(float(r["month"]))} if r.get("month") else {}), "price": float(r["price"])} for r in schedule or []),
        key=lambda r: (r["year"], r.get("month", 1)))
    profile = {
        "id": schedule_id,
        "name": name or (present or {}).get("name") or schedule_id,
        "schedule": rows if schedule is not None else (present or {}).get("schedule") or [],
    }
    if _needs_confirm(cheap=True) and not confirm:
        return _preview(f"{'Change' if present else 'Add'} the carbon-price curve {schedule_id!r}.", profile)
    await _write_library([profile if p is present else p for p in profiles] + ([] if present else [profile]))
    return {"status": "saved", "curve": profile}


@mcp.tool(annotations=_MUT, description=(
    "Remove a named carbon-price curve from the project's carbon-schedule library (ids: list_scenarios carbonSchedules). Scenarios keep the prices they hold. "
    "Re-call with confirm=true to apply."))
async def delete_carbon_schedule(schedule_id: str, confirm: bool = False) -> Any:
    profiles = await _library()
    kept = [p for p in profiles if p["id"] != schedule_id]
    if len(kept) == len(profiles):
        return {"error": f"there is no curve {schedule_id!r}.", "known": [p["id"] for p in profiles]}
    if _needs_confirm(cheap=False) and not confirm:
        return _preview(f"Delete the carbon-price curve {schedule_id!r}.", {"schedule_id": schedule_id})
    await _write_library(kept)
    return {"status": "deleted", "scheduleId": schedule_id, "left": [p["id"] for p in kept]}


# Tool areas (see catalogue.py).
declare_areas({
    "get_carbon_price": "policy",
    "set_carbon_price": "policy",
    "set_carbon_schedule": "policy",
    "delete_carbon_schedule": "policy",
})
