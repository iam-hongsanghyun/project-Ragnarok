r"""Shares a year's limits among the requests. Numbers only: no tables and no finance here.

Every request names its choices in order. A limit is a cap on a sum over the requests that hold its policy, linear in their MW.

Algorithm:
    A set :math:`x` of requests at their present choices is within the limits when

    $$ \sum_{i} u_{ik}\,x_i \le c_k \quad \text{for every limit } k $$
    ASCII: sum over requests of (use per MW * MW given) <= cap, for every limit

    Bids and priority: go down the list (lowest bid or number first, then the order of the requests); one that fits whole is taken, one that does not is refused,
    and the next is tried. Pro rata: all are raised by one common share :math:`\lambda` of what they asked until a limit is full; those that use it stop there and the
    others go on:

    $$ x_i = \lambda_i\,q_i, \qquad \lambda = \min_k \frac{c_k - \sum_{i\ stopped} u_{ik} x_i}{\sum_{i\ running} u_{ik}\,q_i} $$
    ASCII: raise lambda to the smallest (cap left) / (use of all still running); stop those that use that limit; repeat

    A request that is refused, or gets less than the least it accepts, goes on to its next choice, and all are shared out again. At the end a request moves up to a
    better choice where that fits whole beside all others, so none is refused while there is room for it.

    Symbols: q asked, x given [MW]; u use of a limit per MW [currency/MW, 1, MWh/MW]; c cap [currency, MW, MWh].

A request with several limited policies gets the least that any of them gives.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from ..exchange.policy_rules import BIDS, PRIORITY, PRO_RATA

#: ``(policy, "cost" | "mw" | "mwh", year)``; the year of a cost limit is the one in which the money goes out.
Limit = tuple[str, str, int]
_NEAR = 1e-9


@dataclass
class Wish:
    """One choice of a request."""

    combination: frozenset[str]
    mw: float
    use: dict[Limit, float]  # per MW
    least: float = 0.0
    price: float | None = None
    #: It can only be asked for once all policies of one of these sets have refused the request.
    after: tuple[frozenset[str], ...] = (frozenset(),)


@dataclass
class Request:
    """What one company asks for one project, the best choice first."""

    wishes: list[Wish]
    priority: float | None = None
    #: The next choice of a request that states none, by the policies that refused it so far.
    more: Callable[[frozenset[str]], Wish] | None = None


@dataclass
class Tried:
    """A choice and what became of it. ``limits``: those that refused it or cut it."""

    wish: Wish
    given: float = 0.0
    outcome: str = "not_used"
    why: str = ""
    limits: tuple[Limit, ...] = ()


@dataclass
class _State:
    request: Request
    number: int
    tried: list[Tried] = field(default_factory=list)
    refused_by: set[str] = field(default_factory=set)
    at: int = 0

    @property
    def wish(self) -> Wish | None:
        return self.request.wishes[self.at] if self.at < len(self.request.wishes) else None

    def refuse(self, why: str, limits: tuple[Limit, ...]) -> None:
        wish = self.wish
        assert wish is not None
        self.tried.append(Tried(wish, outcome="refused", why=why, limits=limits))
        self.refused_by |= {k[0] for k in limits}
        self.at += 1
        self.settle()

    def settle(self) -> None:
        """Pass over the choices that are not open, and find the next of a request that states none."""
        while (wish := self.wish) is not None and not any(s <= self.refused_by for s in wish.after):
            still = ", ".join(sorted(min((s - self.refused_by for s in wish.after), key=len)))
            self.tried.append(Tried(wish, outcome="refused", why=f"open only once {still} is refused"))
            self.at += 1
        if self.wish is None and self.request.more is not None:
            self.request.wishes.append(self.request.more(frozenset(self.refused_by)))


def said(limit: Limit, now: int) -> str:
    """A limit in words, a cost of another year with that year."""
    policy, measure, year = limit
    return f"{policy}: {measure} limit{f' of {year}' if year != now else ''} reached"


def _room(cap: float) -> float:
    return cap + _NEAR * max(abs(cap), 1.0)


def _in_order(mine: list[tuple[_State, Wish]], limits: list[Limit], caps: dict[Limit, float]) -> dict[int, tuple[Limit, ...]]:
    """Who does not fit, by request, with the limits that are in the way. ``mine`` is in the order of the list."""
    used, out = dict.fromkeys(limits, 0.0), {}
    for s, w in mine:
        full = tuple(k for k in limits if (u := w.use.get(k, 0.0)) and used[k] + u * w.mw > _room(caps[k]))
        if full:
            out[s.number] = full
            continue
        for k in limits:
            used[k] += w.use.get(k, 0.0) * w.mw
    return out


def _filled(mine: list[tuple[_State, Wish]], limits: list[Limit], caps: dict[Limit, float]) -> dict[int, tuple[float, tuple[Limit, ...]]]:
    """The MW each gets when all are cut by one share, and the limits that stopped it."""
    stopped: dict[int, tuple[float, tuple[Limit, ...]]] = {}
    asked = {s.number: w for s, w in mine}
    while len(stopped) < len(asked):
        running = {i: w for i, w in asked.items() if i not in stopped}
        shares: dict[Limit, float] = {}
        for k in limits:
            wanted = sum(w.use.get(k, 0.0) * w.mw for w in running.values())
            if wanted > 0:
                left = caps[k] - sum(asked[i].use.get(k, 0.0) * mw for i, (mw, _) in stopped.items())
                shares[k] = max(left / wanted, 0.0)
        share = min(shares.values(), default=1.0)
        if share >= 1 - _NEAR:
            return stopped | {i: (w.mw, ()) for i, w in running.items()}
        full = [k for k, x in shares.items() if x <= share * (1 + _NEAR)]
        for i, w in running.items():
            if hit := tuple(k for k in full if w.use.get(k, 0.0)):
                stopped[i] = (share * w.mw, hit)
    return stopped


def allocate(requests: list[Request], caps: dict[Limit, float], methods: dict[str, str], now: int) -> list[list[Tried]]:
    """Share the limits out.

    Args:
        requests: In the order that decides between equals.
        caps: What is left of each limit.
        methods: Policy with a limit -> ``bids``, ``priority`` or ``pro_rata``.
        now: The year of the decision, for the reasons.

    Returns:
        For each request its choices in order, with the MW given and why one was refused or cut. Those after the one that is selected are ``not_used``.
    """
    states = [_State(r, i) for i, r in enumerate(requests)]
    for s in states:
        s.settle()
    by_policy = {p: [k for k in caps if k[0] == p] for p in methods}

    def place(policy: str, s: _State, w: Wish) -> tuple[float, int]:
        value = w.price if methods[policy] == BIDS else s.request.priority
        assert value is not None, "a bid or a priority is missing"
        return value, s.number

    while True:
        standing = [(s, w) for s in states if (w := s.wish) is not None]
        refused: dict[int, tuple[Limit, ...]] = {}
        given = {s.number: (w.mw, tuple[Limit, ...]()) for s, w in standing}
        for policy, method in methods.items():
            mine = [(s, w) for s, w in standing if policy in w.combination]
            if method == PRO_RATA:
                shares = _filled(mine, by_policy[policy], caps)
                short = [(shares[s.number][0] / w.mw, w.least / w.mw, s.number) for s, w in mine if shares[s.number][1] and
                         (shares[s.number][0] <= _NEAR * w.mw or shares[s.number][0] < w.least * (1 - _NEAR))]
                if short:  # one at a time: what it leaves may be enough for the others
                    _, _, worst = max(short, key=lambda x: (x[1] - x[0], x[2]))
                    refused[worst] = refused.get(worst, ()) + shares[worst][1]
                for i, one in shares.items():
                    given[i] = min(given[i], one, key=lambda x: x[0])
            else:
                for i, full in _in_order(sorted(mine, key=lambda x: place(policy, *x)), by_policy[policy], caps).items():
                    refused[i] = refused.get(i, ()) + full
        if not refused:
            break
        for s in states:
            if s.number in refused:
                s.refuse("; ".join(said(k, now) for k in refused[s.number]), refused[s.number])

    held = {s.number: (s.at, w, *given[s.number]) for s, w in standing}
    _move_up(states, held, caps)
    out = []
    for s in states:
        at, wish, mw, cut = held.get(s.number, (len(s.request.wishes), None, 0.0, ()))
        rows = s.tried[:at]
        if wish is not None:
            rows.append(Tried(wish, mw, "selected", "; ".join(said(k, now) for k in cut), cut))
            rows += [Tried(w) for w in s.request.wishes[at + 1:]]
        out.append(rows)
    return out


def _move_up(states: list[_State], held: dict[int, tuple[int, Wish, float, tuple[Limit, ...]]], caps: dict[Limit, float]) -> None:
    """Let each request have a better choice that fits whole beside what all others hold."""
    def used(k: Limit, but: int) -> float:
        return sum(w.use.get(k, 0.0) * mw for i, (_, w, mw, _) in held.items() if i != but)

    def rank(s: _State) -> tuple[float, float, int]:
        price, order = s.request.wishes[0].price, s.request.priority
        return float("inf") if price is None else price, float("inf") if order is None else order, s.number

    moved = True
    while moved:
        moved = False
        for s in sorted((s for s in states if s.request.wishes), key=rank):
            for j, t in enumerate(s.tried[:held.get(s.number, (len(s.tried),))[0]]):
                if t.limits and all(used(k, s.number) + u * t.wish.mw <= _room(caps[k]) for k, u in t.wish.use.items() if k in caps):
                    held[s.number] = (j, t.wish, t.wish.mw, ())
                    moved = True
                    break


__all__ = ["BIDS", "PRIORITY", "PRO_RATA", "Limit", "Request", "Tried", "Wish", "allocate", "said"]
