"""The end of a year: fixed costs, building costs, loans, the interest of debt, and the yearly free allowances for carbon (:mod:`.allowances`).

Algorithm:
    $$F_k = f_k P_k,\\qquad C_{k,y} = \\phi_{k,y}\\,(x_k + x^{con}_k)\\,P_k,\\qquad \\phi_{k,y} = \\frac{1}{n_k}\\ (o_k - n_k \\le y < o_k),\\qquad J_a = b_a\\,j_a$$
    ASCII: fixed = f * MW;  building = (capex + connection_cost) * MW / n in each of the n years before o, or all in o when n is blank;
           interest of debt = debt * rate
    A plant that closed in the year pays no fixed cost for it; f * P is then the quantity of an entry ``retirement_<rule>`` whose amount is 0.
    f: currency/MW/year, P: MW, x: currency/MW, n: building_years, o: online_year, b: debt (currency), j: its rate (1/year)
    The payments of a loan are the rows of ``state_loan_payments``: drawn, interest and repaid (currency).
"""

from __future__ import annotations

from backend.app.exchange import Row, Tables
from backend.app.hook_registry.table import use
from backend.market.market.companies.build_limits.building import NEVER

from . import stand_in
from .allowances import Allowances
from .book import Book, accounts_after, debt_of
from .certificates import Obliged
from .contracts import Covered, in_force, selected_prices
from .grid import YEARS, built, own_mw, years_after
from .grid import pay as pay_grid
from .periods import Periods

OUTSIDE = use("exchange.OUTSIDE")
ExchangeError = use("exchange.ExchangeError")
is_blank = use("exchange.is_blank")
Plants = use("exchange.Plants")
number = use("exchange.number")
runs_in = use("exchange.runs_in")
step_year = use("exchange.step_year")
closings = use("retirement_app.closings")


def close(tables: Tables, step: Row) -> Tables:
    """The ledger of the end of a year, from the states as they are after its last day.

    In a run without ST nobody works out what the companies earn or use, so their balances are not known: only the payments that do not depend on them are
    there, and ``state_accounts`` stays as it is. Contracts and certificates have nothing to settle then.

    A year whose days are not run has ``like`` in its step: the payments of that year's days, which ``ledger`` holds by month, come first and are booked as its own,
    and what goes on from year to year is worked out for this one (:mod:`.stand_in`).
    """
    year, like = step_year(step), None if is_blank(step.get("like")) else int(step["like"])
    before: list[Row] = []
    if like is not None:
        before, tables = stand_in.begin(tables, year, like)
    book = Book(f"{year:04d}")
    _assets(tables, book, year)
    closed = _retirements(tables, book, year)
    pay_grid(tables, book, year)
    _loans(tables, book, year)
    grid = {YEARS: years_after(tables, year)} if built(tables) else {}
    if not runs_in(step, "ST"):
        return {"ledger": book.rows(), "retirements": closed, **grid}
    for i, r, debt in debt_of(tables):
        rate = number("state_accounts", i, r, "rate", why=f"interest on the debt of {r['actor']}; 0 = none")
        book.pay(r["actor"], OUTSIDE, "interest", "debt", debt * rate, 0.0, "-")
    contracts = in_force(tables, year, step.get("policy"))
    selected_prices(tables, contracts, Covered(tables, step))
    periods = Periods(tables, contracts)
    if like is not None:
        stand_in.add_periods(tables, periods, contracts, year)
    periods.close()
    obliged = Obliged(tables, year)
    obliged.close(book)
    allowances = Allowances(tables, step)
    allowances.close()
    ledger = book.rows() + periods.ledger + allowances.ledger
    taken = {} if like is None else {n: tables[n] for n in stand_in.TAKEN if n in tables}
    return {"ledger": before + ledger, "retirements": closed, "state_accounts": accounts_after(tables, ledger), "state_balances": [dict(r) for r in tables.get("state_balances", [])],
            **periods.state(), **obliged.state(), **allowances.state(), **grid, **taken}


def _assets(tables: Tables, book: Book, year: int) -> None:
    plants = Plants(tables)
    for i, state in enumerate(tables.get("state_assets", []), start=1):
        name = state["asset"]
        project = plants.project(name)
        if state["status"] == "running":
            plant = plants.get(name, "state_assets")
            mw = own_mw(tables, name, plant.mw, year) if plant.sheet in ("lines", "links") else plant.mw
            book.pay(plant.actor, OUTSIDE, "fixed_cost", name, plants.fixed_cost(plant) * mw, mw, "MW")
        if project is None or state["status"] not in ("building", "running") or is_blank(state.get("online_year")):
            continue
        row, values = project
        share = _share_of_year(row, values, int(number("state_assets", i, state, "online_year")), year)
        if share:
            mw = number("state_assets", i, state, "mw")
            each = number("RAGNAROK_SimProjects", row, values, "capex") + number("RAGNAROK_SimProjects", row, values, "connection_cost", blank=0.0)
            book.pay(state["actor"], OUTSIDE, "building", name, share * each * mw, mw, "MW")


def _retirements(tables: Tables, book: Book, year: int) -> list[Row]:
    """The plants that closed in ``year``: one row each, and one entry of the ledger with the fixed cost per year that ends (:mod:`backend.app.retirement.closings`).

    One that was decided but never came into service had no fixed cost, so it is no closing.
    """
    plants, out = Plants(tables), []
    for i, state in enumerate(tables.get("state_assets", []), start=1):
        if state["status"] != "retired" or is_blank(state.get("retire_year")) or int(number("state_assets", i, state, "retire_year")) != year:
            continue
        if str(state.get("note") or "").startswith(NEVER) or (not is_blank(state.get("online_year")) and int(number("state_assets", i, state, "online_year")) >= year):
            continue
        name = state["asset"]
        plant = plants.get(name, "state_assets")
        mw = own_mw(tables, name, plant.mw, year) if plant.sheet in ("lines", "links") else plant.mw
        each, rule = plants.fixed_cost(plant), closings.rule_of(state, plant.values)
        ends = each * mw
        book.tell(plant.actor, OUTSIDE, f"retirement_{rule}", name, ends, "currency/year")
        out.append({"time": year, "asset": name, "component": state["component"], "actor": plant.actor, "mw": mw, "rule": rule, "fixed_cost": each, "fixed_cost_ends": ends})
    return out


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
