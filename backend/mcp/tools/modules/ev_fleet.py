"""EV fleet module tools: EVs at a fixed bus as storage units (smart charging, vehicle-to-grid).

Thin wrappers over ``/api/ev-fleet/*``; nothing here imports ``backend.app``.

* ``get_ev_fleets``   - read-only: defaults, the fleets the workbook holds and, with a config, the rows it would write.
* ``apply_ev_fleets`` - WRITE (gated, confirm=true): write those rows into the workbook (no fleets removes them).
"""
from __future__ import annotations

from typing import Any

from ...catalogue import declare_areas
from ...server import _MUT, _RO, _needs_confirm, _preview, get_client, mcp

_CONFIG = (
    "config = {fleets: [{name, bus, vehicles, batteryKWh (per vehicle), chargerKW (per vehicle, grid side), dailyKWh (driving energy per vehicle "
    "per day, from the battery), and optionally chargeEfficiency, dischargeEfficiency, v2gShare (0-1 of chargers that can discharge; 0 = one-way "
    "smart charging), initialSoc, degradationCost (currency per MWh V2G delivers to the grid), cyclic, availability (24 shares plugged in by hour of day), driving (24 shares of a day's "
    "driving by hour of day)}]}. "
)


async def _post(path: str, body: dict[str, Any]) -> dict[str, Any]:
    client = get_client()
    return await client._post(path, {"sessionId": client.session_id, **body})


@mcp.tool(annotations=_RO, description=(
    "Electric vehicles, smart charging and vehicle-to-grid (EV, V2G) as workbook rows. Without config: the module's default parameters and "
    "hour-of-day profiles (all assumptions to replace), the buses and the fleets the working model already holds. With config: what the module "
    "would write per fleet: one storage unit ev_<f> (carrier EV) on the fleet's bus, like a BESS: p_nom = vehicles x chargerKW / 1000, "
    "max_hours = battery / p_nom, p_min_pu = -plugged-in share, p_max_pu = v2gShare x plugged-in share, inflow = -driving energy. " + _CONFIG + "Read-only."))
async def get_ev_fleets(config: dict[str, Any] | None = None) -> Any:
    client = get_client()
    if config is None:
        return await client._get("/api/ev-fleet/defaults", {"session_id": client.session_id})
    return await _post("/api/ev-fleet/preview", {"config": config})


@mcp.tool(annotations=_MUT, description=(
    "Add electric-vehicle fleets with smart charging and vehicle-to-grid (EV, V2G) to the working model as storage units: writes one storage_units row per fleet, "
    "the EV carrier and the storage_units-p_max_pu / -p_min_pu / -inflow columns, replacing the fleets it wrote before; the run (single "
    "solve, rolling or pathway) then optimises charging and discharge and reports the evFleets result. A config with no fleets removes them. A "
    "rolling run needs cyclic: false (or make_noncyclic_for_rolling). " + _CONFIG + "Without confirm=true it returns the preview."))
async def apply_ev_fleets(config: dict[str, Any] | None = None, confirm: bool = False) -> Any:
    body = {"config": config}
    if _needs_confirm(cheap=False) and not confirm:
        prev = await _post("/api/ev-fleet/preview", body)
        return _preview("Write the EV fleet rows into the model.", prev)
    return await _post("/api/ev-fleet/apply", body)


# Tool areas (see catalogue.py).
declare_areas({
    "get_ev_fleets": "policy",
    "apply_ev_fleets": "policy",
})
