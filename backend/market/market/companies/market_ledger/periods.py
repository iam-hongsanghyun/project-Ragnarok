"""The settlement periods of ppas with a take-or-pay share or a minimum supply (equations in :mod:`backend.market.market.contracts.contract_terms`).

A month is charged on the first simulated day after it, and every period that is open when the year is closed is charged then, so also one that a run
leaves in the middle. Only simulated hours count, each with the days it stands for, in the energy and in the stated quantity alike: a part of a period owes
that part of the quantity. The rows carry the period as their time. A run that is stopped before keeps the open periods in ``state_contract_periods``;
those that are charged stay there until the year is closed, for a year that this one stands for (:mod:`.stand_in`).
"""

from __future__ import annotations

from dataclasses import fields

from backend.app.exchange import Row, Tables
from backend.app.hook_registry.table import use
from backend.market.market.contracts.contract_terms import Due, Sums

from .book import Book
from .contracts import Contract

ExchangeError = use("exchange.ExchangeError")
is_blank = use("exchange.is_blank")
charge = use("contracts_market.charge")
number = use("exchange.number")

STATE = "state_contract_periods"
_SUMS = tuple(f.name for f in fields(Sums))


def sums_of(r: Row, i: int = 1) -> Sums:
    """The sums in a row of the state."""
    return Sums(*(number(STATE, i, r, c) for c in _SUMS))


class Periods:
    """The open periods of the contracts, and what those that are over charge."""

    def __init__(self, tables: Tables, contracts: list[Contract]) -> None:
        self._contracts = {c.name: c for c in contracts if c.terms.periodic}
        self._open: dict[str, tuple[str, Sums, float]] = {}
        #: Rows of the periods of this year that are charged. They stay until the year is closed.
        self._over: list[Row] = []
        for i, r in enumerate(tables.get(STATE, []), start=1):
            if is_blank(r.get("charged")):
                self._open[r["contract"]] = (str(r["period"]), sums_of(r, i), number(STATE, i, r, "credit"))
            else:
                self._over.append(dict(r))
        for r in sorted(self._over, key=lambda r: str(r["period"]), reverse=True):  # nothing was added since: what is left over goes on
            self._open.setdefault(r["contract"], (str(r["period"]), Sums(), float(r["credit"])))
        self._stated = bool(self._contracts) or bool(self._open)
        #: The payments of periods that ended.
        self.ledger: list[Row] = []

    def close(self, but: str = "") -> None:
        """Charge every open period; ``but``: those that hold this snapshot go on. Without it the year is over."""
        for name, (period, _, _) in list(self._open.items()):
            if not (but and but.startswith(period)):
                self._end(name)
        if not but:
            self._over = []

    def _end(self, name: str) -> None:
        """Charge the open period of a contract, if there is anything in it."""
        period, sums, credit = self._open[name]
        if not any(getattr(sums, c) for c in _SUMS):
            return
        c = self._contracts.get(name)
        if c is None:
            raise ExchangeError(f"{STATE}: {name} has an open period {period}, but it is not in force with take_or_pay or min_supply")
        due = charge(c.terms, sums, credit)
        self._charge(c, period, due)
        self._over.append(self._row(name, period, sums, due.credit) | {"charged": "yes"})
        self._open[name] = (period, Sums(), due.credit)

    def add(self, c: Contract, period: str, sums: Sums) -> None:
        """Hours in the period they belong to. One that was open before it is charged."""
        if c.name in self._open and self._open[c.name][0] != period:
            self._end(c.name)
        _, so_far, credit = self._open.get(c.name, (period, Sums(), 0.0))
        so_far.add(sums)
        self._open[c.name] = (period, so_far, credit)

    def hour(self, c: Contract, time: str, hours: list[Sums]) -> None:
        """Hours that are settled one by one; their payments are added up for the day."""
        _, _, credit = self._open.get(c.name, (time, Sums(), 0.0))
        book = Book(time)
        for sums in hours:
            due = charge(c.terms, sums, credit)
            credit = due.credit
            self._pay(book, c, due, time)
        self.ledger += book.rows()
        self._open[c.name] = (time, Sums(), credit)

    def _charge(self, c: Contract, period: str, due: Due) -> None:
        book = Book(period)
        self._pay(book, c, due, period)
        self.ledger += book.rows()

    @staticmethod
    def _pay(book: Book, c: Contract, due: Due, period: str) -> None:
        price = c.price_of(int(period[:4]))  # a period can be charged in the year after it
        book.pay(c.buyer, c.seller, "take_or_pay", c.name, due.unused * price, due.unused)
        book.pay(c.seller, c.buyer, "carry_over", c.name, due.made_up * price, due.made_up)
        book.pay(c.seller, c.buyer, "resale", c.name, due.resale, due.unused)
        book.pay(c.seller, c.buyer, "shortfall", c.name, due.penalty, due.shortfall)
        book.pay(c.seller, c.buyer, "replacement", c.name, due.replacement_cost, due.replaced)
        book.pay(c.buyer, c.seller, "ppa", c.name, due.replaced * price, due.replaced)

    def state(self) -> Tables:
        """The state table, only where a contract has such terms."""
        if not self._stated:
            return {}
        over = {(r["contract"], str(r["period"])) for r in self._over}
        return {STATE: [*(self._row(name, *found) for name, found in self._open.items() if (name, found[0]) not in over), *self._over]}

    @staticmethod
    def _row(name: str, period: str, sums: Sums, credit: float) -> Row:
        return {"contract": name, "period": period, **{c: getattr(sums, c) for c in _SUMS}, "credit": credit}
