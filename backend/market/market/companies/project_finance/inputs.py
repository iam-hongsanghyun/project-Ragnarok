"""Reads the finance of one project from the exchanged tables. A missing value stops with table, row and column."""

from __future__ import annotations

import math
from collections.abc import Collection, Iterable
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from backend.app.exchange import ExchangeError, Tables
from backend.app.exchange.lookups import Cells
from backend.app.hook_registry.table import use
from backend.market.policy.carbon.carbon import Carbon
from backend.market.policy.carbon.carbon import Terms as CarbonTerms
from backend.market.policy.support.policy_reach import Reach, Subject

from .cashflow import Loan, Terms
from .risk import EquityRisk, Rate, Risk, Volatility

OUTSIDE = use("exchange.OUTSIDE")
check = use("exchange.check")
name_of = use("exchange.name_of")
rows_of = use("exchange.rows_of")
BLOCK = use("carbon.BLOCK")
FLOOR = use("carbon.FLOOR")
PRICE = use("carbon.PRICE")
TO = use("carbon.TO")
price_in = use("contracts_market.price_in")
rank = use("contracts_market.rank")
terms_of = use("contracts_market.read")
acting = use("support.acting")
blocks = use("support.blocks")
closed_contracts = use("support.closed_contracts")
entries = use("support.entries")
entry = use("support.entry")
for_lines = use("support.for_lines")
limits = use("support.limits")
needed = use("support.needed")
rows_of_set = use("support.rows_of_set")
unit_of = use("support.unit_of")
Certificates = use("support.Certificates")
acts_on = use("support.acts_on")
standing = use("support.standing")
year_for = use("support.year_for")
MANDATORY = use("support.MANDATORY")

if TYPE_CHECKING:
    from .outlook import History

ACTORS, PROJECTS, FINANCE = "RAGNAROK_SimActors", "RAGNAROK_SimProjects", "RAGNAROK_SimFinance"
CONTRACTS, POLICIES, MARKET = "RAGNAROK_SimContracts", "RAGNAROK_SimPolicies", "RAGNAROK_SimMarket"
OUTLOOKS, OUTLOOK_VALUES, OUTLOOK_DAYS = "RAGNAROK_SimOutlooks", "RAGNAROK_SimOutlookValues", "RAGNAROK_SimOutlookDays"
LIMITS = "RAGNAROK_SimBuildLimits"
LINES = "RAGNAROK_SimLines"
READS = (ACTORS, PROJECTS, FINANCE, CONTRACTS, POLICIES, MARKET, OUTLOOKS, OUTLOOK_VALUES, LIMITS, LINES)
#: Component sheets of the grid. Their rows in ``state_assets`` are no plants.
GRID = ("lines", "links", "transformers")
HOURS = 8760.0


def lever(instrument: str) -> str:
    """The policy instrument a row belongs to: ``policy_loan_rate`` is a part of ``policy_loan``."""
    return entries()[instrument]["block"] if instrument in entries() else instrument


class TooMuch(ExchangeError):
    """A grant is more than what it is for."""


def find(tables: Tables, name: str, key: str, value: Any, asked_by: str) -> Cells:
    for c in rows_of(tables, name):
        if c.has(key) and str(c.row[key]) == str(value):
            return c
    raise ExchangeError(f"{name}: no row with {key} {value!r}, which {asked_by} names")


def check_inputs(tables: Tables, more: Iterable[str] = ()) -> None:
    """Every input table this part reads follows its definition."""
    for name in (*READS, *more):
        check(name, tables.get(name) or [])


def in_years(c: Cells, year: int) -> bool:
    return c.optional("from_year", year) <= year <= c.optional("to_year", year)


def narrowest(rows: list[Cells], names: list[Collection[str]]) -> Cells | None:
    """The row whose ``applies_to`` comes first in ``names``; two at the same place are refused."""
    for place in names:
        fit = [c for c in rows if str(c.row["applies_to"]) in place]
        if len(fit) > 1:
            raise fit[1].stop(f"says the same as row {fit[0].number}: both are for {fit[1].row['applies_to']}")
        if fit:
            return fit[0]
    return None


@dataclass(frozen=True)
class Case:
    """One project seen by one actor who would decide in ``year`` under ``policy``."""

    tables: Tables
    project: Cells
    actor: str
    actor_type: str
    year: int
    policy: str = ""
    #: Only these instruments of the policy act; ``None`` = all.
    levers: frozenset[str] | None = None
    #: The policy that holds for all other instruments when ``levers`` is given; blank = none.
    against: str = ""
    #: Capacity it would have; blank = ``max_mw``. It matters for contracts of a stated quantity.
    mw: float | None = None
    #: The policies it has besides the mandatory ones, where the set says how each applies; ``None`` = those it gets automatically.
    taken: frozenset[str] | None = None
    #: The year it was selected in, whose rows it keeps for ``taken``; ``None`` = ``year``.
    selected: int | None = None

    @property
    def name(self) -> str:
        return str(self.project.row["project"])

    @property
    def start(self) -> int:
        """First year of operation when building starts in ``year``."""
        return self.year + self.project.whole("lead_years")

    @property
    def size(self) -> float:
        size = self.project.number_in("max_mw", 0) if self.mw is None else self.mw
        if size <= 0:
            raise self.project.stop("max_mw is 0; it must be more")
        return size

    def subject(self) -> Subject:
        """The project as a row of a policy can name it."""
        row = self.project.row
        return Subject(project=self.name, actor=self.actor, type=self.actor_type, carrier=name_of(row.get("carrier")), bus=name_of(row.get("bus")))

    def places(self) -> list[Collection[str]]:
        """From narrow to wide: project, actor, type, carrier, all."""
        return [{self.name}, {self.actor}, {self.actor_type}, {str(self.project.row["carrier"])}, {"all"}]


def actors_of(tables: Tables, project: Cells) -> list[tuple[str, str]]:
    """Who may build the project: ``(name, type)``. A blank ``actor`` is everyone."""
    actors = [(c.text("actor"), c.text("type")) for c in rows_of(tables, ACTORS)]
    if not project.has("actor"):
        if not actors:
            raise ExchangeError(f"{ACTORS}: no rows, so nobody can build {project.row['project']}")
        return actors
    wanted = str(project.row["actor"])
    fit = [a for a in actors if a[0] == wanted] or [a for a in actors if a[1] == wanted]
    if not fit:
        raise project.stop(f"actor {wanted!r} is no name and no type in {ACTORS}")
    return fit


def policy_rows(case: Case) -> dict[str, Cells]:
    """The one row of each instrument of the policy that is for this project in the year of the decision.

    With ``levers`` those instruments are as in ``policy`` and all others as in ``against``.
    """
    rows = _rows_of_policy(case, case.policy)
    if case.levers is None:
        return rows
    others = {i: c for i, c in _rows_of_policy(case, case.against).items() if lever(i) not in case.levers}
    return others | {i: c for i, c in rows.items() if lever(i) in case.levers}


def _rows_of_policy(case: Case, policy: str) -> dict[str, Cells]:
    if not policy:
        return {}
    if not rows_of_set(case.tables, policy):
        raise ExchangeError(f"{POLICIES}: no row with policy {policy!r}. Leave the policy blank for the case without one")
    rows = switched_on(case.tables, policy)
    reach = Reach(case.tables)
    rules, names = reach.rules(policy), list(dict.fromkeys(str(c.row["instrument"]) for c in rows))
    if not rules.active:
        found = {i: row_for(case, rows, i, reach) for i in names}
    else:
        own = policy == case.policy and case.taken is not None
        taken = case.taken if own and case.taken is not None else reach.taken(policy, case.subject(), case.year)
        kept = replace(case, year=case.selected) if own and case.selected is not None else case
        asked = {i: rules.applies(lever(i)) != MANDATORY for i in names}
        found = {i: row_for(kept if asked[i] else case, rows, i, reach) for i in names if not asked[i] or lever(i) in taken}
    out = {i: c for i, c in found.items() if c}
    for name, missing in lacking_parts(case, out).items():
        given = next(i for i in out if lever(i) == name)
        raise ExchangeError(f"{POLICIES}: policy {policy!r} has {given} for {case.name} but no row for {', '.join(missing)}")
    return out


def switched_on(tables: Tables, policy: str) -> list[Cells]:
    """The rows of a policy set that act on plants. Those for the grid are read by :mod:`.grid`."""
    return [Cells(POLICIES, i, r) for i, r in acting(tables, policy) if not for_lines(r.get("instrument"))]


def row_for(case: Case, rows: list[Cells], instrument: str, reach: Reach | None = None) -> Cells | None:
    """The row of an instrument that holds for the project in the year of the decision (:mod:`backend.market.policy.support.policy_reach`)."""
    mine = {c.number: c for c in rows if str(c.row["instrument"]) == instrument}
    held = (reach or Reach(case.tables)).first([(i, c.row) for i, c in mine.items()], case.subject(), case.year)
    return None if held is None else mine[held.number]


def lacking_parts(case: Case, found: dict[str, Cells]) -> dict[str, list[str]]:
    """Block -> what it still needs for the project, of the blocks that have a row for it."""
    out: dict[str, list[str]] = {}
    for name in dict.fromkeys(lever(i) for i in found if i in entries()):
        parts = blocks()[name]
        if name == BLOCK and set(found) & set(parts) != {PRICE}:  # its rows hold year by year, so only what is wrong in this one is said
            lost = [PRICE] if FLOOR in found and PRICE not in found else [TO] if PRICE in found and TO not in found else []
            out |= {name: lost} if lost else {}
            continue
        # only where a row can be missing does the finance row matter
        from_risk = any(entry(p)["need"] == "stated" for p in parts) and follows_risk(finance_row(case))
        if missing := [p for p in needed(name, from_risk) if p not in found]:
            out[name] = missing
    return out


def follows_risk(finance: Cells) -> bool:
    """Whether the loan terms of a finance row follow from risk. A blank ``loan_terms`` is ``stated``."""
    return finance.has("loan_terms") and finance.text("loan_terms", ("stated", "from_risk")) == "from_risk"


def value_of(rows: dict[str, Cells], instrument: str, terms: str) -> float | None:
    """The number an instrument has for the project, in the unit of its row; ``None``: no row holds. Its unit, limits and ``terms`` are checked."""
    known, c = entry(instrument), rows.get(instrument)
    if c is None:
        return None
    unit = unit_of(c.text("unit"))
    if unit not in known["units"]:
        raise c.stop(f"unit of {instrument} is {c.row['unit']!r}; it can be {', '.join(known['units'])}")
    if known.get("rate"):
        same_terms(c, terms)
    value = c.number_in("value", *limits(instrument, unit))
    if (above := known.get("above")) is not None and value <= above:
        raise c.stop(f"value is {value:g}; it must be above {above:g}")
    return value


def same_terms(c: Cells, terms: str) -> None:
    if c.has("terms") and c.text("terms", ("real", "nominal")) != terms:
        raise c.stop(f"terms is {c.row['terms']}, but the finance of the project is {terms}. State both the same way")


def contracts_offered_by_policy(tables: Tables) -> set[str]:
    """Contracts that some policy opens (``long_contract``), also by a row that is off. They are in force only under a policy that names them."""
    return closed_contracts(tables)


@dataclass(frozen=True)
class Sale:
    """What contracts pay the project, by operating year."""

    names: tuple[str, ...]
    covered: tuple[float, ...]  # share of the energy
    price: tuple[float, ...]  # average price of the covered energy, as paid (currency/MWh)
    capacity: tuple[float, ...]  # currency/MW
    cfd: tuple[float, ...] = ()  # MWh/MW under a contract for difference
    cfd_price: tuple[float, ...] = ()  # its average price, as paid (currency/MWh)
    cfd_buyers: tuple[str, ...] = ()
    ppa: tuple[float, ...] = ()  # MWh/MW of its own output that ppas take


@dataclass(frozen=True)
class Held:
    """What the grid holds back of a project, and where the hours of a year are read."""

    lost: float = 0.0  # MWh per MW and year
    compensated: bool = False  # the paid energy holds it
    history: History | None = None


def contracts_of(case: Case, energy: float, life: int, terms: str, rows: dict[str, Cells], held: Held | None = None) -> Sale:
    """The contracts of the project, each read once from the contract table.

    A ppa without optional terms covers all energy up to its quantity. Once one ppa of the project states a term, all of them are laid hour by hour over
    the use of their buyers and charged by the settlement of the ledger (:mod:`.coverage`).
    """
    opened, chosen = contracts_offered_by_policy(case.tables), rows.get("long_contract")
    if chosen is not None:
        if unit_of(chosen.text("unit")) != "contract":
            raise chosen.stop(f"unit of long_contract is {chosen.row['unit']!r}; it is contract, and value is the name of the contract")
        find(case.tables, CONTRACTS, "contract", chosen.row["value"], f"{POLICIES}, row {chosen.number}")
    named = str(chosen.row["value"]) if chosen else None
    mwh, money, capacity = [0.0] * life, [0.0] * life, [0.0] * life
    cfd, cfd_money = [0.0] * life, [0.0] * life
    by_ppa = [0.0] * life
    used: list[str] = []
    buyers: list[str] = []
    by_hour: list[dict[str, Any]] | None = None
    contracts, hourly = rows_of(case.tables, CONTRACTS), _any_terms(case, named, opened)
    if hourly or any(c.has("priority") for c in contracts):  # their turns in a day, as in the ledger
        contracts.sort(key=lambda c: rank(c.row, c.number))
    for c in contracts:
        kind, name = str(c.row["kind"]), str(c.row["contract"])
        if kind not in ("ppa", "cfd", "capacity") or (name in opened and name != named) or c.row.get("status") == "offered":
            continue  # an offered contract is in force only once it is signed
        if str(c.row["seller"]) not in (case.actor, case.actor_type, "all") or (c.has("subject") and str(c.row["subject"]) != case.name):
            continue
        same_terms(c, terms)
        stated, unit = c.number_in("price"), unit_of(c.text("price_unit"))
        wanted = "currency/MW/year" if kind == "capacity" else "currency/MWh"
        if unit != wanted:
            raise c.stop(f"price_unit of a {kind} is {c.row['price_unit']!r}; it must be {wanted}")
        if kind == "ppa" and by_hour is None and hourly:
            by_hour = _by_hour(case, energy, life, named, held or Held())
        if kind == "ppa" and by_hour is not None:
            if c.has("quantity") and not c.has("subject"):
                raise c.stop("quantity is stated but subject is blank, so the share of each plant is not known")
            for t, year in enumerate(by_hour):
                if (paid := year.get(name)) is not None:
                    mwh[t] += paid.mwh
                    money[t] += paid.mwh * paid.price
                    capacity[t] += paid.fixed
                    by_ppa[t] += paid.taken
            if any(name in year for year in by_hour):
                used.append(name)
            continue
        size: float | None = None
        if c.has("quantity"):
            if not c.has("subject"):
                raise c.stop("quantity is stated but subject is blank, so the share of each plant is not known")
            size, qu = c.number_in("quantity", 0), unit_of(c.text("quantity_unit"))
            if qu not in (("MW",) if kind == "capacity" else ("MW", "MWh/year")):
                raise c.stop(f"quantity_unit of a {kind} is {c.row['quantity_unit']!r}; it must be MW{'' if kind == 'capacity' else ' or MWh/year'}")
            size = size / case.size * (HOURS if qu == "MW" and kind != "capacity" else 1)
        first, last = c.optional("from_year", case.start), c.optional("to_year", case.start + life)
        if c.has("years"):
            last = min(last, case.start + c.whole("years", 1) - 1)
        active = [t for t in range(life) if first <= case.start + t <= last]
        for t in active:
            per = price_in(c.row, c.number, stated, case.start + t)
            if kind == "capacity":
                capacity[t] += per * (1 if size is None else min(size, 1))
            else:
                take = energy - mwh[t] if size is None else min(size, energy - mwh[t])
                mwh[t] += take
                money[t] += take * per
                if kind == "cfd":
                    cfd[t] += take
                    cfd_money[t] += take * per
                else:
                    by_ppa[t] += take
        if active:
            used.append(name)
            if kind == "cfd":
                buyers.append(str(c.row["buyer"]))
    if by_hour is not None and energy and (over := [t for t in range(life) if mwh[t] > energy * (1 + 1e-9)]):
        if any(cfd):
            raise case.project.stop(f"{case.name} would sell the same energy under a ppa and a cfd ({', '.join(used)}). Keep one of them, or give both a quantity that fits its output")
        raise case.project.stop(f"{case.name} makes {energy:g} MWh per MW in {case.start + over[0]}, but its contracts ({', '.join(used)}) have it deliver {mwh[over[0]]:g}, the rest bought "
                                "in the market. The finance of a plant that is short in the market is not worked out: state a smaller quantity or min_supply")
    return Sale(tuple(used), tuple(m / energy if energy else 0.0 for m in mwh), tuple(v / m if m else 0.0 for v, m in zip(money, mwh)), tuple(capacity),
                tuple(cfd), tuple(v / m if m else 0.0 for v, m in zip(cfd_money, cfd)), tuple(dict.fromkeys(buyers)), tuple(by_ppa))


def not_counted(case: Case) -> list[str]:
    """Contracts the project sells under whose payments its finance leaves out, each with its kind."""
    return [f"{c.row['contract']} ({c.row['kind']})" for c in rows_of(case.tables, CONTRACTS)
            if str(c.row["kind"]) not in ("ppa", "cfd", "capacity") and c.row.get("status") != "offered" and c.has("subject") and str(c.row["subject"]) == case.name
            and str(c.row["seller"]) in (case.actor, case.actor_type, "all")]


def _any_terms(case: Case, named: str | None, opened: set[str]) -> bool:
    """Whether a ppa of the project states an optional term."""
    return any(terms_of(c.row, c.number).stated for c in rows_of(case.tables, CONTRACTS)
               if str(c.row["kind"]) == "ppa" and c.row.get("status") != "offered" and (str(c.row["contract"]) not in opened or str(c.row["contract"]) == named)
               and str(c.row["seller"]) in (case.actor, case.actor_type, "all") and (not c.has("subject") or str(c.row["subject"]) == case.name))


def _by_hour(case: Case, energy: float, life: int, named: str | None, held: Held) -> list[dict[str, Any]]:
    from .coverage import of_project  # it reads the outlook, which reads this module
    from .outlook import History

    return of_project(case, life, energy, held.lost, held.compensated, named, held.history or History(case.tables))  # type: ignore[return-value]


def finance_row(case: Case) -> Cells:
    return find(case.tables, FINANCE, "finance", case.project.text("finance"), f"{PROJECTS}, row {case.project.number}")


def one_basis(tables: Tables, names: Iterable[str]) -> tuple[str, float, int | None]:
    """``(terms, inflation, money_year)`` shared by the finance rows; different ones cannot be compared and are refused."""
    seen: dict[tuple[str, float, int | None], Cells] = {}
    for name in dict.fromkeys(names):
        c = find(tables, FINANCE, "finance", name, PROJECTS)
        seen.setdefault(basis(c), c)
    if len(seen) > 1:
        a, b = list(seen.values())[:2]
        raise b.stop(f"terms, inflation or money_year differ from row {a.number}: the needed prices would not be the same money")
    return next(iter(seen))


#: The years ``equity_risk_years`` can name (:func:`.risk.equity_return`).
EQUITY_YEARS = ("operating", "first", "loan")


def equity_follows_risk(finance: Cells) -> bool:
    """Whether the required return of equity of a finance row follows from risk. A blank ``equity_return_rule`` is ``stated``."""
    return finance.has("equity_return_rule") and finance.text("equity_return_rule", ("stated", "from_risk")) == "from_risk"


def own_equity_return(finance: Cells) -> float | None:
    """The required return of equity stated for the project itself (1/yr), which holds where no policy sets another; ``None``: it follows from risk.

    Above -1, where a worth can be worked out.
    """
    if equity_follows_risk(finance):
        return None
    value = finance.number_in("equity_return")
    if value <= -1:
        raise finance.stop(f"equity_return is {value:g}; it must be above -1")
    return value


def basis(c: Cells) -> tuple[str, float, int | None]:
    terms = c.text("terms", ("real", "nominal"))
    if terms == "real":
        if c.optional("inflation", 0):
            raise c.stop("inflation is stated but terms is real: real rates and prices hold no inflation")
        return terms, 0.0, None
    return terms, c.number_in("inflation", why="terms is nominal"), c.whole("money_year", why="terms is nominal")


@dataclass(frozen=True)
class Setup:
    """The cash-flow terms of a project and where they come from."""

    terms: Terms
    sale: Sale
    #: The items a policy can move: name -> (value, unit).
    items: dict[str, tuple[float, str]]
    base_rate: float
    support: float  # interest support, taken off the rate of the market loan
    guaranteed: float  # share of the market loan
    default_rate: float
    loss_share: float
    risk_price: float
    lender: str
    policy_lender: str
    notes: tuple[str, ...] = field(default=())
    fee: float = 0.0  # guarantee fee on the domestic market loan (1/yr)
    foreign_share: float = 0.0  # of the market loan
    public_connection: float = 0.0  # connection cost paid by the public (currency/MW)
    rec: float = 0.0  # income from certificates, weight x price, per MWh that is paid for (currency/MWh)
    rec_payer: str = OUTSIDE
    payer_rate: float | None = None  # discount rate of who pays (1/yr); None = not stated
    carbon_price: float = 0.0  # of the policy, in the variable cost (currency/t)
    #: Income from certificates of the obligation (RPS) by operating year, per MWh that is paid for, at the expected price; empty = none (:mod:`.certificate_income`).
    certificates: tuple[float, ...] = ()
    certificate_free: float = 0.0  # the same for a MWh without a contract (currency/MWh)
    #: What the loan terms follow from; ``None`` = they are stated, or there is no loan.
    risk: Risk | None = None
    #: Whether the policy states the required return of equity, and the one stated for the project itself (``None``: it follows from risk).
    return_by_policy: bool = False
    own_equity_return: float | None = None
    #: What the required return of equity follows from; ``None`` = it is stated. Until the needed price is found ``terms.equity_return`` is then nan.
    equity_risk: EquityRisk | None = None


def _subsidy(rows: dict[str, Cells], gross: float) -> float:
    c = rows.get("investment_subsidy")
    if c is None:
        return 0.0
    value = value_of(rows, "investment_subsidy", "")
    assert value is not None
    amount = value * gross if unit_of(c.row["unit"]) == "0-1" else value
    if amount > gross:
        raise TooMuch(str(c.stop(f"value is {amount:g} per MW, more than the investment of {gross:g}")))
    return amount


def _public_connection(rows: dict[str, Cells], connection: float) -> float:
    c = rows.get("public_connection")
    if c is None:
        return 0.0
    value = value_of(rows, "public_connection", "")
    assert value is not None
    amount = value * connection if unit_of(c.row["unit"]) == "0-1" else value
    if amount > connection:
        raise TooMuch(str(c.stop(f"value is {amount:g} per MW, more than the connection cost of {connection:g}")))
    return amount


def lacking_certificates(tables: Tables, policy: str, year: int) -> list[str]:
    """Why the certificates of a policy cannot be paid in a year, to a plant that stands or to a project decided then: each reason once, with one it is about."""
    rows = Certificates(tables, policy)
    if not rows:
        return []
    subjects = [(s, year_for("rec_price", decided, year)) for s, sheet, decided in standing(tables) if acts_on("rec_price", sheet)]
    subjects += [(Case(tables, p, actor, kind, year).subject(), year) for p in rows_of(tables, PROJECTS) for actor, kind in actors_of(tables, p)]
    out: dict[str, str] = {}
    for s, at in subjects:
        if why := rows.fault(rows.held(s, at)):
            out.setdefault(why, f"{why} ({s})")
    return list(out.values())


def rec_income(rows: dict[str, Cells]) -> float:
    """Income from certificates per MWh sold in the market: weight x price (currency/MWh)."""
    return (value_of(rows, "rec_price", "") or 0.0) * (value_of(rows, "rec_weight", "") or 0.0)


def _volatility(f: Cells, covered: Collection[float], why: str) -> Volatility:
    """How the volatility of CFADS is found, for the loan and the equity alike."""
    way = f.text("volatility", ("stated", "from_market"), why)
    if way == "stated":
        stated = f.number_in("cv_uncontracted", 0, why="volatility is stated"), f.number_in("cv_contracted", 0, why="volatility is stated")
        if stated[0] < stated[1]:
            raise f.stop(f"cv_uncontracted is {stated[0]:g}, below cv_contracted {stated[1]:g}. A contract that adds risk needs volatility = from_market")
        part = any(0 < q < 1 for q in covered)
        return Volatility(f.number_in("price_output_correlation", -1, 1, "a contract covers a part of the energy") if part else 0.0, stated)
    why = "volatility is from_market"
    price_cv, output_cv = f.number_in("price_cv", 0, why=why), f.number_in("output_cv", 0, why=why)
    return Volatility(f.number_in("price_output_correlation", -1, 1, why), None, price_cv, output_cv)


def return_twice(rows: dict[str, Cells]) -> str | None:
    """Why a policy gives a project two answers for its required return of equity; ``None``: it does not."""
    if "equity_return" not in rows or "equity_risk_price" not in rows:
        return None
    return str(rows["equity_risk_price"].stop(f"it makes the required return of equity follow from risk, and row {rows['equity_return'].number} states it. Keep one of them"))


def return_from_risk(f: Cells, rows: dict[str, Cells]) -> bool:
    """Whether the required return of equity follows from risk under the rows of a policy that hold for the project."""
    return "equity_return" not in rows and ("equity_risk_price" in rows or equity_follows_risk(f))


def _equity_risk(f: Cells, rows: dict[str, Cells], covered: Collection[float], terms: str) -> EquityRisk | None:
    """What the required return of equity follows from; ``None`` = it is stated. The risk-free rate is an input of its own: the base rate of the loan never stands in for it."""
    if why := return_twice(rows):
        raise ExchangeError(why)
    price, risk_free = value_of(rows, "equity_risk_price", terms), value_of(rows, "risk_free_rate", terms)
    if not return_from_risk(f, rows):
        return None
    why = "equity_return_rule is from_risk" if price is None else "a policy has equity_risk_price"
    if price is None:
        price = f.number_in("equity_risk_price", why=why)
    if risk_free is None:
        risk_free = f.number_in("risk_free_rate", why=why)
    return EquityRisk(_volatility(f, covered, why), risk_free, price, f.text("equity_risk_years", EQUITY_YEARS, why))


def _risk(f: Cells, rows: dict[str, Cells], rate: Rate, guaranteed: float, covered: Collection[float]) -> Risk:
    """What the loan terms of a finance row follow from. Every value is stated; none has a default."""
    why = "loan_terms is from_risk"
    cv = _volatility(f, covered, why)
    accepted = None
    if f.text("dscr_rule", ("stated", "from_shortfall"), why) == "from_shortfall":
        accepted = f.number_in("accepted_shortfall", 0, 1, "dscr_rule is from_shortfall")
        if not 0 < accepted < 0.5:
            raise f.stop(f"accepted_shortfall is {accepted:g}; it must be above 0 and below 0.5, where the DSCR is above 1")
    return Risk(
        rate=rate, calibration=f.number_in("default_calibration", 0, why=why), loss_share=f.number_in("loss_given_default", 0, 1, why),
        margin=f.number_in("lender_margin", why=why), correlation=cv.correlation, stated_cv=cv.stated_cv, price_cv=cv.price_cv, output_cv=cv.output_cv,
        guaranteed=guaranteed, accepted=accepted,
    )


def carbon_rows(case: Case) -> Carbon | None:
    """The carbon rows for the project where they say more than a price; ``None``: a price of the year of the decision is all, and it holds for the whole life."""
    own = case.levers is None or BLOCK in case.levers
    found = Carbon(case.tables, case.policy if own else case.against, case.taken if own else None)
    return found if found and found.on(case.subject()) else None


@dataclass(frozen=True)
class Need:
    """A cell that may be blank in general and is needed by this project."""

    cells: Cells
    column: str
    why: str
    least: float | None = None

    @property
    def blank(self) -> bool:
        return not self.cells.has(self.column)

    def read(self) -> float:
        return self.cells.number_in(self.column, self.least, why=self.why)

    def said(self) -> str:
        return str(self.cells.stop(f"{self.column} is blank ({self.why})"))


def emissions_of(case: Case) -> Need:
    return Need(case.project, "co2", f"the carbon price of {case.policy or case.against} is for this project", 0)


def co2_need(case: Case, rows: dict[str, Cells]) -> Need | None:
    """The emissions of the project, where a carbon price is for it: in the year of the decision, or in a year of its life where carbon goes by year (:func:`carbon_rows`)."""
    if (carbon := carbon_rows(case)) is None:
        return emissions_of(case) if PRICE in rows else None
    life = case.project.whole("life_years", 1)
    return emissions_of(case) if len(carbon.without_price(case.subject(), case.start, case.start + life - 1)) < life else None


def covered_by(case: Case, sale: Sale) -> str:
    """Which contracts cover a part of the energy of the project; blank: none."""
    return f"contract {', '.join(sale.names)} covers {case.name}" if any(sale.covered) else ""


def loan_needs(case: Case, covered: str = "") -> dict[str, Need]:
    """What the loan of a project asks for by column. ``covered`` says which contract covers a part of its energy; blank = none does."""
    f = finance_row(case)
    if f.number_in("max_debt_share", 0, 1) <= 0:
        return {}
    if follows_risk(f):
        if f.text("dscr_rule", ("stated", "from_shortfall"), "loan_terms is from_risk") == "from_shortfall":
            return {}
        return {"debt_energy": Need(case.project, "debt_energy", "the project uses debt and its DSCR is stated", 0)}
    out = {"debt_energy": Need(case.project, "debt_energy", "the project uses debt", 0)}
    if covered:
        out |= {"contract_dscr": Need(f, "contract_dscr", covered, 1), "contract_spread": Need(f, "contract_spread", covered)}
    return out


def carbon_by_year(case: Case, carbon: Carbon, life: int) -> tuple[tuple[CarbonTerms, ...], float, list[str]]:
    """What carbon costs one MW of the project in each year of operation, its emissions (t/MWh), and a note on the years without a price."""
    s, last = case.subject(), case.start + life - 1
    terms = tuple(carbon.terms(s, y).per_mw(case.size) for y in range(case.start, last + 1))
    gone = carbon.without_price(s, case.start, last)
    need = co2_need(case, {})
    co2 = need.read() if need else 0.0
    if not gone:
        return terms, co2, []
    spans = [y for y in gone if y - 1 not in gone], [y for y in gone if y + 1 not in gone]
    said = ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in zip(*spans))
    return terms, co2, [f"No row of {PRICE} holds in {said}, so a tonne costs nothing there. Leave to_year of the last row blank to keep its value for all later years."]


def lacking_carbon(tables: Tables, policy: str, year: int) -> list[str]:
    """Why the carbon rows of a policy cannot be charged in a year to a plant that stands or a project: each reason once, with one it is about."""
    carbon = Carbon(tables, policy)
    if not carbon:
        return []
    subjects = [s for s, sheet, _ in standing(tables) if acts_on(PRICE, sheet)]
    subjects += [Case(tables, p, actor, kind, year).subject() for p in rows_of(tables, PROJECTS) for actor, kind in actors_of(tables, p)]
    out: dict[str, str] = {}
    for s in subjects:
        try:
            if carbon.on(s):
                carbon.terms(s, year).offered(0.0)
        except ExchangeError as exc:
            out.setdefault(str(exc).replace(f" for {s} ", " "), str(exc))
    return list(out.values())


def variable_cost(case: Case, rows: dict[str, Cells]) -> float:
    """Variable cost with the carbon price of the policy (currency/MWh). Where carbon goes by year (:func:`carbon_rows`) it is not in it."""
    own = case.project.number_in("variable_cost")
    if carbon_rows(case) is not None:
        return own
    price, need = value_of(rows, "carbon_price", ""), co2_need(case, rows)
    return own if price is None or need is None else own + price * need.read()


def setup(case: Case, rows: dict[str, Cells], energy: float, held: Held | None = None) -> Setup:
    """The terms of the cash flow of ``case``, which is paid for ``energy`` MWh per MW and year."""
    p, f = case.project, finance_row(case)
    terms, inflation, money_year = basis(f)
    notes: list[str] = []
    life, lead = p.whole("life_years", 1), p.whole("lead_years")
    building = p.whole("building_years") if p.has("building_years") else 0
    if building > lead:
        raise p.stop(f"building_years is {building}, longer than lead_years {lead}")
    if lead and not p.has("building_years"):
        notes.append("building_years is blank: the investment is paid on the start-up day, without interest during building.")
    capex, connection = p.number_in("capex", 0), p.optional("connection_cost", 0, 0)
    public = _public_connection(rows, connection)
    connection -= public
    subsidy = _subsidy(rows, capex + connection)
    sale = contracts_of(case, energy, life, terms, rows, held)
    if left_out := not_counted(case):
        notes.append(f"{', '.join(left_out)}: only a ppa, a cfd and a capacity contract count as income of the project here; what these pay is in the accounts of the company alone.")
    share = f.number_in("max_debt_share", 0, 1)
    chosen = rows.get("long_contract")
    if chosen is not None and find(case.tables, CONTRACTS, "contract", chosen.row["value"], POLICIES).row.get("status") == "offered":
        notes.append(f"{chosen.row['value']} is offered and not signed yet, so the policy changes nothing.")
    support = value_of(rows, "interest_support", terms) or 0.0
    guaranteed = value_of(rows, "guarantee", terms) or 0.0
    policy_share = value_of(rows, "policy_loan_share", terms) or 0.0
    new_base = value_of(rows, "base_rate", terms)
    base = f.number_in("base_rate") if new_base is None else new_base
    tenor = f.whole("tenor_years", 1)

    from_risk = follows_risk(f)
    fee = value_of(rows, "guarantee_fee", terms) or 0.0
    foreign_share = value_of(rows, "foreign_share", terms) or 0.0
    foreign_rate = (value_of(rows, "foreign_rate", terms) or 0.0) + (value_of(rows, "hedging_cost", terms) or 0.0)
    dscr = contract_dscr = 1.0
    risk: Risk | None = None
    spread, covered_share, debt_energy = 0.0, 0.0, 1.0
    if not from_risk:  # without a loan nobody asks for its terms
        spread = f.number_in("spread") if share > 0 else f.optional("spread", 0.0)
    loans: tuple[Loan, ...] = ()
    needs = loan_needs(case, covered_by(case, sale))
    if share > 0 and from_risk:
        risk = _risk(f, rows, Rate(base, support, fee, foreign_share, foreign_rate), guaranteed, sale.covered)
        if risk.accepted is None:
            debt_energy = needs["debt_energy"].read()
            dscr = f.number_in("dscr", 1, why="dscr_rule is stated")
            contract_dscr = f.optional("contract_dscr", dscr, 1)
            if "guarantee_dscr" in rows:
                asked = value_of(rows, "guarantee_dscr", terms)
                assert asked is not None
                dscr, contract_dscr = asked, min(contract_dscr, asked)
        else:
            notes.append("The DSCR keeps the same accepted chance of a shortfall under every policy, so a contract acts mainly through more debt, not through the spread. "
                         "debt_energy is not used: the volatility holds the risk of output already.")
        covered_share, spread = sum(sale.covered[:tenor]) / min(tenor, life), risk.margin
        unused = [i for i in ("guarantee_spread", "guarantee_default", "guarantee_loss") if i in rows]
        if unused:
            notes.append(f"{', '.join(unused)} of the policy are not used: under loan_terms = from_risk they follow from risk.")
    elif share > 0:
        debt_energy = needs["debt_energy"].read()
        dscr = contract_dscr = f.number_in("dscr", 1)
        if "guarantee" in rows:
            guaranteed_dscr, guaranteed_spread = value_of(rows, "guarantee_dscr", terms), value_of(rows, "guarantee_spread", terms)
            assert guaranteed_dscr is not None and guaranteed_spread is not None
            dscr = contract_dscr = guaranteed_dscr
            spread = guaranteed_spread
        if any(sale.covered):
            contract_dscr = needs["contract_dscr"].read()
            contract_dscr = min(contract_dscr, dscr) if "guarantee" in rows else contract_dscr
            theirs = needs["contract_spread"].read()
            covered_share = sum(sale.covered[:tenor]) / min(tenor, life)
            spread = covered_share * (min(theirs, spread) if "guarantee" in rows else theirs) + (1 - covered_share) * spread
    if share > 0:
        rate = Rate(base, support, fee, foreign_share, foreign_rate).of(spread)
        if risk is None and rate <= -1:  # a spread that follows from risk is judged once it is known
            raise f.stop(f"the loan rate is {rate:g} (-100% or less), and a debt that is gone after a year has no service")
        if risk is None and rate < 0:
            notes.append(f"The loan rate is {rate:g}, below 0: the lender pays the project for the loan.")
        loans = (Loan("market", 1 - policy_share, rate, tenor),)
        if policy_share:
            years, policy_rate = rows["policy_loan_tenor"], value_of(rows, "policy_loan_rate", terms)
            assert policy_rate is not None
            value_of(rows, "policy_loan_tenor", terms)
            loans += (Loan("policy", policy_share, policy_rate, years.whole("value", 1)),)
        long = max(x.tenor for x in loans if x.share > 0)
        if long > life:
            raise f.stop(f"a loan of {long} years is longer than the life of {case.name} ({life} years)")
    elif any(lever(i) in ("policy_loan", "guarantee", "interest_support", "foreign_capital") for i in rows):
        notes.append("max_debt_share is 0, so loan policies change nothing.")

    tax = f.number_in("tax_rate", 0, 1)
    wear, losses, before_tax = 1, "none", False
    if tax > 0:
        why = "tax_rate is above 0"
        before_tax = f.text("return_basis", ("after_tax", "before_tax"), why) == "before_tax"
        wear = f.whole("depreciation_years", 1, why)
        losses = f.text("tax_losses", ("carry", "refund", "none"), why)
    equity_risk = _equity_risk(f, rows, sale.covered, terms)
    if before_tax and equity_risk is not None:
        raise f.stop("return_basis is before_tax, but equity_return_rule is from_risk: the return that follows from the volatility of the equity is one after tax")
    policy_return, own_return = value_of(rows, "equity_return", terms), None
    if equity_risk is None:
        own_return = own_equity_return(f)
        if "risk_free_rate" in rows:
            notes.append("risk_free_rate of the policy is not used: the required return of equity is stated.")
    in_force = policy_return if policy_return is not None else math.nan if own_return is None else own_return
    carbon, co2 = (), 0.0
    if (by_year := carbon_rows(case)) is not None:
        carbon, co2, more = carbon_by_year(case, by_year, life)
        notes += more
    result = Terms(
        capex=capex, connection=connection, subsidy=subsidy, fixed_cost=p.number_in("fixed_cost"), variable_cost=variable_cost(case, rows),
        energy=energy, life=life, building_years=building, equity_return=in_force, tax_rate=tax,
        max_debt_share=share, debt_energy=debt_energy, dscr=dscr, contract_dscr=contract_dscr, loans=loans, covered=sale.covered, capacity_income=sale.capacity,
        depreciation_years=wear, tax_losses=losses, inflation=inflation, years_to_start=case.start - money_year if money_year is not None else 0,
        carbon=carbon, co2=co2, before_tax=before_tax,
    )
    carbon_mean = float(result.carbon_cost(energy).mean()) / energy if carbon and energy > 0 else 0.0
    weight = covered_share if share > 0 else sum(sale.covered) / life
    items = {
        "net_investment": (result.net_investment, "currency/MW"), "variable_cost": (result.variable_cost + carbon_mean if carbon else result.variable_cost, "currency/MWh"),
        "base_rate": (base, "0-1"), "spread": (spread, "0-1"), "interest_support": (support, "0-1"),
        "loan_rate": (sum(x.share * x.rate for x in loans) if loans else 0.0, "0-1"),
        "policy_loan_share": (policy_share if loans else 0.0, "0-1"), "tenor": (float(max((x.tenor for x in loans if x.share > 0), default=0)), "year"),
        "dscr": (1 / (weight / contract_dscr + (1 - weight) / dscr), "-"), "contracted_share": (weight, "0-1"),
        "capacity_income": (sum(sale.capacity) / life, "currency/MW/year"),
        "guarantee_fee": (fee if loans else 0.0, "0-1"), "foreign_share": (foreign_share if loans else 0.0, "0-1"), "rec_income": (rec_income(rows), "currency/MWh"),
    }
    if equity_risk is not None:
        items |= {"risk_free_rate": (equity_risk.risk_free, "0-1"), "equity_risk_price": (equity_risk.price, "0-1")}
    lender = f.text("lender") if f.has("lender") else OUTSIDE
    policy_lender = OUTSIDE
    if "policy_loan_lender" in rows:
        policy_lender = rows["policy_loan_lender"].text("value")
    return Setup(
        terms=result, sale=sale, items=items, base_rate=base, support=support, guaranteed=guaranteed,
        default_rate=value_of(rows, "guarantee_default", terms) or 0.0, loss_share=value_of(rows, "guarantee_loss", terms) or 0.0,
        risk_price=value_of(rows, "guarantee_risk_price", terms) or 0.0, lender=lender, policy_lender=policy_lender, notes=tuple(notes),
        fee=fee, foreign_share=foreign_share, public_connection=public, rec=rec_income(rows),
        rec_payer=rows["rec_payer"].text("value") if "rec_payer" in rows else OUTSIDE,
        payer_rate=f.number_in("payer_discount_rate", 0) if f.has("payer_discount_rate") else None, risk=risk, carbon_price=0.0 if carbon else value_of(rows, "carbon_price", "") or 0.0,
        return_by_policy=policy_return is not None, own_equity_return=None if policy_return is None else own_return, equity_risk=equity_risk,
    )
