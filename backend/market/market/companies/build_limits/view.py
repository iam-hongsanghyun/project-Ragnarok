"""What the project states as limits, what stands and is decided against each total, and the names a new row can use. Nothing is changed."""

from __future__ import annotations

from typing import Any

from backend.app.exchange import Row, Tables
from backend.app.hook_registry.table import use as from_table
from backend.market.market.companies.project_finance.assets import name_projects
from backend.market.market.companies.project_finance.inputs import LIMITS

from .building import waiting_in_order
from .total_limits import Totals, carriers, faults

ExchangeError = from_table("exchange.ExchangeError")
name_of = from_table("exchange.name_of")
Reach = from_table("support.Reach")
opening = from_table("market_clock.opening")

COLUMNS = ("kind", "applies_to", "bus", "region", "mw", "from_year", "to_year", "source", "queue")
_USE = ("item", "year", "standing", "building", "waiting", "left", "tightest_year")


def _use(sheets: Tables, wrong: dict[int, str], year: int) -> tuple[dict[int, dict[str, Any]], list[str]]:
    """Per row of a total what it counts at the start of a run, and what is worth knowing."""
    rows: list[Row] = [{"kind": "building"} if i in wrong else r for i, r in enumerate(sheets.get(LIMITS) or [], start=1)]  # a wrong row keeps its number
    totals = Totals({**sheets, LIMITS: rows})
    if not totals:
        return {}, []
    try:
        assets = opening(sheets)["tables"]["state_assets"]
        name_projects(sheets, assets)
        waiting = waiting_in_order(assets, year)
        held, turns = totals.queue(assets, waiting, year)
    except ExchangeError as exc:
        return {}, [f"What stands is not known: {exc}"]
    notes = totals.exceeded(held, year)
    notes += [f"{a['asset']} {'never begins' if turn is None else f'waits until {turn}'}: {why}" for a, (turn, why) in zip(waiting, turns) if turn != year]
    return {r["row"]: {k: r[k] for k in _USE} for r in totals.rows(held, year)}, notes


def limits(sheets: Tables, year: int | None) -> dict[str, Any]:
    """The rows with their faults, the MW used and left of each total in ``year``, and the choices.

    ``left``: MW that may still stand from that year on, ``tightest_year`` the year that decides it. ``year`` of a row is later where the limit begins later.
    """
    wrong, odd = faults(sheets)
    use, notes = ({}, ["No year is given and the run settings have none, so what is used and left is not shown."]) if year is None else _use(sheets, wrong, year)
    reach = Reach(sheets)
    rows = [{"row": i, **{c: r.get(c) for c in COLUMNS}, "wrong": wrong.get(i), "remark": odd.get(i), **use.get(i, dict.fromkeys(_USE))}
            for i, r in enumerate(sheets.get(LIMITS) or [], start=1)]
    return {"sheet": LIMITS, "year": year, "rows": rows, "notes": notes, "carriers": sorted(carriers(sheets) - {"all", ""}),
            "buses": [n for b in reach.sheet("buses") if (n := name_of(b.get("name")))], "regions": [n for n, buses in reach.regions.items() if buses] if reach.columns else [],
            "region_hint": reach.hint}
