"""Maintenance tool: ``set_maintenance`` (WRITE, cheap), maintainable / duration / events / pu on a Generator, Link or Process.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.
"""
from __future__ import annotations

from typing import Any

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import _BUILD_ANN, _needs_confirm, _preview, get_client, mcp


_MAINT_SHEETS = {"generator": "generators", "generators": "generators", "link": "links",
                 "links": "links", "process": "processes", "processes": "processes"}


@mcp.tool(
    annotations=_BUILD_ANN,
    description=(
        "Configure scheduled maintenance (PyPSA 1.3+) on a Generator, Link or Process. The solver then "
        "places maintenance events itself: maintenance_duration (hours per event), maintenance_events "
        "(count per horizon), maintenance_pu (fraction of capacity unavailable, 0-1). maintainable=false "
        "switches it off. For dates the user knows, or a placement that rolling runs can use, take set_maintenance_schedule and place_maintenance instead; the column "
        "maintenance_source (series | place | none, set_component) says where a unit's outages come from. Maintenance adds binaries (a MILP): set run option forceLp=true to relax it. "
        "Results: the 'maintenance' result block, and generators-maintenance / maintenance_start series; "
        "adequacy, outage Monte Carlo and ELCC derate by the solved schedule."
    ),
)
async def set_maintenance(
    component: str,
    name: str,
    maintainable: bool = True,
    maintenance_duration: float | None = None,
    maintenance_events: int | None = None,
    maintenance_pu: float | None = None,
    confirm: bool = False,
) -> Any:
    sheet = _MAINT_SHEETS.get(component.lower())
    if sheet is None:
        return {"error": "component must be Generator, Link or Process."}
    if maintenance_pu is not None and not 0.0 <= maintenance_pu <= 1.0:
        return {"error": "maintenance_pu must be in [0, 1]."}
    attrs: dict[str, Any] = {"maintainable": maintainable}
    for key, val in (
        ("maintenance_duration", maintenance_duration),
        ("maintenance_events", maintenance_events),
        ("maintenance_pu", maintenance_pu),
    ):
        if val is not None:
            attrs[key] = val
    if _needs_confirm(cheap=True) and not confirm:
        return _preview(f"Set maintenance on {component} {name!r}.", {"sheet": sheet, "name": name, "attributes": attrs})
    return await get_client().set_component(sheet, name, attrs)


# Tool areas (see catalogue.py).
declare_areas({
    "set_maintenance": "time_ops",
})
