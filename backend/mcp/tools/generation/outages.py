"""Planned-outage tool: ``relax_maintenance`` (WRITE, gated, confirm=true), maintainable = false (Force-LP refuses maintainable units).

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.
"""
from __future__ import annotations

from typing import Any

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import _MUT, _needs_confirm, _preview, get_client, mcp


async def _post(path: str, body: dict[str, Any]) -> Any:
    client = get_client()
    return await client._post(path, {"sessionId": client.session_id, **body})


@mcp.tool(annotations=_MUT, description=(
    "Force-LP is PyPSA's linearized unit commitment and cannot relax scheduled maintenance (no native switch), so a Force-LP run with maintainable units is refused. "
    "This writes maintainable = false on every generator / link / process and lists what changed. It stands in the logs of the parts that own the units "
    "(get_function_log), with the original flags kept: a repeat replaces it, remove_log_entry or go_back_in_log makes them maintainable again. Applied on confirm."))
async def relax_maintenance(confirm: bool = False) -> Any:
    if _needs_confirm(cheap=False) and not confirm:
        found = await _post("/api/model/relax-maintenance", {"apply": False})
        return _preview("Set maintainable = false on every component.", {"changed": found.get("changed")})
    return await _post("/api/model/relax-maintenance", {})


# Tool areas (see catalogue.py).
declare_areas({
    "relax_maintenance": "time_ops",
})
