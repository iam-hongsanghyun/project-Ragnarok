"""Session tools: the working model as it is now, its sheets and series, and the sessions of the server.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.
"""
from __future__ import annotations

from typing import Any, Literal

from mcp.types import ToolAnnotations

from backend.mcp.catalogue import declare_areas
from backend.mcp.client import RagnarokAPIError
from backend.mcp.server import _BUILD_ANN, _RO, _needs_confirm, _preview, get_client, mcp


@mcp.tool(
    annotations=_RO,
    description="What is loaded right now in the working session: file name, component counts, snapshot window, sheet list with columns and sizes, and costBasisMigration when an older file's costs were converted on load. settingProblems lists the run modes of the project that a run would refuse, each with the reason. Empty {} if nothing is loaded.",
)
async def get_world_state() -> Any:
    client = get_client()
    meta = await client.get_meta()
    if not meta:
        return {"loaded": False}
    problems = await client.run_setting_problems()
    return {**meta, "settingProblems": problems} if problems else meta


async def read_sheet(sheet: str) -> dict[str, Any] | None:
    """The whole sheet ``{kind, columns, rows}``, or None when the model has no such sheet."""
    client = get_client()
    try:
        head = await client.get_sheet_page(sheet, 0, 1)
        rows = (await client.get_sheet_page(sheet, 0, head["total"]))["rows"] if head["total"] > 1 else head["rows"]
    except RagnarokAPIError as exc:
        if exc.status == 404:
            return None
        raise
    columns = list(dict.fromkeys([*head["columns"], *(c for r in rows for c in r)]))
    return {"kind": head["kind"], "columns": columns, "rows": rows}


@mcp.tool(
    annotations=_RO,
    description="Return one page of a sheet's rows (static or time-series). Use offset/limit to page — never dump a whole 8760-row sheet. columns = [names] returns only these columns (plus name / snapshot). where = {column: value, or a list of values} returns only matching rows, e.g. {'carrier': ['gas', 'coal']}; offset, limit and total then count the matches, and rowNumbers gives each row's number in the sheet, as edit_sheet takes it.",
)
async def get_sheet_page(
    name: str, offset: int = 0, limit: int = 100, columns: list[str] | None = None, where: dict[str, Any] | None = None
) -> Any:
    if where:
        sheet = await read_sheet(name)
        if sheet is None:
            return {"error": f"the working model has no sheet {name!r}; get_world_state lists the sheets."}
        page = {"name": name, "kind": sheet["kind"], "columns": sheet["columns"], "offset": offset, "limit": limit}
        unknown = [c for c in where if c not in sheet["columns"]]
        if unknown:
            return {"error": f"sheet {name!r} has no column {', '.join(unknown)}.", "columns": sheet["columns"]}
        wanted = {c: {str(v) for v in (value if isinstance(value, list) else [value])} for c, value in where.items()}
        hits = [(i, r) for i, r in enumerate(sheet["rows"]) if all(str(r.get(c, "")) in v for c, v in wanted.items())]
        chosen = hits[offset : offset + limit]
        page.update(total=len(hits), rows=[r for _, r in chosen], rowNumbers=[i for i, _ in chosen])
    else:
        page = await get_client().get_sheet_page(name, offset=offset, limit=limit)
    if columns:
        keep = [c for c in page["columns"] if c in columns or c in ("name", "snapshot")]
        missing = [c for c in columns if c not in page["columns"]]
        page = {**page, "columns": keep, "rows": [{c: r[c] for c in keep if c in r} for r in page["rows"]]}
        if missing:
            page["notInSheet"] = missing
    return page


@mcp.tool(
    annotations=_RO,
    description="Derive a chart-ready series from a sheet of the WORKING model (inputs; for a solved run use get_run_series), computed server-side. mode ∈ duration | daily_profile | grouped. duration/grouped need 'column'; grouped needs 'group_by', with agg = sum | mean | max | min | count.",
)
async def derive_series(
    name: str,
    mode: str,
    column: str | None = None,
    columns: str | None = None,
    group_by: str | None = None,
    agg: str = "sum",
    max_points: int = 800,
) -> Any:
    return await get_client().derive_series(
        name,
        mode,
        column=column,
        columns=columns,
        groupBy=group_by,
        agg=agg,
        maxPoints=max_points,
    )


@mcp.tool(
    annotations=_RO,
    description="List the working-model sessions on this server that hold a project, newest first: id, file name, scenario, saved time, snapshot count, component counts. This agent works in the session named by RAGNAROK_SESSION_ID (default 'bifrost'); the browser shows one session at a time and can switch in Settings -> Sessions (or open ?session=<id>). A session is created by the first model saved in it; this agent changes session only by being started with another RAGNAROK_SESSION_ID.",
)
async def list_sessions() -> Any:
    out = await get_client().list_sessions()
    if isinstance(out, dict):
        out["thisAgentSession"] = get_client().session_id
    return out


@mcp.tool(
    annotations=_BUILD_ANN,
    description="Bulk-transform a time-series sheet (e.g. loads-p_set, generators-p_max_pu). op = set (value — overwrites every selected cell, blanks included) | scale (factor) | offset (delta) | shift (shift, wrap) | clip (min_value, max_value) | interpolate (fills gaps) | grow (growth_pct). Optional columns restricts to some assets. Computed from the original values, which the log of the part that owns the assets keeps (get_function_log): the same op again on the same assets REPLACES its earlier entry (scale 2, then scale 4, is x4 of the original), also a multiply (scale) or set made by forge_query; different ops all act, in order. mode 'add' leaves the earlier entry, so both act. Take it out with remove_log_entry or go_back_in_log.",
)
async def transform_series(
    sheet: str,
    op: str,
    value: float | None = None,
    factor: float | None = None,
    delta: float | None = None,
    shift: int | None = None,
    wrap: bool | None = None,
    min_value: float | None = None,
    max_value: float | None = None,
    growth_pct: float | None = None,
    columns: list[str] | None = None,
    mode: Literal["replace", "add"] = "replace",
    confirm: bool = False,
) -> Any:
    if op == "set" and value is None:
        # The endpoint defaults value=0.0, so a missing value would silently
        # zero the whole series instead of erroring.
        return {"error": "op='set' requires 'value' (the constant to write)."}
    args = {
        "value": value,
        "factor": factor,
        "delta": delta,
        "shift": shift,
        "wrap": wrap,
        "minValue": min_value,
        "maxValue": max_value,
        "growthPct": growth_pct,
        "columns": columns,
        "mode": mode,
    }
    if _needs_confirm(cheap=True) and not confirm:
        shown = {k: v for k, v in args.items() if v is not None}
        return _preview(
            f"Transform series {sheet!r} ({op}).", {"sheet": sheet, "op": op, **shown}
        )
    return await get_client().transform_series(sheet, op, **args)


@mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=True, openWorldHint=False
    ),
    description="Clear this session: deletes its whole project (the model, every app and run setting, the scenarios, the edit journal), so undo_journal_entry cannot bring it back. Stored runs stay. To empty single sheets use clear_sheet.",
)
async def clear_session(confirm: bool = False) -> Any:
    client = get_client()
    if _needs_confirm(cheap=False) and not confirm:
        return _preview(
            "Clear the working model (wipes the loaded network).",
            {"session": client.session_id},
        )
    return await client.clear_session()


@mcp.tool(
    annotations=_RO,
    description="Per-column statistics for an input sheet (count, nulls, min/max/mean/median/std/quartiles/histogram; every distinct value with its count for categoricals; the run setting limitResultRows can shorten that list, topLimit says so). Characterise a sheet without paging its raw rows into context. Optional comma-separated 'columns' to restrict.",
)
async def get_sheet_stats(name: str, columns: str | None = None) -> Any:
    return await get_client().get_sheet_stats(name, columns)


@mcp.tool(
    annotations=_RO,
    description="A windowed, downsampled slice of an INPUT time-series sheet in the working session (e.g. one asset's year of a demand or p_max_pu sheet). columns is comma-separated (omit for all); max_points caps returned points so an 8760-row sheet never enters context whole; agg is mean|point|min|max (another one is refused). Prefer this over get_sheet_page for time-series.",
)
async def get_series_window(
    name: str,
    start: int = 0,
    end: int | None = None,
    columns: str | None = None,
    max_points: int | None = None,
    agg: str = "mean",
) -> Any:
    return await get_client().get_series_window(name, start, end, columns, max_points, agg)


@mcp.tool(
    annotations=_RO,
    description="Sorted distinct non-empty values of one column in a working-model sheet (master=true: in the master model) — e.g. every carrier, every bus a generator uses. Cheaper than paging the sheet.",
)
async def get_distinct_values(sheet: str, column: str, master: bool = False) -> Any:
    return await get_client().distinct_values(sheet, column, master=master)


# Tool areas (see catalogue.py).
declare_areas({
    "get_world_state": "inspect",
    "get_sheet_page": "inspect",
    "derive_series": "inspect",
    "transform_series": "transforms",
    "clear_session": "session",
    "list_sessions": "session",
    "get_sheet_stats": "inspect",
    "get_series_window": "inspect",
    "get_distinct_values": "inspect",
})
