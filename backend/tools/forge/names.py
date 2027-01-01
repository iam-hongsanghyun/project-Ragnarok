"""The names of an edit: a sheet, column or filter that is not in the model is refused, as an edit of nothing looks like one that is done. Pure, no I/O."""
from __future__ import annotations

from typing import Any

from backend.app.hook_registry.table import use

component_schema = use("engine.component_schema")
is_series_sheet_name = use("session.is_series_sheet_name")

Rows = list[dict[str, Any]]
_ORDER = ("gt", "lt", "ge", "le")


def _blank(value: Any) -> bool:
    return value is None or str(value).strip() == ""


def _is_number(value: Any) -> bool:
    try:
        float(value)
    except (TypeError, ValueError):
        return False
    return True


def _has(rows: Rows, column: str) -> bool:
    return any(column in r for r in rows)


def _inputs(sheet: str) -> dict[str, str]:
    """Input column of a PyPSA component -> the type of its values."""
    return {str(a["attribute"]): str(a.get("type") or "") for a in (component_schema(sheet) or {}).get("attributes", []) if a.get("status") == "input"}


def sheet_rows(sheet: str, rows: Rows | None) -> Rows:
    """The rows of a sheet that an edit or a filter names."""
    if not rows:
        raise ValueError(f"The model has no rows on a sheet {sheet!r}." if sheet else "State the sheet to edit.")
    return rows


def check_edited(sheet: str, column: str, rows: Rows, action: str) -> None:
    """The column that an edit writes: a number of a component. ``multiply`` and ``add`` need values to start from."""
    if not column:
        raise ValueError(f"State the column of {sheet} to edit.")
    kinds = _inputs(sheet)
    if column == "name" or kinds.get(column) == "string":
        raise ValueError(f"{sheet}.{column} holds text, so it cannot take a number. Edit it in the sheet.")
    if column not in kinds and not _has(rows, column):
        raise ValueError(f"{sheet} has no column {column!r} and PyPSA has no such input. Check the name; to use a column of your own, add it to the sheet first.")
    if action in ("multiply", "add") and not any(_is_number(r.get(column)) for r in rows):
        raise ValueError(f"No row of {sheet} has a number in {column!r}, so there is nothing to {action}. Use set.")


def check_filter(sheet: str, column: str, rows: Rows) -> None:
    """The column that a filter reads."""
    if not column:
        raise ValueError("A filter has a value but no column. State the column, or remove the filter.")
    if not _has(rows, column) and column not in _inputs(sheet):
        raise ValueError(f"{sheet} has no column {column!r} to filter by.")


def check_adjustment(adjustment: dict[str, Any], rows: Rows | None) -> None:
    """Refuse an adjustment whose sheet, column or filters are not there, or that has a filter without a value."""
    sheet, column = str(adjustment.get("sheet") or ""), str(adjustment.get("attribute") or "")
    if is_series_sheet_name(sheet):
        raise ValueError(f"{sheet} is a time series. Edit it with Query & Edit, temporal (over MCP: forge_query with temporal=true).")
    there = sheet_rows(sheet, rows)
    check_edited(sheet, column, there, str(adjustment.get("action")))
    for f in adjustment.get("filters") or []:
        if _blank(f.get("column")) and _blank(f.get("value")):
            continue  # an empty line of the screen
        check_filter(sheet, str(f.get("column") or ""), there)
        if _blank(f.get("value")):
            raise ValueError(f"The filter on {f['column']!r} has no value, and without it every row would change. Enter the value, or remove the filter.")


def check_query(query: Any, rows_of: Any) -> None:
    """The same for a :class:`.resolver.Query`. ``rows_of``: sheet -> its rows, or ``None``."""
    there = sheet_rows(query.target, rows_of(query.target))
    edit = query.edit
    if query.temporal:
        if not rows_of(f"{query.target}-{query.attribute}"):
            raise ValueError(f"No series sheet '{query.target}-{query.attribute}' in the session: attach or import the time series first.")
    elif edit is not None:
        check_edited(query.target, query.attribute, there, edit.op)
        if edit.op == "derive" and edit.source_attr and not any(_is_number(r.get(edit.source_attr)) for r in there):
            raise ValueError(f"No row of {query.target} has a number in {edit.source_attr!r}, the column to derive from.")
    for f in query.filters:
        sheet, rows = query.target, there
        if f.join is not None:
            check_filter(query.target, f.join.ref_column, there)
            sheet, rows = f.join.component, sheet_rows(f.join.component, rows_of(f.join.component))
        check_filter(sheet, f.column, rows)
        given = f.values if f.op == "in" else f.value
        if given is None or given == []:
            raise ValueError(f"The filter on {f.column!r} has no value. Enter it, or remove the filter.")
        if f.op in _ORDER and not _is_number(given):
            raise ValueError(f"The filter on {f.column!r} compares numbers, and {given!r} is not one.")
