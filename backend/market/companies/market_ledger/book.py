"""The payments of one call and what they do to the accounts.

Algorithm:
    $$c'_a = \\max(0,\\, c_a + n_a),\\qquad b'_a = b_a + \\max(0,\\, -(c_a + n_a)),\\qquad n_a = \\sum_{r=a} m - \\sum_{p=a} m$$
    ASCII: cash' = max(0, cash + net);  debt' = debt + max(0, -(cash + net));  net = received - paid
    c: cash, b: debt, n: net payments of the call, m: amount of a payment (all in currency)
"""

from __future__ import annotations

from collections import defaultdict

from backend.app.exchange import Row, Tables
from backend.app.hook_registry.table import use

ExchangeError = use("exchange.ExchangeError")
is_blank = use("exchange.is_blank")
number = use("exchange.number")


class Book:
    """Payments added up by payer, receiver, reason and subject."""

    def __init__(self, time: str, weight: float = 1.0) -> None:
        self._time = time
        self._weight = weight
        self._sums: dict[tuple[str, str, str, str | None], list[float]] = defaultdict(lambda: [0.0, 0.0])
        self._units: dict[tuple[str, str, str, str | None], str] = {}
        self._events: list[Row] = []

    def pay(self, payer: str, receiver: str, reason: str, subject: str | None, amount: float, quantity: float = 0.0, unit: str = "MWh") -> None:
        """Add a payment. A negative amount is a payment the other way; unit ``-`` = no quantity stands behind it."""
        key = (payer, receiver, reason, subject)
        self._sums[key][0] += amount * self._weight
        self._sums[key][1] += quantity * self._weight
        self._units[key] = unit

    def tell(self, payer: str, receiver: str, reason: str, subject: str, quantity: float, unit: str) -> None:
        """Add an entry without money: something that ends or begins, with the figure behind it. Its amount is 0, so no sum changes."""
        self._events.append({"time": self._time, "payer": payer, "receiver": receiver, "reason": reason, "subject": subject, "amount": 0.0, "quantity": quantity, "unit": unit})

    def rows(self) -> list[Row]:
        """The ``ledger`` rows. What added up to nothing is left out; what :meth:`tell` added comes last."""
        out: dict[tuple[str, str, str, str | None], Row] = {}
        for (payer, receiver, reason, subject), (amount, quantity) in self._sums.items():
            if amount == 0:
                continue
            if amount < 0:
                payer, receiver, amount = receiver, payer, -amount
            key = (payer, receiver, reason, subject)
            if key in out:
                out[key]["amount"] += amount
                out[key]["quantity"] += quantity
                continue
            unit = self._units.get(key) or self._units[receiver, payer, reason, subject]
            out[key] = {"time": self._time, "payer": payer, "receiver": receiver, "reason": reason, "subject": subject,
                        "amount": amount, "quantity": quantity, "unit": unit}
        return [r | {"quantity": None, "unit": None} if r["unit"] == "-" else r for r in out.values()] + self._events


def net_payments(rows: list[Row]) -> dict[str, float]:
    """actor -> received minus paid."""
    net: dict[str, float] = defaultdict(float)
    for r in rows:
        net[r["payer"]] -= r["amount"]
        net[r["receiver"]] += r["amount"]
    return dict(net)


def accounts_after(tables: Tables, ledger: list[Row]) -> list[Row]:
    """``state_accounts`` after the payments: they go to ``cash``, and what does not fit in cash goes to ``debt``.

    Only an actor with a ``cash`` row has a balance to change. Other accounts stay as they are.
    """
    rows = [dict(r) for r in tables.get("state_accounts", [])]
    place = {(r["actor"], r["account"]): i for i, r in enumerate(rows)}
    for actor, amount in net_payments(ledger).items():
        cash = place.get((actor, "cash"))
        if cash is None:
            continue
        after = number("state_accounts", cash + 1, rows[cash], "value") + amount
        rows[cash]["value"] = max(after, 0.0)
        if after < 0:
            debt = place.get((actor, "debt"))
            if debt is None:
                raise ExchangeError(f"state_accounts, row {cash + 1}: {actor} is short of {-after:g} and has no debt account")
            rows[debt]["value"] = number("state_accounts", debt + 1, rows[debt], "value") - after
    return rows


def debt_of(tables: Tables) -> list[tuple[int, Row, float]]:
    """The debt accounts with something on them: row number, row and balance."""
    out = []
    for i, r in enumerate(tables.get("state_accounts", []), start=1):
        if r["account"] == "debt" and not is_blank(r.get("value")):
            value = number("state_accounts", i, r, "value")
            if value > 0:
                out.append((i, r, value))
    return out
