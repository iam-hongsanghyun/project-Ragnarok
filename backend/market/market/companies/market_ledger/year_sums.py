"""What a year has added up to so far: every payment by payer, receiver and reason, and every use that a tariff or the market serves.

Kept only where a rule of a tariff or a refund reads it (:mod:`.supply_tariff`).
"""

from __future__ import annotations

from collections.abc import Iterable

import numpy as np

from backend.app.exchange import Row, Tables
from backend.app.hook_registry.table import use

REFUNDS = use("contracts_market.refund_rules_RULES")
RULES = use("contracts_market.tariff_rules_RULES")

MONEY, USE = "state_year_money", "state_year_use"


def wanted(tables: Tables) -> bool:
    """Whether anything reads the sums."""
    return bool(tables.get(RULES) or tables.get(REFUNDS))


def money_after(tables: Tables, year: int, ledger: list[Row]) -> list[Row]:
    """The payments of the year with those of ``ledger``. Those of other years are over."""
    sums = {(str(r["payer"]), str(r["receiver"]), str(r["reason"])): float(r["amount"]) for r in tables.get(MONEY) or [] if int(r["year"]) == year}
    for r in ledger:
        key = (str(r["payer"]), str(r["receiver"]), str(r["reason"]))
        sums[key] = sums.get(key, 0.0) + float(r["amount"])
    return [{"year": year, "payer": p, "receiver": q, "reason": why, "amount": a} for (p, q, why), a in sums.items()]


def received(money: list[Row], actor: str, reasons: Iterable[str]) -> float:
    """What an actor got under some reasons, less what it paid under them (currency)."""
    names = set(reasons)
    return sum(float(r["amount"]) * ((r["receiver"] == actor) - (r["payer"] == actor)) for r in money if r["reason"] in names)


class Uses:
    """The uses of the year with one more day."""

    def __init__(self, tables: Tables, year: int, weight: float) -> None:
        self.on, self.year, self.weight = wanted(tables), year, weight
        self._rows = {(r["seller"], r.get("contract"), r["demand"], r["site"]): dict(r) for r in tables.get(USE) or [] if int(r["year"]) == year} if self.on else {}

    def count(self, seller: str, contract: str | None, demand: str, site: str, mw: np.ndarray, hours: np.ndarray, bill: float, next_bill: float) -> None:
        """Add a use of the day: what it drew (MW), its bill, and the same energy at the stated price of the next year (currency)."""
        if not self.on:
            return
        key = (seller, contract, demand, site)
        row = self._rows.setdefault(key, {"year": self.year, "seller": seller, "contract": contract, "demand": demand, "site": site, "mwh": 0.0, "bill": 0.0, "next_bill": 0.0, "peak_mw": 0.0})
        for column, value in (("mwh", float((mw * hours).sum())), ("bill", bill), ("next_bill", next_bill)):
            row[column] += value * self.weight
        row["peak_mw"] = max(row["peak_mw"], float(mw.max(initial=0.0)))

    def state(self) -> Tables:
        return {USE: list(self._rows.values())} if self.on else {}
