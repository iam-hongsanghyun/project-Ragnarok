r"""How each policy of a set applies, which go together, how many a project may have, and what a year may take: sheets the user fills, with no value of its own.

A policy is a block of ``policy_instruments.json`` (``guarantee`` with all its parts). Without a row it is ``mandatory``, and where every one is mandatory
nothing here has an effect.

Algorithm:
    Automatic policies are taken one after another in the order of the list, each one that goes with all taken before while there are fewer than the most:

    $$ A_0 = \emptyset, \qquad A_i = A_{i-1} \cup \{b_i\} \text{ if } |A_{i-1}| < K \text{ and } (a, b_i) \notin F\ \forall a \in A_{i-1}, \text{ else } A_{i-1} $$
    ASCII: go down the list; take b if fewer than K are taken and no pair (a, b) with a taken one is forbidden

    A company may add chosen ones to them: every set :math:`A \cup C` with :math:`|A \cup C| \le K` and no forbidden pair is a combination.

    Where a pair says that one policy needs another, a combination loses the policies that lack theirs:

    $$ S \leftarrow S \setminus \{a : (a, b) \in N,\ b \notin S\} \text{ until nothing changes} $$
    ASCII: take out every a with a pair "a needs b" and no b; repeat

    Symbols: N the pairs of a policy and one it needs; b_i the i-th automatic policy that is for the project; K the most policies [-]; F the forbidden pairs. Mandatory ones are in neither count nor pairs.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable
from dataclasses import dataclass, field

from backend.app.exchange import Row, Tables
from backend.app.hook_registry.table import use

from .policy_instruments import blocks, pays_lines

ExchangeError = use("exchange.ExchangeError")
is_blank = use("exchange.is_blank")
number = use("exchange.number")
NO = use("exchange.NO")
YES = use("exchange.YES")

RULES, PAIRS, LIMITS = "RAGNAROK_SimPolicyRules", "RAGNAROK_SimPolicyPairs", "RAGNAROK_SimPolicyLimits"
AWARDS = "state_awards"
MANDATORY, AUTOMATIC, CHOSEN = MODES = ("mandatory", "automatic", "chosen")
BIDS, PRIORITY, PRO_RATA = ALLOCATIONS = ("bids", "priority", "pro_rata")
SPENDING, COMMITMENT = COUNTS = ("spending", "commitment")
#: What a project selected by its bid is paid: the stated value, its own bid, or the bid of the last selected.
STATED, OWN_BID, LAST_BID = PAYS = ("stated", "own_bid", "last_bid")
#: What a yearly limit can be on, with its unit.
MEASURES = {"cost": "currency", "mw": "MW", "mwh": "MWh", "projects": "-"}
#: What a limit on cost counts: money that goes out, or that less what comes back.
GROSS, NET = BASES = ("gross", "net")
#: Of a pair: the two do not go together, or the first is only had with the second.
APART, NEEDS = RELATIONS = ("apart", "needs")
#: ``block`` of the row that holds for the set as a whole.
WHOLE = "all"
NONE, JOIN = "none", " + "
#: Policies that can refuse a project without a limit, because a partner has to be found first.
MATCHED = ("ppa",)


def name_combination(taken: Collection[str], order: Iterable[str]) -> str:
    """A combination in words: its policies in the order of the list, or ``none``."""
    return JOIN.join(b for b in order if b in taken) or NONE


def blocks_in(text: object) -> frozenset[str]:
    """The policies in the name of a combination, in whatever order they are written."""
    names = [n.strip() for n in ("" if is_blank(text) else str(text)).split(JOIN.strip()) if n.strip()]
    return frozenset() if names in ([], [NONE]) else frozenset(names)


@dataclass(frozen=True)
class Rule:
    """How one policy applies. A blank ``allocation``, ``counts`` or ``carries`` is not stated."""

    block: str
    applies: str = MANDATORY
    allocation: str | None = None
    counts: str | None = None
    carries: bool | None = None
    pays: str = STATED
    #: The highest bid allowed; ``None`` = no such bound.
    highest: float | None = None
    #: What a seller who weighs a ppa expects from it where it is paid by a bid (currency/MW); ``None`` = 0.
    fallback: float | None = None
    #: What a limit on cost counts; ``gross`` or ``net``.
    basis: str = GROSS


@dataclass(frozen=True)
class PolicyRules:
    """The rules of one policy set."""

    policy: str
    #: Every policy the program knows, in the order of the list.
    rules: dict[str, Rule]
    #: The most policies of a project; ``None`` = no limit.
    most: int | None = None
    forbidden: frozenset[frozenset[str]] = frozenset()
    #: ``(a, b)``: ``a`` is only had with ``b``.
    needs: frozenset[tuple[str, str]] = frozenset()
    #: ``(policy, year)`` -> measure -> limit; the year ``None`` holds for every year without a row of its own.
    limits: dict[tuple[str, int | None], dict[str, float]] = field(default_factory=dict)

    @property
    def order(self) -> list[str]:
        """The policies that are not mandatory, in the order of the list."""
        return [b for b, r in self.rules.items() if r.applies != MANDATORY]

    @property
    def active(self) -> bool:
        """Whether anything is not mandatory. If not, all is as without these sheets."""
        return bool(self.order)

    def applies(self, block: str) -> str:
        return self.rules[block].applies if block in self.rules else MANDATORY

    def limit(self, block: str, year: int) -> dict[str, float]:
        """The limits of a policy in a year, by measure; one that is not there does not limit."""
        return self.limits.get((block, year), self.limits.get((block, None), {}))

    @property
    def limited(self) -> list[str]:
        """The policies with a limit in some year."""
        there = {b for (b, _), of in self.limits.items() if of}
        return [b for b in self.rules if b in there]

    @property
    def by_bids(self) -> list[str]:
        """The policies with a limit that is given to the lowest bids."""
        return [b for b in self.limited if self.rules[b].allocation == BIDS]

    def fits(self, taken: Collection[str], block: str) -> bool:
        """Whether one more policy goes with those that are taken."""
        return (self.most is None or len(taken) < self.most) and not any(frozenset((t, block)) in self.forbidden for t in taken)

    def complete(self, taken: Collection[str]) -> frozenset[str]:
        """What is left of some policies without those that lack one they need. A mandatory policy is always there."""
        out = frozenset(taken)
        while lacking := {a for a, b in self.needs if a in out and b not in out and self.applies(b) != MANDATORY}:
            out -= lacking
        return out

    def _greedy(self, there: Collection[str]) -> frozenset[str]:
        """The automatic policies one after another, before those are left out that lack one they need."""
        out: set[str] = set()
        for b in self.order:
            if b in there and self.applies(b) == AUTOMATIC and self.fits(out, b):
                out.add(b)
        return frozenset(out)

    def automatic(self, there: Collection[str]) -> frozenset[str]:
        """What a project gets without asking, of the policies that are for it."""
        return self.complete(self._greedy(there))

    def combinations(self, there: Collection[str]) -> list[frozenset[str]]:
        """Every combination a company may ask for: the automatic ones, and any chosen ones that go with them and with each other. Fewest policies first."""
        found = level = [self._greedy(there)]
        options = [b for b in self.order if b in there and self.applies(b) == CHOSEN]
        while level:
            level = list(dict.fromkeys(s | {b} for s in level for b in options if b not in s and self.fits(s, b)))
            found = found + level
        return list(dict.fromkeys(map(self.complete, found)))

    def after_refusals(self, there: Collection[str]) -> list[tuple[frozenset[str], frozenset[str]]]:
        """``(refused, combination)``: the combinations, and those that open when automatic policies refused it, by a limit or for want of a partner."""
        out: list[tuple[frozenset[str], frozenset[str]]] = []
        done, wait = set(), [frozenset[str]()]
        while wait:
            refused = wait.pop(0)
            if refused in done:
                continue
            done.add(refused)
            left = frozenset(there) - refused
            out += [(refused, c) for c in self.combinations(left)]
            wait += [refused | {b} for b in self.order if b in self.automatic(left) and (b in self.limited or b in MATCHED)]
        return out


def _least_0(sheet: str, i: int, row: Row, column: str) -> float:
    value = number(sheet, i, row, column)
    if value < 0:
        raise ExchangeError(f"{sheet}, row {i}: {column} is {value:g}; it must be at least 0")
    return value


def _word(sheet: str, i: int, row: Row, column: str, allowed: Collection[str]) -> str | None:
    if is_blank(row.get(column)):
        return None
    said = str(row[column]).strip().lower()
    if said not in allowed:
        raise ExchangeError(f"{sheet}, row {i}: {column} is {row[column]!r}; it can be {', '.join(allowed)}")
    return said


def _block(sheet: str, i: int, row: Row, column: str = "block") -> str:
    name = "" if is_blank(row.get(column)) else str(row[column]).strip()
    if name not in blocks():
        raise ExchangeError(f"{sheet}, row {i}: {column} is {name!r}, which is no policy; there are {', '.join(blocks())}")
    return name


def _of(tables: Tables, sheet: str, policy: str) -> list[tuple[int, Row]]:
    return [(i, r) for i, r in enumerate(tables.get(sheet) or [], start=1) if policy and str(r.get("policy")) == policy]


def rules_of(tables: Tables, policy: object) -> PolicyRules:
    """The rules of a policy set. Without rows every policy is mandatory.

    Raises:
        ExchangeError: a word, a number or a policy that is not known, or a policy stated twice.
    """
    name = "" if is_blank(policy) else str(policy)
    rows, most = {}, None
    for i, r in _of(tables, RULES, name):
        if str(r.get("block")).strip() == WHOLE:
            if not is_blank(r.get("max_policies")):
                value = _least_0(RULES, i, r, "max_policies")
                if value != int(value):
                    raise ExchangeError(f"{RULES}, row {i}: max_policies is {value:g}, not a whole number")
                most = int(value)
            continue
        block = _block(RULES, i, r)
        if block in rows:
            raise ExchangeError(f"{RULES}, row {i}: same policy and block as row {rows[block][0]}")
        if pays_lines(block) and (_word(RULES, i, r, "applies", MODES) or MANDATORY) != MANDATORY:
            raise ExchangeError(f"{RULES}, row {i}: applies is {r['applies']!r}, and {block} is for lines: their owners do not choose among policies, so it can only be {MANDATORY}")
        rows[block] = (i, r)

    def place(block: str) -> tuple[float, int]:
        i, r = rows.get(block, (0, {}))
        return number(RULES, i, r, "order", blank=float("inf")), list(blocks()).index(block)

    rules = {}
    for block in sorted(blocks(), key=place):
        i, r = rows.get(block, (0, {}))
        carries = _word(RULES, i, r, "carry_over", (*YES, *NO))
        rules[block] = Rule(block, _word(RULES, i, r, "applies", MODES) or MANDATORY, _word(RULES, i, r, "allocation", ALLOCATIONS),
                            _word(RULES, i, r, "budget_counts", COUNTS), None if carries is None else carries in YES,
                            _word(RULES, i, r, "pays", PAYS) or STATED, None if is_blank(r.get("highest_bid")) else number(RULES, i, r, "highest_bid"),
                            None if is_blank(r.get("fallback_worth")) else number(RULES, i, r, "fallback_worth"), _word(RULES, i, r, "cost_basis", BASES) or GROSS)
    pairs, needs = set(), set()
    for i, r in _of(tables, PAIRS, name):
        a, b = _block(PAIRS, i, r, "first"), _block(PAIRS, i, r, "second")
        if a == b:
            raise ExchangeError(f"{PAIRS}, row {i}: first and second are both {a}")
        if _word(PAIRS, i, r, "relation", RELATIONS) == NEEDS:
            needs.add((a, b))
        else:
            pairs.add(frozenset((a, b)))
    limits: dict[tuple[str, int | None], dict[str, float]] = {}
    for i, r in _of(tables, LIMITS, name):
        year = None if is_blank(r.get("year")) else int(number(LIMITS, i, r, "year"))
        key = _block(LIMITS, i, r), year
        if key in limits:
            raise ExchangeError(f"{LIMITS}, row {i}: {key[0]} has two rows for {'every year' if year is None else year}")
        limits[key] = {m: _least_0(LIMITS, i, r, m) for m in MEASURES if not is_blank(r.get(m))}
    return PolicyRules(name, rules, most, frozenset(pairs), frozenset(needs), limits)


def awards(tables: Tables, policy: object) -> dict[tuple[str, str, int], frozenset[str]]:
    """``(project, actor, year of the decision)`` -> the policies a project was selected with under this set."""
    return {(str(r["project"]), str(r["actor"]), int(r["year"])): blocks_in(r["combination"]) for r in tables.get(AWARDS) or [] if str(r.get("policy")) == str(policy)}
