"""The policy choice in the yearly step of the clock: :func:`offer` before the companies decide, :func:`settle` after, before the finance carries it out.

Both are asked where some policy of the set is not mandatory, or a company decides by a rule for ``apply`` (:func:`asked`). Where every policy is mandatory, or there
is none, a project has the one combination ``none``, and an application for it is a ``build``: nothing is kept in the states.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any

from backend.app.exchange import Row, Tables
from backend.app.hook_registry.table import use as from_table
from backend.market.market.companies.project_finance.inputs import Case
from backend.market.market.companies.project_finance.outlook import History

from ..policy_bids import (
    Paid,
    bid_for,
    bid_unit,
    cells,
    least_bid,
    pays_money,
    unit_asked,
    with_bids,
    with_paid,
)
from ..policy_instruments import SHEET, acting, blocks
from ..policy_reach import Reach, applicants, chooses
from ..policy_rules import (
    AWARDS,
    BIDS,
    COMMITMENT,
    LAST_BID,
    MANDATORY,
    MEASURES,
    NET,
    PAIRS,
    PRIORITY,
    PRO_RATA,
    RULES,
    SPENDING,
    STATED,
    PolicyRules,
    blocks_in,
    name_combination,
)
from .allocate import Limit, Request, Tried, Wish, allocate
from .options import (
    Option,
    allowed,
    evaluate,
    needs_bid,
    options,
    points_of,
    row_of,
    without_partner,
)
from .outlay import COSTED, ByYear, energy, most_payable, outlay
from .partners import PPA, Match, Matcher, Want, find_partners

ExchangeError = from_table("exchange.ExchangeError")
is_blank = from_table("exchange.is_blank")
deciding = from_table("exchange.deciding")
names_in = from_table("exchange.names_in")
number = from_table("exchange.number")
rows_of = from_table("exchange.rows_of")
step_year = from_table("exchange.step_year")
OFFERS = from_table("market_contracts.OFFERS")
NEVER = from_table("build_limits.NEVER")
by_cell_or_name = from_table("build_limits.by_cell_or_name")
mw_left = from_table("build_limits.mw_left")
room = from_table("build_limits.room")
waiting_in_order = from_table("build_limits.waiting_in_order")
ASSETS = from_table("project_finance.ASSETS")
DECISIONS = from_table("project_finance.DECISIONS")
PROJECTS = from_table("project_finance.PROJECTS")
actors_of = from_table("project_finance.actors_of")
find = from_table("project_finance.find")
lever = from_table("project_finance.lever")
policy_rows = from_table("project_finance.policy_rows")
Totals = from_table("build_limits.Totals")

COSTS, LEFT = "state_award_costs", "state_policy_left"
OPTIONS, REQUESTS, YEARS, POINTS = "policy_options", "policy_requests", "policy_years", "policy_bid_points"
#: What the companies are shown.
OFFERED = (OPTIONS, POINTS)
#: The states of this part. They stay empty, and nobody is handed them, where it does nothing.
STATES = (AWARDS, COSTS, LEFT)
APPLY = "apply"


def _policy(step: Row) -> str:
    return "" if is_blank(step.get("policy")) else str(step["policy"])


def active(tables: Tables, step: Row) -> bool:
    """Whether some policy of the set that is switched on is not mandatory."""
    return chooses(tables, _policy(step))


def asked(tables: Tables, step: Row) -> bool:
    """Whether the companies are shown combinations: there is something to choose, or a rule that always chooses among them."""
    return active(tables, step) or bool(applicants(tables))


def offer(tables: Tables, step: Row, matcher: Matcher | None = find_partners) -> Tables:
    """What the companies are shown: every combination each of them may choose for each project, worked out with its finance for the MW there is room for."""
    policy, year = _policy(step), step_year(step)
    totals, assets = Totals(tables), tables.get(ASSETS) or []
    held = totals.queue(assets, waiting_in_order(assets, year), year)[0] if totals else []
    rules, history, out, points = Reach(tables).rules(policy), History(tables), list[Row](), list[Row]()
    for p in rows_of(tables, PROJECTS):
        left = room(p, year, mw_left(p, assets, by_cell_or_name), totals, held)
        for actor, kind in actors_of(tables, p) if left > 0 else ():
            case = Case(tables, p, actor, kind, year, policy, mw=left)
            found = options(rules, case, history, str(step["start"]), matcher)
            out += [row_of(rules, case, o) for o in found]
            points += [r for o in {o.combination: o for o in found}.values() for r in points_of(rules, case, o)]
    return {OPTIONS: out, POINTS: points}


def open_to_applicants(tables: Tables, seen: list[Row], offered: list[Row]) -> list[Row]:
    """``seen`` with the ``buildable_mw`` of who applies and never builds without a choice: the most that some combination lets it build.

    The finance part gives the MW without any chosen policy. For a ``build`` that is right, but a project that only a chosen policy lets be financed would look closed.
    """
    only = applicants(tables) - set(deciding(tables, "LT", "build"))
    most: dict[tuple[str, str], float] = {}
    for r in offered:
        if r["actor"] in only:
            key = str(r["actor"]), str(r["project"])
            most[key] = max(most.get(key, 0.0), r["buildable_mw"])
    return [r | {"value": most[key]} if r["name"] == "buildable_mw" and (key := (str(r["actor"]), str(r.get("item")))) in most else r for r in seen]


@dataclass
class Settled:
    """What came of the requests of a year."""

    #: The decisions for the finance: every ``apply`` that was selected has become a ``build``, and those that were refused are gone.
    decisions: list[Row]
    tables: Tables
    #: Contracts that were matched for the projects selected, rows of ``RAGNAROK_SimContracts``.
    contracts: list[Row] = field(default_factory=list)


@dataclass
class _Asked:
    """One request with the finance of each of its choices."""

    case: Case
    rules: PolicyRules
    history: History
    date: str
    matcher: Matcher | None
    row: Row  # the decision the build is made from
    request: Request = field(default_factory=lambda: Request([]))
    options: dict[int, Option] = field(default_factory=dict)  # by the id of the wish
    worked: dict[tuple[frozenset[str], float, Paid | None], Option] = field(default_factory=dict)
    #: Choices that take a ppa with less energy than the project could sign alone -> the least MW of it, by the id of the wish.
    less: dict[int, float] = field(default_factory=dict)
    #: How many choices the request states itself; those after them are found as others are refused.
    stated: int = 0

    def option(self, combination: frozenset[str], mw: float, paid: Paid | None) -> Option:
        """A combination with its finance at what is paid, worked out once."""
        key = (combination, mw, paid)
        if key not in self.worked:
            self.worked[key] = evaluate(replace(self.case, mw=mw), self.history, self.date, combination, self.matcher, paid)
        return self.worked[key]

    def by_bid(self, combination: frozenset[str]) -> str | None:
        """The policy of a combination that is paid by a bid; there is one at most (:func:`faults`)."""
        return next((b for b in self.rules.order if b in combination and self.rules.rules[b].pays != STATED), None)

    def paid(self, combination: frozenset[str], price: float | None) -> Paid | None:
        """What a combination pays at a price; ``None``: the stated values."""
        block = self.by_bid(combination)
        if block is None or price is None:
            return None
        return Paid(block, price, bid_unit(self.case.tables, self.case.policy, block) or "")

    def _barred(self, combination: frozenset[str], price: float | None) -> tuple[str, str] | None:
        """The policy that does not allow so high a bid, and why."""
        for b in needs_bid(self.rules, combination):
            highest = self.rules.rules[b].highest
            if highest is not None and price is not None and price > highest:
                return b, f"{b}: the bid of {price:g} is above the highest allowed, {highest:g}"
        return None

    def wish(self, combination: frozenset[str], i: int, r: Row, after: tuple[frozenset[str], ...] = (frozenset(),)) -> Wish:
        """A choice that row ``i`` of the decisions asks for, worked out for its size."""
        where, size = f"{DECISIONS}, row {i}", float(r["quantity"])
        price = None if is_blank(r.get("price")) else number(DECISIONS, i, r, "price")
        barred, block = self._barred(combination, price), self.by_bid(combination)
        paid = None if barred else self.paid(combination, price)
        if paid is not None and (least := least_bid(paid.block, paid.unit)) is not None and paid.value < least:
            raise ExchangeError(f"{where}: price is {paid.value:g}, the bid of {self.case.actor} for {paid.block}; it must be at least {least:g} {paid.unit}")
        option = self.option(combination, size, paid)
        if option.finance is None and paid is not None:  # the bid is what cannot be: the company goes on to its next choice
            barred, option = (paid.block, f"{paid.block}: the bid of {paid.value:g} cannot be paid: {option.why}"), self.option(combination, size, None)
        if option.match is not None and not option.match.contracts:  # nobody to sign with: the company goes on to its next choice
            barred = barred or (PPA, str(option.why))
        elif option.finance is None:
            raise ExchangeError(f"{where}: {self.case.actor} cannot have {self.case.name} with {name_combination(combination, self.rules.order)}: {option.why}")
        if price is None and (bids := needs_bid(self.rules, combination)):
            raise ExchangeError(f"{where}: {self.case.actor}, {r['kind']} of {self.case.name}: price is blank, and {', '.join(bids)} is given to the lowest bids. "
                                f"State it in a decision of the kind {APPLY}")
        made = Wish(combination, size, {}, 0.0 if is_blank(r.get("least_mw")) else number(DECISIONS, i, r, "least_mw"), price, after, barred,
                    most=None if block is None or option.finance is None else most_payable(option.finance, block))
        self.options[id(made)] = option
        if not is_blank(r.get("least_mw")):
            self.less[id(made)] = made.least
        return made

    def build(self, i: int, r: Row) -> None:
        """A build that names no policies gets the automatic ones, and where one refuses it those that are then left."""
        there = Reach(self.case.tables).there(self.case.policy, self.case.subject(), self.case.year)
        made: dict[frozenset[str], Wish] = {}

        def wish(refused: frozenset[str]) -> Wish:
            combination = self.rules.automatic(there - refused)
            if combination not in made:
                made[combination] = self.wish(combination, i, r)
            return made[combination]

        self.request.wishes, self.request.more, self.stated = [wish(frozenset())], wish, 1

    def apply(self, rows: list[tuple[int, Row]]) -> None:
        """The choices of the company, the first rank first."""
        may = allowed(self.rules, self.case)
        for i, r in sorted(rows, key=lambda x: number(DECISIONS, x[0], x[1], "rank", blank=1.0)):
            combination = blocks_in(r.get("combination"))
            after = tuple(refused for refused, c in may if c == combination)
            if not after:
                raise ExchangeError(f"{DECISIONS}, row {i}: {self.case.actor} may not combine {r.get('combination')!r} for {self.case.name}; it may have "
                                    + ", ".join(dict.fromkeys(name_combination(c, self.rules.order) for _, c in may)))
            self.request.wishes.append(self.wish(combination, i, r, after))
        self.stated = len(self.request.wishes)


class _Year:
    """The limits of one year and what the earlier ones left."""

    def __init__(self, tables: Tables, rules: PolicyRules, year: int) -> None:
        self.rules, self.year = rules, year
        self.costs: dict[str, ByYear] = defaultdict(lambda: defaultdict(float))
        for i, r in enumerate(tables.get(COSTS) or [], start=1):
            self.costs[str(r["block"])][int(number(COSTS, i, r, "year"))] += number(COSTS, i, r, "cost")
        self.carried = {}
        #: What is limited in some year.
        self.stated = {(b, m) for (b, _), of in rules.limits.items() for m in of}
        for i, r in enumerate(tables.get(LEFT) or [], start=1):
            block, measure, since = str(r["block"]), str(r["limit"]), int(number(LEFT, i, r, "year"))
            if str(r["policy"]) == rules.policy and rules.rules[block].carries and since < year:
                left = number(LEFT, i, r, "left")
                for y in range(since + 1, year):  # years in which nobody was asked
                    limit = rules.limit(block, y).get(measure)
                    if limit is not None:
                        left += limit - (self.costs[block].get(y, 0.0) if self.by_spending(block, measure) else 0.0)
                self.carried[block, measure] = left

    def by_spending(self, block: str, measure: str) -> bool:
        return measure == "cost" and self.rules.rules[block].counts == SPENDING

    def limit(self, block: str, measure: str) -> float | None:
        """The limit of this year with what was carried over."""
        own = self.rules.limit(block, self.year).get(measure)
        return None if own is None else own + self.carried.get((block, measure), 0.0)

    def limited(self, block: str) -> bool:
        return block in self.rules.limited

    def caps(self, block: str, last: int) -> dict[Limit, float]:
        """What is left for new requests. Money spent year by year has a cap in every year to ``last``; with carry-over one for all years up to it."""
        out: dict[Limit, float] = {}
        for measure in ("mw", "mwh", "projects", "cost"):
            if not self.by_spending(block, measure):
                if (cap := self.limit(block, measure)) is not None:
                    out[block, measure, self.year] = cap
                continue
            before = self.carried.get((block, measure), 0.0)
            for y in range(self.year, last + 1):
                if (own := self.rules.limit(block, y).get(measure)) is None:
                    continue
                own -= self.costs[block].get(y, 0.0)
                if self.rules.rules[block].carries:
                    before = own = before + own
                out[block, measure, y] = own
        return out

    def use(self, block: str, costs: ByYear, mwh: float, last: int, mw: float) -> dict[Limit, float]:
        """What one MW of a request of ``mw`` uses of each cap of :meth:`caps`; a project counts as one whatever its size."""
        out: dict[Limit, float] = {}
        before = 0.0
        for block_, measure, y in self.caps(block, last):
            if measure != "cost":
                out[block_, measure, y] = {"mw": 1.0, "mwh": mwh, "projects": 1.0 / mw}[measure]
            elif not self.by_spending(block, measure):
                out[block_, measure, y] = sum(costs.values())
            elif self.rules.rules[block].carries:
                before += costs.get(y, 0.0)
                out[block_, measure, y] = before
            else:
                out[block_, measure, y] = costs.get(y, 0.0)
        return out


def _requests(tables: Tables, step: Row, rules: PolicyRules, decisions: list[Row], matcher: Matcher | None) -> list[_Asked]:
    """The builds and applications of the step, each project of each actor once, with the finance of what they ask for."""
    policy, year, date = _policy(step), step_year(step), str(step["start"])
    history, out = History(tables), []
    groups: dict[tuple[str, str, str], list[tuple[int, Row]]] = defaultdict(list)
    for i, r in enumerate(decisions, start=1):
        if r["kind"] in ("build", APPLY) and float(r["quantity"]) > 0:
            groups[str(r["kind"]), str(r["actor"]), str(r["subject"])].append((i, r))
    for (kind, actor, name), rows in groups.items():
        i, r = rows[0]
        project = find(tables, PROJECTS, "project", name, f"{DECISIONS}, row {i}")
        kinds = dict(actors_of(tables, project))
        if actor not in kinds:
            raise ExchangeError(f"{DECISIONS}, row {i}: {actor} may not build {name}")
        one = _Asked(Case(tables, project, actor, kinds[actor], year, policy, mw=float(r["quantity"])), rules, history, date, matcher, r)
        if any(rules.rules[b].allocation == PRIORITY for b in rules.limited):
            one.request.priority = project.number_in("priority", why=f"a limit is shared out by priority ({RULES})")
        if kind == "build":
            one.build(i, r)
        else:
            one.apply(rows)
        out.append(one)
    return out


def never_began(assets: list[Row], before: list[Row], year: int) -> dict[tuple[str, str], Row]:
    """The plants decided in ``year`` that no total capacity leaves room for, by company and project. ``before``: the plants as they were before the decisions."""
    known = {str(a["asset"]) for a in before}
    return {(str(a["actor"]), str(a["project"])): a for a in assets
            if str(a.get("note") or "").startswith(NEVER) and a["asset"] not in known and int(a["decided_year"]) == year}


def settle(tables: Tables, step: Row, decisions: list[Row], matcher: Matcher | None = find_partners, never: Mapping[tuple[str, str], Row] | None = None) -> Settled:
    """Share the limits of the year and the use of the buyers of ppas out among the builds and applications, and keep what each selected project gets.

    Args:
        tables: The tables of the step with the state before the decisions.
        step: The row of ``step``.
        decisions: The decisions of the step. Others than ``build`` and ``apply`` pass through.
        matcher: Finds the contracts of ``ppa``.
        never: Plants of this year that no total capacity leaves room for (:func:`never_began`). They are refused whatever they ask for, and use nothing of a limit.

    Raises:
        ExchangeError: a combination that is not allowed, a missing bid or priority, or a rule that is not stated.
    """
    policy, year = _policy(step), step_year(step)
    rules = Reach(tables).rules(policy)
    if missing := faults(rules, tables):
        raise ExchangeError(missing[0])
    asked = _requests(tables, step, rules, decisions, matcher)
    for a in asked:
        if gone := (never or {}).get((a.case.actor, a.case.name)):
            a.request.more = None
            for w in a.request.wishes:
                w.barred, w.after = ("", str(gone["note"])), (frozenset(),)
    book = _Year(tables, rules, year)
    on = [b for b in rules.rules if any(acting(tables, policy, n) for n in blocks()[b])]
    limited = [b for b in on if rules.applies(b) != MANDATORY and book.limited(b)]
    amounts = _Amounts(asked)

    # As far as money can go out for what is asked now.
    last = max([year, *(a.case.start + a.case.project.whole("life_years", 1) for a in asked)])
    caps = {k: v for b in limited for k, v in book.caps(b, last).items()}
    one_price = [b for b in limited if rules.rules[b].pays == LAST_BID]

    def uses(option: Option) -> dict[Limit, float]:
        return {k: v for b in limited if b in option.combination for k, v in book.use(b, amounts.costs(option, b), amounts.mwh(option, b), last, option.finance.case.size if option.finance is not None else 1.0).items()}

    def at_price(a: _Asked, w: Wish, price: float) -> dict[Limit, float] | None:
        option = a.option(w.combination, w.mw, a.paid(w.combination, price))
        return None if option.finance is None else uses(option)

    filled: set[int] = set()

    def fill(a: _Asked, w: Wish) -> Wish:
        if id(w) in filled or a.options[id(w)].finance is None:
            return w
        filled.add(id(w))
        w.use = uses(a.options[id(w)])
        if a.by_bid(w.combination) in one_price:
            w.at = lambda price: at_price(a, w, price)
        return w

    for a in asked:
        for w in a.request.wishes:
            fill(a, w)
        if a.request.more is not None:
            a.request.more = lambda refused, a=a, more=a.request.more: fill(a, more(refused))  # type: ignore[misc]

    def share() -> list[list[Tried]]:
        for a in asked:
            del a.request.wishes[a.stated:]
        return allocate([a.request for a in asked], caps, {b: str(rules.rules[b].allocation) for b in limited}, year, one_price)

    results, contracts = _with_partners(asked, share, uses, matcher)

    chosen = [(a, t) for a, tried in zip(asked, results, strict=True) for t in tried if t.outcome == "selected"]
    # From here on the finance, the costs and the award are those at the price that is paid.
    paid = {id(t): a.paid(t.wish.combination, t.wish.price if t.paid is None else t.paid) for a, t in chosen}
    for a, t in chosen:
        if PPA in t.wish.combination:
            continue  # worked out with the contracts that were signed
        a.options[id(t.wish)] = option = a.option(t.wish.combination, t.wish.mw, paid[id(t)])
        if option.finance is None:
            raise ExchangeError(f"{a.case.actor} cannot have {a.case.name} with {name_combination(t.wish.combination, rules.order)} at the price of all, {t.paid:g}: {option.why}")
    built = {(a.case.actor, a.case.name): t.given for a, t in chosen}
    out: list[Row] = []
    for r in decisions:
        if r["kind"] not in ("build", APPLY) or float(r["quantity"]) <= 0:
            out.append(r)
    for a, _t in chosen:
        kept = {k: a.row[k] for k in ("step", "actor", "subject", "place", "time", "unit", "reason") if k in a.row}
        out.append(kept | {"kind": "build", "quantity": built[a.case.actor, a.case.name]})

    awards = [*(tables.get(AWARDS) or []), *({"project": a.case.name, "actor": a.case.actor, "year": year, "policy": policy,
                                              "combination": name_combination(t.wish.combination, rules.order), "mw": t.given} | cells(paid[id(t)]) for a, t in chosen)]
    costs = list(tables.get(COSTS) or [])
    for a, t in chosen:
        option = a.options[id(t.wish)]
        for b in amounts.held(option):
            costs += [{"project": a.case.name, "actor": a.case.actor, "decided_year": year, "block": b, "year": y, "cost": x * t.given}
                      for y, x in sorted(amounts.costs(option, b).items())]
    years = [_result(b, book, amounts, asked, results, chosen) | _mean_paid(b, [(t.given, p) for _, t in chosen if (p := paid[id(t)]) is not None]) for b in on]
    left = _carry(book, limited, {str(r["block"]): r for r in years})
    states = {AWARDS: awards, COSTS: costs, LEFT: left} if active(tables, step) else {n: list(tables.get(n) or []) for n in STATES}
    return Settled(out, states | {REQUESTS: _said(year, rules, asked, results, paid), YEARS: years}, contracts)


def _with_partners(asked: list[_Asked], share: Callable[[], list[list[Tried]]], uses: Callable[[Option], dict[Limit, float]],
                   matcher: Matcher | None) -> tuple[list[list[Tried]], list[Row]]:
    """The limits shared out, with a partner for everyone who is selected with a ppa, and the contracts in the order they are signed.

    All that are selected with a ppa are matched at once. One that finds nobody, or less energy than it could sign alone, is refused and goes on to its next choice;
    then all is shared out again, so what it had taken is free for the others. Where one with less energy is among them only the first to sign is refused at a time:
    the others may have been short because of it.
    """
    before: dict[int, Wish] = {}
    refused: list[Wish] = []
    lost: set[int] = set()
    while True:
        results = share()
        claims = [(a, t) for a, tried in zip(asked, results, strict=True) for t in tried if t.outcome == "selected" and PPA in t.wish.combination]
        now = {id(t.wish): t.wish for _, t in claims}
        gone = {i for i, w in before.items() if i not in now and w.barred is None} - lost
        before = now
        if gone and refused:  # a limit has put out one that had a partner, so the use of its buyer may be free again
            lost |= gone
            for w in refused:
                w.barred = None
            refused, before = [], {}
            continue
        if not claims or matcher is None:
            return results, []
        history, date = claims[0][0].history, claims[0][0].date
        paid = [a.paid(t.wish.combination, t.wish.price if t.paid is None else t.paid) for a, t in claims]
        cases = [replace(a.case, mw=t.given, taken=t.wish.combination, selected=a.case.year, tables=with_paid(a.case.tables, a.case.policy, p)) for (a, t), p in zip(claims, paid, strict=True)]
        found = matcher([Want(c, without_partner(c, history, date)) for c in cases], history, date)
        short = [(m.places[0] if m.places else None, t.wish, why) for (a, t), p, m in zip(claims, paid, found, strict=True)
                 if (why := _too_little(a.option(t.wish.combination, t.given, p).match, m, a.less.get(id(t.wish))))]
        if short:
            first = min((x[0] for x in short if x[0] is not None), default=None)
            for place, w, why in short:
                if place == first:
                    w.barred = (PPA, why)
                    refused.append(w)
            continue
        rows = tuple(c for _, c in sorted(((i, c) for m in found for i, c in zip(m.places, m.contracts, strict=True)), key=lambda x: x[0]))
        grew, others = False, dict(history.coming)
        try:
            history.coming = others | {c.name: (c.actor, c.size, c.start) for c in cases}
            for (a, t), p, m in zip(claims, paid, found, strict=True):
                option = evaluate(replace(a.case, mw=t.given), history, date, t.wish.combination, matcher, p, m, rows)
                if option.finance is None:
                    raise ExchangeError(f"{a.case.actor} cannot have {a.case.name} with the ppa that was found: {option.why}")
                a.options[id(t.wish)] = option
                for k, x in uses(option).items():  # a loan or a contract of another policy may cost more with it
                    if x > t.wish.use.get(k, 0.0) + 1e-9 * max(1.0, abs(x)):
                        t.wish.use[k], grew = x, True
        finally:
            history.coming = others
        if not grew:
            return results, list(rows)


def _too_little(alone: Match | None, found: Match, least: float | None) -> str | None:
    """Why the contracts of a project are not what it applied for; ``None``: they are. ``least``: the MW from which on it takes less energy than it could sign alone."""
    if not found.contracts:
        return found.why or f"{PPA}: no contract was found"
    if alone is None or found.mwh >= alone.mwh * (1 - 1e-6) or (least is not None and found.mw >= least):
        return None
    return f"{PPA}: other projects signed first, and {found.mwh:.6g} of the {alone.mwh:.6g} MWh a year it could sign alone are left"


class _Amounts:
    """What each policy of an option pays and reaches per MW, worked out once."""

    def __init__(self, asked: Iterable[_Asked]) -> None:
        self._found: dict[tuple[int, str], Any] = {}
        self._kept = list(asked)  # so that an id stays with its option

    @staticmethod
    def _net(case: Case, block: str) -> bool:
        return Reach(case.tables).rules(case.policy).rules[block].basis == NET

    def held(self, option: Option) -> list[str]:
        """The policies of an option that have a row for the project, the mandatory ones among them."""
        key = (id(option), "")
        if key not in self._found:
            self._found[key] = list(option.combination) if option.finance is None else [b for b in dict.fromkeys(lever(i) for i in policy_rows(option.finance.case)) if b in blocks()]
        return self._found[key]

    def costs(self, option: Option, block: str) -> ByYear:
        """currency/MW by calendar year; empty where the option has not the policy or nobody pays."""
        key = (id(option), f"cost {block}")
        if key not in self._found:
            assert option.finance is not None
            self._found[key] = (outlay(option.finance, block, self._net(option.finance.case, block)) or {}) if block in self.held(option) else {}
        return self._found[key]

    def mwh(self, option: Option, block: str) -> float:
        key = (id(option), f"mwh {block}")
        if key not in self._found:
            assert option.finance is not None
            self._found[key] = energy(option.finance, block) if block in self.held(option) else 0.0
        return self._found[key]


def _said(year: int, rules: PolicyRules, asked: list[_Asked], results: list[list[Tried]], paid: dict[int, Paid | None]) -> list[Row]:
    return [{"year": year, "actor": a.case.actor, "project": a.case.name, "rank": rank, "combination": name_combination(t.wish.combination, rules.order), "mw": t.wish.mw,
             "price": t.wish.price, "outcome": t.outcome, "given_mw": t.given, "why": t.why or None}
            | ({} if (p := paid.get(id(t))) is None else {"paid": p.value, "paid_unit": p.unit})
            | (m.cells() if t.outcome == "selected" and (m := a.options[id(t.wish)].match) is not None else {})
            for a, tried in zip(asked, results, strict=True) for rank, t in enumerate(tried, start=1)]


def _mean_paid(block: str, given: list[tuple[float, Paid]]) -> Row:
    """What a policy pays by bids on average, weighted by MW; nothing where it pays its stated value."""
    mine = [(mw, p) for mw, p in given if p.block == block]
    total = sum(mw for mw, _ in mine)
    return {"paid": sum(mw * p.value for mw, p in mine) / total, "paid_unit": mine[0][1].unit} if total else {}


def _result(block: str, book: _Year, amounts: _Amounts, asked: list[_Asked], results: list[list[Tried]], chosen: list[tuple[_Asked, Tried]]) -> Row:
    """The row of ``policy_years`` of one policy."""
    rules, year = book.rules, book.year
    has = [(a, t, a.options[id(t.wish)]) for a, t in chosen if block in amounts.held(a.options[id(t.wish)])]
    wanted = [max((t.wish.mw for t in tried if t.outcome != "not_used" and block in amounts.held(a.options[id(t.wish)])), default=0.0)
              for a, tried in zip(asked, results, strict=True)]
    counts = rules.rules[block].counts or SPENDING
    new = sum(t.given * (sum(c.values()) if counts == COMMITMENT else c.get(year, 0.0)) for _, t, o in has for c in (amounts.costs(o, block),))
    stopped = dict.fromkeys(k for tried in results for t in tried for k in t.limits if k[0] == block)
    return {
        "year": year, "block": block, "applies": rules.applies(block), "requests": sum(1 for w in wanted if w), "requested_mw": sum(wanted), "selected": len(has),
        "selected_mw": sum(t.given for _, t, _ in has), "cost": new + (book.costs[block].get(year, 0.0) if counts == SPENDING else 0.0) if block in COSTED else None,
        "counts": counts if block in COSTED else None, "mwh": sum(t.given * amounts.mwh(o, block) for _, t, o in has),
        **{f"{m}_limit": book.limit(block, m) if block in rules.limited else None for m in MEASURES if m != "projects" or (block, m) in book.stated},
        "limited_by": ", ".join(m if y == year else f"{m} of {y}" for _, m, y in stopped) or None,
    }


def _carry(book: _Year, limited: list[str], years: dict[str, Row]) -> list[Row]:
    """What goes on into the next year, of the policies that carry over."""
    out = []
    for b in limited:
        if not book.rules.rules[b].carries:
            continue
        for measure, used in (("cost", years[b]["cost"]), ("mw", years[b]["selected_mw"]), ("mwh", years[b]["mwh"]), ("projects", years[b]["selected"])):
            limit = book.limit(b, measure)
            left = book.carried.get((b, measure)) if limit is None else limit - used
            if left is not None:
                out.append({"policy": book.rules.policy, "block": b, "limit": measure, "year": book.year, "left": left})
    return out


def _bid_faults(rules: PolicyRules, tables: Tables) -> list[str]:
    """What does not fit of the payment by bids and the highest bid."""
    out = []
    for b, r in rules.rules.items():
        what = " and ".join([*([f"pays {r.pays}"] if r.pays != STATED else []), *(["has a highest bid"] if r.highest is not None else [])])
        if not what:
            continue
        if r.pays != STATED and bid_for(b) is None:
            out.append(f"{RULES}: {b} of {rules.policy} {what}, and a bid has no meaning for it: it states a rate, a share or terms of a loan, not an amount of money. "
                       f"What can be paid by a bid: {', '.join(with_bids())}")
            continue
        if b not in rules.limited or r.applies == MANDATORY or r.allocation != BIDS:
            out.append(f"{RULES}: {b} of {rules.policy} {what}, but nobody bids for it. It must be automatic or chosen, with a yearly limit whose allocation is {BIDS}")
            continue
        if r.pays == STATED:
            continue
        try:
            bid_unit(tables, rules.policy, b)
        except ExchangeError as exc:
            out.append(str(exc))
    # One application states one bid. Two policies can share it only where it is the needed price of the project for both, and no amount one of them pays.
    taking = [b for b in rules.order if b in rules.by_bids and any(acting(tables, rules.policy, n) for n in blocks()[b])]
    for k, b in enumerate(taking):
        for other in taking[k + 1:]:
            if rules.most in (0, 1) or frozenset((b, other)) in rules.forbidden or not any(pays_money(tables, rules.policy, x) for x in (b, other)):
                continue
            out.append(f"{RULES}: {b} and {other} of {rules.policy} both take bids, in {unit_asked(tables, rules.policy, b)} and {unit_asked(tables, rules.policy, other)}. "
                       f"An application states one bid, which cannot be for both: do not let them go together ({PAIRS}), or share out one of them another way")
    return out


def _offer_faults(rules: PolicyRules, tables: Tables) -> list[str]:
    """What the ppa of a set leaves open."""
    rows, out = acting(tables, rules.policy, "ppa"), []
    if rows and rules.applies(PPA) == MANDATORY:
        out.append(f"{RULES}: {PPA} of {rules.policy} is mandatory, and nobody can be made to sign one. State whether it is automatic or chosen")
    there = {str(o.get("offer")) for o in tables.get(OFFERS) or []}
    for i, r in rows:
        if lost := [n for n in names_in(r.get("value")) if n not in there]:
            out.append(f"{SHEET}, row {i}: {', '.join(lost)} is not in {OFFERS}")
    return out


def faults(rules: PolicyRules, tables: Tables) -> list[str]:
    """What the rules of a set leave open: each limit needs to know how it is shared out, what it counts and whether what is left goes on, and a payment by bids what is bid."""
    out = _offer_faults(rules, tables)
    for b in rules.limited:
        r, measures = rules.rules[b], {m for (block, _), of in rules.limits.items() if block == b for m in of}
        if r.applies == MANDATORY:
            out.append(f"{RULES}: {b} of {rules.policy} has a yearly limit and is mandatory, so nobody could be refused. Make it automatic or chosen, or take the limit away")
            continue
        blank = [c for c, v in (("allocation", r.allocation), ("carry_over", r.carries), ("budget_counts", r.counts if "cost" in measures else "")) if v is None]
        if blank:
            out.append(f"{RULES}: {', '.join(blank)} of {b} in {rules.policy} is blank, and {b} has a yearly limit")
        if "projects" in measures and r.allocation == PRO_RATA:
            out.append(f"{RULES}: {b} of {rules.policy} has a limit on the number of projects, and {PRO_RATA} gives everyone a part, so no number of projects is left out. Share it out by {BIDS} or {PRIORITY}")
        if "cost" in measures and b not in COSTED:
            out.append(f"{RULES}: {b} of {rules.policy} has a limit on its cost, and what it costs is not known here: it changes a rate or a price. Limit MW or MWh")
    return out + _bid_faults(rules, tables)
