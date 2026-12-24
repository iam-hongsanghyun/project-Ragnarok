"""Repairs of a model that a run does not make by itself: fill the discount rate, blank placeholder bounds. Pure, no I/O."""

from __future__ import annotations

from typing import Any

from backend.tools.forge.helpers import Model, Row, cell_text, copy_rows

#: Component sheets whose rows can carry PyPSA's cost columns.
_COST_SHEETS = ("generators", "storage_units", "stores", "lines", "links", "processes", "transformers")


def fill_discount_rate(model: Model, rate: float, *, overwrite: bool = False) -> dict[str, Any]:
    """Write ``discount_rate`` into every row that carries an ``overnight_cost``.

    PyPSA annuitises ``overnight_cost`` with the ROW's own ``discount_rate`` and refuses a row that has
    none; Ragnarok no longer fills it in at run time. This is the visible action that does: the
    Settings -> Discount rate value lands in the workbook column, where it can be read and edited
    per asset. Rows that already carry a rate are left alone unless ``overwrite``.

    Returns:
        ``{sheets, filled, overwritten, skipped}``; ``sheets`` holds only the changed sheets' rows.

    Raises:
        ValueError: ``rate`` is not a fraction in [0, 1) (a percentage typed as 5 would be 500 %).
    """
    if not 0.0 <= float(rate) < 1.0:
        raise ValueError(f"discount rate must be a fraction in [0, 1) (0.05 = 5 %), got {rate!r}.")
    changed: dict[str, list[Row]] = {}
    filled = overwritten = skipped = 0
    for sheet in _COST_SHEETS:
        rows = copy_rows(model, sheet)
        touched = False
        for row in rows:
            if cell_text(row.get("overnight_cost")).strip() in ("", "nan", "NaN", "None"):
                continue
            have = cell_text(row.get("discount_rate")).strip() not in ("", "nan", "NaN", "None")
            if have and not overwrite:
                skipped += 1
                continue
            row["discount_rate"] = float(rate)
            touched = True
            if have:
                overwritten += 1
            else:
                filled += 1
        if touched:
            changed[sheet] = rows
    return {"sheets": changed, "filled": filled, "overwritten": overwritten, "skipped": skipped}


def clean_placeholder_bounds(model: Model) -> dict[str, Any]:
    """Blank every placeholder bound (a finite 1e9+ value standing for "no limit").

    The visible replacement of the run-time snap to +/-inf: the offending cells are cleared, so the row takes
    PyPSA's own default (``inf`` for ``*_nom_max`` / ``*_sum_max`` / ``lifetime`` / ``v_ang_max``, ``-inf`` for
    ``*_sum_min``). A genuine finite cap is never touched. See :mod:`backend.run.engine.network.placeholders`.

    Returns:
        ``{sheets, cleaned, cells}``; ``sheets`` holds only the changed sheets' rows, ``cells`` lists
        ``{sheet, name, column, value}``.
    """
    from backend.run.engine.network.placeholders import find_placeholders

    cells = find_placeholders(model)
    changed: dict[str, list[Row]] = {}
    for sheet, name, column, _value in cells:
        rows = changed.setdefault(sheet, copy_rows(model, sheet))
        for row in rows:
            if cell_text(row.get("name")) == name and column in row:
                row.pop(column)
    return {
        "sheets": changed,
        "cleaned": len(cells),
        "cells": [{"sheet": sh, "name": nm, "column": col, "value": val} for sh, nm, col, val in cells],
    }
