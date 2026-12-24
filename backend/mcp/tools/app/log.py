"""Log tools: what is applied to the model, by function, and taking it out again.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.
"""
from __future__ import annotations

from typing import Any

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import _MUT, _RO, _needs_confirm, _preview, get_client, mcp

_FUNCTIONS = "function: model, network, generation, renewables, storage, demand or policy."


@mcp.tool(
    annotations=_RO,
    description=(
        "What is applied to the model now: the log of bulk operations (multiply, add, set, ...) that act on its values, by the function that owns the rows. " + _FUNCTIONS +
        " Without one: all of them. sheet and column narrow it (a time-series sheet, e.g. loads-p_set, has no column). The values are computed from the kept originals, so each "
        "entry gives per cell the original and the present value (a series: means), its parameters and time. typed: cells whose value was changed since by hand or by a "
        "function without a log; it counts as their original from then on. The list typed gives these values with the original of before (take_back_typed_value). Not get_journal, which lists every edit of the session, nor get_server_log."
    ),
)
async def get_function_log(function: str | None = None, sheet: str | None = None, column: str | None = None) -> Any:
    return await get_client().get_function_log(function, sheet, column)


@mcp.tool(
    annotations=_MUT,
    description=(
        "Take one entry out of the log of a function: its cells are computed again from the original with the entries that remain, also those of other functions. " + _FUNCTIONS +
        " Entry ids: get_function_log."
    ),
)
async def remove_log_entry(function: str, entry_id: int, confirm: bool = False) -> Any:
    if _needs_confirm(cheap=True) and not confirm:
        return _preview(f"Take entry {entry_id} out of the {function} log.", {"function": function, "entry": entry_id})
    return await get_client().change_function_log("remove", function, entry_id)


@mcp.tool(
    annotations=_MUT,
    description=(
        "Go back to an entry of the log of a function: every later entry of that function is taken out, those of other functions stay. Without entry_id: back to the original values, "
        "the whole log of the function is taken out. " + _FUNCTIONS
    ),
)
async def go_back_in_log(function: str, entry_id: int | None = None, confirm: bool = False) -> Any:
    if _needs_confirm(cheap=False) and not confirm:
        where = "the original values" if entry_id is None else f"entry {entry_id}"
        return _preview(f"Take the {function} log back to {where}.", {"function": function, "entry": entry_id})
    return await get_client().change_function_log("back", function, entry_id)


@mcp.tool(
    annotations=_MUT,
    description=(
        "Take back a value that was typed over an original: the original of before counts again, and the entries of the log made before act on the cell again. The values are the list "
        "typed of get_function_log, with the sheet, column (blank for a time-series sheet) and name to give here. " + _FUNCTIONS
    ),
)
async def take_back_typed_value(function: str, sheet: str, name: str, column: str = "", confirm: bool = False) -> Any:
    if _needs_confirm(cheap=True) and not confirm:
        return _preview(f"Take back the typed value of {name} in {' '.join(filter(None, [sheet, column]))}.", {"function": function, "sheet": sheet, "column": column, "name": name})
    return await get_client().take_back_typed(function, sheet, column, name)


# Tool areas (see catalogue.py).
declare_areas({
    "get_function_log": "build",
    "remove_log_entry": "build",
    "go_back_in_log": "build",
    "take_back_typed_value": "build",
})
