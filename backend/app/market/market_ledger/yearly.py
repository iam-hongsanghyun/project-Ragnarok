"""The end of a year: fixed costs, building costs, loans and the interest of debt.

Algorithm:
    $$F_k = f_k P_k,\\qquad C_{k,y} = \\phi_{k,y}\\,(x_k + x^{con}_k)\\,P_k,\\qquad \\phi_{k,y} = \\frac{1}{n_k}\\ (o_k - n_k \\le y < o_k),\\qquad J_a = b_a\\,j_a$$
    ASCII: fixed = f * MW;  building = (capex + connection_cost) * MW / n in each of the n years before o, or all in o when n is blank;
           interest of debt = debt * rate
    f: currency/MW/year, P: MW, x: currency/MW, n: building_years, o: online_year, b: debt (currency), j: its rate (1/year)
    The payments of a loan are the rows of ``state_loan_payments``: drawn, interest and repaid (currency).
"""

from __future__ import annotations

from ..exchange import OUTSIDE, ExchangeError, Row, Tables, is_blank
from ..exchange.lookups import Plants, number, runs_in, step_year
from .book import Book, accounts_after, debt_of


def close(tables: Tables, step: Row) -> Tables:
    """The ledger of the end of a year, from the states as they are after its last day.

    In a run without ST nobody works out what the companies earn, so their balances are not known: only the payments that do not depend on them are
    there, and ``state_accounts`` stays as it is.

    A year whose days are not run has ``like`` in its step: the payments of that year's days, which ``ledger`` holds by month, come first and are booked as its own.
    """
    year = step_year(step)
    before: list[Row] = []
    if not is_blank(step.get("like")):
        before, accounts = _as_in(tables, year)
        tables = tables | {"state_accounts": accounts}
    book = Book(f"{year:04d}")
    _assets(tables, book, year)
    _loans(tables, book, year)
    if not runs_in(step, "ST"):
        return {"ledger": book.rows()}
    for i, r, debt in debt_of(tables):
        rate = number("state_accounts", i, r, "rate", why=f"interest on the debt of {r['actor']}; 0 = none")
        book.pay(r["actor"], OUTSIDE, "interest", "debt", debt * rate, 0.0, "-")
    ledger = book.rows()
    return {"ledger": before + ledger, "state_accounts": accounts_after(tables, ledger), "state_balances": [dict(r) for r in tables.get("state_balances", [])]}


def _as_in(tables: Tables, year: int) -> tuple[list[Row], list[Row]]:
    """The payments of another year's days as those of a year that is not run: the rows with the months of ``year``, and the accounts after them.

    ``ledger`` holds them by month. They reach the accounts month by month, not day by day, so a debt within a month is not seen.
    """
    out: list[Row] = []
    for month in sorted({str(r["time"])[5:7] for r in tables.get("ledger", [])}):
        rows = [r | {"time": f"{year:04d}-{month}"} for r in tables["ledger"] if str(r["time"])[5:7] == month]
        tables = tables | {"state_accounts": accounts_after(tables, rows)}
        out += rows
    return out, [dict(r) for r in tables.get("state_accounts", [])]


def _assets(tables: Tables, book: Book, year: int) -> None:
    plants = Plants(tables)
    for i, state in enumerate(tables.get("state_assets", []), start=1):
        name = state["asset"]
        project = plants.project(name)
        if state["status"] == "running":
            plant = plants.get(name, "state_assets")
            book.pay(plant.actor, OUTSIDE, "fixed_cost", name, plants.fixed_cost(plant) * plant.mw, plant.mw, "MW")
        if project is None or state["status"] not in ("building", "running") or is_blank(state.get("online_year")):
            continue
        row, values = project
        share = _share_of_year(row, values, int(number("state_assets", i, state, "online_year")), year)
        if share:
            mw = number("state_assets", i, state, "mw")
            each = number("RAGNAROK_SimProjects", row, values, "capex") + number("RAGNAROK_SimProjects", row, values, "connection_cost", blank=0.0)
            book.pay(state["actor"], OUTSIDE, "building", name, share * each * mw, mw, "MW")


def _share_of_year(row: int, project: Row, online: int, year: int) -> float:
    """The part of the building cost that is paid in ``year``."""
    years = int(number("RAGNAROK_SimProjects", row, project, "building_years", blank=0))
    if years == 0:
        return float(year == online)
    return 1 / years if online - years <= year < online else 0.0


def _loans(tables: Tables, book: Book, year: int) -> None:
    """What every loan moves in the year. A loan that is not over and has no row for the year stops the run."""
    rows = tables.get("state_loan_payments", [])
    planned = {r["loan"] for r in rows}
    now = {r["loan"]: (i, r) for i, r in enumerate(rows, start=1) if int(number("state_loan_payments", i, r, "year")) == year}
    for i, loan in enumerate(tables.get("state_loans", []), start=1):
        name = loan["loan"]
        if name not in now:
            if name not in planned and number("state_loans", i, loan, "balance") > 0:
                raise ExchangeError(f"state_loans, row {i}: {name} has no row in state_loan_payments")
            continue
        j, r = now[name]
        lender, borrower = loan["lender"], loan["borrower"]
        for payer, receiver, reason, column in ((lender, borrower, "loan", "drawn"), (borrower, lender, "interest", "interest"),
                                                (borrower, lender, "principal", "repaid")):
            book.pay(payer, receiver, reason, name, number("state_loan_payments", j, r, column), 0.0, "-")
