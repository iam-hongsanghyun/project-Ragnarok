"""Sheet tools: columns of a sheet, rounding, clearing, and writing a time-series sheet from a file or from the snapshots.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``. Each write replaces the rows of
one sheet in one request, as the table editor of the screen does, and leaves every other sheet as it is.

* ``edit_columns``        - WRITE (gated): add, rename or delete columns of a sheet.
* ``clear_sheet``         - WRITE (gated): remove every row of a sheet.
* ``round_values``        - WRITE (gated): round, ceil or floor numeric columns (Forge -> Round).
* ``import_series_file``  - WRITE (gated): a CSV file into one time-series sheet.
* ``seed_series_sheet``   - WRITE (gated): a new time-series sheet with a row per snapshot and a column per component.
"""
from __future__ import annotations

import csv
import io
import math
import re
from datetime import datetime
from typing import Any

from backend.mcp.catalogue import declare_areas
from backend.mcp.client import RagnarokAPIError
from backend.mcp.server import _MUT, _needs_confirm, _preview, _resolve_in, get_client, mcp

from ..app.session import read_sheet

#: Columns that say which row it is: the time axis of a series, the name of a component. They cannot be renamed or deleted.
_SERIES_KEYS = ("snapshot", "name", "datetime", "timestep", "index", "period")


async def _rewrite(sheet: str, rows: list[dict[str, Any]], columns: list[str], before: int) -> Any:
    """Replace the rows of ``sheet`` (it had ``before`` rows). The first row names every column: the store lists columns from it."""
    if rows:
        rows = [{c: rows[0].get(c, "") for c in columns}, *rows[1:]]
    ops: list[dict[str, Any]] = [{"op": "deleteRows", "rows": list(range(before))}] if before else []
    ops += [{"op": "addRow", "values": r} for r in rows]
    return await get_client().patch_sheet(sheet, ops)


def _missing(sheet: str) -> dict[str, Any]:
    return {"error": f"the working model has no sheet {sheet!r}; get_world_state lists the sheets."}


def _number(value: Any) -> float | None:
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        n = float(value)
    except (TypeError, ValueError):
        return None
    return n if math.isfinite(n) else None


@mcp.tool(
    annotations=_MUT,
    description=(
        "Add, rename or delete columns of one sheet of the working model, static or time-series (generators-p_max_pu: a column is one component's "
        "series). add = {column: value for every row} ('' = blank cells), rename = {old: new}, delete = [column]; applied in the order delete, rename, "
        "add. The column that names the row (name, snapshot, period) stays. Renaming a component's name in its own sheet is set_component, not this. "
        "Without confirm=true it returns what would change."
    ),
)
async def edit_columns(
    sheet: str, add: dict[str, Any] | None = None, rename: dict[str, str] | None = None, delete: list[str] | None = None, confirm: bool = False
) -> Any:
    add, rename, delete = add or {}, rename or {}, delete or []
    if not (add or rename or delete):
        return {"error": "give add, rename or delete."}
    data = await read_sheet(sheet)
    if data is None:
        return _missing(sheet)
    columns, rows = data["columns"], data["rows"]
    if not rows:
        return {"error": f"sheet {sheet!r} has no rows, so it holds no columns; add a row with edit_sheet first."}
    keys = [c for c in (_SERIES_KEYS if data["kind"] == "series" else ("name", "snapshot", "period")) if c in columns]
    held = [c for c in [*rename, *delete] if c in keys]
    if held:
        return {"error": f"{', '.join(held)} names the rows of {sheet!r} and cannot be renamed or deleted."}
    unknown = [c for c in [*rename, *delete] if c not in columns]
    if unknown:
        return {"error": f"sheet {sheet!r} has no column {', '.join(unknown)}.", "columns": columns}
    gone = set(delete)
    result = [rename.get(c, c) for c in columns if c not in gone] + list(add)
    twice = sorted({c for c in result if result.count(c) > 1})
    if twice:
        return {"error": f"column {', '.join(twice)} would be there twice."}
    change = {"sheet": sheet, "rows": len(rows), "added": list(add), "renamed": rename, "deleted": delete}
    if _needs_confirm(cheap=False) and not confirm:
        return _preview(f"Change the columns of sheet {sheet!r}.", {**change, "columnsAfter": result})
    out = [{**{rename.get(c, c): v for c, v in r.items() if c not in gone}, **add} for r in rows]
    await _rewrite(sheet, out, result, len(rows))
    return {"status": "applied", **change}


@mcp.tool(
    annotations=_MUT,
    description=(
        "Remove every row of one sheet of the working model (the sheet stays, empty): a component sheet, a time-series sheet or a RAGNAROK_ sheet. "
        "Rows of other sheets that name its components stay; run validate_model after it. Without confirm=true it returns the number of rows."
    ),
)
async def clear_sheet(sheet: str, confirm: bool = False) -> Any:
    data = await read_sheet(sheet)
    if data is None:
        return _missing(sheet)
    count = len(data["rows"])
    if not count:
        return {"status": "nothing to clear", "sheet": sheet}
    if _needs_confirm(cheap=False) and not confirm:
        return _preview(f"Remove all {count} row(s) of sheet {sheet!r}.", {"sheet": sheet, "rows": count})
    await _rewrite(sheet, [], [], count)
    return {"status": "cleared", "sheet": sheet, "rows": count}


@mcp.tool(
    annotations=_MUT,
    description=(
        "Round the numbers of a sheet (Forge -> Round): op = round (half up) | ceil | floor, to `decimals` places. columns: which ones; default every column "
        "whose filled cells are all numbers. Works on static and time-series sheets; blank and text cells stay. The original values are kept in the log of the "
        "function that owns the rows: rounding the same cells again starts from them and replaces the earlier rounding, so more decimals bring digits back. See "
        "get_function_log, remove_log_entry, go_back_in_log. Without confirm=true it returns how many cells would change and examples."
    ),
)
async def round_values(sheet: str, decimals: int, op: str = "round", columns: list[str] | None = None, confirm: bool = False) -> Any:
    if op not in ("round", "ceil", "floor") or decimals < 0:
        return {"error": "op must be round | ceil | floor, and decimals 0 or more."}
    gated = _needs_confirm(cheap=False) and not confirm
    try:
        res = await get_client().forge_round({"sheet": sheet, "decimals": decimals, "op": op, "columns": columns, "apply": not gated})
    except RagnarokAPIError as exc:
        if exc.status != 400:
            raise
        data = await read_sheet(sheet)
        if data is None:
            return _missing(sheet)
        unknown = [c for c in columns or [] if c not in data["columns"]]
        return {"error": f"sheet {sheet!r} has no column {', '.join(unknown)}.", "columns": data["columns"]} if unknown else {"error": exc.detail}
    change = {k: res[k] for k in ("sheet", "op", "decimals", "columns", "changed")}
    if not res["changed"]:
        return {"status": "nothing to change", **change}
    if gated:
        return _preview(f"{op} {res['changed']} cell(s) of sheet {sheet!r}.", {**change, "examples": res["examples"]})
    return {"status": "applied", **change, "log": res["log"]}


_DATE_FORMATS = {"ymd": ("%Y/%m/%d", "%Y.%m.%d"), "dmy": ("%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y"), "mdy": ("%m/%d/%Y", "%m-%d-%Y", "%m.%d.%Y")}


def _instant(label: Any, order: str = "ymd") -> Any:
    """A snapshot label as a moment in time, so that '2030-01-01 00:00' and '2030-01-01T00:00:00' are the same; other text as it is."""
    text = str(label).strip()
    try:
        return datetime.fromisoformat(text).replace(tzinfo=None)
    except ValueError:
        pass
    for day in (*_DATE_FORMATS[order], *_DATE_FORMATS["ymd"]):  # a text that begins with the year is always read so
        for clock in ("", " %H:%M", " %H:%M:%S"):
            try:
                return datetime.strptime(text, day + clock)
            except ValueError:
                continue
    return text


async def _date_order(labels: list[str]) -> tuple[str, str | None]:
    """``(order, why it cannot be read)``: the project's date format; ``auto``: the order the whole column proves, else nothing is guessed."""
    settings = (await get_client().get_run_settings())["settings"]
    order = next((s["value"] for s in settings if s["setting"] == "dateFormat"), None) or "auto"
    if order != "auto":
        return str(order), None
    found = [m for m in (re.match(r"(\d{1,2})[-/.](\d{1,2})[-/.]\d{4}(?!\d)", str(v).strip()) for v in labels) if m]
    first_is_day, second_is_day = any(int(m[1]) > 12 for m in found), any(int(m[2]) > 12 for m in found)
    unclear = next((m.string for m in found if int(m[1]) != int(m[2])), None)
    if first_is_day == second_is_day and unclear is not None:
        return "dmy", (f"the first column: {unclear!r} can be day-month-year or month-day-year. Write ISO 8601 (2030-04-03T00:00:00), "
                       "pass date_order, or set the project's dateFormat.")
    return ("mdy" if second_is_day else "dmy"), None


def _label(row: dict[str, Any]) -> Any:
    return next((row[k] for k in ("snapshot", "name", "datetime", "timestep", "index") if row.get(k) not in (None, "")), None)


async def _axis() -> dict[Any, str]:
    """moment -> label of the model's snapshots, in their order, each once."""
    data = await read_sheet("snapshots")
    labels = [_label(r) for r in (data or {"rows": []})["rows"]]
    axis: dict[Any, str] = {}
    for label in labels:
        if label is not None:
            axis.setdefault(_instant(label), str(label))
    return axis


async def _component_names(sheet: str) -> list[str]:
    parent = await read_sheet(sheet.rsplit("-", 1)[0]) if "-" in sheet else None
    return [str(r["name"]) for r in (parent or {"rows": []})["rows"] if r.get("name") not in (None, "")]


@mcp.tool(
    annotations=_MUT,
    description=(
        "Read a CSV file into ONE time-series sheet of the working model (Tables -> Import CSV), e.g. sheet='loads-p_set'. The first column is the snapshot, "
        "each further column one component's series, named in the header. Rows are matched to the model's snapshots by date and time. replace=false (default) "
        "changes only the columns the file has and keeps the rest of the sheet; replace=true makes the file the whole sheet. date_order = ymd | dmy | mdy for "
        "dates that are not ISO; default the project's dateFormat setting; with neither, a date that can be read two ways is refused, never guessed. A sheet that does not exist is made. Without confirm=true it returns columns, matched rows, and what does not fit: "
        "columns that are no component, rows that are no snapshot (left out), snapshots the file does not cover."
    ),
)
async def import_series_file(sheet: str, path: str, replace: bool = False, date_order: str | None = None, confirm: bool = False) -> Any:
    if date_order is not None and date_order not in _DATE_FORMATS:
        return {"error": "date_order must be ymd | dmy | mdy."}
    if "-" not in sheet:
        return {"error": "sheet must be a time-series sheet such as loads-p_set or generators-p_max_pu."}
    src = _resolve_in(path)
    if not src.exists():
        return {"error": f"file not found: {src}"}
    text = src.read_text(encoding="utf-8-sig")
    try:
        dialect: Any = csv.Sniffer().sniff(text.split("\n", 1)[0], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    table = [r for r in csv.reader(io.StringIO(text), dialect) if any(cell.strip() for cell in r)]
    if len(table) < 2 or len(table[0]) < 2:
        return {"error": "the file needs a header row, a snapshot column and at least one series column."}
    columns = [c.strip() for c in table[0][1:]]
    axis = await _axis()
    if not axis:
        return {"error": "the model has no snapshots; set them first (set_snapshots)."}
    if two := next((r[0] for r in table[1:] if re.match(r"\d{1,2}[-/.]\d{1,2}[-/.]\d{1,2}(?!\d)", r[0].strip())), None):
        return {"error": f"the first column: {two!r} has a year of two digits. Write ISO 8601 with a four-digit year, such as 2030-04-03T00:00:00."}
    if date_order is None:
        date_order, unclear = await _date_order([r[0] for r in table[1:]])
        if unclear:
            return {"error": unclear}
    values: dict[Any, dict[str, Any]] = {}
    off_axis: list[str] = []
    not_numbers = 0
    for record in table[1:]:
        moment = _instant(record[0], date_order)
        if moment not in axis:
            off_axis.append(record[0])
            continue
        cells: dict[str, Any] = {}
        for column, cell in zip(columns, record[1:], strict=False):
            number = _number(cell.strip())
            not_numbers += number is None and bool(cell.strip())
            cells[column] = "" if number is None else number
        values[moment] = cells
    if not values:
        return {"error": "no row of the file is a snapshot of the model.", "fileLabels": off_axis[:3], "modelLabels": list(axis.values())[:3]}
    names = await _component_names(sheet)
    present = await read_sheet(sheet)
    old = present["rows"] if present else []
    kept = [] if replace else [c for c in (present["columns"] if present else []) if c not in columns]
    if replace or not old:
        rows = [{"snapshot": label, **values[m]} for m, label in axis.items() if m in values]
        all_columns = ["snapshot", *columns]
    else:
        rows, seen = [], set()
        for row in old:
            moment = _instant(_label(row))
            seen.add(moment)
            rows.append({**row, **values.get(moment, {})})
        key = next((k for k in ("snapshot", "name", "datetime", "timestep", "index") if k in present["columns"]), "snapshot")
        rows += [{key: axis[m], **values[m]} for m in axis if m in values and m not in seen]
        all_columns = [*present["columns"], *(c for c in columns if c not in present["columns"])]
    report = {
        "sheet": sheet, "columns": columns, "rowsMatched": len(values), "keptColumns": len([c for c in kept if c not in _SERIES_KEYS]),
        "notComponents": [c for c in columns if c not in names], "rowsNotSnapshots": len(off_axis), "firstNotSnapshots": off_axis[:3],
        "snapshotsNotCovered": len(axis) - len(values), "cellsNotNumbers": not_numbers,
    }
    if _needs_confirm(cheap=False) and not confirm:
        return _preview(f"{'Replace' if replace else 'Merge'} {src.name} into sheet {sheet!r}.", report)
    await _rewrite(sheet, rows, all_columns, len(old))
    return {"status": "applied", **report}


@mcp.tool(
    annotations=_MUT,
    description=(
        "Make a time-series sheet to fill in, e.g. sheet='generators-p_max_pu': one row per snapshot of the model and one column per component. value: the "
        "number every cell starts with; default blank, because 0 is a real value (it would switch a generator or a load off). components: which ones; default "
        "every row of the parent sheet. Write values with edit_sheet, transform_series, forge_query(temporal=true) or import_series_file. "
        "A sheet that has rows is replaced only with replace=true. Without confirm=true it returns the size."
    ),
)
async def seed_series_sheet(
    sheet: str, value: float | None = None, components: list[str] | None = None, replace: bool = False, confirm: bool = False
) -> Any:
    names = await _component_names(sheet)
    if not names:
        return {"error": f"{sheet!r} is not a time-series sheet of components in the model; write <list>-<attribute>, e.g. loads-p_set."}
    unknown = [c for c in components or [] if c not in names]
    if unknown:
        return {"error": f"the model has no {', '.join(unknown)} in {sheet.rsplit('-', 1)[0]}."}
    axis = await _axis()
    if not axis:
        return {"error": "the model has no snapshots; set them first (set_snapshots)."}
    present = await read_sheet(sheet)
    old = len(present["rows"]) if present else 0
    if old and not replace:
        return {"error": f"sheet {sheet!r} already has {old} rows; edit it, or pass replace=true."}
    chosen = components or names
    size = {"sheet": sheet, "rows": len(axis), "components": len(chosen), "value": value, "replacedRows": old}
    if _needs_confirm(cheap=False) and not confirm:
        return _preview(f"Write {len(axis)} rows for {len(chosen)} component(s) into sheet {sheet!r}.", size)
    cell = "" if value is None else value
    rows = [{"snapshot": label, **dict.fromkeys(chosen, cell)} for label in axis.values()]
    await _rewrite(sheet, rows, ["snapshot", *chosen], old)
    return {"status": "applied", **size}


# Tool areas (see catalogue.py).
declare_areas({
    "edit_columns": "build",
    "clear_sheet": "build",
    "round_values": "build",
    "import_series_file": "data",
    "seed_series_sheet": "build",
})
