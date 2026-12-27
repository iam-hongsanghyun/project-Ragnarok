"""Stored-run tools: list, rename, delete, promote, export and import runs, and read their series and sheets.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.
"""
from __future__ import annotations

from typing import Any

from mcp.types import ToolAnnotations

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import (
    _EXPORT_ANN,
    _MUT,
    _RO,
    _needs_confirm,
    _preview,
    _resolve_in,
    _resolve_out,
    get_client,
    mcp,
)

from ..run.live import fields_of_run, load_into_controls


@mcp.tool(
    annotations=_RO,
    description="List stored solve runs (newest first) with their names and metadata.",
)
async def list_runs() -> Any:
    return await get_client().list_runs()


@mcp.tool(
    annotations=_RO,
    description="A windowed, downsampled slice of a stored run's OUTPUT time-series sheet — per-generator dispatch, line loading, storage state-of-charge, per-bus LMPs, reserve held (generators-r, storage_units-r; further products -r2, -r3, ...; of flexible demand generators-r_flex, links-r_flex, -r2_flex, ...), anything get_analytics/get_derived only aggregate. Use for asset-level questions after a solve ('was the battery ever empty?', 'which line was congested in week 3?'). columns comma-separated; max_points caps size; agg mean|min|max|sum.",
)
async def get_run_series(
    run_name: str,
    sheet: str,
    start: int = 0,
    end: int | None = None,
    columns: str | None = None,
    max_points: int | None = None,
    agg: str = "mean",
) -> Any:
    return await get_client().get_run_series(run_name, sheet, start, end, columns, max_points, agg)


@mcp.tool(
    annotations=_MUT,
    description="Load a stored run's input model back into the working session as the editable model — the History 'Import project' fast path. Use it to iterate on a past run ('take last month's run and add 2 GW of storage'). REPLACES the current working model. restore_controls=true also makes the run's window, carbon price, constraints and run modes the live run controls (as the screen does), so the next submit_solve repeats them; without it the controls of the model before stay. Guarded (it discards the current model).",
)
async def promote_run(run_name: str, confirm: bool = False, restore_controls: bool = False) -> Any:
    client = get_client()
    if _needs_confirm(cheap=False) and not confirm:
        return _preview(f"Replace the working model with stored run {run_name!r}.", {"run": run_name, **({"restore_controls": True} if restore_controls else {})})
    out = await client.promote_run(run_name)
    if restore_controls:
        run = await client.get_analytics(run_name)
        window = {k: run[k] for k in ("snapshotStart", "snapshotEnd") if run.get(k) is not None}
        fields = {**fields_of_run(run.get("scenario"), run.get("options")), **window}
        out = {**out, "controls": await load_into_controls(fields)}
    return out


@mcp.tool(
    annotations=_MUT,
    description="Rename a stored run (its file, identity and display labels together) — tidy the machine-named runs your solves produce. 409 if the new name is taken.",
)
async def rename_run(name: str, new_name: str, confirm: bool = False) -> Any:
    client = get_client()
    if _needs_confirm(cheap=True) and not confirm:
        return _preview(f"Rename run {name!r} to {new_name!r}.", {"name": name, "newName": new_name})
    return await client.rename_run(name, new_name)


@mcp.tool(
    annotations=_MUT,
    description="Delete a stored run from History (bundle + meta). Destructive and always gated — prune failed experiments only when you are sure. Use get_run_series / get_analytics to inspect a run before deleting.",
)
async def delete_run(name: str, confirm: bool = False) -> Any:
    client = get_client()
    # Always gate a permanent deletion, even at auto (mirrors ALWAYS_GATED intent).
    if not confirm:
        return _preview(f"Permanently delete stored run {name!r}.", {"name": name})
    return await client.delete_run(name)


@mcp.tool(
    annotations=_EXPORT_ANN,
    description="Export a STORED run to a file on disk. kind='package' writes a re-importable Ragnarok Project .zip (canonical bundle + readable xlsx + this session's chat); kind='xlsx' writes just the workbook, with 'parts' a comma-separated subset of metadata,model,result. 'dest' overrides the output path (a directory or trailing / gets a default filename). Returns the written path and byte size. Does not change the model.",
)
async def export_run(
    run_name: str,
    kind: str = "package",
    parts: str = "metadata,model,result",
    dest: str | None = None,
) -> Any:
    kind = kind.lower()
    if kind not in ("xlsx", "package"):
        return {"error": "kind must be 'xlsx' or 'package'."}
    data, suggested = await get_client().download_run(
        run_name, kind=kind, parts=parts if kind == "xlsx" else None
    )
    default = suggested or f"{run_name}.{'zip' if kind == 'package' else 'xlsx'}"
    out = _resolve_out(dest, default)
    out.write_bytes(data)
    return {"status": "exported", "path": str(out), "bytes": len(data), "kind": kind, "run": run_name}


@mcp.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False),
    description="Import a RESULT-bearing file from disk as a new History run (model + results): a Ragnarok project .zip, a solved PyPSA file (.nc, .h5, .hdf5), or a bare results .xlsx / .xls from another tool whose analytics are derived from its outputs. The working model is untouched; open the run with get_analytics. Re-call with confirm=true to apply.",
)
async def import_result(path: str, confirm: bool = False) -> Any:
    src = _resolve_in(path)
    if not src.exists():
        return {"error": f"file not found: {src}"}
    if _needs_confirm(cheap=False) and not confirm:
        return _preview(f"Store {src.name} as a History run.", {"path": str(src)})
    out = await get_client().import_result_file(src.read_bytes(), src.name)
    return {"status": "stored", "run": out.get("name"), "meta": out.get("meta")}


@mcp.tool(
    annotations=_RO,
    description="One page of a STORED run's input model sheet (what that run solved), e.g. to compare it with the working model.",
)
async def get_run_model_sheet(run_name: str, sheet: str, offset: int = 0, limit: int = 200) -> Any:
    return await get_client().get_run_model_sheet(run_name, sheet, offset, limit)


# Tool areas (see catalogue.py).
declare_areas({
    "list_runs": "results",
    "get_run_series": "results",
    "promote_run": "run",
    "rename_run": "run",
    "delete_run": "run",
    "export_run": "files",
    "import_result": "files",
    "get_run_model_sheet": "results",
})
