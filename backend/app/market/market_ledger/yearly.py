"""The end of a year: fixed costs, building costs, loans and the interest of debt.

Algorithm:
    $$I_l = B_l\\,i_l,\\qquad F_k = f_k P_k,\\qquad C_k = \\phi_{k,y}\\,(x_k + x^{con}_k)\\,P_k$$
    ASCII: interest = balance * rate;  fixed = f * MW;  building = share of the year * (capex + connection_cost) * MW
    B: principal outstanding during the year (currency), i: interest rate (1/year), f: currency/MW/year, P: MW, x: currency/MW,
    phi: 1 in one year, or 1/(online_year - decided_year) in each year before the asset runs
"""

from __future__ import annotations

from ..exchange import OUTSIDE, ExchangeError, Row, Tables, is_blank
from ..exchange.lookups import Plants, blank_error, number, step_year
from .book import Book, accounts_after, debt_of

PAYMENTS = ("at_start", "even", "at_online")


def close(tables: Tables, step: Row) -> Tables:
    """The ledger of the end of a year, from the states as they are after its last day."""
    year = step_year(step)
    book = Book(f"{year:04d}")
    _assets(tables, book, year)
    for i, r in enumerate(tables.get("state_loans", []), start=1):
        balance = number("state_loans", i, r, "balance")
        due = number("state_loans", i, r, "due", blank=0.0)
        if due > balance * (1 + 1e-9):
            raise ExchangeError(f"state_loans, row {i}: due {due:g} is more than balance {balance:g}")
        book.pay(r["lender"], r["borrower"], "loan", r["loan"], number("state_loans", i, r, "drawn", blank=0.0), 0.0, "-")
        book.pay(r["borrower"], r["lender"], "interest", r["loan"], balance * number("state_loans", i, r, "rate"), 0.0, "-")
        book.pay(r["borrower"], r["lender"], "principal", r["loan"], due, 0.0, "-")
    for i, r, debt in debt_of(tables):
        rate = number("state_accounts", i, r, "rate", why=f"interest on the debt of {r['actor']}; 0 = none")
        book.pay(r["actor"], OUTSIDE, "interest", "debt", debt * rate, 0.0, "-")
    ledger = [{**r, "quantity": None, "unit": None} if r["unit"] == "-" else r for r in book.rows()]
    return {"ledger": ledger, "state_accounts": accounts_after(tables, ledger), "state_balances": [dict(r) for r in tables.get("state_balances", [])]}


def _assets(tables: Tables, book: Book, year: int) -> None:
    plants = Plants(tables)
    for i, state in enumerate(tables.get("state_assets", []), start=1):
        name = state["asset"]
        project = plants.project(name)
        if state["status"] == "running":
            plant = plants.get(name, "state_assets")
            book.pay(plant.actor, OUTSIDE, "fixed_cost", name, plants.fixed_cost(plant) * plant.mw, plant.mw, "MW")
        if project is None or state["status"] not in ("building", "running") or is_blank(state.get("decided_year")):
            continue
        row, values = project
        share = _share_of_year(row, values, i, state, year)
        if share:
            mw = number("state_assets", i, state, "mw")
            each = number("RAGNAROK_SimProjects", row, values, "capex") + number("RAGNAROK_SimProjects", row, values, "connection_cost", blank=0.0)
            book.pay(state["actor"], OUTSIDE, "building", name, share * each * mw, mw, "MW")


def _share_of_year(row: int, project: Row, i: int, state: Row, year: int) -> float:
    """The part of the building cost that is paid in ``year``."""
    decided = int(number("state_assets", i, state, "decided_year"))
    payment = project.get("payment")
    if is_blank(payment):
        raise blank_error("RAGNAROK_SimProjects", row, "payment", f"when the cost of {state['asset']} is paid: {', '.join(PAYMENTS)}")
    if payment not in PAYMENTS:
        raise ExchangeError(f"RAGNAROK_SimProjects, row {row}: payment is {payment!r}, not one of {', '.join(PAYMENTS)}")
    if payment == "at_start":
        return float(year == decided)
    online = int(number("state_assets", i, state, "online_year"))
    if payment == "at_online":
        return float(year == online)
    years = max(online - decided, 1)
    return 1 / years if decided <= year < decided + years else 0.0
