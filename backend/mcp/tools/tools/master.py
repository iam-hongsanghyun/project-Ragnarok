"""Master tools: the stored full model and the working model cut from it.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.
"""
from __future__ import annotations

from typing import Any

from mcp.types import ToolAnnotations

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import _MUT, _RO, _needs_confirm, _preview, _resolve_in, get_client, mcp


@mcp.tool(
    annotations=_RO,
    description="Metadata for the multi-year MASTER model stored in this session (its sheets and the calendar 'years' it spans), or {} if none is stored. The master is the multi-year superset a pathway solve derives each year's working model from. The values a filter can name (carriers, countries, ...) are in get_distinct_values(master=true). Pair with derive_from_master.",
)
async def get_master_meta(first_month: int = 1) -> Any:
    return await get_client().get_master_meta(first_month)


@mcp.tool(
    annotations=_MUT,
    description="Derive this session's working model from its stored multi-year MASTER by keeping only selected 'years' and applying attribute 'filters' ([{sheet, column, values}]). mode is required: 'deactivate' marks excluded components inactive; 'remove' hard-deletes them. first_month (1-12): the month a year starts in, 4 keeps April to March; get_master_meta(first_month=...) lists the years counted so. REPLACES the working model (get_master_meta first). This is the pathway-model assembly step.",
)
async def derive_from_master(
    years: list[int] | None = None,
    filters: list[dict[str, Any]] | None = None,
    mode: str | None = None,
    confirm: bool = False,
    first_month: int = 1,
) -> Any:
    client = get_client()
    if _needs_confirm(cheap=False) and not confirm:
        return _preview(
            f"Derive the working model from the master (years={years}, mode={mode}).",
            {"years": years, "filters": filters, "mode": mode, "first_month": first_month},
        )
    return await client.derive_from_master(years, filters, mode, first_month)


@mcp.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False),
    description="Store a multi-year project (.db/.zip/.xlsx on disk) as the MASTER model — the source derive_from_master filters into the working model. The working model is untouched; replaces any previous master. Re-call with confirm=true to apply.",
)
async def import_master(path: str, confirm: bool = False) -> Any:
    src = _resolve_in(path)
    if not src.exists():
        return {"error": f"file not found: {src}"}
    if _needs_confirm(cheap=False) and not confirm:
        return _preview(f"Store {src.name} as the master model.", {"path": str(src)})
    return await get_client().import_master(src.read_bytes(), src.name)


@mcp.tool(
    annotations=_MUT,
    description="Remove the stored master model (the working model is untouched). Re-call with confirm=true to apply.",
)
async def clear_master(confirm: bool = False) -> Any:
    if _needs_confirm(cheap=False) and not confirm:
        return _preview("Remove the stored master model.", {})
    return await get_client().clear_master()


# Tool areas (see catalogue.py).
declare_areas({
    "get_master_meta": "files",
    "derive_from_master": "transforms",
    "import_master": "files",
    "clear_master": "files",
})
