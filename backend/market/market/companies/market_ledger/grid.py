r"""The grid at the end of a year: what is paid for building and running it, and what it costs a year.

Algorithm:
    $$ G_{a,y} = \sum_{i:\ o_i \le y < o_i + L_i} A_i + \sum_{i:\ o_i \le y} f_i, \qquad \text{paid in } y:\quad K_i / n_i \ \ (b_i \le y < o_i) $$
    ASCII: G[a,y] = sum of A[i] while y is in the life of i + sum of f[i] once it runs;  paid for building: K[i]/n[i] in each year from b[i] until it runs

    :math:`A`: yearly recovery of the money in an investment (currency/yr, :mod:`..project_finance.grid`), :math:`f`: operation (currency/yr), :math:`K`: cost (currency), :math:`b, o`: years
    in which it is begun and first runs, :math:`n = o - b`, :math:`L`: life (years).

:math:`G` is a cost, not a payment: the loans behind it are paid as every other loan, and the owner's own money earns what is left. A grant pays its share of each year of building.
"""

from __future__ import annotations

from backend.app.exchange import Row, Tables
from backend.app.hook_registry.table import use

from .book import Book

OUTSIDE = use("exchange.OUTSIDE")
is_blank = use("exchange.is_blank")

STATE, YEARS = "state_grid", "state_grid_years"


def built(tables: Tables) -> list[Row]:
    """The investments that are begun or stand; what was held back is none."""
    return [r for r in tables.get(STATE) or [] if r["status"] != "held"]


def own_mw(tables: Tables, line: str, mw: float, year: int) -> float:
    """MW of a line whose fixed cost is that of its own row: not what was added since, and nothing where its cost is stated with the grid."""
    mine = [r for r in built(tables) if r["line"] == line]
    if any(r["status"] == "standing" for r in mine):
        return 0.0
    return mw - sum(float(r["mw"]) for r in mine if int(r["online"]) <= year)


def yearly_cost(tables: Tables, year: int) -> dict[str, tuple[float, float]]:
    """Owner -> recovery of the money in its grid and operation in a year (currency)."""
    out: dict[str, tuple[float, float]] = {}
    for r in built(tables):
        back, run = out.get(str(r["actor"]), (0.0, 0.0))
        online = int(r["online"])
        if online <= year:
            back += float(r["recovery"]) if year < online + int(r["life_years"]) else 0.0
            run += float(r["fixed_cost"])
        out[str(r["actor"])] = (back, run)
    return out


def pay(tables: Tables, book: Book, year: int) -> None:
    """Building, grants and operation of the year."""
    for r in built(tables):
        begun, online, name = int(r["begun"]), int(r["online"]), str(r["investment"])
        if begun <= year < online:
            book.pay(r["actor"], OUTSIDE, "building", name, float(r["cost"]) / (online - begun), float(r["mw"]), "MW")
            if not is_blank(r.get("granter")):
                book.pay(r["granter"], r["actor"], "grant", name, float(r["grant"]) / (online - begun), 0.0, "-")
        if online <= year:
            book.pay(r["actor"], OUTSIDE, "fixed_cost", name, float(r["fixed_cost"]), 0.0, "-")


def years_after(tables: Tables, year: int) -> list[Row]:
    """``state_grid_years`` with the year: the cost of each owner's grid, what was invested, and its loans."""
    rows = [dict(r) for r in tables.get(YEARS) or [] if int(r["year"]) != year]
    loans = {str(x["loan"]): str(x["asset"]) for x in tables.get("state_loans") or [] if not is_blank(x.get("asset"))}
    for actor, (back, run) in yearly_cost(tables, year).items():
        mine = {str(r["investment"]): r for r in built(tables) if r["actor"] == actor}
        now = [r for r in mine.values() if int(r["begun"]) <= year < int(r["online"])]
        flows = [r for r in tables.get("state_loan_payments") or [] if loans.get(str(r["loan"])) in mine and int(r["year"]) == year]
        rows.append({
            "year": year, "actor": actor, "recovery": back, "operation": run, "cost": back + run,
            "invested": sum(float(r["cost"]) / (int(r["online"]) - int(r["begun"])) for r in now), "granted": sum(float(r["grant"]) / (int(r["online"]) - int(r["begun"])) for r in now),
            **{k: sum(float(f[k]) for f in flows) for k in ("drawn", "interest", "repaid")}, "debt": sum(float(f["balance"]) for f in flows)})
    return rows
