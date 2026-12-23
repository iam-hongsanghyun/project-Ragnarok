"""A choice as edits of one sheet (``ops``, as ``PATCH /api/session/sheet/{name}`` takes them). Nothing is written here.

Only the cells that change are touched: rows and columns that are not named stay as they are.
"""

from __future__ import annotations

import math
from typing import Any

from ..exchange import ExchangeError, Row, Tables, is_blank
from ..exchange import market_names as names
from ..exchange.lookups import when
from ..market_clock.answer import KINDS
from . import view
from .view import RULES, VALUES, text


class _Plan:
    """The edits of one sheet, each with what it does to its row."""

    def __init__(self, sheet: str, rows: list[Row]) -> None:
        self.sheet, self.rows = sheet, rows
        self.cells: list[dict[str, Any]] = []
        self.gone: list[int] = []
        self.new: list[Row] = []
        self.changes: list[dict[str, Any]] = []
        self.notes: list[str] = []

    def change(self, index: int, **cells: Any) -> None:
        """Set cells of row ``index`` (from 1); one that has the value already is left alone."""
        before = self.rows[index - 1]
        cells = {k: v for k, v in cells.items() if not (is_blank(before.get(k)) and is_blank(v)) and before.get(k) != v}
        if cells:
            self.cells += [{"op": "set", "row": index - 1, "column": k, "value": v} for k, v in cells.items()]
            self.changes.append({"row": index, "before": before, "after": before | cells})

    def add(self, **cells: Any) -> None:
        self.new.append({k: v for k, v in cells.items() if not is_blank(v)})
        self.changes.append({"row": None, "before": None, "after": self.new[-1]})

    def remove(self, index: int) -> None:
        self.gone.append(index - 1)
        self.changes.append({"row": index, "before": self.rows[index - 1], "after": None})

    def said(self) -> dict[str, Any]:
        ops = [*self.cells, *([{"op": "deleteRows", "rows": self.gone}] if self.gone else []), *({"op": "addRow", "values": r} for r in self.new)]
        return {"sheet": self.sheet, "ops": ops, "changes": self.changes, "notes": self.notes}


def _day(value: Any) -> str:
    """A date as YYYY-MM-DD; nothing where it is blank."""
    return "" if is_blank(value) else when(value, names.SHEET, 0).date().isoformat()


def _only(given: dict[str, Any], *known: str) -> None:
    if odd := sorted(set(given) - set(known)):
        raise ExchangeError(f"unknown field {', '.join(odd)}; there are {', '.join(known)}")


def market(sheets: Tables, given: dict[str, Any]) -> dict[str, Any]:
    """State a name of the market from a date on (``from_date`` blank: from the beginning), or ``remove`` that row."""
    _only(given, "name", "value", "unit", "source", "from_date", "remove")
    name, since = text(given.get("name")), _day(given.get("from_date"))
    plan = _Plan(names.SHEET, sheets.get(names.SHEET, []))
    there = [i for i, r in enumerate(plan.rows, start=1) if text(r.get("name")) == name and str("" if is_blank(r.get("from_date")) else r["from_date"])[:10] == since]
    if given.get("remove"):
        if not there:
            raise ExchangeError(f"{names.SHEET}: no row named {name}" + (f" from {since}" if since else " without a from_date"))
        plan.remove(there[0])
        return plan.said()
    entry = names.find(name)
    if entry is None or entry["name"] not in view.listed():
        raise ExchangeError(f"{names.SHEET}: no part of the market reads {name!r}; the names are {', '.join(view.listed())} (a reserve product: reserve.<product>.<item>)")
    try:
        cells = {"value": names.cell(name, "" if is_blank(given.get("value")) else given["value"])}
    except ValueError as exc:
        raise ExchangeError(f"{names.SHEET}: {exc}") from None
    actors = view.types(sheets)
    if entry.get("from") == "actors" and cells["value"] not in actors:
        raise ExchangeError(f"{names.SHEET}: {name}: {cells['value']!r} is not in {view.ACTORS}; it has {', '.join(actors) or 'no rows'}")
    cells |= {k: given[k] for k in ("unit", "source") if not is_blank(given.get(k))}
    if there:
        plan.change(there[0], **cells)
    else:
        plan.add(name=name, **({"unit": entry["unit"]} if entry["unit"] != "-" else {}) | cells, from_date=since)
    return plan.said()


def _whom(sheets: Tables, given: dict[str, Any]) -> str:
    whom, kinds = text(given.get("applies_to")), view.types(sheets)
    if whom not in {*kinds, *kinds.values()} or not whom:
        raise ExchangeError(f"{RULES}: applies_to: {whom!r} is no actor and no type of {view.ACTORS}; there are "
                            f"{', '.join(dict.fromkeys((*filter(None, kinds.values()), *kinds))) or 'none'}")
    return whom


def rule(sheets: Tables, given: dict[str, Any]) -> dict[str, Any]:
    """The rule an actor or a type decides by, whether it is on (``active``) and its ``order``; ``remove`` takes the row away.

    What is not given stays as it is: an ``order`` that is blank text is cleared.
    """
    _only(given, "applies_to", "stage", "decision", "rule", "active", "order", "remove")
    stage, decision, plan = text(given.get("stage")), text(given.get("decision")), _Plan(RULES, sheets.get(RULES, []))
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
        if (on in names.YES) != (there is None or view.is_on(there[1])):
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


def _asked(sheets: Tables, whom: str, decision: str, plan: _Plan) -> dict[str, dict[str, Any]] | None:
    """The values that the rules for this name and decision ask for; ``None``: nobody can say, as no pack is connected."""
    found, _, why = view.offered(sheets)
    if why:
        plan.notes.append(f"the names and units were not looked up: {why}")
        return None
    of_type = view.types(sheets).get(whom, "")
    rows = [next((r for name in (whom, of_type) if name and (r := view.rule_row(sheets, name, stage, decision))), None) for stage in KINDS]
    rules = list(dict.fromkeys(text(r[1].get("rule")) for r in rows if r))
    if not rules:
        raise ExchangeError(f"{VALUES}: {whom} has no rule for {decision}; choose the rule first")
    return {v["name"]: v for n in rules for v in found.get(n, {}).get("values", ())}


def values(sheets: Tables, given: dict[str, Any]) -> dict[str, Any]:
    """The values a rule asks for: ``values`` = ``{name: number}``, a list where the rule asks many (all of it: what is not in it goes), ``None`` to
    remove one. A new row has the unit the rule asks for, unless ``units`` names another; one that is there keeps its own.
    """
    _only(given, "applies_to", "decision", "values", "units", "source")
    whom, decision, plan = _whom(sheets, given), text(given.get("decision")), _Plan(VALUES, sheets.get(VALUES, []))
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


KIND = {"market": market, "rule": rule, "values": values}
