"""Demand-response module tools.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.

* ``get_demand_response``         - read-only: the ``dr_*`` rows the demand-response module would write, and those it wrote.
* ``apply_demand_response``       - WRITE (gated, confirm=true): write those rows into the workbook (a disabled config removes them).
"""
from __future__ import annotations

from typing import Any

from ...catalogue import declare_areas
from ...server import _MUT, _RO, _needs_confirm, _preview, get_client, mcp


async def _post(path: str, body: dict[str, Any]) -> dict[str, Any]:
    client = get_client()
    return await client._post(path, {"sessionId": client.session_id, **body})


_DR_CONFIG = (
    "config = options.demandResponseConfig: {enabled, shiftFraction (0-1 of each load's peak), maxShiftHours, elasticEnabled, elasticFraction, wtpMax, "
    "loads (names; empty = all)}. "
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


# Tool areas (see catalogue.py).
declare_areas({
    "get_demand_response": "policy",
    "apply_demand_response": "policy",
})
