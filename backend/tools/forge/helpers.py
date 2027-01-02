"""Forge: bulk adjust and revert, and the readers of a cell. Pure, no I/O; shared by the GUI and MCP.

:func:`apply_adjustments` and :func:`revert_adjustments` are a Python port of ``tools/forge/logic/adjust.ts``, kept behaviour-identical (parity
tests in ``backend/tests/model/test_forge_build_helpers.py`` replay the fixtures of the TS suites).
"""

from __future__ import annotations

import math
from typing import Any

Row = dict[str, Any]
Model = dict[str, list[Row]]

_MISSING = object()


def cell_number(value: Any) -> float:
    """``numberValue`` of app/utils/helpers.ts — non-numeric -> 0."""
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(value) else 0.0
    if isinstance(value, str):
        try:
            parsed = float(value)
        except ValueError:
            return 0.0
        return parsed if math.isfinite(parsed) else 0.0
    return 0.0


def cell_text(value: Any) -> str:
    """``stringValue`` — None -> ''."""
    return "" if value is None else str(value)


def _js_number(value: Any) -> float:
    """JS ``Number(x)`` for a cell: ``_MISSING`` (undefined) -> NaN, ``None``/'' -> 0."""
    if value is _MISSING:
        return math.nan
    if value is None:
        return 0.0
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        text = value.strip()
        if text == "":
            return 0.0
        try:
            return float(text)
        except ValueError:
            return math.nan
    return math.nan


_SEP = "\x00"


def cell_key(sheet: str, name: str, attribute: str) -> str:
    return f"{sheet}{_SEP}{name}{_SEP}{attribute}"


def has_number(row: Row, attribute: str) -> bool:
    """Whether a multiply or an add can act on the cell; an empty one counts as 0, a missing one does not."""
    return math.isfinite(_js_number(row.get(attribute, _MISSING)))


def columns_of(rows: list[Row]) -> list[str]:
    keys: set[str] = set()
    for row in rows:
        if isinstance(row, dict):
            keys.update(row)
    return sorted(keys)


def row_matches(row: Row, filters: list[dict[str, Any]]) -> bool:
    """Equality match on every filter that has both a column and a value."""
    for f in filters:
        column, value = f.get("column"), f.get("value")
        if not column or value is None or value == "":
            continue
        cell = row.get(column)
        if cell_text(cell).strip() != str(value).strip():
            return False
    return True


def apply_action(current: float, action: str, amount: float) -> float:
    if action == "multiply":
        return current * (amount / 100)
    if action == "add":
        return current + amount
    return amount  # 'set'


def copy_rows(model: Model, sheet: str) -> list[Row]:
    return [dict(r) for r in model.get(sheet) or []]


def apply_adjustments(
    model: Model, adjustments: list[dict[str, Any]], baseline: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Apply adjustments in order onto a copy of ``model`` (later ones see earlier results).

    Returns ``{sheets, changed, perAdjustment, baseline}``; ``sheets`` holds only
    changed sheets. The first time a cell changes its original value goes into
    ``baseline`` (never overwritten; ``None`` = attribute absent originally).
    """
    working: dict[str, list[Row]] = {}
    next_baseline: dict[str, Any] = dict(baseline or {})
    per_adjustment: list[int] = []
    changed = 0
    for adj in adjustments:
        sheet, attribute = adj.get("sheet"), adj.get("attribute")
        if not sheet or not attribute:
            per_adjustment.append(0)
            continue
        rows = working.setdefault(sheet, copy_rows(model, sheet))
        action, amount = adj.get("action", "set"), float(adj.get("amount", 0))
        count = 0
        for row in rows:
            if not row_matches(row, adj.get("filters") or []):
                continue
            current = _js_number(row.get(attribute, _MISSING))
            finite = math.isfinite(current)
            if action != "set" and not finite:
                continue
            nxt = apply_action(current if finite else 0.0, action, amount)
            if nxt != current or not finite:
                key = cell_key(sheet, cell_text(row.get("name")), attribute)
                if key not in next_baseline:
                    next_baseline[key] = row.get(attribute)  # absent -> None
                row[attribute] = int(nxt) if float(nxt).is_integer() and abs(nxt) < 1e15 else nxt
                count += 1
        per_adjustment.append(count)
        changed += count
    touched: dict[str, list[Row]] = {}
    for i, adj in enumerate(adjustments):
        sheet = adj.get("sheet")
        if per_adjustment[i] > 0 and sheet in working:
            touched[sheet] = working[sheet]
    return {"sheets": touched, "changed": changed, "perAdjustment": per_adjustment, "baseline": next_baseline}


def revert_adjustments(
    model: Model, adjustments: list[dict[str, Any]], baseline: dict[str, Any],
) -> dict[str, Any]:
    """Restore targeted cells to their original value from ``baseline`` (idempotent)."""
    working: dict[str, list[Row]] = {}
    changed_sheets: list[str] = []
    reverted = 0
    for adj in adjustments:
        sheet, attribute = adj.get("sheet"), adj.get("attribute")
        if not sheet or not attribute:
            continue
        rows = working.setdefault(sheet, copy_rows(model, sheet))
        for row in rows:
            if not row_matches(row, adj.get("filters") or []):
                continue
            key = cell_key(sheet, cell_text(row.get("name")), attribute)
            if key not in baseline:
                continue
            orig = baseline[key]
            if orig is None:
                if attribute in row:
                    del row[attribute]
                    reverted += 1
                    if sheet not in changed_sheets:
                        changed_sheets.append(sheet)
            elif row.get(attribute, _MISSING) != orig:
                row[attribute] = orig
                reverted += 1
                if sheet not in changed_sheets:
                    changed_sheets.append(sheet)
    return {"sheets": {s: working[s] for s in changed_sheets}, "reverted": reverted}


def match_count(model: Model, sheet: str, filters: list[dict[str, Any]]) -> int:
    return sum(1 for r in model.get(sheet) or [] if row_matches(r, filters))
