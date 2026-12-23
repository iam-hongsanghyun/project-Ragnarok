"""Reads the finance of one project from the exchanged tables. A missing value stops with table, row and column."""

from __future__ import annotations

import math
from collections.abc import Collection, Iterable
from dataclasses import dataclass, field
from typing import Any

from ..exchange import OUTSIDE, ExchangeError, Row, Tables, check, is_blank
from .cashflow import Loan, Terms

ACTORS, PROJECTS, FINANCE = "RAGNAROK_SimActors", "RAGNAROK_SimProjects", "RAGNAROK_SimFinance"
CONTRACTS, POLICIES, MARKET = "RAGNAROK_SimContracts", "RAGNAROK_SimPolicies", "RAGNAROK_SimMarket"
OUTLOOKS, OUTLOOK_VALUES, LIMITS = "RAGNAROK_SimOutlooks", "RAGNAROK_SimOutlookValues", "RAGNAROK_SimBuildLimits"
LINES = "RAGNAROK_SimLines"
READS = (ACTORS, PROJECTS, FINANCE, CONTRACTS, POLICIES, MARKET, OUTLOOKS, OUTLOOK_VALUES, LIMITS, LINES)
#: Component sheets of the grid. Their rows in ``state_assets`` are no plants.
GRID = ("lines", "links", "transformers")
HOURS = 8760.0

#: What each policy instrument is stated in. ``guarantee`` is the share of the loan that is guaranteed.
INSTRUMENTS: dict[str, tuple[str, ...]] = {
    "investment_subsidy": ("currency/MW", "0-1"),
    "interest_support": ("0-1",),
    "policy_loan_share": ("0-1",),
    "policy_loan_rate": ("0-1",),
    "policy_loan_tenor": ("year",),
    "policy_loan_lender": ("actor",),
    "guarantee": ("0-1",),
    "guarantee_spread": ("0-1",),
    "guarantee_dscr": ("-",),
    "guarantee_default": ("0-1",),
    "guarantee_loss": ("0-1",),
    "guarantee_risk_price": ("0-1",),
    "long_contract": ("contract",),
    "base_rate": ("0-1",),
    "carbon_price": ("currency/t",),
}
#: Instruments that only mean something together.
SETS: dict[str, tuple[str, ...]] = {
    "policy_loan": ("policy_loan_share", "policy_loan_rate", "policy_loan_tenor"),
    "guarantee": ("guarantee", "guarantee_spread", "guarantee_dscr", "guarantee_default", "guarantee_loss", "guarantee_risk_price"),
}
_RATES = {"interest_support", "policy_loan_rate", "guarantee_spread", "base_rate"}
_WORDS = {"통화": "currency", "원": "currency", "년": "year", "yr": "year", "주체": "actor", "계약": "contract", "tco2": "t"}


def lever(instrument: str) -> str:
    """The policy instrument a row belongs to: ``policy_loan_rate`` is a part of ``policy_loan``."""
    return next((name for name, parts in SETS.items() if instrument in parts or instrument.startswith(f"{name}_")), instrument)


def unit_of(text: Any) -> str:
    """A unit in one spelling: ``통화/MW/년`` and ``currency/MW/yr`` are the same."""
    return "/".join(_WORDS.get(w.strip().lower(), w.strip()) for w in str(text).split("/"))


@dataclass(frozen=True)
class Cells:
    """One row with its place, so that a missing or wrong cell can be named."""

    table: str
    number: int
    row: Row

    def stop(self, why: str) -> ExchangeError:
        return ExchangeError(f"{self.table}, row {self.number}: {why}")

    def has(self, column: str) -> bool:
        return not is_blank(self.row.get(column))

    def text(self, column: str, allowed: Collection[str] = (), why: str = "") -> str:
        if not self.has(column):
            raise self.stop(f"{column} is blank{why and f' ({why})'}")
        value = str(self.row[column]).strip()
        if allowed and value not in allowed:
            raise self.stop(f"{column} is {value!r}; it can be {', '.join(allowed)}")
        return value

    def number_in(self, column: str, low: float | None = None, high: float | None = None, why: str = "") -> float:
        if not self.has(column):
            raise self.stop(f"{column} is blank{why and f' ({why})'}")
        try:
            value = float(self.row[column])
        except (TypeError, ValueError):
            raise self.stop(f"{column} is {self.row[column]!r}, not a number") from None
        if not math.isfinite(value) or (low is not None and value < low) or (high is not None and value > high):
            raise self.stop(f"{column} is {value:g}; it must be {'a finite number' if low is None else f'at least {low:g}'}{f' and at most {high:g}' if high is not None else ''}")
        return value

    def optional(self, column: str, blank: float, low: float | None = None, high: float | None = None) -> float:
        return self.number_in(column, low, high) if self.has(column) else blank

    def whole(self, column: str, low: int = 0, why: str = "") -> int:
        value = self.number_in(column, low, why=why)
        if value != int(value):
            raise self.stop(f"{column} is {value:g}; it must be a whole number of years")
        return int(value)


def rows_of(tables: Tables, name: str) -> list[Cells]:
    return [Cells(name, i, r) for i, r in enumerate(tables.get(name) or [], start=1)]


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
    #: Capacity it would have; blank = ``max_mw``. It matters for contracts of a stated quantity.
    mw: float | None = None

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
    """The one row of each instrument of the policy that is for this project in the year of the decision."""
    if not case.policy:
        return {}
    rows = [c for c in rows_of(case.tables, POLICIES) if str(c.row["policy"]) == case.policy]
    if not rows:
        raise ExchangeError(f"{POLICIES}: no row with policy {case.policy!r}. Leave the policy blank for the case without one")
    out: dict[str, Cells] = {}
    for instrument in dict.fromkeys(str(c.row["instrument"]) for c in rows):
        if instrument == "equity_return":
            raise next(c for c in rows if c.row["instrument"] == instrument).stop("equity_return is no policy: policies are compared at the same required return of equity")
        if case.levers is not None and lever(instrument) not in case.levers:
            continue
        found = narrowest([c for c in rows if str(c.row["instrument"]) == instrument and in_years(c, case.year)], case.places())
        if found:
            out[instrument] = found
    for name, parts in SETS.items():
        given = [i for i in out if lever(i) == name]
        missing = [p for p in parts if p not in out]
        if given and missing:
            raise ExchangeError(f"{POLICIES}: policy {case.policy!r} has {given[0]} for {case.name} but no row for {', '.join(missing)}")
    return out


def _value(rows: dict[str, Cells], instrument: str, terms: str, low: float | None = 0, high: float | None = None) -> float | None:
    c = rows.get(instrument)
    if c is None:
        return None
    unit = unit_of(c.text("unit"))
    if unit not in INSTRUMENTS[instrument]:
        raise c.stop(f"unit of {instrument} is {c.row['unit']!r}; it can be {', '.join(INSTRUMENTS[instrument])}")
    if instrument in _RATES:
        same_terms(c, terms)
    return c.number_in("value", low, 1 if unit == "0-1" and high is None else high)


def same_terms(c: Cells, terms: str) -> None:
    if c.has("terms") and c.text("terms", ("real", "nominal")) != terms:
        raise c.stop(f"terms is {c.row['terms']}, but the finance of the project is {terms}. State both the same way")


def contracts_offered_by_policy(tables: Tables) -> set[str]:
    """Contracts that some policy opens (``long_contract``). They are in force only under a policy that names them."""
    return {str(c.row["value"]) for c in rows_of(tables, POLICIES) if c.row["instrument"] == "long_contract"}


@dataclass(frozen=True)
class Sale:
    """What contracts pay the project, by operating year."""

    names: tuple[str, ...]
    covered: tuple[float, ...]  # share of the energy
    price: tuple[float, ...]  # average price of the covered energy, as paid (currency/MWh)
    capacity: tuple[float, ...]  # currency/MW


def contracts_of(case: Case, energy: float, life: int, terms: str, rows: dict[str, Cells]) -> Sale:
    """The contracts of the project, each read once from the contract table."""
    opened, chosen = contracts_offered_by_policy(case.tables), rows.get("long_contract")
    if chosen is not None:
        if unit_of(chosen.text("unit")) != "contract":
            raise chosen.stop(f"unit of long_contract is {chosen.row['unit']!r}; it is contract, and value is the name of the contract")
        find(case.tables, CONTRACTS, "contract", chosen.row["value"], f"{POLICIES}, row {chosen.number}")
    named = str(chosen.row["value"]) if chosen else None
    mwh, money, capacity = [0.0] * life, [0.0] * life, [0.0] * life
    used: list[str] = []
    for c in rows_of(case.tables, CONTRACTS):
        kind, name = str(c.row["kind"]), str(c.row["contract"])
        if kind not in ("ppa", "cfd", "capacity") or (name in opened and name != named) or c.row.get("status") == "offered":
            continue  # an offered contract is in force only once it is signed
        if str(c.row["seller"]) not in (case.actor, case.actor_type, "all") or (c.has("subject") and str(c.row["subject"]) != case.name):
            continue
        same_terms(c, terms)
        per, unit = c.number_in("price"), unit_of(c.text("price_unit"))
        wanted = "currency/MW/year" if kind == "capacity" else "currency/MWh"
        if unit != wanted:
            raise c.stop(f"price_unit of a {kind} is {c.row['price_unit']!r}; it must be {wanted}")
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
            if kind == "capacity":
                capacity[t] += per * (1 if size is None else min(size, 1))
            else:
                take = energy - mwh[t] if size is None else min(size, energy - mwh[t])
                mwh[t] += take
                money[t] += take * per
        if active:
            used.append(name)
    return Sale(tuple(used), tuple(m / energy if energy else 0.0 for m in mwh), tuple(v / m if m else 0.0 for v, m in zip(money, mwh)), tuple(capacity))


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


def _subsidy(rows: dict[str, Cells], gross: float) -> float:
    c = rows.get("investment_subsidy")
    if c is None:
        return 0.0
    value = _value(rows, "investment_subsidy", "", 0)
    assert value is not None
    amount = value * gross if unit_of(c.row["unit"]) == "0-1" else value
    if amount > gross:
        raise c.stop(f"value is {amount:g} per MW, more than the investment of {gross:g}")
    return amount


def variable_cost(case: Case, rows: dict[str, Cells]) -> float:
    """Variable cost with the carbon price of the policy (currency/MWh)."""
    own = case.project.number_in("variable_cost")
    price = _value(rows, "carbon_price", "", 0)
    return own if price is None else own + price * case.project.number_in("co2", 0, why=f"the carbon price of {case.policy} is for this project")


def setup(case: Case, rows: dict[str, Cells], energy: float) -> Setup:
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
    subsidy = _subsidy(rows, capex + connection)
    sale = contracts_of(case, energy, life, terms, rows)
    share = f.number_in("max_debt_share", 0, 1)
    chosen = rows.get("long_contract")
    if chosen is not None and find(case.tables, CONTRACTS, "contract", chosen.row["value"], POLICIES).row.get("status") == "offered":
        notes.append(f"{chosen.row['value']} is offered and not signed yet, so the policy changes nothing.")
    support = _value(rows, "interest_support", terms) or 0.0
    guaranteed = _value(rows, "guarantee", terms) or 0.0
    policy_share = _value(rows, "policy_loan_share", terms) or 0.0
    new_base = _value(rows, "base_rate", terms, None)
    base = f.number_in("base_rate") if new_base is None else new_base
    tenor = f.whole("tenor_years", 1)

    dscr = contract_dscr = 1.0
    spread, covered_share, debt_energy = f.number_in("spread"), 0.0, 1.0
    loans: tuple[Loan, ...] = ()
    if share > 0:
        debt_energy = p.number_in("debt_energy", 0, why="the project uses debt")
        dscr = contract_dscr = f.number_in("dscr", 1)
        if "guarantee" in rows:
            guaranteed_dscr, guaranteed_spread = _value(rows, "guarantee_dscr", terms, 1), _value(rows, "guarantee_spread", terms)
            assert guaranteed_dscr is not None and guaranteed_spread is not None
            dscr = contract_dscr = guaranteed_dscr
            spread = guaranteed_spread
        if any(sale.covered):
            why = f"contract {', '.join(sale.names)} covers {case.name}"
            contract_dscr = min(f.number_in("contract_dscr", 1, why=why), dscr) if "guarantee" in rows else f.number_in("contract_dscr", 1, why=why)
            theirs = f.number_in("contract_spread", why=why)
            covered_share = sum(sale.covered[:tenor]) / min(tenor, life)
            spread = covered_share * (min(theirs, spread) if "guarantee" in rows else theirs) + (1 - covered_share) * spread
        rate = base + spread - support
        if rate <= -1 or (support and rate < 0):
            raise rows["interest_support"].stop(f"value takes the loan rate below 0: {base:g} + {spread:g} - {support:g}") if support else f.stop("the loan rate is -100% or less")
        loans = (Loan("market", 1 - policy_share, rate, tenor),)
        if policy_share:
            years, policy_rate = rows["policy_loan_tenor"], _value(rows, "policy_loan_rate", terms)
            assert policy_rate is not None
            _value(rows, "policy_loan_tenor", terms)
            loans += (Loan("policy", policy_share, policy_rate, years.whole("value", 1)),)
        long = max(x.tenor for x in loans if x.share > 0)
        if long > life:
            raise f.stop(f"a loan of {long} years is longer than the life of {case.name} ({life} years)")
    elif any(lever(i) in ("policy_loan", "guarantee", "interest_support") for i in rows):
        notes.append("max_debt_share is 0, so loan policies change nothing.")

    tax = f.number_in("tax_rate", 0, 1)
    wear, losses = 1, "none"
    if tax > 0:
        why = "tax_rate is above 0"
        f.text("return_basis", ("after_tax",), why)
        wear = f.whole("depreciation_years", 1, why)
        losses = f.text("tax_losses", ("carry", "refund", "none"), why)
    result = Terms(
        capex=capex, connection=connection, subsidy=subsidy, fixed_cost=p.number_in("fixed_cost"), variable_cost=variable_cost(case, rows),
        energy=energy, life=life, building_years=building, equity_return=f.number_in("equity_return", 0), tax_rate=tax,
        max_debt_share=share, debt_energy=debt_energy, dscr=dscr, contract_dscr=contract_dscr, loans=loans, covered=sale.covered, capacity_income=sale.capacity,
        depreciation_years=wear, tax_losses=losses, inflation=inflation, years_to_start=case.start - money_year if money_year is not None else 0,
    )
    weight = covered_share if share > 0 else sum(sale.covered) / life
    items = {
        "net_investment": (result.net_investment, "currency/MW"), "variable_cost": (result.variable_cost, "currency/MWh"),
        "base_rate": (base, "0-1"), "spread": (spread, "0-1"), "interest_support": (support, "0-1"),
        "loan_rate": (sum(x.share * x.rate for x in loans) if loans else 0.0, "0-1"),
        "policy_loan_share": (policy_share if loans else 0.0, "0-1"), "tenor": (float(max((x.tenor for x in loans if x.share > 0), default=0)), "year"),
        "dscr": (1 / (weight / contract_dscr + (1 - weight) / dscr), "-"), "contracted_share": (weight, "0-1"),
        "capacity_income": (sum(sale.capacity) / life, "currency/MW/year"),
    }
    lender = f.text("lender") if f.has("lender") else OUTSIDE
    policy_lender = OUTSIDE
    if "policy_loan_lender" in rows:
        policy_lender = rows["policy_loan_lender"].text("value")
    return Setup(
        terms=result, sale=sale, items=items, base_rate=base, support=support, guaranteed=guaranteed,
        default_rate=_value(rows, "guarantee_default", terms) or 0.0, loss_share=_value(rows, "guarantee_loss", terms) or 0.0,
        risk_price=_value(rows, "guarantee_risk_price", terms) or 0.0, lender=lender, policy_lender=policy_lender, notes=tuple(notes),
    )
