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

    One price for all: every one that is taken is paid the bid of the last one taken, and what a cost limit counts follows that price. So the next bid :math:`b_j`, which
    is no lower than those taken, fits only if all of them do at its price:

    $$ \sum_{i \in S \cup \{j\}} u_{ik}(b_j)\,q_i \le c_k $$
    ASCII: sum over those taken and j of (use per MW at the price b_j * MW asked) <= cap

    Those taken are never paid more than the cap holds, and one that is taken is paid at least its bid.

    A request that is refused, or gets less than the least it accepts, goes on to its next choice, and all are shared out again. At the end a request moves up to a
    better choice where that fits whole beside all others, so none is refused while there is room for it.

    Symbols: q asked, x given [MW]; u use of a limit per MW [currency/MW, 1, MWh/MW]; c cap [currency, MW, MWh]; b bid [unit of what is paid]; S those taken.

A request with several limited policies gets the least that any of them gives.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable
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
    #: The policy that refuses it whatever the others ask, and why; ``None``: none does.
    barred: tuple[str, str] | None = None
    #: What one MW uses when it is paid another price than its bid; ``None`` = that price cannot be paid to it. Blank: the use does not depend on it.
    at: Callable[[float], dict[Limit, float] | None] | None = None
    #: The highest price that can be paid to it; ``None`` = no such bound.
    most: float | None = None

    def uses(self, price: float | None) -> dict[Limit, float] | None:
        """What one MW uses at a price; ``None``: it cannot be paid."""
        if price is None or price == self.price:
            return self.use
        if self.most is not None and price > _room(self.most):
            return None
        return self.use if self.at is None else self.at(price)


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
    #: The one price of all that hold a policy with one; ``None``: it has no such policy.
    paid: float | None = None
    #: It did not fit beside the others, so it may once some of them are gone.
    crowded: bool = False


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

    def refuse(self, why: str, limits: tuple[Limit, ...], by: Iterable[str] = ()) -> None:
        wish = self.wish
        assert wish is not None
        self.tried.append(Tried(wish, outcome="refused", why=why, limits=limits, crowded=True))
        self.refused_by |= {k[0] for k in limits} | set(by)
        self.at += 1
        self.settle()

    def settle(self) -> None:
        """Pass over the choices that are barred or not open, and find the next of a request that states none."""
        while True:
            if self.wish is None and self.request.more is not None:
                self.request.wishes.append(self.request.more(frozenset(self.refused_by)))
            wish = self.wish
            if wish is None:
                return
            if not any(s <= self.refused_by for s in wish.after):
                still = ", ".join(sorted(min((s - self.refused_by for s in wish.after), key=len)))
                self.tried.append(Tried(wish, outcome="refused", why=f"open only once {still} is refused"))
            elif wish.barred is not None:
                self.tried.append(Tried(wish, outcome="refused", why=wish.barred[1]))
                self.refused_by.add(wish.barred[0])
            else:
                return
            self.at += 1


def said(limit: Limit, now: int) -> str:
    """A limit in words, a cost of another year with that year."""
    policy, measure, year = limit
    return f"{policy}: {measure} limit{f' of {year}' if year != now else ''} reached"


def _room(cap: float) -> float:
    return cap + _NEAR * max(abs(cap), 1.0)


Uses = dict[int, dict[Limit, float]]


def _in_order(mine: list[tuple[_State, Wish]], limits: list[Limit], caps: dict[Limit, float], uses: Uses) -> dict[int, tuple[Limit, ...]]:
    """Who does not fit, by request, with the limits that are in the way. ``mine`` is in the order of the list."""
    used, out = dict.fromkeys(limits, 0.0), {}
    for s, w in mine:
        use = uses[s.number]
        full = tuple(k for k in limits if (u := use.get(k, 0.0)) and used[k] + u * w.mw > _room(caps[k]))
        if full:
            out[s.number] = full
            continue
        for k in limits:
            used[k] += use.get(k, 0.0) * w.mw
    return out


@dataclass
class _OnePrice:
    """Who has a policy that pays all the bid of the last one, in the order of the bids."""

    price: float | None = None
    #: Request -> the limits it does not fit in at its price.
    full: dict[int, tuple[Limit, ...]] = field(default_factory=dict)
    #: Request -> why its price cannot be paid to all.
    not_payable: dict[int, str] = field(default_factory=dict)


def _at_one_price(policy: str, mine: list[tuple[_State, Wish]], limits: list[Limit], caps: dict[Limit, float]) -> _OnePrice:
    out, taken = _OnePrice(), list[tuple[_State, Wish]]()
    by_price = any(k[1] == "cost" for k in limits)
    for s, w in mine:
        assert w.price is not None
        together = [*taken, (s, w)]
        uses: list[tuple[dict[Limit, float], float]] = []
        for _, x in together:
            use = x.uses(w.price) if by_price or (x.most is not None and w.price > _room(x.most)) else x.use
            if use is not None:
                uses.append((use, x.mw))
        if len(uses) < len(together):
            out.not_payable[s.number] = f"{policy}: its bid of {w.price:g} would be the price of all, and one that is selected cannot be paid so much"
            continue
        if full := tuple(k for k in limits if uses[-1][0].get(k, 0.0) and sum(u.get(k, 0.0) * mw for u, mw in uses) > _room(caps[k])):
            out.full[s.number] = full
            continue
        taken, out.price = together, w.price
    return out


def _filled(mine: list[tuple[_State, Wish]], limits: list[Limit], caps: dict[Limit, float], uses: Uses) -> dict[int, tuple[float, tuple[Limit, ...]]]:
    """The MW each gets when all are cut by one share, and the limits that stopped it."""
    stopped: dict[int, tuple[float, tuple[Limit, ...]]] = {}
    asked = {s.number: w for s, w in mine}
    while len(stopped) < len(asked):
        running = {i: w for i, w in asked.items() if i not in stopped}
        shares: dict[Limit, float] = {}
        for k in limits:
            wanted = sum(uses[i].get(k, 0.0) * w.mw for i, w in running.items())
            if wanted > 0:
                left = caps[k] - sum(uses[i].get(k, 0.0) * mw for i, (mw, _) in stopped.items())
                shares[k] = max(left / wanted, 0.0)
        share = min(shares.values(), default=1.0)
        if share >= 1 - _NEAR:
            return stopped | {i: (w.mw, ()) for i, w in running.items()}
        full = [k for k, x in shares.items() if x <= share * (1 + _NEAR)]
        for i, w in running.items():
            if hit := tuple(k for k in full if uses[i].get(k, 0.0)):
                stopped[i] = (share * w.mw, hit)
    return stopped


def _price_of(w: Wish, prices: dict[str, float | None]) -> float | None:
    """The one price a wish is paid; ``None``: it has no policy with one."""
    return next((p for b, p in prices.items() if b in w.combination), None)


def _payable(w: Wish, prices: dict[str, float | None]) -> dict[Limit, float]:
    """What a wish uses at the prices; one that cannot be paid is refused elsewhere, so its own use stands."""
    found = w.uses(_price_of(w, prices)) if any(k[1] == "cost" for k in w.use) else w.use
    return w.use if found is None else found


def allocate(requests: list[Request], caps: dict[Limit, float], methods: dict[str, str], now: int, one_price: Collection[str] = ()) -> list[list[Tried]]:
    """Share the limits out.

    Args:
        requests: In the order that decides between equals.
        caps: What is left of each limit.
        methods: Policy with a limit -> ``bids``, ``priority`` or ``pro_rata``.
        now: The year of the decision, for the reasons.
        one_price: The policies given to the lowest bids that pay all the bid of the last one. A choice has one of them at most.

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
        auctions = {p: _at_one_price(p, sorted(((s, w) for s, w in standing if p in w.combination), key=lambda x, p=p: place(p, *x)), by_policy[p], caps)  # type: ignore[misc]
                    for p in methods if p in one_price}
        prices = {p: a.price for p, a in auctions.items()}
        uses = {s.number: _payable(w, prices) for s, w in standing}
        reasons = {i: (p, why) for p, a in auctions.items() for i, why in a.not_payable.items()}
        for policy, method in methods.items():
            mine = [(s, w) for s, w in standing if policy in w.combination]
            if policy in auctions:
                for i, full in auctions[policy].full.items():
                    refused[i] = refused.get(i, ()) + full
            elif method == PRO_RATA:
                shares = _filled(mine, by_policy[policy], caps, uses)
                short = [(shares[s.number][0] / w.mw, w.least / w.mw, s.number) for s, w in mine if shares[s.number][1] and
                         (shares[s.number][0] <= _NEAR * w.mw or shares[s.number][0] < w.least * (1 - _NEAR))]
                if short:  # one at a time: what it leaves may be enough for the others
                    _, _, worst = max(short, key=lambda x: (x[1] - x[0], x[2]))
                    refused[worst] = refused.get(worst, ()) + shares[worst][1]
                for i, one in shares.items():
                    given[i] = min(given[i], one, key=lambda x: x[0])
            else:
                for i, full in _in_order(sorted(mine, key=lambda x: place(policy, *x)), by_policy[policy], caps, uses).items():
                    refused[i] = refused.get(i, ()) + full
        if not refused and not reasons:
            break
        for s in states:
            if s.number in refused or s.number in reasons:
                by, why = reasons.get(s.number, ("", ""))
                limits = refused.get(s.number, ())
                s.refuse("; ".join([*(said(k, now) for k in limits), *([why] if why else [])]), limits, [by] if by else [])

    held = {s.number: (s.at, w, *given[s.number]) for s, w in standing}
    _move_up(states, held, caps, one_price)
    prices = _prices(held, one_price)
    out = []
    for s in states:
        at, wish, mw, cut = held.get(s.number, (len(s.request.wishes), None, 0.0, ()))
        rows = s.tried[:at]
        if wish is not None:
            rows.append(Tried(wish, mw, "selected", "; ".join(said(k, now) for k in cut), cut, _price_of(wish, prices)))
            rows += [Tried(w) for w in s.request.wishes[at + 1:]]
        out.append(rows)
    return out


Held = dict[int, tuple[int, Wish, float, tuple[Limit, ...]]]


def _prices(held: Held, one_price: Collection[str]) -> dict[str, float | None]:
    """The highest bid among those that hold each policy with one price."""
    return {p: max((w.price for _, w, _, _ in held.values() if p in w.combination and w.price is not None), default=None) for p in one_price}


def _fits(held: Held, number: int, caps: dict[Limit, float], one_price: Collection[str], before: dict[str, float | None]) -> bool:
    """Whether what all hold is within the limits that request ``number`` uses, and within all where its bid changes the price of others."""
    now = _prices(held, one_price)
    if any((p := _price_of(w, now)) is not None and w.uses(p) is None for _, w, _, _ in held.values()):
        return False
    uses = {i: _payable(w, now) for i, (_, w, _, _) in held.items()}
    touched = {k for k, u in uses[number].items() if u} if now == before else set(caps)
    return all(sum(uses[i].get(k, 0.0) * mw for i, (_, _, mw, _) in held.items()) <= _room(caps[k]) for k in caps if k in touched)


def _move_up(states: list[_State], held: Held, caps: dict[Limit, float], one_price: Collection[str]) -> None:
    """Let each request have a better choice that fits whole beside what all others hold."""
    def rank(s: _State) -> tuple[float, float, int]:
        price, order = s.request.wishes[0].price, s.request.priority
        return float("inf") if price is None else price, float("inf") if order is None else order, s.number

    moved = True
    while moved:
        moved = False
        for s in sorted((s for s in states if s.request.wishes), key=rank):
            for j, t in enumerate(s.tried[:held.get(s.number, (len(s.tried),))[0]]):
                after = held | {s.number: (j, t.wish, t.wish.mw, ())}
                if t.crowded and _fits(after, s.number, caps, one_price, _prices(held, one_price)):
                    held[s.number] = after[s.number]
                    moved = True
                    break


__all__ = ["BIDS", "PRIORITY", "PRO_RATA", "Limit", "Request", "Tried", "Wish", "allocate", "said"]
