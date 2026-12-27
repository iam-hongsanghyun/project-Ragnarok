"""Rows that name a bus or a carrier the model does not have."""
from __future__ import annotations

import math
import re
from typing import Any

from backend.app.hook_registry.table import use

component_sheets = use("engine.component_sheets")
text = use("utils.text")
workbook_rows = use("utils.workbook_rows")

_BUS_COLUMN = re.compile(r"bus\d*")


def _name(value: Any) -> str:
    """A name as text; a whole number read from a spreadsheet as ``1.0`` is ``1``."""
    if isinstance(value, float):
        if math.isnan(value):  # NaN: an empty cell
            return ""
        if value.is_integer():
            return str(int(value))
    return text(value)


def missing_references(model: dict[str, Any]) -> tuple[list[str], list[str]]:
    """``(bus messages, carrier messages)``: one message per sheet, column and missing name, with every row that has it.

    A run refuses a missing bus. A missing carrier is added with PyPSA's defaults (no emissions), and the run says so.
    """
    known = {sheet: {_name(row.get("name")) for row in workbook_rows(model, sheet)} for sheet in ("buses", "carriers")}
    found: dict[tuple[str, str, str, str], list[str]] = {}
    for sheet in component_sheets():
        if sheet in ("carriers", "snapshots", "network"):
            continue
        for row in workbook_rows(model, sheet):
            name = _name(row.get("name"))
            if not name:
                continue
            for column, value in row.items():
                target = "carriers" if column == "carrier" else "buses" if _BUS_COLUMN.fullmatch(str(column)) else None
                wanted = _name(value)
                if target and wanted and wanted not in known[target]:
                    found.setdefault((target, sheet, str(column), wanted), []).append(name)
    messages: dict[str, list[str]] = {"buses": [], "carriers": []}
    for (target, sheet, column, wanted), rows in found.items():
        listed = ", ".join(f"'{r}'" for r in rows)
        messages[target].append(f"{sheet}: {column} '{wanted}' is not on the {target} sheet (row{'s' if len(rows) > 1 else ''} {listed}).")
    return messages["buses"], messages["carriers"]
