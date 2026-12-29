r"""Whom a row of ``RAGNAROK_SimPolicies`` is for, and which of several rows holds: the one rule that the finance, the dispatch, the contracts and the
baselines use, and that the screen and the MCP tools show.

A row names a target (``applies_to``), optionally regions (``region``, blank = everywhere) and names it does not hold for (``leave_out``). Names in one cell
have commas between them.

Algorithm:
    Of the rows of an instrument that are on, hold in the year, name the subject, lie in its region and do not leave it out, the narrowest holds:

    $$ r^* = \arg\min_r\ (n(r),\ g(r)), \qquad n = 1..6 \text{ for plant, project, actor, type, carrier, all}, \qquad g = 0 \text{ with a region, else } 1 $$
    ASCII: the target decides first (plant, project, actor, type, carrier, all); at the same target a row with a region goes before one without

    A row with a ``priority`` goes before all without one, the smallest number first, so :math:`(n, g)` decides only among equals: :math:`\arg\min_r (k(r), n(r), g(r))`
    with :math:`k` the priority, :math:`\infty` where it is blank.
    ASCII: argmin over r of (priority, n, g), a blank priority last

    Two rows with the same :math:`(k, n, g)` stop the calculation. A list of one region is not narrower than a list of two.

    Where the set says that a policy is not mandatory (:mod:`.policy_rules`), its row holds only for who has the policy: a plant that was selected with it, or,
    where nothing was selected, who gets it automatically.

A region is a value of the columns of ``buses`` that the market names for its own regions (``pasa_region_column``, ``reserve.regionColumn``). Where it names
none, every bus is a region, as in PASA.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from functools import cached_property

from backend.app.exchange import Row, Tables
from backend.app.hook_registry.table import use

from .policy_bids import Paid, paid_of
from .policy_instruments import SHEET, acting, blocks, cell, entries
from .policy_rules import MANDATORY, PolicyRules, awards, rules_of

OUTSIDE = use("exchange.OUTSIDE")
ExchangeError = use("exchange.ExchangeError")
is_blank = use("exchange.is_blank")
PLANT_SHEETS = use("exchange.PLANT_SHEETS")
deciding = use("exchange.deciding")
name_of = use("exchange.name_of")
names_in = use("exchange.names_in")
number = use("exchange.number")
types = use("exchange.types")

#: From narrow to wide: what ``applies_to`` of a row can name.
PLACES = ("plant", "project", "actor", "type", "carrier", "all")
#: Names of ``RAGNAROK_SimMarket`` whose value is a column of ``buses`` with regions.
REGION_COLUMNS = ("pasa_region_column", "reserve.regionColumn")
MARKET, PROJECTS = "RAGNAROK_SimMarket", "RAGNAROK_SimProjects"
OPENING_ASSETS = "RAGNAROK_Sim_state_assets"


def chooses(tables: Tables, policy: object) -> bool:
    """Whether some policy of the set that is switched on is not mandatory."""
    name = name_of(policy)
    return bool(name) and any(acting(tables, name, n) for b in rules_of(tables, name).order for n in blocks()[b])


def applicants(tables: Tables) -> set[str]:
    """The actors whose rule decides ``apply``: they choose among the combinations of policies also where there is but one."""
    return set(deciding(tables, "LT", "apply"))


@dataclass(frozen=True)
class Subject:
    """What a row can be for: a candidate project (no ``name``), or a plant that stands, with the ``project`` it was built from."""

    name: str = ""
    project: str = ""
    actor: str = ""
    type: str = ""
    carrier: str = ""
    bus: str = ""
    other_bus: str = ""  # the far end of a line

    def place(self, target: str) -> int | None:
        """Where ``target`` comes among :data:`PLACES`; ``None``: it is not this one."""
        mine = (self.name, self.project, self.actor, self.type, self.carrier, "all")
        return next((i for i, n in enumerate(mine) if n and n == target), None)

    def __str__(self) -> str:
        return self.name or self.project


@dataclass(frozen=True)
class Fit:
    """A row that is for a subject. ``order``: how narrow it is, the narrowest first."""

    order: tuple[int, int]
    number: int
    row: Row

    @property
    def place(self) -> str:
        return PLACES[self.order[0]]

    @property
    def rank(self) -> tuple[float, int, int]:
        """What decides which of several rows holds, the least first: its priority, then how narrow it is."""
        return number(SHEET, self.number, self.row, "priority", blank=float("inf")), *self.order


class Reach:
    """The rule for the rows of one project. ``tables`` needs ``buses`` and ``RAGNAROK_SimMarket`` only where a row has a region."""

    def __init__(self, tables: Tables) -> None:
        self._tables = tables
        self._rules: dict[str, PolicyRules] = {}
        self._taken: dict[tuple[str, Subject, int], frozenset[str]] = {}
        self._awards: dict[str, dict[str, frozenset[str]]] = {}
        self._paid: dict[str, dict[str, Paid]] = {}

    def rules(self, policy: object) -> PolicyRules:
        """How the policies of a set apply."""
        name = name_of(policy)
        if name not in self._rules:
            self._rules[name] = rules_of(self._tables, name)
        return self._rules[name]

    @cached_property
    def _decisions(self) -> dict[str, tuple[str, str, int]]:
        """Plant -> the project, actor and year of the decision it was built by, where they are known."""
        return {name_of(a["asset"]): (name_of(a.get("project")) or name_of(a["asset"]), name_of(a.get("actor")), int(float(a["decided_year"])))
                for a in self._tables.get("state_assets") or [] if not is_blank(a.get("decided_year"))}

    def _selected(self, policy: str) -> dict[str, frozenset[str]]:
        """Plant -> what it was selected with, for the plants a run built under the rules."""
        if policy not in self._awards:
            given = awards(self._tables, policy)
            self._awards[policy] = {n: given[k] for n, k in self._decisions.items() if k in given} if given else {}
        return self._awards[policy]

    def paid(self, policy: object, plant: str, block: str) -> float | None:
        """What a policy pays a plant by the bid it was selected with; ``None``: the stated value."""
        name = name_of(policy)
        if name not in self._paid:
            given = paid_of(self._tables, name)
            self._paid[name] = {n: given[k] for n, k in self._decisions.items() if k in given} if given else {}
        found = self._paid[name].get(plant)
        return found.value if found is not None and found.block == block else None

    def there(self, policy: str, s: Subject, year: int) -> frozenset[str]:
        """The policies that are not mandatory and that have a row for a subject in a year, whether or not it gets them."""
        out = set()
        for block in self.rules(policy).order:
            names = [n for n in blocks()[block] if not s.name or entries()[n].get("plants")]
            if any(self.fits(acting(self._tables, policy, n), s, year) for n in names):
                out.add(block)
        return frozenset(out)

    def taken(self, policy: str, s: Subject, year: int) -> frozenset[str]:
        """The policies that are not mandatory and that a subject has: what it was selected with, or else what it gets automatically."""
        key = (policy, s, year)
        if key not in self._taken:
            selected = self._selected(policy).get(s.name) if s.name else None
            self._taken[key] = self.rules(policy).automatic(self.there(policy, s, year)) if selected is None else selected
        return self._taken[key]

    def has(self, row: Row, s: Subject, year: int) -> bool:
        """Whether the policy of a row is mandatory, or one the subject has."""
        block, policy = entries().get(name_of(row.get("instrument")), {}).get("block", ""), name_of(row.get("policy"))
        return self.rules(policy).applies(block) == MANDATORY or block in self.taken(policy, s, year)

    def sheet(self, name: str) -> list[Row]:
        """The rows of a sheet the rule reads."""
        return self._tables.get(name) or []

    @cached_property
    def columns(self) -> tuple[str, ...]:
        """The columns of ``buses`` with regions; none: every bus is one."""
        return tuple(dict.fromkeys(name_of(r.get("value")) for r in self._tables.get(MARKET) or [] if r.get("name") in REGION_COLUMNS and not is_blank(r.get("value"))))

    @cached_property
    def regions(self) -> dict[str, frozenset[str] | None]:
        """Region -> its buses, in the order of the sheet; ``None``: two columns use the name for different buses."""
        out: dict[str, frozenset[str] | None] = {}
        for column in self.columns or ("name",):
            found: dict[str, set[str]] = {}
            for b in self._tables.get("buses") or []:
                if region := name_of(b.get(column)):
                    found.setdefault(region, set()).add(name_of(b.get("name")))
            for region, buses in found.items():
                out[region] = frozenset(buses) if out.get(region, buses) == buses else None
        return out

    @property
    def hint(self) -> str | None:
        """What to fill in, and where, for regions wider than a bus."""
        if not self._tables.get("buses"):
            return "The sheet buses has no rows, so there is no region to choose."
        if not self.columns:
            return (f"No column of regions is stated, so every bus is a region. For wider ones fill a column of the sheet buses with the region of each bus, and name that "
                    f"column in {MARKET} (Market rules) under {REGION_COLUMNS[0]}.")
        empty = [c for c in self.columns if all(is_blank(b.get(c)) for b in self._tables["buses"])]
        return f"The sheet buses has no values in {', '.join(empty)}, which {MARKET} names as a column of regions. Fill it with the region of each bus." if empty else None

    def buses(self, names: Iterable[str], where: str) -> frozenset[str]:
        """The buses of regions; a name that is none is refused."""
        out: frozenset[str] = frozenset()
        for n in names:
            if n not in self.regions:
                kind = f"no value of {', '.join(self.columns)} in buses" if self.columns else "no bus, and no column of regions is stated"
                raise ExchangeError(f"{where}: region {n!r} is {kind}; there are {', '.join(self.regions) or 'none'}")
            mine = self.regions[n]
            if mine is None:
                raise ExchangeError(f"{where}: region {n!r} stands for different buses in {' and '.join(self.columns)}. Use different names")
            out |= mine
        return out

    def order(self, i: int, row: Row, s: Subject) -> tuple[int, int] | None:
        """How narrow a row is for a subject, whether or not it leaves it out; ``None``: it is not for it."""
        at = s.place(name_of(row.get("applies_to")))
        if at is None:
            return None
        regions = names_in(row.get("region"))
        if not regions:
            return at, 1
        return (at, 0) if self.buses(regions, f"{SHEET}, row {i}") & {s.bus, s.other_bus} - {""} else None

    def fits(self, rows: Iterable[tuple[int, Row]], s: Subject, year: int) -> list[Fit]:
        """The rows (of one instrument) that are for a subject in a year, the one that holds first."""
        out = [Fit(order, i, r) for i, r in rows if holds_in(i, r, year) and not leaves_out(r, s) and (order := self.order(i, r, s))]
        return sorted(out, key=lambda f: f.rank)

    def winner(self, rows: Iterable[tuple[int, Row]], s: Subject, year: int) -> Fit | None:
        """The row that holds, if its policy is mandatory or the subject has it."""
        first = self.first(rows, s, year)
        return first if first is not None and self.has(first.row, s, year) else None

    def first(self, rows: Iterable[tuple[int, Row]], s: Subject, year: int) -> Fit | None:
        """The narrowest row for a subject, whether or not it has the policy. Two that are equally narrow are refused."""
        fits = self.fits(rows, s, year)
        if len(fits) > 1 and fits[0].rank == fits[1].rank:
            a, b = fits[:2]
            place = f"{b.row['applies_to']}{' in its region' if b.order[1] == 0 else ''}"
            raise ExchangeError(f"{SHEET}, row {b.number}: says the same as row {a.number}: both are {b.row.get('instrument')} for {place}, and {s} is in both in {year}. "
                                "Give one another target, region or years, leave it out of one, state which goes first (priority), or switch one off")
        return fits[0] if fits else None


def leaves_out(row: Row, s: Subject) -> bool:
    """Whether a row leaves a subject out: by its name, or by the project it was built from."""
    return any(n in (s.name, s.project) for n in names_in(row.get("leave_out")))


def holds_in(i: int, row: Row, year: int) -> bool:
    """Whether ``year`` is in the years of a row; a blank one is no bound."""
    return number(SHEET, i, row, "from_year", blank=year) <= year <= number(SHEET, i, row, "to_year", blank=year)


def stands(tables: Tables) -> Iterator[tuple[str, str, Row]]:
    """``(name, component sheet, row)`` of every plant that stands: those of the opening state, or of the component sheets. A link is one where it has an owner."""
    opening = [r for r in tables.get(OPENING_ASSETS) or [] if not is_blank(r.get("asset"))]
    if opening:
        yield from ((name_of(r["asset"]), name_of(r.get("component")), r) for r in opening if r.get("status") != "retired" and r.get("component") in (*PLANT_SHEETS, "links"))
        return
    for sheet in (*PLANT_SHEETS, "links"):
        for r in tables.get(sheet) or []:
            if (name := name_of(r.get("name"))) and (sheet != "links" or not is_blank(r.get("owner"))):
                yield name, sheet, r


def standing(tables: Tables) -> list[tuple[Subject, str, int | None]]:
    """Every plant that stands as a subject, its component sheet, and the year it was decided where it is known."""
    kinds, projects = types(tables), {name_of(r.get("project")): r for r in tables.get(PROJECTS) or []}
    rows = {sheet: {name_of(r.get("name")): r for r in tables.get(sheet) or []} for sheet in (*PLANT_SHEETS, "links")}
    out = []
    for name, sheet, r in stands(tables):
        project = name_of(r.get("project")) or name
        known = rows.get(sheet, {}).get(name) or projects.get(project) or {}
        actor = name_of(r.get("actor")) or name_of(known.get("owner"))
        bus = known.get("bus") if not is_blank(known.get("bus")) else known.get("bus1")
        out.append((Subject(name, project if project in projects else "", actor, name_of(kinds.get(actor)), name_of(known.get("carrier")), name_of(bus)), sheet,
                    None if is_blank(r.get("decided_year")) else int(float(r["decided_year"]))))
    return out


def year_for(instrument: str, decided: int | None, year: int) -> int:
    """The year that counts for a plant that stands: what was part of the decision (a contract, certificates) goes by its year where that is known, all else by the year of operation."""
    return decided if decided is not None and entries().get(instrument, {}).get("plant_year") == "decided" else year


class Certificates:
    """What the certificates of a policy (block ``rec_income``) pay and who pays them, by the same rule as every other instrument."""

    def __init__(self, tables: Tables, policy: object) -> None:
        self._rows = {n: rows for n in blocks()["rec_income"] if (rows := acting(tables, policy, n))}
        self._reach, self._payers, self._policy = Reach(tables), {*types(tables), OUTSIDE}, policy

    def __bool__(self) -> bool:
        return bool(self._rows)

    def held(self, s: Subject, year: int) -> dict[str, Fit]:
        """The rows that hold for a subject in a year; none: it earns no certificates."""
        return {n: f for n, rows in self._rows.items() if (f := self._reach.winner(rows, s, year))}

    def fault(self, held: dict[str, Fit]) -> str | None:
        """What keeps the rows from being paid: a missing part, or a value that cannot be."""
        if not held:
            return None
        first = next(iter(held.values()))
        where = f"{SHEET}, row {first.number} ({first.row['instrument']})"
        if missing := [n for n in blocks()["rec_income"] if n not in held]:
            return f"{where}: no row of {', '.join(missing)} goes with it." + (" State who pays for the certificates: an actor, or outside" if "rec_payer" in missing else "")
        for name, f in held.items():
            try:
                value = cell(name, f.row.get("value"), str(f.row.get("unit")))
            except ValueError as exc:
                return f"{SHEET}, row {f.number}: {exc}"
            if name == "rec_payer" and value not in self._payers:
                return f"{SHEET}, row {f.number}: rec_payer {value!r} is not in RAGNAROK_SimActors, and is not outside"
        return None

    def of(self, s: Subject, year: int) -> tuple[float, str] | None:
        """Income per MWh (weight x price, currency/MWh) and its payer; ``None``: the policy has none for it."""
        held = self.held(s, year)
        if why := self.fault(held):
            raise ExchangeError(f"{why} ({s})")
        if not held:
            return None
        paid = self._reach.paid(self._policy, s.name, "rec_income")
        price = float(held["rec_price"].row["value"]) if paid is None else paid
        return price * float(held["rec_weight"].row["value"]), name_of(held["rec_payer"].row["value"])


def acts_on(instrument: str, sheet: str) -> bool:
    """Whether an instrument acts on a standing plant of a component sheet. Most act only when something is built or financed."""
    return sheet in entries().get(instrument, {}).get("plants", ())


def not_on_plants(instrument: str, plant: str) -> str:
    """Why an instrument is not for a plant that stands, and which are."""
    able = ", ".join(n for n, e in entries().items() if e.get("plants"))
    return f"{instrument} acts only when something is built or financed, so it does not reach {plant}, which already stands. What can: {able}"


def faults(tables: Tables, rows: Iterable[tuple[int, Row]]) -> dict[int, str]:
    """Row -> what is wrong with whom it is for: a region or a left-out name that is not there, or a standing plant the instrument does not act on."""
    reach, plants = Reach(tables), {n: sheet for n, sheet, _ in stands(tables)}
    projects = {name_of(r.get("project")) for r in tables.get(PROJECTS) or []}
    others = {"all", *projects, *(name_of(r.get(k)) for r in tables.get("RAGNAROK_SimActors") or [] for k in ("actor", "type")),
              *(name_of(r.get("carrier")) for sheet in (PROJECTS, *PLANT_SHEETS) for r in tables.get(sheet) or [])}
    out: dict[int, str] = {}
    for i, r in rows:
        where = f"{SHEET}, row {i}"
        try:
            reach.buses(names_in(r.get("region")), where)
        except ExchangeError as exc:
            out[i] = str(exc)
            continue
        if lost := [n for n in names_in(r.get("leave_out")) if n not in projects and n not in plants]:
            out[i] = f"{where}: leave_out names {', '.join(lost)}, which is no project and no plant"
            continue
        whom, instrument = name_of(r.get("applies_to")), name_of(r.get("instrument"))
        if whom in plants and whom not in others and instrument in entries() and not acts_on(instrument, plants[whom]):
            out[i] = f"{where}: {not_on_plants(instrument, whom)}"
    return out


def idle(tables: Tables, rows: Iterable[tuple[int, Row]]) -> list[str]:
    """Rows that are on and act on nothing: an instrument no part reads, or a target that is no name of the project."""
    reach, plants = Reach(tables), standing(tables)
    known = {"all", *(n for s, _, _ in plants for n in (s.name, s.project, s.actor, s.type, s.carrier)),
             *(name_of(r.get("project")) for r in reach.sheet(PROJECTS)), *(name_of(r.get("carrier")) for r in reach.sheet(PROJECTS)),
             *(name_of(r.get(k)) for r in reach.sheet("RAGNAROK_SimActors") for k in ("actor", "type")), *(name_of(r.get("line")) for r in reach.sheet("RAGNAROK_SimLines"))}
    unowned = {name_of(r.get("name")) for r in reach.sheet("links") if is_blank(r.get("owner"))}
    out = []
    for i, r in rows:
        name, whom = name_of(r.get("instrument")), name_of(r.get("applies_to"))
        if name not in entries():
            out.append(f"{SHEET}, row {i}: no part reads the instrument {name!r}, so the row changes nothing")
        elif whom in unowned and whom not in known:
            out.append(f"{SHEET}, row {i}: applies_to {whom!r} is a link without an owner. A link is a plant a policy can reach only where links.owner names its company, so the row changes nothing")
        elif whom not in known:
            out.append(f"{SHEET}, row {i}: applies_to {whom!r} names nothing of the project, so the row changes nothing")
    return out


def ties(tables: Tables, policy: object, year: int) -> list[str]:
    """Rows of a policy that are equally narrow for a plant that stands, each pair once."""
    reach, out = Reach(tables), {}
    for instrument in (n for n, e in entries().items() if e.get("plants")):
        rows = acting(tables, policy, instrument)
        for s, sheet, decided in standing(tables) if len(rows) > 1 else ():
            if not acts_on(instrument, sheet):
                continue
            fits = reach.fits(rows, s, year_for(instrument, decided, year))
            if len(fits) > 1 and fits[0].rank == fits[1].rank and (pair := (fits[0].number, fits[1].number)) not in out:
                try:
                    reach.winner(rows, s, year_for(instrument, decided, year))
                except ExchangeError as exc:
                    out[pair] = str(exc)
    return list(out.values())
