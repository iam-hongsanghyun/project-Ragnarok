"""What the module states of its run settings (:mod:`backend.app.hook_registry.statements`)."""
from __future__ import annotations

from copy import deepcopy
from typing import Any

from backend.app.hook_registry.table import use

from .parts import parts

RunSetting = use("hook_registry.RunSetting")


def _default() -> dict[str, Any]:
    return {"enabled": False, "units": "selected", "rules": [], "wholeUnits": False}


def _fields() -> dict[str, tuple[Any, ...]]:
    owned = {p.id: (p.carriers[:1].upper() + p.carriers[1:], list(p.components)) for p in parts()}
    return {
        "enabled": ("boolean", None, "Let units retire. A unit without an avoidable fixed cost stays, and the results say so."),
        "units": ("string", None, "Which units may retire: selected = those with can_retire = true or named by a rule; all = every unit that gives power to the electric system, except can_retire = false.", ["selected", "all"]),
        "rules[]": ("object[]", None, "Rows of a sheet that may retire, by a column. A rule that finds no row refuses the run."),
        "rules[].component": ("string", None, "Sheet.", ["generators", "storage_units", "links", "processes"]),
        "rules[].column": ("string", None, "Column of that sheet, e.g. carrier, name or bus."),
        "rules[].values": ("string[]", None, "Values of the column, one or more."),
        "wholeUnits": ("boolean", None, "Retire only whole units, a whole-number problem: the size of one is p_nom_mod, else outage_unit_mw, else the row. false = any part of a unit."),
        "parts": ("object", None, "What one part of the system has of its own; a field that is not stated is read from the common values above. Its rules are added to the common ones."),
        **{f"parts.{part}{field}": info for part, (what, sheets) in owned.items() for field, info in {
            "": ("object", None, f"{what}."),
            ".enabled": ("boolean", None, "Let them retire; null = the common value."),
            ".units": ("string", None, "Which of them may retire; null = the common value.", ["selected", "all"]),
            ".rules[]": ("object[]", None, "More rows of this part that may retire. A rule that finds no row of the part refuses the run."),
            ".rules[].component": ("string", None, "Sheet of this part.", sheets),
            ".rules[].column": ("string", None, "Column of that sheet."),
            ".rules[].values": ("string[]", None, "Values of the column, one or more."),
            ".wholeUnits": ("boolean", None, "Retire only whole units of this part; null = the common value."),
        }.items()},
    }


def settings() -> tuple[Any, ...]:
    """The setting; asked for after every part is registered."""
    return (
        RunSetting(
            "retirementConfig", "retirement", "economic retirement",
            default=_default,
            clone=lambda c: {**_default(), **deepcopy(c), "rules": [{**r, "values": list(r.get("values") or [])} for r in c.get("rules") or []]},
            text="Economic retirement in a run that chooses capacity (single run, or LT of the chain): today's units become sizes between 0 and p_nom, charged only their avoidable "
                 "fixed cost: {enabled, units: selected|all, rules: [{component, column, values}], wholeUnits, parts: {generation|renewables|storage: the same fields where one part has "
                 "a value of its own}}. ",
            meaning="Economic retirement: today's units become sizes between 0 and p_nom (p_nom_min is kept), charged only their fixed cost, the column "
                    "fom_cost (currency per MW and year; the older retirement_fixed_cost is read where it is blank or 0). closings lists each closing with its rule."
                    "  Investment is sunk: neither charged nor saved. Needs a run that chooses capacity: a single "
                    "run, or a chain with LT, whose MT and ST take the sizes over. The size is the choice for the modelled period, not a year of closure. Not with investment "
                    "periods, rolling without LT, stochastic, N-1, or studies that solve again.",
            reader="backend/app/retirement/units.py",
            fields=_fields(),
        ),
    )
