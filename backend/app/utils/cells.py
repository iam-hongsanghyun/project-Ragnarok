"""The readers of a cell of a sheet, and a copy of its rows. Pure, no I/O; shared by the build helpers, the checks and Forge."""
from __future__ import annotations

import math
from typing import Any

Row = dict[str, Any]
Model = dict[str, list[Row]]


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


def copy_rows(model: Model, sheet: str) -> list[Row]:
    return [dict(r) for r in model.get(sheet) or []]
