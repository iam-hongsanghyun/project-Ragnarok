"""The rule of a company and its values as edits of their sheets (``ops``, as ``PATCH /api/session/sheet/{name}`` takes them). Nothing is written here.

Only the cells that change are touched: rows and columns that are not named stay as they are.
"""

from __future__ import annotations

import math
from typing import Any

from backend.app.exchange import Row, Tables
from backend.app.exchange.sheet_plan import SheetPlan
from backend.app.hook_registry.table import use

from . import rules_view as view
from .rules_view import RULES, VALUES

ExchangeError = use("exchange.ExchangeError")
is_blank = use("exchange.is_blank")
names = use("exchange.market_names")
only = use("exchange.only")
KINDS = use("market_clock.KINDS")
ACTORS = use("rules.ACTORS")
is_on = use("rules.is_on")
text = use("rules.text")
types = use("rules.types")


def _whom(sheets: Tables, given: dict[str, Any]) -> str:
    whom, kinds = text(given.get("applies_to")), types(sheets)
    if whom not in {*kinds, *kinds.values()} or not whom:
        raise ExchangeError(f"{RULES}: applies_to: {whom!r} is no actor and no type of {ACTORS}; there are "
                            f"{', '.join(dict.fromkeys((*filter(None, kinds.values()), *kinds))) or 'none'}")
    return whom


def rule(sheets: Tables, given: dict[str, Any]) -> dict[str, Any]:
    """The rule an actor or a type decides by, whether it is on (``active``) and its ``order``; ``remove`` takes the row away.

    What is not given stays as it is: an ``order`` that is blank text is cleared.
    """
    only(given, "applies_to", "stage", "decision", "rule", "active", "order", "remove")
    stage, decision, plan = text(given.get("stage")), text(given.get("decision")), SheetPlan(RULES, sheets.get(RULES, []))
    there = view.rule_row(sheets, text(given.get("applies_to")), stage, decision)
    if given.get("remove"):
        if there is None:
            raise ExchangeError(f"{RULES}: no row for {given.get('applies_to')}, {stage}, {decision}")
        plan.remove(there[0])
        return plan.said()
    whom = _whom(sheets, given)
    if decision not in KINDS.get(stage, {}):
        raise ExchangeError(f"{RULES}: {stage or 'no stage'} does not decide {decision or 'nothing'}; " + "; ".join(f"{s}: {', '.join(d)}" for s, d in KINDS.items()))
    cells: Row = {}
    if name := text(given.get("rule")):
        found, _, why = view.offered(sheets)
        fits = [n for n, r in found.items() if r["decision"] == decision]
        if why:
            plan.notes.append(f"{name} was not looked up: {why}")
        elif name not in fits:
            raise ExchangeError(f"{RULES}: {name!r} is no rule for {decision}; there are {', '.join(fits) or 'none'}")
        cells["rule"] = name
    elif there is None:
        raise ExchangeError(f"{RULES}: {whom} has no row for {decision} at {stage}: state its rule")
    if given.get("active") is not None:
        on = str(given["active"]).strip().lower()
        if on not in (*names.YES, *names.NO):
            raise ExchangeError(f"{RULES}: active: {given['active']!r} is not yes or no")
        if (on in names.YES) != (there is None or is_on(there[1])):
            cells["active"] = "yes" if on in names.YES else "no"
    if given.get("order") is not None:
        cells["order"] = None if is_blank(given["order"]) else _number(f"{RULES}: order", given["order"])
    if there:
        plan.change(there[0], **cells)
    else:
        plan.add(applies_to=whom, stage=stage, decision=decision, **cells)
    return plan.said()


def _number(where: str, value: Any) -> float | int:
    try:
        out = math.nan if isinstance(value, bool) else float(value)
    except (TypeError, ValueError):
        out = math.nan
    if not math.isfinite(out):
        raise ExchangeError(f"{where}: {value!r} is not a number")
    return int(out) if out.is_integer() else out


def _asked(sheets: Tables, whom: str, decision: str, plan: SheetPlan) -> dict[str, dict[str, Any]] | None:
    """The values that the rules for this name and decision ask for; ``None``: nobody can say, as no pack is connected."""
    found, _, why = view.offered(sheets)
    if why:
        plan.notes.append(f"the names and units were not looked up: {why}")
        return None
    of_type = types(sheets).get(whom, "")
    rows = [next((r for name in (whom, of_type) if name and (r := view.rule_row(sheets, name, stage, decision))), None) for stage in KINDS]
    rules = list(dict.fromkeys(text(r[1].get("rule")) for r in rows if r))
    if not rules:
        raise ExchangeError(f"{VALUES}: {whom} has no rule for {decision}; choose the rule first")
    return {v["name"]: v for n in rules for v in found.get(n, {}).get("values", ())}


def values(sheets: Tables, given: dict[str, Any]) -> dict[str, Any]:
    """The values a rule asks for: ``values`` = ``{name: number}``, a list where the rule asks many (all of it: what is not in it goes), ``None`` to
    remove one. A new row has the unit the rule asks for, unless ``units`` names another; one that is there keeps its own.
    """
    only(given, "applies_to", "decision", "values", "units", "source")
    whom, decision, plan = _whom(sheets, given), text(given.get("decision")), SheetPlan(VALUES, sheets.get(VALUES, []))
    asked, units = None, given.get("units") or {}
    if any(v is not None for v in (given.get("values") or {}).values()):
        asked = _asked(sheets, whom, decision, plan)
    for name, value in (given.get("values") or {}).items():
        where = f"{VALUES}: {whom}, {decision}, {name}"
        ask = (asked or {}).get(name)
        family = ask["many"] if ask else isinstance(value, list) or (value is None and not view.value_rows(sheets, whom, decision, name))
        there = view.value_rows(sheets, whom, decision, name, family)
        if value is None:
            if not there:
                raise ExchangeError(f"{where}: there is no row to remove")
            for i, _ in there:
                plan.remove(i)
            continue
        if asked is not None and ask is None:
            raise ExchangeError(f"{where}: the rule asks for no such value; it asks for {', '.join(asked) or 'none'}")
        if isinstance(value, list) != family:
            raise ExchangeError(f"{where}: give {'a list' if family else 'one number'}")
        if family and not value:
            raise ExchangeError(f"{where}: the list is empty; null removes it")
        unit = units.get(name)
        if unit is None and ask and len(ask["unit"]) == 1:
            unit = ask["unit"][0]
        taken = [text(r.get("name")) for _, r in there]
        free = (n for k in range(1, len(taken) + len(value) + 1) if (n := f"{name}/{k}") not in taken) if family else iter([name])
        for k, v in enumerate(value if family else [value]):
            more = {"source": given["source"]} if not is_blank(given.get("source")) else {}
            if k < len(there):
                index, row = there[k]
                stated = units[name] if name in units else unit if is_blank(row.get("unit")) else row["unit"]
                plan.change(index, value=_number(where, v), unit=stated, **more)
            elif is_blank(unit):
                raise ExchangeError(f"{where}: state its unit in units" + (f", one of {', '.join(ask['unit'])}" if ask else ""))
            else:
                plan.add(applies_to=whom, decision=decision, name=next(free), value=_number(where, v), unit=unit, **more)
        for index, _ in there[len(value) if family else 1:]:
            plan.remove(index)
    return plan.said()
