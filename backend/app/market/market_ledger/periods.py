"""The settlement periods of ppas with a take-or-pay share or a minimum supply (equations in :mod:`..exchange.contract_terms`).

A month is charged on the first simulated day after it, and every period that is open when the year is closed is charged then, so also one that a run
leaves in the middle. Only simulated hours count, each with the days it stands for, in the energy and in the stated quantity alike: a part of a period owes
that part of the quantity. The rows carry the period as their time. A run that is stopped before keeps the open periods in ``state_contract_periods``.
"""

from __future__ import annotations

from dataclasses import fields

from ..exchange import ExchangeError, Row, Tables
from ..exchange.contract_terms import Due, Sums, charge
from ..exchange.lookups import number
from .book import Book
from .contracts import Contract

STATE = "state_contract_periods"
_SUMS = tuple(f.name for f in fields(Sums))


class Periods:
    """The open periods of the contracts, and what those that are over charge."""

    def __init__(self, tables: Tables, contracts: list[Contract]) -> None:
        self._contracts = {c.name: c for c in contracts if c.terms.periodic}
        self._open: dict[str, tuple[str, Sums, float]] = {}
        for i, r in enumerate(tables.get(STATE, []), start=1):
            sums = Sums(*(number(STATE, i, r, c) for c in _SUMS))
            self._open[r["contract"]] = (str(r["period"]), sums, number(STATE, i, r, "credit"))
        self._stated = bool(self._contracts) or bool(self._open)
        #: The payments of periods that ended.
        self.ledger: list[Row] = []

    def close(self, but: str = "") -> None:
        """Charge every open period; ``but``: those that hold this snapshot go on."""
        for name, (period, sums, credit) in list(self._open.items()):
            if (but and but.startswith(period)) or not any(getattr(sums, c) for c in _SUMS):
                continue
            c = self._contracts.get(name)
            if c is None:
                raise ExchangeError(f"{STATE}: {name} has an open period {period}, but it is not in force with take_or_pay or min_supply")
            due = charge(c.terms, sums, credit)
            self._charge(c, period, due)
            self._open[name] = (period, Sums(), due.credit)

    def add(self, c: Contract, period: str, sums: Sums) -> None:
        """The hours of a day in the period they belong to."""
        before = self._open.get(c.name, (period, Sums(), 0.0))
        before[1].add(sums)
        self._open[c.name] = (period, before[1], before[2])

    def hour(self, c: Contract, time: str, hours: list[Sums]) -> None:
        """Hours that are settled one by one; their payments are added up for the day."""
        _, _, credit = self._open.get(c.name, (time, Sums(), 0.0))
        book = Book(time)
        for sums in hours:
            due = charge(c.terms, sums, credit)
            credit = due.credit
            self._pay(book, c, due)
        self.ledger += book.rows()
        self._open[c.name] = (time, Sums(), credit)

    def _charge(self, c: Contract, period: str, due: Due) -> None:
        book = Book(period)
        self._pay(book, c, due)
        self.ledger += book.rows()

    @staticmethod
    def _pay(book: Book, c: Contract, due: Due) -> None:
        book.pay(c.buyer, c.seller, "take_or_pay", c.name, due.unused * c.price, due.unused)
        book.pay(c.seller, c.buyer, "carry_over", c.name, due.made_up * c.price, due.made_up)
        book.pay(c.seller, c.buyer, "resale", c.name, due.resale, due.unused)
        book.pay(c.seller, c.buyer, "shortfall", c.name, due.penalty, due.shortfall)
        book.pay(c.seller, c.buyer, "replacement", c.name, due.replacement_cost, due.replaced)
        book.pay(c.buyer, c.seller, "ppa", c.name, due.replaced * c.price, due.replaced)

    def state(self) -> Tables:
        """The state table, only where a contract has such terms."""
        if not self._stated:
            return {}
        return {STATE: [{"contract": name, "period": period, **{c: getattr(sums, c) for c in _SUMS}, "credit": credit}
                        for name, (period, sums, credit) in self._open.items()]}
