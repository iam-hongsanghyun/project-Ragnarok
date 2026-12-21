"""Workbook tools: components and their attributes, sheet edits, the typed ``add_*`` constructors, fragment merge and maintenance.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.

A model built here is persisted, visible live in a GUI on the same session, and solvable via the real queue: one unified world.

* ``list_components`` / ``describe_component`` - read-only: every PyPSA component type and its full attribute schema.
* ``edit_sheet``      - WRITE (cheap): in-session edits of one sheet.
* ``add_bus`` / ``add_generator`` / ``add_load`` / ``add_line`` / ``add_storage`` - WRITE (cheap): typed constructors.
* ``add_component`` / ``set_component`` / ``remove_component`` - WRITE: any component, any attribute.
* ``merge_fragment``  - WRITE (gated): merge an importer / siting / PyPSA-Earth fragment into the working model.
* ``set_maintenance`` - WRITE (cheap): maintainable / duration / events / pu on a Generator, Link or Process.
"""
from __future__ import annotations

from typing import Any

from ...catalogue import declare_areas
from ...server import (
    _BUILD_ANN,
    _MUT,
    _gated_preview,
    _needs_confirm,
    _preview,
    get_client,
    mcp,
)


@mcp.tool(
    annotations=_MUT,
    description=(
        "Merge a WorkbookFragment (from import_dataset, siting_scan or PyPSA-Earth) into the working model with the "
        "GUI's 'Add to workbook' rules: rows are appended with name dedupe (never a whole-sheet replace), carriers "
        "are unioned (existing values win; a fuel-price fragment overwrites and re-prices generators), snapshots are "
        "unioned and temporal sheets widened, provenance recorded. Without confirm=true returns the row counts the "
        "merge would produce."
    ),
)
async def merge_fragment(fragment: dict[str, Any], confirm: bool = False) -> Any:
    gated = _needs_confirm(cheap=False) and not confirm
    res = await get_client().merge_fragment(fragment, apply=not gated)
    res.pop("model", None)  # counts, not the merged model
    return _gated_preview(res) if gated else res


_MAINT_SHEETS = {"generator": "generators", "generators": "generators", "link": "links",
                 "links": "links", "process": "processes", "processes": "processes"}


@mcp.tool(
    annotations=_BUILD_ANN,
    description=(
        "Configure scheduled maintenance (PyPSA 1.3+) on a Generator, Link or Process. The solver then "
        "places maintenance events itself: maintenance_duration (hours per event), maintenance_events "
        "(count per horizon), maintenance_pu (fraction of capacity unavailable, 0-1). maintainable=false "
        "switches it off. Maintenance adds binaries (a MILP): set run option forceLp=true to relax it. "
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
    "merge_fragment": "data",
    "set_maintenance": "time_ops",
})
