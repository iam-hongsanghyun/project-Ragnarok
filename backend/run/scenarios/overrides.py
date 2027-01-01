"""Per-scenario model overrides — compact cell patches applied at run time.

A scenario preset may carry ``modelOverrides``: a list of
``{sheet, name, column, value}`` cell patches (e.g. ``generators · solar1 ·
p_nom = 500``). They let scenarios differ in the *model* — capacity above all —
without each scenario carrying a whole network. The patch is applied to the run's
model snapshot in :func:`backend.run.queue.submit._resolve_payload_model`, so the solved (and stored)
run reflects the override and it shows up in both the scenario diff and the
results Comparison.

Pure + no I/O so it is unit-tested directly.
"""

from __future__ import annotations

import re
from typing import Any

from backend.app.hook_registry.table import use


def rows_named(rows: list[Any], name: str) -> list[int]:
    """Where the rows are that ``name`` of an override means: the one with this ``name``, or, in a table whose rows have no name, every row with ``column=value``, such as ``offer=PPA``."""
    found = [i for i, r in enumerate(rows) if isinstance(r, dict) and r.get("name") is not None and str(r["name"]) == name]
    column, sign, value = name.partition("=")
    if found or not sign or any(isinstance(r, dict) and r.get("name") is not None for r in rows):
        return found[:1]
    return [i for i, r in enumerate(rows) if isinstance(r, dict) and str(r.get(column.strip())).strip() == value.strip()]


def override_problems(model: dict[str, list[dict[str, Any]]], overrides: Any) -> list[str]:
    """One sentence for each override that has no cell in ``model`` or gives a text for a number: a run is refused for it, not solved without the change."""
    schema = use("engine.component_schema")
    number = use("utils.number")
    out = []
    for i, ov in enumerate(overrides if isinstance(overrides, list) else []):
        given = ov if isinstance(ov, dict) else {}
        where, (sheet, name, column) = f"modelOverrides[{i}]", (str(given.get(k) if given.get(k) is not None else "").strip() for k in ("sheet", "name", "column"))
        if lacking := [k for k, v in (("sheet", sheet), ("name", name), ("column", column)) if not v]:
            out.append(f"{where}: {', '.join(lacking)} is not given. A cell of a scenario needs its sheet, name and column.")
            continue
        rows = [r for r in model.get(sheet) or [] if isinstance(r, dict)]
        if not rows_named(rows, name):
            out.append(f"{where}: the model has no {sheet} row named {name!r}, so there is no cell to change.{' The rows of this table have no name: give column=value, such as offer=PPA.' if not any(r.get("name") is not None for r in rows) else ''}" if rows else f"{where}: the model has no sheet {sheet!r} with rows.")
            continue
        attributes = {a["attribute"]: a for a in (schema(sheet) or {}).get("attributes", [])}
        if attributes and column not in attributes and not any(column in r for r in rows):
            out.append(f"{where}: {sheet} has no column {column!r}.")
            continue
        kind, value = str((attributes.get(column) or {}).get("type") or ""), given.get("value")
        if re.search(r"float|int|static|series", kind) and value not in (None, "") and number(value, None) is None and str(value).strip().lower() not in ("inf", "-inf", "infinity", "-infinity"):
            out.append(f"{where}: {sheet} {name}.{column} is {value!r}, which is not a number.")
    return out


def apply_model_overrides(
    model: dict[str, list[dict[str, Any]]], overrides: list[dict[str, Any]]
) -> dict[str, list[dict[str, Any]]]:
    """Return a shallow copy of ``model`` with each override cell set.

    Each override is ``{sheet, name, column, value}`` and patches the row whose
    ``name`` matches, on the named sheet (:func:`rows_named`). Overrides that reference a missing sheet
    or component name change nothing (an override only edits an existing component —
    it never invents rows), and the run is refused for them (:func:`override_problems`). Only the touched sheets are copied; others are shared.
    """
    if not overrides:
        return model

    # Group overrides by sheet so each touched sheet is copied once.
    by_sheet: dict[str, list[dict[str, Any]]] = {}
    for ov in overrides:
        if not isinstance(ov, dict):
            continue
        sheet = ov.get("sheet")
        name = ov.get("name")
        column = ov.get("column")
        if not sheet or name is None or not column:
            continue
        by_sheet.setdefault(str(sheet), []).append(ov)

    if not by_sheet:
        return model

    out = dict(model)
    for sheet, patches in by_sheet.items():
        rows = model.get(sheet)
        if not isinstance(rows, list):
            continue
        new_rows = [dict(r) if isinstance(r, dict) else r for r in rows]
        for ov in patches:
            for i in rows_named(new_rows, str(ov.get("name"))):
                new_rows[i][str(ov.get("column"))] = ov.get("value")
        out[sheet] = new_rows
    return out
