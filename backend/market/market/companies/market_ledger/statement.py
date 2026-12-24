"""The statement of an actor for a year, and of a parent company with everyone under it."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from typing import Any

from backend.app.exchange import Row
from backend.app.hook_registry.table import use

ExchangeError = use("exchange.ExchangeError")
is_blank = use("exchange.is_blank")


def groups(actors: list[Row]) -> dict[str, list[str]]:
    """Parent -> itself and every actor under it, at any depth. Only actors that are someone's parent."""
    parent = {r["actor"]: None if is_blank(r.get("parent")) else r["parent"] for r in actors}
    out: dict[str, list[str]] = defaultdict(list)
    for actor, first in parent.items():
        seen, up = [actor], first
        while up is not None:
            if up in seen:
                raise ExchangeError(f"RAGNAROK_SimActors: {actor} is its own parent through {' > '.join(seen)}")
            if up not in parent:
                raise ExchangeError(f"RAGNAROK_SimActors: parent {up} of {seen[-1]} is not an actor")
            out[up].append(actor)
            seen.append(up)
            up = parent[up]
    return {p: [p, *members] for p, members in out.items()}


def _balance(accounts: list[Row] | None, members: Iterable[str], account: str) -> float | None:
    """The sum of an account over the actors that have it; ``None`` when none has."""
    found = [float(r["value"]) for r in accounts or [] if r["account"] == account and r["actor"] in members]
    return sum(found) if found else None


def statement(name: str, members: list[str], payments: list[Row], opening: list[Row] | None, closing: list[Row] | None) -> dict[str, Any]:
    """Received and paid by reason, and the balances at both ends. Payments between the members are left out.

    ``unexplained``: change of cash minus change of debt minus the payments; 0 when the books are right, ``None`` when a balance is not
    kept for every member.
    """
    inside = set(members)
    received: dict[str, float] = defaultdict(float)
    paid: dict[str, float] = defaultdict(float)
    for r in payments:
        if not r["amount"]:
            continue  # an entry without money, such as a retirement
        if r["receiver"] in inside and r["payer"] not in inside:
            received[r["reason"]] += r["amount"]
        elif r["payer"] in inside and r["receiver"] not in inside:
            paid[r["reason"]] += r["amount"]
    net = sum(received.values()) - sum(paid.values())
    out: dict[str, Any] = {
        "actor": name, "members": members, "received": dict(received), "paid": dict(paid), "net": net,
        "opening": {a: _balance(opening, inside, a) for a in ("cash", "debt")},
        "closing": {a: _balance(closing, inside, a) for a in ("cash", "debt")},
    }
    kept = {r["actor"] for r in opening or [] if r["account"] == "cash"}
    out["unexplained"] = None
    if inside <= kept and closing is not None:
        change = {a: (out["closing"][a] or 0.0) - (out["opening"][a] or 0.0) for a in ("cash", "debt")}
        out["unexplained"] = change["cash"] - change["debt"] - net
    return out


def statements(actors: list[Row], payments: list[Row], opening: list[Row] | None, closing: list[Row] | None) -> dict[str, Any]:
    """One statement per actor and one per parent company, for the payments of a year."""
    return {
        "actors": [statement(r["actor"], [r["actor"]], payments, opening, closing) for r in actors],
        "parents": [statement(p, members, payments, opening, closing) for p, members in groups(actors).items()],
    }
