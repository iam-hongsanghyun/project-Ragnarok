"""Repairs of a model that a run does not make by itself: fill the discount rate, blank placeholder bounds. Pure, no I/O."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from backend.app.hook_registry.table import use
from backend.tools.forge.helpers import Model, Row

same = use("log_app.same")
cell_text = use("forge.cell_text")
copy_rows = use("forge.copy_rows")

#: Component sheets whose rows can carry PyPSA's cost columns.
COST_SHEETS = ("generators", "storage_units", "stores", "lines", "links", "processes", "transformers")


def _blank(value: Any) -> bool:
    return cell_text(value).strip() in ("", "nan", "NaN", "None")


def fill_discount_rate(model: Model, rate: float, *, overwrite: bool = False, start: Mapping[str, Sequence[Any]] | None = None) -> dict[str, Any]:
    """Write ``discount_rate`` into every row that carries an ``overnight_cost``.

    PyPSA annuitises ``overnight_cost`` with the ROW's own ``discount_rate`` and refuses a row that has
    none; Ragnarok no longer fills it in at run time. This is the visible action that does: the
    Settings -> Discount rate value lands in the workbook column, where it can be read and edited
    per asset. Rows that already carry a rate are left alone unless ``overwrite``.

    Args:
        start: sheet -> the rate that each row has without an earlier fill; the present rates where it is not given. A row that only an
            earlier fill gave a rate is filled again, unless it has this rate already.

    Returns:
        ``{sheets, filled, overwritten, skipped, written}``; ``sheets`` holds only the changed sheets' rows, ``written`` the places of the rows written.

    Raises:
        ValueError: ``rate`` is not a fraction in [0, 1) (a percentage typed as 5 would be 500 %).
    """
    if not 0.0 <= float(rate) < 1.0:
        raise ValueError(f"discount rate must be a fraction in [0, 1) (0.05 = 5 %), got {rate!r}.")
    changed: dict[str, list[Row]] = {}
    written: dict[str, list[int]] = {}
    filled = overwritten = skipped = 0
    for sheet in COST_SHEETS:
        rows = copy_rows(model, sheet)
        places: list[int] = []
        for i, row in enumerate(rows):
            if _blank(row.get("overnight_cost")):
                continue
            now = row.get("discount_rate")
            have = not _blank(start[sheet][i] if start and sheet in start else now)
            if not overwrite and (have or same(now, float(rate))):
                skipped += 1
                continue
            row["discount_rate"] = float(rate)
            places.append(i)
            if have:
                overwritten += 1
            else:
                filled += 1
        if places:
            changed[sheet], written[sheet] = rows, places
    return {"sheets": changed, "filled": filled, "overwritten": overwritten, "skipped": skipped, "written": written}


def clean_placeholder_bounds(model: Model) -> dict[str, Any]:
    """Blank every placeholder bound (a finite 1e9+ value standing for "no limit").

    The visible replacement of the run-time snap to +/-inf: the offending cells are cleared, so the row takes
    PyPSA's own default (``inf`` for ``*_nom_max`` / ``*_sum_max`` / ``lifetime`` / ``v_ang_max``, ``-inf`` for
    ``*_sum_min``). A genuine finite cap is never touched. See :mod:`backend.run.engine.network.placeholders`.

    Returns:
        ``{sheets, cleaned, cells}``; ``sheets`` holds only the changed sheets' rows, ``cells`` lists
        ``{sheet, name, column, value}``.
    """
    find_placeholders = use("network_engine.find_placeholders")
    is_placeholder = use("network_engine.is_placeholder")

    cells = find_placeholders(model)
    changed: dict[str, list[Row]] = {}
    for sheet, name, column, _value in cells:
        rows = changed.setdefault(sheet, copy_rows(model, sheet))
        for row in rows:
            if cell_text(row.get("name")) == name and is_placeholder(column, row.get(column)):
                row.pop(column)
    return {
        "sheets": changed,
        "cleaned": len(cells),
        "cells": [{"sheet": sh, "name": nm, "column": col, "value": val} for sh, nm, col, val in cells],
    }
