r"""The break-even bid of a combination: what the project has to be paid for its equity to earn just its required return.

Algorithm:
    $$ b^* = \min\{\, b \in [\underline b, \overline b] : NPV_E(b) \ge 0 \,\} $$
    ASCII: the lowest bid b between the least and the most a policy may pay at which the equity is worth at least 0 at its required return

    Symbols: b bid, in the unit of the policy (currency/MWh, currency/MW or currency/MW/year); NPV_E value of the equity on the start-up day at the expected prices,
    with b in the place of the stated value and all else of the combination as stated [currency/MW]. It does not fall with b.

A policy that pays no amount of money (a rate, a share, terms of a loan) can still be given to the lowest bids. Such a bid only sets the order: it is the needed
price of the project with the combination, in currency/MWh. For every policy the lower bid is the better one.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from backend.market.market.companies.project_finance.project import Finance

from ..policy_bids import (
    Paid,
    least_bid,
    pays_money,
    stated_value,
    unit_asked,
)
from .outlay import most_payable

#: What counts as 0, as a share of the money invested, and how close the two sides of the answer come.
_NEAR = 1e-10
#: Widenings and steps before the search gives up; each doubles the range or cuts it.
_STEPS = 60


@dataclass(frozen=True)
class Bid:
    """The break-even bid for one policy; without a value, why there is none."""

    unit: str
    value: float | None = None
    why: str | None = None


def _search(profit: Callable[[float], float | None], start: float, low: float | None, high: float | None) -> tuple[float | None, bool]:
    """The least ``x`` in ``[low, high]`` with ``profit(x) >= 0``, for a profit that does not fall, and whether ``x`` moved it at all. ``None``: there is no such ``x``."""
    def inside(x: float) -> float:
        return min(max(x, x if low is None else low), x if high is None else high)

    x = inside(start)
    y, width = profit(x), max(abs(start), 1.0)
    good, bad = ((x, y), None) if y is not None and y >= 0 else (None, (x, y))
    for _ in range(_STEPS):
        if good and bad:
            break
        edge = good or bad
        assert edge is not None
        new = inside(edge[0] - width if good else edge[0] + width)
        if new == edge[0]:
            return (new if good else None), True  # at the end of what may be paid
        y, width = profit(new), 2 * width
        if y is not None and y == edge[1]:
            return None, False
        if y is not None and y >= 0:
            good = (new, y)
        else:
            bad = (new, y)
    if not (good and bad):
        return None, True
    for step in range(2 * _STEPS):
        (a, ya), (b, yb) = bad, good
        assert yb is not None
        if yb == 0 or b - a <= _NEAR * max(1.0, abs(b)):
            break
        # on the line between both, and every third time in the middle, so that a bent line or a jump cannot hold it up
        x = (a + b) / 2 if ya is None or step % 3 == 2 else b - (b - a) * yb / (yb - ya)
        if not a < x < b:
            x = (a + b) / 2
        y = profit(x)
        if y is not None and y >= 0:
            good = (x, y)
        else:
            bad = (x, y)
    return good[0], True


def break_even(f: Finance, blocks: list[str], work: Callable[[Paid], Finance | None]) -> Bid | None:
    """The break-even bid of a combination for the policies of it that are given to the lowest bids; ``None``: there is none of them.

    Args:
        f: The finance of the combination at the stated values.
        blocks: The policies of the combination that need a bid.
        work: The finance at what one policy pays instead; ``None``: that cannot be paid.
    """
    if not blocks:
        return None
    case, block = f.case, blocks[0]
    tables, policy = case.tables, case.policy
    money = [b for b in blocks if pays_money(tables, policy, b)]
    if money and len(blocks) > 1:
        return Bid("", why=f"{' and '.join(blocks)} take bids, and an application states one")
    unit = unit_asked(tables, policy, block) or ""
    if not money:
        return Bid(unit, f.needed)
    if f.at_expected is None:
        return Bid(unit, why="there is no expected price (RAGNAROK_SimOutlooks has no row for the project), so there is no profit to look at")
    near = _NEAR * (float(f.at_expected.spend.sum()) or 1.0)

    def profit(x: float) -> float | None:
        found = work(Paid(block, x, unit))
        if found is None or found.at_expected is None:
            return None
        worth = found.at_expected.npv_equity
        return 0.0 if abs(worth) <= near else worth

    most = most_payable(f, block)
    value, moves = _search(profit, stated_value(tables, policy, block), least_bid(block, unit), most)
    if value is not None:
        return Bid(unit, value)
    if not moves:
        return Bid(unit, why=f"what {block} pays does not change the profit of the project")
    return Bid(unit, why=f"no bid for {block}{'' if most is None else f' up to {most:g} {unit}, which is all it can pay,'} gives the equity its required return")


__all__ = ["Bid", "break_even"]
