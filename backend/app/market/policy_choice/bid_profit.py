r"""What a project earns when it is paid a bid, from its break-even bid upwards.

``equity_profit`` of a combination is worked out at the stated value. Where a policy pays bids that is not what the project gets, so a rule needs the profit at the
amount it bids. It rises with the amount, on a straight line only as long as neither the loan nor the tax changes its form.

Algorithm:
    $$ \Pi(b) \approx \Pi_k + \frac{\Pi_{k+1}-\Pi_k}{b_{k+1}-b_k}\,(b-b_k), \quad b_k \le b \le b_{k+1}, \qquad |\Pi(b_j) - \text{line}(b_j)| \le \epsilon I \ \text{at each point tried} $$
    ASCII: profit(b) is on the line between two points b[k], b[k+1]; a span is cut in three until the profit at both cuts is within eps * I of the line

    Symbols: b amount paid, in the unit of the bid; Pi equity profit on the day of the decision [currency/MW]; I money invested at the break-even bid [currency/MW];
    eps = 1e-4 [-]. The money invested and its equity part are held to the same line. A bend between two cuts that leaves both on the line is not seen.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

#: How far the numbers may be from the line between two points, as a share of the money invested, and the narrowest span that is cut, as a share of the whole.
_NEAR, _NARROW = 1e-4, 1e-3


@dataclass(frozen=True)
class Point:
    """The project when it is paid ``bid``; without numbers: it cannot be financed at that."""

    bid: float
    profit: float | None = None  # of the equity, on the day of the decision (currency/MW)
    invested: float | None = None  # on the start-up day (currency/MW)
    equity: float | None = None  # part of it that is equity (currency/MW)


def _on_line(a: Point, b: Point, x: Point, near: float) -> bool:
    if any(p.profit is None for p in (a, b, x)):
        return a.profit is None and b.profit is None and x.profit is None
    w = (x.bid - a.bid) / (b.bid - a.bid)
    return all(abs(getattr(a, k) * (1 - w) + getattr(b, k) * w - getattr(x, k)) <= near for k in ("profit", "invested", "equity"))


def bid_points(first: float, last: float, at: Callable[[float], Point]) -> tuple[Point, ...]:
    """Points from the break-even bid to ``last`` between which the numbers lie on a line; the first alone where ``last`` is not above it."""
    begin = at(first)
    if last <= first or begin.profit is None:
        return (begin,)
    near, narrow = _NEAR * (begin.invested or 1.0), _NARROW * (last - first)

    def between(a: Point, b: Point) -> list[Point]:
        """What is needed after ``a``, up to and with ``b``."""
        if b.bid - a.bid <= narrow:
            return [b]
        c, d = (at(a.bid + (b.bid - a.bid) * k / 3) for k in (1, 2))
        if _on_line(a, b, c, near) and _on_line(a, b, d, near):
            return [b]
        return [*between(a, c), *between(c, d), *between(d, b)]

    found = [begin]
    for p in between(begin, at(last)):  # neighbours on one line need no point between them
        if len(found) > 1 and _on_line(found[-2], p, found[-1], near / 10):
            found[-1] = p
        else:
            found.append(p)
    return tuple(found)


__all__ = ["Point", "bid_points"]
