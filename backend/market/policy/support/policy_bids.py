"""What a project that was selected by an auction is paid: the value its policy states, or a bid, kept with the award for the whole term.

A bid is an amount of money: a contract price, a certificate price, or a grant per MW. The instruments with ``bid`` in ``policy_instruments.json`` can be paid
by one; the others state a rate, a share or a term of a loan. A share of the investment is no bid either: the lowest share is not the least money.

The number that is paid is put where the stated one stands (:func:`with_paid`), so the needed price, the loan, the profit of the equity and the cost of the policy
all follow from it. The daily settlement asks :class:`.policy_reach.Reach` for the same number plant by plant.
"""

from __future__ import annotations

from dataclasses import dataclass

from backend.app.exchange import Row, Tables
from backend.app.hook_registry.table import use

from .policy_instruments import SHEET, acting, blocks, entries, limits, unit_of
from .policy_rules import AWARDS

ExchangeError = use("exchange.ExchangeError")
is_blank = use("exchange.is_blank")
number = use("exchange.number")

CONTRACTS = "RAGNAROK_SimContracts"
CONTRACT = "long_contract"
#: The unit of a bid for a policy that pays no amount of money: the needed price of the project.
ORDER_UNIT = "currency/MWh"


@dataclass(frozen=True)
class Paid:
    """What one policy pays a project instead of its stated value."""

    block: str
    value: float
    unit: str


def bid_for(block: str) -> str | None:
    """The instrument of a policy whose value a bid can be; ``None``: a bid has no meaning for it."""
    return next((n for n in blocks()[block] if entries()[n].get("bid")), None)


def with_bids() -> list[str]:
    """The policies that can be paid by a bid."""
    return [b for b in blocks() if bid_for(b)]


def _contracts(tables: Tables, policy: str) -> dict[str, str]:
    """Contract -> the unit of its price, for those the policy opens."""
    named = {str(r["value"]) for _, r in acting(tables, policy, CONTRACT)}
    return {str(c["contract"]): unit_of(c.get("price_unit")) for c in tables.get(CONTRACTS) or [] if str(c.get("contract")) in named}


def bid_unit(tables: Tables, policy: str, block: str) -> str | None:
    """The unit of the bids for a policy; ``None``: no row of it is on.

    Raises:
        ExchangeError: its rows are not in one unit of money, so its bids could not be compared.
    """
    name = bid_for(block)
    if name is None:
        return None
    able = entries()[name]["bid"]
    if name == CONTRACT:
        units = {u: f"{CONTRACTS}: price_unit of {c}" for c, u in _contracts(tables, policy).items()}
    else:
        units = {unit_of(r.get("unit")): f"{SHEET}, row {i}: unit of {name}" for i, r in acting(tables, policy, name)}
    for unit, where in units.items():
        if unit not in able:
            raise ExchangeError(f"{where} is {unit}, and {block} is paid by a bid. A bid is an amount of money, in {' or '.join(able)}")
    if len(units) > 1:
        raise ExchangeError(f"{' and '.join(units.values())} are {' and '.join(units)}, so the bids for {block} cannot be compared. Use one unit")
    return next(iter(units), None)


def pays_money(tables: Tables, policy: str, block: str) -> bool:
    """Whether a policy of a set pays one kind of amount of money, so that a bid can say how much."""
    try:
        return bid_unit(tables, policy, block) is not None
    except ExchangeError:
        return False


def unit_asked(tables: Tables, policy: str, block: str) -> str | None:
    """The unit of every bid for a policy: of the amount it pays, or currency/MWh where it pays none and a bid only sets the order.

    ``None``: it could pay an amount, and no row of it is on.
    """
    try:
        return ORDER_UNIT if bid_for(block) is None else bid_unit(tables, policy, block)
    except ExchangeError:
        return ORDER_UNIT


def stated_value(tables: Tables, policy: str, block: str) -> float:
    """An amount the policy states: a place to begin a search at, since rows of other projects may state others."""
    name = bid_for(block)
    if name == CONTRACT:
        named = _contracts(tables, policy)
        return next(number(CONTRACTS, i, r, "price") for i, r in enumerate(tables.get(CONTRACTS) or [], start=1) if str(r.get("contract")) in named)
    return next(number(SHEET, i, r, "value") for i, r in acting(tables, policy, name))


def least_bid(block: str, unit: str) -> float | None:
    """The least a bid for a policy may be; ``None``: any number."""
    name = bid_for(block)
    return None if name is None else limits(name, unit)[0]


def with_paid(tables: Tables, policy: str, paid: Paid | None) -> Tables:
    """The tables as one project sees them that is paid ``paid`` under ``policy``: its number stands where the stated one was."""
    if paid is None:
        return tables
    name = bid_for(paid.block)
    if name == CONTRACT:
        named = _contracts(tables, policy)
        return tables | {CONTRACTS: [r | {"price": paid.value} if str(r.get("contract")) in named else r for r in tables.get(CONTRACTS) or []]}
    rows = {i for i, _ in acting(tables, policy, name)}
    return tables | {SHEET: [r | {"value": paid.value} if i in rows else r for i, r in enumerate(tables.get(SHEET) or [], start=1)]}


def cells(paid: Paid | None) -> Row:
    """``paid`` as columns of ``state_awards``; none for a project that gets the stated values."""
    return {} if paid is None else {"paid_policy": paid.block, "paid": paid.value, "paid_unit": paid.unit}


def paid_of(tables: Tables, policy: object) -> dict[tuple[str, str, int], Paid]:
    """``(project, actor, year of the decision)`` -> what it is paid, for the projects that are paid by a bid under this set."""
    return {(str(r["project"]), str(r["actor"]), int(r["year"])): Paid(str(r["paid_policy"]), float(r["paid"]), str(r["paid_unit"]))
            for r in tables.get(AWARDS) or [] if str(r.get("policy")) == str(policy) and not is_blank(r.get("paid_policy"))}


__all__ = ["Paid", "bid_for", "bid_unit", "cells", "least_bid", "paid_of", "pays_money", "stated_value", "unit_asked", "with_bids", "with_paid"]
