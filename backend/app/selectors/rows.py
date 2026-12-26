"""Rows of a sheet by the values of one column."""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any


@dataclass(kw_only=True)
class RowRule:
    """The rows of ``component`` (a sheet) whose ``column``, as text, is one of ``values``. No values: every row."""

    component: str
    column: str
    values: tuple[str, ...]


def cell_text(value: Any) -> str:
    """A cell as the text a filter compares: blank for None / NaN, ``1`` for ``1.0``."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        if math.isnan(value):
            return ""
        if value.is_integer():
            return str(int(value))
    return str(value).strip()


def matching_names(model: dict[str, Any], rule: RowRule) -> list[str]:
    """Names of the component rows the rule's filter selects, in sheet order."""
    wanted = set(rule.values)
    out: list[str] = []
    for row in model.get(rule.component) or []:
        if not isinstance(row, dict):
            continue
        name = cell_text(row.get("name"))
        if name and (not wanted or cell_text(row.get(rule.column)) in wanted):
            out.append(name)
    return out
