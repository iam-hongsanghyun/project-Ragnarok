"""The policy choice in the yearly step of the clock: :func:`offer` before the companies decide, :func:`settle` after, before the finance carries it out.

Both do nothing where every policy of the set is mandatory (:func:`active`).
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from typing import Any

from ..exchange import ExchangeError, Row, Tables, is_blank
from ..exchange.lookups import number, step_year
from ..exchange.policy_instruments import acting, blocks
from ..exchange.policy_reach import Reach
from ..exchange.policy_rules import (
    AWARDS,
    COMMITMENT,
    MANDATORY,
    PRIORITY,
    RULES,
    SPENDING,
    PolicyRules,
    blocks_in,
    name_combination,
)
from ..project_finance.assets import ASSETS, DECISIONS
from ..project_finance.inputs import (
    PROJECTS,
    Case,
    actors_of,
    find,
    lever,
    policy_rows,
    rows_of,
)
from ..project_finance.outlook import History
from .allocate import Limit, Request, Tried, Wish, allocate
from .options import Matcher, Option, allowed, evaluate, needs_bid, options, row_of
from .outlay import COSTED, ByYear, energy, outlay

COSTS, LEFT = "state_award_costs", "state_policy_left"
OPTIONS, REQUESTS, YEARS = "policy_options", "policy_requests", "policy_years"
#: The states of this part. They stay empty, and nobody is handed them, where it does nothing.
STATES = (AWARDS, COSTS, LEFT)
APPLY = "apply"


def _policy(step: Row) -> str:
    return "" if is_blank(step.get("policy")) else str(step["policy"])


def active(tables: Tables, step: Row) -> bool:
    """Whether some policy of the set that is switched on is not mandatory."""
    policy = _policy(step)
    if not policy:
        return False
    rules = Reach(tables).rules(policy)
    return any(acting(tables, policy, n) for b in rules.order for n in blocks()[b])


def _left(tables: Tables, project: str, most: float) -> float:
    """MW of a project that can still be built."""
    return most - sum(float(a["mw"]) for a in tables.get(ASSETS) or [] if project in (a.get("project"), a["asset"]) and a["status"] != "retired")


def offer(tables: Tables, step: Row, matcher: Matcher | None = None) -> Tables:
    """What the companies are shown: every combination each of them may choose for each project, worked out with its finance."""
    policy, year = _policy(step), step_year(step)
    rules, history, out = Reach(tables).rules(policy), History(tables), []
    for p in rows_of(tables, PROJECTS):
        left = _left(tables, str(p.row["project"]), p.number_in("max_mw", 0))
        for actor, kind in actors_of(tables, p) if left > 0 else ():
            case = Case(tables, p, actor, kind, year, policy, mw=left)
            out += [row_of(rules, case, o) for o in options(rules, case, history, str(step["start"]), matcher)]
    return {OPTIONS: out}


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

    def wish(self, combination: frozenset[str], i: int, r: Row, after: tuple[frozenset[str], ...] = (frozenset(),)) -> Wish:
        """A choice that row ``i`` of the decisions asks for, worked out for its size."""
        where, size = f"{DECISIONS}, row {i}", float(r["quantity"])
        option = evaluate(replace(self.case, mw=size), self.history, self.date, combination, self.matcher)
        if option.finance is None:
            raise ExchangeError(f"{where}: {self.case.actor} cannot have {self.case.name} with {name_combination(combination, self.rules.order)}: {option.why}")
        if is_blank(r.get("price")) and (bids := needs_bid(self.rules, combination)):
            raise ExchangeError(f"{where}: {self.case.actor}, {r['kind']} of {self.case.name}: price is blank, and {', '.join(bids)} is given to the lowest bids. "
                                f"State it in a decision of the kind {APPLY}")
        made = Wish(combination, size, {}, 0.0 if is_blank(r.get("least_mw")) else number(DECISIONS, i, r, "least_mw"),
                    None if is_blank(r.get("price")) else number(DECISIONS, i, r, "price"), after)
        self.options[id(made)] = option
        return made

    def build(self, i: int, r: Row) -> None:
        """A build that names no policies gets the automatic ones, and where one refuses it those that are then left."""
        there = Reach(self.case.tables).there(self.case.policy, self.case.subject(), self.case.year)
        self.request.wishes = [self.wish(self.rules.automatic(there), i, r)]
        self.request.more = lambda refused: self.wish(self.rules.automatic(there - refused), i, r)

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


class _Year:
    """The limits of one year and what the earlier ones left."""

    def __init__(self, tables: Tables, rules: PolicyRules, year: int) -> None:
        self.rules, self.year = rules, year
        self.costs: dict[str, ByYear] = defaultdict(lambda: defaultdict(float))
        for i, r in enumerate(tables.get(COSTS) or [], start=1):
            self.costs[str(r["block"])][int(number(COSTS, i, r, "year"))] += number(COSTS, i, r, "cost")
        self.carried = {}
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
        for measure in ("mw", "mwh", "cost"):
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

    def use(self, block: str, costs: ByYear, mwh: float, last: int) -> dict[Limit, float]:
        """What one MW uses of each cap of :meth:`caps`."""
        out: dict[Limit, float] = {}
        before = 0.0
        for block_, measure, y in self.caps(block, last):
            if measure != "cost":
                out[block_, measure, y] = 1.0 if measure == "mw" else mwh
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


def settle(tables: Tables, step: Row, decisions: list[Row], matcher: Matcher | None = None) -> Settled:
    """Share the limits of the year out among the builds and applications, and keep what each selected project gets.

    Args:
        tables: The tables of the step with the state before the decisions.
        step: The row of ``step``.
        decisions: The decisions of the step. Others than ``build`` and ``apply`` pass through.
        matcher: Finds the contracts of ``ppa``.

    Raises:
        ExchangeError: a combination that is not allowed, a missing bid or priority, or a rule that is not stated.
    """
    policy, year = _policy(step), step_year(step)
    rules = Reach(tables).rules(policy)
    if missing := faults(rules):
        raise ExchangeError(missing[0])
    asked = _requests(tables, step, rules, decisions, matcher)
    book = _Year(tables, rules, year)
    on = [b for b in rules.rules if any(acting(tables, policy, n) for n in blocks()[b])]
    limited = [b for b in on if rules.applies(b) != MANDATORY and book.limited(b)]
    amounts = _Amounts(asked)

    # As far as money can go out for what is asked now.
    last = max([year, *(a.case.start + a.case.project.whole("life_years", 1) for a in asked)])
    caps = {k: v for b in limited for k, v in book.caps(b, last).items()}

    def fill(a: _Asked, w: Wish) -> Wish:
        for b in limited:
            if b in w.combination:
                w.use.update(book.use(b, amounts.costs(a.options[id(w)], b), amounts.mwh(a.options[id(w)], b), last))
        return w

    for a in asked:
        for w in a.request.wishes:
            fill(a, w)
        if a.request.more is not None:
            a.request.more = lambda refused, a=a, more=a.request.more: fill(a, more(refused))  # type: ignore[misc]
    results = allocate([a.request for a in asked], caps, {b: str(rules.rules[b].allocation) for b in limited}, year)

    chosen = [(a, t) for a, tried in zip(asked, results, strict=True) for t in tried if t.outcome == "selected"]
    built = {(a.case.actor, a.case.name): t.given for a, t in chosen}
    out: list[Row] = []
    contracts: list[Row] = []
    for r in decisions:
        if r["kind"] not in ("build", APPLY) or float(r["quantity"]) <= 0:
            out.append(r)
    for a, t in chosen:
        kept = {k: a.row[k] for k in ("step", "actor", "subject", "place", "time", "unit", "reason") if k in a.row}
        out.append(kept | {"kind": "build", "quantity": built[a.case.actor, a.case.name]})
        match = a.options[id(t.wish)].match
        for c in match.contracts if match else ():
            contracts.append(c | ({} if is_blank(c.get("quantity")) else {"quantity": float(c["quantity"]) * t.given / t.wish.mw}))

    awards = [*(tables.get(AWARDS) or []), *({"project": a.case.name, "actor": a.case.actor, "year": year, "policy": policy,
                                              "combination": name_combination(t.wish.combination, rules.order), "mw": t.given} for a, t in chosen)]
    costs = list(tables.get(COSTS) or [])
    for a, t in chosen:
        option = a.options[id(t.wish)]
        for b in amounts.held(option):
            costs += [{"project": a.case.name, "actor": a.case.actor, "decided_year": year, "block": b, "year": y, "cost": x * t.given}
                      for y, x in sorted(amounts.costs(option, b).items())]
    years = [_result(b, book, amounts, asked, results, chosen) for b in on]
    left = _carry(book, limited, {str(r["block"]): r for r in years})
    return Settled(out, {AWARDS: awards, COSTS: costs, LEFT: left, REQUESTS: _said(year, rules, asked, results), YEARS: years}, contracts)


class _Amounts:
    """What each policy of an option pays and reaches per MW, worked out once."""

    def __init__(self, asked: Iterable[_Asked]) -> None:
        self._found: dict[tuple[int, str], Any] = {}
        self._kept = list(asked)  # so that an id stays with its option

    def held(self, option: Option) -> list[str]:
        """The policies of an option that have a row for the project, the mandatory ones among them."""
        key = (id(option), "")
        if key not in self._found:
            assert option.finance is not None
            self._found[key] = [b for b in dict.fromkeys(lever(i) for i in policy_rows(option.finance.case)) if b in blocks()]
        return self._found[key]

    def costs(self, option: Option, block: str) -> ByYear:
        """currency/MW by calendar year; empty where the option has not the policy or nobody pays."""
        key = (id(option), f"cost {block}")
        if key not in self._found:
            assert option.finance is not None
            self._found[key] = (outlay(option.finance, block) or {}) if block in self.held(option) else {}
        return self._found[key]

    def mwh(self, option: Option, block: str) -> float:
        key = (id(option), f"mwh {block}")
        if key not in self._found:
            assert option.finance is not None
            self._found[key] = energy(option.finance, block) if block in self.held(option) else 0.0
        return self._found[key]


def _said(year: int, rules: PolicyRules, asked: list[_Asked], results: list[list[Tried]]) -> list[Row]:
    return [{"year": year, "actor": a.case.actor, "project": a.case.name, "rank": rank, "combination": name_combination(t.wish.combination, rules.order), "mw": t.wish.mw,
             "price": t.wish.price, "outcome": t.outcome, "given_mw": t.given, "why": t.why or None}
            for a, tried in zip(asked, results, strict=True) for rank, t in enumerate(tried, start=1)]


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
        **{f"{m}_limit": book.limit(block, m) if block in rules.limited else None for m in ("cost", "mw", "mwh")},
        "limited_by": ", ".join(m if y == year else f"{m} of {y}" for _, m, y in stopped) or None,
    }


def _carry(book: _Year, limited: list[str], years: dict[str, Row]) -> list[Row]:
    """What goes on into the next year, of the policies that carry over."""
    out = []
    for b in limited:
        if not book.rules.rules[b].carries:
            continue
        for measure, used in (("cost", years[b]["cost"]), ("mw", years[b]["selected_mw"]), ("mwh", years[b]["mwh"])):
            limit = book.limit(b, measure)
            left = book.carried.get((b, measure)) if limit is None else limit - used
            if left is not None:
                out.append({"policy": book.rules.policy, "block": b, "limit": measure, "year": book.year, "left": left})
    return out


def faults(rules: PolicyRules) -> list[str]:
    """What the rules of a set leave open: each limit needs to know how it is shared out, what it counts and whether what is left goes on."""
    out = []
    for b in rules.limited:
        r, measures = rules.rules[b], {m for (block, _), of in rules.limits.items() if block == b for m in of}
        if r.applies == MANDATORY:
            out.append(f"{RULES}: {b} of {rules.policy} has a yearly limit and is mandatory, so nobody could be refused. Make it automatic or chosen, or take the limit away")
            continue
        blank = [c for c, v in (("allocation", r.allocation), ("carry_over", r.carries), ("budget_counts", r.counts if "cost" in measures else "")) if v is None]
        if blank:
            out.append(f"{RULES}: {', '.join(blank)} of {b} in {rules.policy} is blank, and {b} has a yearly limit")
        if "cost" in measures and b not in COSTED:
            out.append(f"{RULES}: {b} of {rules.policy} has a limit on its cost, and what it costs is not known here: it changes a rate or a price. Limit MW or MWh")
    return out
