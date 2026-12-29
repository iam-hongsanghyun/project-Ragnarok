"""EV fleet module tools: EVs at a fixed bus as storage units (smart charging, vehicle-to-grid).

Thin wrappers over ``/api/ev-fleet/*``; nothing here imports ``backend.app``.

* ``get_ev_fleets``   - read-only: the fleets as entered and in the workbook and, with a config, the rows it would write.
* ``load_ev_fleet_data`` - read-only: the shipped example values as fields of a fleet, to pass on to apply_ev_fleets.
* ``apply_ev_fleets`` - WRITE (gated, confirm=true): write those rows into the workbook (no fleets removes them).
"""
from __future__ import annotations

import json
from typing import Any

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import _MUT, _RO, _needs_confirm, _preview, get_client, mcp

_CONFIG = (
    "config = {fleets: [{name, bus, vehicles, batteryKWh (per vehicle), chargerKW (per vehicle, grid side), dailyKWh (driving energy per vehicle "
    "per day, from the battery), cyclic (true: the battery ends where it started), initialSoc (0-1; required when cyclic is false), driving (24 shares of a day's "
    "driving by hour of day, or 168 by hour of the week; required when dailyKWh is above 0), and optionally chargeEfficiency and dischargeEfficiency (blank = 1), "
    "v2gShare (0-1 of chargers that can discharge; blank or 0 = one-way smart charging), degradationCost (currency per MWh V2G delivers to the grid; blank = 0), "
    "availability (24 or 168 shares plugged in; blank = always)}]}. A missing required value is an error with its name. "
)


#: Where the screen keeps the fleets a person edits, so that both sides show the same list.
_CONFIG_KEY = "ui:ev-fleet:config"


async def _stored_config(client: Any) -> dict[str, Any]:
    """The fleets as they were entered, on the screen or by apply_ev_fleets."""
    state = (await client.get_app_state() or {}).get("state") or {}
    try:
        config = json.loads(state.get(_CONFIG_KEY) or "{}")
    except ValueError:
        config = {}
    return config if isinstance(config, dict) and "fleets" in config else {"fleets": []}


async def _post(path: str, body: dict[str, Any]) -> dict[str, Any]:
    client = get_client()
    return await client._post(path, {"sessionId": client.session_id, **body})


@mcp.tool(annotations=_RO, description=(
    "Electric vehicles, smart charging and vehicle-to-grid (EV, V2G) as workbook rows. Without config: the buses, "
    "the names of the fleets the working model already holds and config, the fleets as they were entered (change it and pass it back). With config: what the module "
    "would write per fleet: one storage unit ev_<f> (carrier EV) on the fleet's bus, like a BESS: p_nom = vehicles x chargerKW / 1000, "
    "max_hours = battery / p_nom, p_min_pu = -plugged-in share, p_max_pu = v2gShare x plugged-in share, inflow = -driving energy. " + _CONFIG + "Read-only."))
async def get_ev_fleets(config: dict[str, Any] | None = None) -> Any:
    client = get_client()
    if config is None:
        return {**await client._get("/api/ev-fleet/defaults", {"session_id": client.session_id}), "config": await _stored_config(client)}
    return await _post("/api/ev-fleet/preview", {"config": config})


@mcp.tool(annotations=_RO, description=(
    "Load the example data for an electric-vehicle fleet shipped with Ragnarok (EV, V2G): efficiencies, V2G share, starting charge, cyclic, and the availability and "
    "driving profiles by hour of day, as fields of a fleet. No run uses them by itself: put the ones you want in the fleet you pass to apply_ev_fleets, and change them. Read-only."))
async def load_ev_fleet_data() -> Any:
    client = get_client()
    return (await client._get("/api/ev-fleet/defaults", {"session_id": client.session_id, "load": "true"}))["example"]


@mcp.tool(annotations=_MUT, description=(
    "Add electric-vehicle fleets with smart charging and vehicle-to-grid (EV, V2G) to the working model as storage units: writes one storage_units row per fleet, "
    "the EV carrier and the storage_units-p_max_pu / -p_min_pu / -inflow columns, replacing ALL the fleets it wrote before: to add or change one, take config from get_ev_fleets and pass every fleet; the run (single "
    "solve, rolling or pathway) then optimises charging and discharge and reports the evFleets result. A config with no fleets removes them. A "
    "rolling run needs cyclic: false (or make_noncyclic_for_rolling). " + _CONFIG + "Without confirm=true it returns the preview."))
async def apply_ev_fleets(config: dict[str, Any] | None = None, confirm: bool = False) -> Any:
    body = {"config": config}
    if _needs_confirm(cheap=False) and not confirm:
        prev = await _post("/api/ev-fleet/preview", body)
        return _preview("Write the EV fleet rows into the model.", prev)
    out = await _post("/api/ev-fleet/apply", body)
    await get_client().set_app_state({_CONFIG_KEY: json.dumps({"fleets": (config or {}).get("fleets") or []})}, replace=False)
    return out


# Tool areas (see catalogue.py).
declare_areas({
    "get_ev_fleets": "policy",
    "load_ev_fleet_data": "policy",
    "apply_ev_fleets": "policy",
})
