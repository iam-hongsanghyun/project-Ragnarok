"""Cell values a run accepts and that are most likely wrong: the checks the screen marks in the workbook, for an agent.

Each finding names the sheet, the column, how many rows and the first of them. Missing buses and carriers are in
:mod:`backend.run.engine.network.references`.
"""
from __future__ import annotations

import math
from collections.abc import Callable
from typing import Any

from backend.app.hook_registry.table import use

PLACEHOLDER_THRESHOLD = use("network_engine.PLACEHOLDER_THRESHOLD")

_SENSES = ("<=", ">=", "==", "<", ">")
_NEVER_NEGATIVE = frozenset({
    "p_nom", "p_nom_min", "p_nom_max", "s_nom", "s_nom_min", "s_nom_max", "e_nom", "e_nom_min", "e_nom_max",
})


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None or (isinstance(value, str) and not value.strip()):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def _listed(names: list[str]) -> str:
    return ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")


def _numeric_columns(sheet: str) -> list[str]:
    """The input columns of a sheet that hold a number."""
    component_schema = use("engine.component_schema")

    return [a["attribute"] for a in (component_schema(sheet) or {}).get("attributes", []) if a.get("status") == "input" and a.get("storage") != "series"
            and not a["attribute"].startswith("bus") and a["attribute"] != "name"]


def value_problems(model: dict[str, Any], options: dict[str, Any] | None = None) -> list[tuple[str, str, str]]:
    """``(code, message, what to do)`` for each column with values that are very likely wrong."""
    component_sheets = use("engine.component_sheets")
    build_standard_types = use("engine.build_standard_types")

    threshold = use("project_settings.threshold_of_run")  # sizes outside this range slow the solver down
    most, least = threshold(options, "thresholdValueMax"), threshold(options, "thresholdValueMin")
    out: list[tuple[str, str, str]] = []

    def rows_of(sheet: str) -> list[dict[str, Any]]:
        rows = model.get(sheet)
        return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []

    def check(sheet: str, column: str, wrong: Callable[[float], bool], code: str, says: str, fix: str) -> None:
        hits = [str(r.get("name", "")) for r in rows_of(sheet) if (v := _number(r.get(column))) is not None and wrong(v)]
        if hits:
            out.append((code, f"{sheet}.{column}: {says} on {len(hits)} row(s) ({_listed(hits)}).", fix))

    for sheet in component_sheets():
        if sheet in ("snapshots", "network") or not rows_of(sheet):
            continue
        present = {c for r in rows_of(sheet) for c in r}
        for column in (c for c in _numeric_columns(sheet) if c in present):
            if column in _NEVER_NEGATIVE:
                check(sheet, column, lambda v: v < 0, "negative_value", "a negative value", "Correct the sign.")
            check(sheet, column, lambda v: most < abs(v) < PLACEHOLDER_THRESHOLD, "very_large_value",
                  f"above {most:.0e}", "Check the unit. Very large numbers can slow the solver down or make it less exact.")
            check(sheet, column, lambda v: 0 < abs(v) < least, "very_small_value",
                  f"not zero and below {least:.0e}", "Check the unit. Very small numbers can make the solver less exact.")
        for column in sorted(c for c in present if c.endswith("_pu")):
            check(sheet, column, lambda v: abs(v) > 1, "share_above_one", "beyond 1 (100 % of the capacity)",
                  "A per-unit value is a share of the capacity: give 0.4 for 40 %.")
        if "efficiency" in present:
            if sheet == "generators":
                check(sheet, "efficiency", lambda v: v <= 0, "efficiency_non_positive", "0 or below", "The entered value is kept and not replaced with 1.")
            check(sheet, "efficiency", lambda v: v > 5, "efficiency_unit", "above 5", "Give a ratio (0.55) or a COP, not percent.")
        for eff_col in ("efficiency_store", "efficiency_dispatch"):
            if sheet == "storage_units" and eff_col in present:
                check(sheet, eff_col, lambda v: v <= 0, "efficiency_non_positive", "0 or below", "The entered value is kept and not replaced with 1.")
    check("carriers", "co2_emissions", lambda v: v > 5, "emission_unit", "above 5 tCO2/MWh", "Give tonnes per MWh of fuel; a value in kg is 1000 times too large.")
    senses = [str(r.get("name", "")) for r in rows_of("global_constraints") if str(r.get("sense") or "").strip() not in ("", *_SENSES)]
    if senses:
        out.append(("unknown_sense", f"global_constraints.sense is not one of {', '.join(_SENSES)} on {len(senses)} row(s) ({_listed(senses)}).",
                    "Give <=, >= or ==."))
    for sheet, kind in (("lines", "line_types"), ("transformers", "transformer_types")):
        typed = [(str(r.get("name", "")), str(r.get("type") or "").strip()) for r in rows_of(sheet)]
        typed = [(n, t) for n, t in typed if t and t != "nan"]
        if not typed:
            continue
        known = {str(t.get("name")) for t in (*build_standard_types()[kind], *rows_of(kind))}
        for wanted in dict.fromkeys(t for _n, t in typed if t not in known):
            users = [n for n, t in typed if t == wanted]
            out.append(("unknown_type", f"{sheet}.type {wanted!r} is neither a standard type nor on the {kind} sheet ({_listed(users)}).",
                        "Take a name from list_standard_types, or add the type to the sheet."))
    return out
