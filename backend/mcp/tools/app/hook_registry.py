"""The register of the modules: every function of the program, and what it takes in.

Thin wrapper over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.
"""
from __future__ import annotations

from typing import Any

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import _RO, get_client, mcp


@mcp.tool(
    annotations=_RO,
    description="Every function (module) of the program with its place in the menu, its pages, what a run can solve of it, and what each page takes in. Without function: the list, {functions: [{id, place, hint, pages: [{id, label, solves, takes}]}]}, where takes counts the sheets, columns, series, rows and settings of the page; a page without takes has no inputs (a result or an action). function='market/fuel' gives one in full: its own sheets, its columns in shared sheets, its series (generators-p_max_pu), which rows of a shared sheet are its own, and the names of its run settings; sheets = {sheet: {key, series}}, key = the columns that together name a row. An input has an address: a cell is 'sheet / row name / column' (several naming columns joined: 'RAGNAROK_BuyTariffs / T | energy / price'), a series 'sheet / name', a setting its name, and a sheet without a key is addressed whole; ' @ case' after it means that input in a case. In a name, a backslash stands before / | @ and \\. An experimental function is listed only while Experimental functions are on in Settings. The rows themselves: read_sheet; settings: get_run_settings.",
)
async def get_module_register(function: str | None = None) -> Any:
    answer = await get_client().get_module_register(function)
    if function is not None:
        return answer
    return {"functions": [_short(fn) for fn in answer["functions"]]}


def _short(fn: dict[str, Any]) -> dict[str, Any]:
    pages = []
    for item in fn["items"]:
        page: dict[str, Any] = {"id": item["id"], "label": item["label"]}
        if item["solves"]:
            page["solves"] = [choice["id"] for choice in item["solves"]]
        if item["inputs"]:
            page["takes"] = {what: len(those) for what, those in item["inputs"].items()}
        pages.append(page)
    return {"id": fn["id"], "place": " > ".join(fn["place"]), "hint": fn["hint"], **({"experimental": True} if fn["experimental"] else {}), "pages": pages}


# Tool areas (see catalogue.py).
declare_areas({"get_module_register": "inspect"})
