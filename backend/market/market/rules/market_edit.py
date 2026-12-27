"""A rule of the market as edits of its sheet (``ops``, as ``PATCH /api/session/sheet/{name}`` takes them). Nothing is written here.

Only the cells that change are touched: rows and columns that are not named stay as they are.
"""

from __future__ import annotations

from typing import Any

from backend.app.exchange import Tables
from backend.app.hook_registry.table import use

from . import market_view as view
from .market_view import text

ExchangeError = use("exchange.ExchangeError")
is_blank = use("exchange.is_blank")
names = use("exchange.market_names")
when = use("exchange.when")
SheetPlan = use("exchange.SheetPlan")
only = use("exchange.only")


def _day(value: Any) -> str:
    """A date as YYYY-MM-DD; nothing where it is blank."""
    return "" if is_blank(value) else when(value, names.SHEET, 0).date().isoformat()


def market(sheets: Tables, given: dict[str, Any]) -> dict[str, Any]:
    """State a name of the market from a date on (``from_date`` blank: from the beginning), or ``remove`` that row."""
    only(given, "name", "value", "unit", "source", "from_date", "remove")
    name, since = text(given.get("name")), _day(given.get("from_date"))
    plan = SheetPlan(names.SHEET, sheets.get(names.SHEET, []))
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
