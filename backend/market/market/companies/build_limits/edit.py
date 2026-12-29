"""A limit as edits of ``RAGNAROK_SimBuildLimits``. Nothing is written here."""

from __future__ import annotations

from typing import Any

from backend.app.exchange import Tables
from backend.app.hook_registry.table import use
from backend.market.market.companies.project_finance.inputs import LIMITS

from .total_limits import faults

ExchangeError = use("exchange.ExchangeError")
is_blank = use("exchange.is_blank")
name_of = use("exchange.name_of")
names_in = use("exchange.names_in")
SheetPlan = use("exchange.SheetPlan")
only = use("exchange.only")


def _year(name: str, value: Any) -> int | None:
    if is_blank(value):
        return None
    try:
        year = float(value)
        if isinstance(value, bool) or not year.is_integer():
            raise ValueError
    except (TypeError, ValueError, OverflowError):
        raise ExchangeError(f"{LIMITS}: {name}: {value!r} is not a year") from None
    return int(year)


def state(sheets: Tables, choice: dict[str, Any]) -> dict[str, Any]:
    """State a limit, change its MW, last year or source, or remove it (``mw`` ``None``).

    ``kind`` (always stated), ``applies_to`` (blank: all), ``bus``, ``region`` and ``from_year`` name the row. ``to_year``, ``source`` and ``queue`` stay where they are not given, and a
    blank text clears them. A row that no run would take is refused.
    """
    only(choice, "kind", "applies_to", "bus", "region", "from_year", "to_year", "mw", "source", "queue")
    if "mw" not in choice:
        raise ExchangeError(f"{LIMITS}: mw: state the MW, or null to remove the row")
    if not name_of(choice.get("kind")):
        raise ExchangeError(f"{LIMITS}: kind is not stated: total (the most MW that may stand), building (MW of a carrier that may begin in a year) or connection (the same, at a bus)")
    plan = SheetPlan(LIMITS, sheets.get(LIMITS) or [])
    kind, whom, bus = name_of(choice.get("kind")), name_of(choice.get("applies_to")) or "all", name_of(choice.get("bus"))
    region, since = ", ".join(names_in(choice.get("region"))), _year("from_year", choice.get("from_year"))

    def same(r: dict[str, Any]) -> bool:
        return (name_of(r.get("kind")), name_of(r.get("applies_to")), name_of(r.get("bus"))) == (kind, whom, bus) and set(names_in(r.get("region"))) == set(names_in(region)) \
            and name_of(r.get("from_year")) == name_of(since)

    at = next((i for i, r in enumerate(plan.rows, start=1) if same(r)), None)
    if choice["mw"] is None:
        if at is None:
            raise ExchangeError(f"{LIMITS}: there is no such row to remove: {kind}, {whom}{bus and f', bus {bus}'}{region and f', region {region}'}{f', from {since}' if since else ''}")
        plan.remove(at)
        return plan.said()
    try:
        cells: dict[str, Any] = {"mw": float(choice["mw"])}
    except (TypeError, ValueError):
        raise ExchangeError(f"{LIMITS}: mw is {choice['mw']!r}, not a number") from None
    if choice.get("to_year") is not None:
        cells["to_year"] = _year("to_year", choice["to_year"])
    if choice.get("source") is not None:
        cells["source"] = name_of(choice["source"]) or None
    if choice.get("queue") is not None:
        cells["queue"] = name_of(choice["queue"]) or None
    if at is None:
        plan.add(kind=kind, applies_to=whom, bus=bus, region=region, from_year=since, **cells)
    else:
        plan.change(at, **cells)
    if plan.changes:
        wrong, odd = faults({**sheets, LIMITS: [plan.changes[0]["after"]]})
        if wrong:
            raise ExchangeError(wrong[1].replace("row 1", f"row {at}" if at else "new row"))
        plan.notes += [t.replace("row 1", f"row {at}" if at else "new row") for t in odd.values()]
    return plan.said()
