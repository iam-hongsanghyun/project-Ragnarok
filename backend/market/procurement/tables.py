"""The tables of a buyer and what is wrong in a row.

``RAGNAROK_BuySites``, one row for each site:

=================  ==================================================================================================
``site``           name
``buses``          its buses, separated by a comma; the first one has the meter
``market_price``   currency/MWh: a number, or the name of a series of ``RAGNAROK_BuySeries``; blank = none
``price_run``      instead of ``market_price``: a stored run, and in ``price_bus`` the bus whose price it is
``export_price``   currency/MWh paid for a surplus of the site's own output: a number or a series; blank = nothing is sold
=================  ==================================================================================================

``RAGNAROK_BuyOffers``, one row for each offer, and ``RAGNAROK_BuyTariffs``, one row for each line of a tariff: see :data:`OFFER_COLUMNS` and
:data:`TARIFF_COLUMNS`. ``site`` may stay blank while there is one site.

Required are only the values that the meaning of a row needs (:func:`offer_needs`). A value that a row cannot use, and a column whose function does not
exist yet (:data:`LATER`), is refused by its name: nothing that was entered is passed over.
"""
from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from itertools import pairwise
from typing import Any

SITES, OFFERS, TARIFFS, SERIES = "RAGNAROK_BuySites", "RAGNAROK_BuyOffers", "RAGNAROK_BuyTariffs", "RAGNAROK_BuySeries"
TARGETS, PROGRAMS = "RAGNAROK_BuyTargets", "RAGNAROK_BuyPrograms"
RISK, CASES = "RAGNAROK_BuyRisk", "RAGNAROK_BuyScenarios"
INDEX = "snapshot"
#: Run option: solve the sites only.
OPTION = "procurementConfig"

DELIVERED, SETTLED, CERTIFICATE = "delivered", "settled", "certificate"
KINDS = (DELIVERED, SETTLED, CERTIFICATE)
FIXED, FOLLOWS, FLOOR, CAP, COLLAR = "fixed", "index", "floor", "cap", "collar"
STRUCTURES = (FIXED, FOLLOWS, FLOOR, CAP, COLLAR)
ENERGY_PART, DEMAND_PART, FIXED_PART, LEVY_PART = "energy", "demand", "fixed", "levy"
PARTS = (ENERGY_PART, DEMAND_PART, FIXED_PART, LEVY_PART)
MONTH, LAST_MONTHS, CONTRACTED = "month", "last_months", "contracted"
BASES = (MONTH, LAST_MONTHS, CONTRACTED)
OF_TARIFF, OF_METER = "tariff", "meter"
DEMAND_OF = (OF_TARIFF, OF_METER)
YEAR, HOUR = "year", "hour"
MATCHING = (YEAR, MONTH, HOUR)
COUNT_OFFERS, COUNT_OWN, CERTIFICATES, COUNT_SOLD = "offers", "own", "certificates", "sold"
COUNTS = (COUNT_OFFERS, COUNT_OWN, CERTIFICATES, COUNT_SOLD)
PER_HOUR, PER_MONTH, PER_YEAR = "hour", "month", "year"
AVAILABLE_PER = (PER_HOUR, PER_MONTH, PER_YEAR)
POWER, GAS = "power", "gas"
ENERGIES = (POWER, GAS)
BUY, SELL = "buy", "sell"
SIDES = (BUY, SELL)
ONLY_PRICE, WHOLE_DAY = "price", "all"
DRAWS = (ONLY_PRICE, WHOLE_DAY)
ACTIVE = "no = the row is left out of the run, as if it were not entered; blank = yes"
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")

#: Column -> what it means (unit in brackets). The screen, the MCP tools and the manual say the same.
SITE_COLUMNS = {
    "site": "name of the site",
    "buses": "its buses, separated by a comma; the first has the meter",
    "market_price": "market price [currency/MWh]: a number or the name of a series",
    "price_run": "instead of market_price: a stored run whose price is taken",
    "price_bus": "the bus of that run; in the loop with the grid, the bus at which a site draws that no line joins to the model",
    "export_price": "price of sold surplus of own output [currency/MWh]: a number or a series; blank = nothing is sold",
    "gas_bus": "the bus of its gas, for a boiler or a CHP; gas offers and tariffs are bought there; blank = no gas",
    "gas_market_price": "market price of gas [currency/MWh]: a number or the name of a series, for gas offers that follow it",
    "resampled": "yes = the hours of the model were averaged or thinned out in Model > Time, which writes it; a demand charge is refused then",
}
OFFER_COLUMNS = {
    "offer": "name",
    "site": "site; blank = the only one",
    "energy": "power or gas (MWh of gas on the basis of the efficiencies of boiler and CHP); blank = power",
    "kind": "delivered (energy arrives), settled (money only) or certificate (proof of renewable energy, no energy)",
    "seller": "text",
    "active": ACTIVE,
    "side": "for a settled contract, the side the site takes: buy (pays the price, is paid the market price) or sell (the other way round); blank = buy",
    "choose_one": "group of offers of which at most one is signed; blank = no group",
    "signed": "yes = in force today with max_mw: a fact, not a choice",
    "structure": "fixed, index (market price plus margin), floor, cap or collar; a certificate has a fixed price and may leave it blank",
    "price": "fixed price, or the floor of a floor or collar [currency/MWh]",
    "max_mwh": "for a certificate: the most that can be bought in a year [MWh]; blank = no limit",
    "cap_price": "the cap of a cap or collar [currency/MWh]",
    "margin": "on top of the market price of an index offer [currency/MWh]; blank = 0",
    "premium": "on top of the price of a floor, cap or collar [currency/MWh]; blank = 0",
    "min_mw": "least power if it is signed [MW]; blank = none",
    "max_mw": "most power [MW]",
    "lot_mw": "only whole lots of this size [MW]; blank = any size",
    "profile": "output for each MW by hour: a generator, a series or 24 factors; blank = 1 in every hour",
    "take_share": "share of the quantity paid for even if it is not taken [0 to 1]; blank = 0",
    "excess_share": "share of the market price paid for output the site does not use [0 to 1]; blank = nothing is paid",
    "in_grid": "for delivered power, in the loop with the grid: yes = its energy is made in the grid model already, no = it comes from outside and is added there; blank = yes where profile is a generator of the model, else the run names the offer",
    "delivery_charge": "grid and other charges [currency/MWh]; blank = 0",
    "fixed_cost": "yearly cost [currency/MW/year]; blank = 0",
    "renewable": "yes = its energy is renewable",
    "start_from": "first year in which it can begin; signed: the year in which it began, also one before the run; blank = the first year of the run",
    "start_to": "last year in which it can begin; the run chooses between the years it models; blank = start_from",
    "term_years": "how long it lasts from the year in which it begins [years]; blank = no end",
    "indexation": "change of price, cap_price, margin and premium for each year after price_year (0.02 = 2 %, below 0 = they fall); blank = 0",
    "price_year": "the year for which the prices are entered; blank = the year in which it begins",
}
TARIFF_COLUMNS = {
    "tariff": "name; the lines of one tariff have the same",
    "line": "name of the line; blank = its part and number",
    "site": "site; blank = the only one",
    "active": ACTIVE,
    "choose_one": "group of tariffs of which exactly one is taken; blank = no group",
    "energy": "power or gas, the same for all lines of a tariff; blank = power",
    "part": "energy (price per MWh), demand (price per MW of the highest power and month), fixed (price per month) or levy (share of other lines)",
    "months": "months it holds in, such as 1-3, 11; blank = all",
    "days": "days it holds on, such as mon-fri; blank = all",
    "hours": "hours it holds in, counted by their start, such as 9-17 (9:00 to 18:00) or 22-6; blank = all",
    "from_mwh": "for energy: the line is a tier and begins at this quantity of a month [MWh]; blank = 0",
    "to_mwh": "for energy: the tier ends at this quantity of a month [MWh]; blank = no end",
    "price": "currency/MWh for energy, currency/MW/month for demand, currency/month for fixed, a share for levy (0.1 = 10 %)",
    "demand_basis": "for demand, the power that is paid: month (highest power of the month), last_months (the same, and at least a share of the months before) or contracted (one power for the whole year, not below any hour)",
    "demand_of": "for demand, whose power counts: tariff (bought under the tariff) or meter (all power through the meter: what offers deliver too); blank = tariff",
    "look_back_months": "for last_months: how many months before count",
    "floor_share": "for last_months: share of the highest power of these months that is paid at least [0 to 1]",
    "earlier_peaks": "for last_months: highest power of the months before the run [MW], the oldest first, one for each month of look_back_months; one number stands for all",
    "levy_on": "for levy: parts (energy, demand, fixed) or names of lines it is taken on, separated by a comma; blank = every line of the tariff that is no levy",
    "from_year": "first year in which the line holds; blank = from the beginning",
    "to_year": "last year in which the line holds; blank = no end",
    "change": "change of the price for each year after price_year (0.02 = 2 %); blank = 0",
    "price_year": "the year for which the price is entered; blank = from_year",
}
TARGET_COLUMNS = {
    "target": "name",
    "site": "site; blank = the only one",
    "active": ACTIVE,
    "share": "renewable share of all power the site uses [0 to 1]",
    "matching": "year (over the hours of the run), month (in each month) or hour (only renewable energy of the same hour counts)",
    "counts": "what counts, separated by a comma: offers, own, certificates, and sold (renewable output of these offers and own equipment that is sold, where its certificates are kept); blank = offers, own, certificates (by hour: offers, own)",
    "shortfall_price": "price of each MWh that is missing [currency/MWh]; blank = the target must be met",
    "year": "the year in which it holds, so a share can rise from one row to the next; blank = every year of the run",
}
PROGRAM_COLUMNS = {
    "program": "name",
    "site": "site; blank = the only one",
    "active": ACTIVE,
    "available_price": "payment for power that is kept ready [currency/MW for each available_per]; blank = 0",
    "available_per": "what available_price is for: hour (each hour in which it can be called), month (each month in which it can be called) or year",
    "delivered_price": "payment for energy delivered in a call [currency/MWh]; blank = 0",
    "max_mw": "most power that can be promised [MW]; blank = what the equipment can give",
    "months": "months it can be called in, such as 6-9; blank = all",
    "days": "days it can be called on, such as mon-fri; blank = all",
    "hours": "hours it can be called in, counted by their start, such as 17-20; blank = all",
    "call_hours": "longest call [h]; storage holds the energy for it",
    "calls": "the calls: a series with the share of the promised power that is called in each hour [0 to 1]; blank = no call is in the plan, the power is only kept ready",
    "most_calls": "most calls in a year of the run; after them nothing is kept ready; blank = no limit",
    "rest_hours": "hours after a call in which it is not called again [h]; blank = 0",
    "penalty": "for energy that is called and not delivered [currency/MWh]; blank = every call must be met",
    "equipment": "names of the own equipment that may take part, separated by a comma; blank = all that makes or stores power",
}
RISK_COLUMNS = {
    "risk": "name; the table has one row",
    "active": ACTIVE,
    "cvar_level": "level of the CVaR [0 to below 1]: 0.9 = the mean cost of the worst tenth of the scenarios",
    "risk_weight": "weight of the CVaR against the expected cost [0 to 1], one number or several separated by a comma: a mix is worked out for each; blank = only the plan is priced in the scenarios",
    "cvar_most": "the most the CVaR may be [currency], one number or several separated by a comma: the mix of least expected cost within each",
    "scenarios": "how many scenarios are drawn; blank = none, only those of the table scenarios",
    "seed": "start of the random numbers, a whole number: the same one gives the same scenarios; blank = 7",
    "block_hours": "length of the pieces of the run that are exchanged between its days [h]; blank = 24",
    "draws": "what a drawn day brings: price (the market price; load and output stay as planned) or all (price, load, output and operation of that day together); blank = price",
    "price_spread": "standard deviation of the level of the market price from one scenario to the next, as a share of it (0.2 = 20 %); blank = 0, only the days differ",
    "gas_price_spread": "the same for the market price of gas; blank = 0",
    "load_spread": "the same for the load at the meter; blank = 0, the load is as planned",
    "volume_spread": "the same for the output of offers with a profile; blank = 0, the output is as planned",
}
CASE_COLUMNS = {
    "scenario": "name",
    "active": ACTIVE,
    "price_factor": "the market price is multiplied by it; blank = 1",
    "price_adder": "added to the market price after that [currency/MWh]; blank = 0",
    "gas_price_factor": "the same for the market price of gas; blank = 1",
    "gas_price_adder": "added to the market price of gas [currency/MWh]; blank = 0",
    "load_factor": "the load at the meter is multiplied by it; blank = 1",
    "volume_factor": "the output of offers with a profile is multiplied by it; blank = 1",
}
#: The columns of a tariff line that only some parts use.
PART_USES = {
    ENERGY_PART: ("months", "days", "hours", "from_mwh", "to_mwh"), DEMAND_PART: ("months", "days", "hours", "demand_basis", "demand_of", "look_back_months", "floor_share", "earlier_peaks"),
    FIXED_PART: ("months",), LEVY_PART: ("levy_on",),
}
_LOOK_BACK = ("look_back_months", "floor_share", "earlier_peaks")
#: Column -> what it is for. Known to the plan, not built yet: a value is refused, for the run could not keep it.
LATER: dict[str, dict[str, str]] = {
    OFFERS: {"place": "the link with Siting"}, TARIFFS: {}, SITES: {}, TARGETS: {}, PROGRAMS: {}, RISK: {}, CASES: {},
}
COLUMNS = {SITES: SITE_COLUMNS, OFFERS: OFFER_COLUMNS, TARIFFS: TARIFF_COLUMNS, TARGETS: TARGET_COLUMNS, PROGRAMS: PROGRAM_COLUMNS, RISK: RISK_COLUMNS, CASES: CASE_COLUMNS}
KEY = {SITES: ("site",), OFFERS: ("offer",), TARIFFS: ("tariff", "line"), TARGETS: ("target",), PROGRAMS: ("program",), RISK: ("risk",), CASES: ("scenario",)}
NAMES = {SITES: "site", OFFERS: "offer", TARIFFS: "tariff", TARGETS: "target", PROGRAMS: "program", RISK: "risk", CASES: "scenario"}

_USES = {FIXED: ("price",), FOLLOWS: ("margin",), FLOOR: ("price", "premium"), CAP: ("cap_price", "premium"), COLLAR: ("price", "cap_price", "premium")}
_NEEDS = {FIXED: ("price",), FOLLOWS: (), FLOOR: ("price",), CAP: ("cap_price",), COLLAR: ("price", "cap_price")}
_ONLY_DELIVERED = ("take_share", "excess_share", "delivery_charge", "in_grid")
#: What a certificate, which is no power, does not use.
_NO_CERTIFICATE = ("choose_one", "side", "cap_price", "margin", "premium", "min_mw", "max_mw", "lot_mw", "profile", "take_share", "excess_share", "delivery_charge", "in_grid", "fixed_cost", "start_to")
_MONEY = ("price", "cap_price", "margin", "premium", "delivery_charge", "fixed_cost")
_SIZES = ("min_mw", "max_mw", "lot_mw")
_SHARES = ("take_share", "excess_share")
#: The prices of an offer that ``indexation`` changes.
INDEXED = ("price", "cap_price", "margin", "premium")


@dataclass(frozen=True)
class Problem:
    """What keeps a row from a run. ``missing``: a value or a row beside it is not entered yet, so the row may be stored; otherwise a value is wrong."""

    text: str
    missing: bool = False


@dataclass(frozen=True)
class Site:
    name: str
    buses: tuple[str, ...]
    market_price: float | str | None = None
    export_price: float | str | None = None
    price_run: str = ""
    price_bus: str = ""
    resampled: bool = False
    gas_bus: str = ""
    gas_market_price: float | str | None = None

    @property
    def named(self) -> tuple[str, ...]:
        """Every bus the row names."""
        return (*self.buses, self.gas_bus) if self.gas_bus else self.buses

    def bus(self, energy: str) -> str:
        """The bus on which an energy is bought."""
        return self.gas_bus if energy == GAS else self.meter

    def has_price(self, energy: str) -> bool:
        return self.gas_market_price is not None if energy == GAS else self.has_market_price

    @property
    def meter(self) -> str:
        return self.buses[0]

    @property
    def has_market_price(self) -> bool:
        return self.market_price is not None or bool(self.price_run)


@dataclass(frozen=True)
class Offer:
    """One offer. Prices in currency/MWh, sizes in MW, ``fixed_cost`` in currency/MW/year."""

    name: str
    site: str
    kind: str
    structure: str
    max_mw: float
    seller: str = ""
    signed: bool = False
    price: float = 0.0
    cap_price: float = 0.0
    margin: float = 0.0
    premium: float = 0.0
    min_mw: float = 0.0
    lot_mw: float = 0.0
    profile: str = ""
    take_share: float = 0.0
    excess_share: float = 0.0
    delivery_charge: float = 0.0
    fixed_cost: float = 0.0
    renewable: bool = False
    choose_one: str = ""
    energy: str = POWER
    max_mwh: float | None = None  # certificates of a year; None = no limit
    start_from: int | None = None
    start_to: int | None = None
    term_years: float | None = None  # None = no end
    indexation: float = 0.0
    price_year: int | None = None
    in_grid: bool | None = None  # whether the grid model makes its energy already; None = not stated
    sold: bool = False  # a settled contract in which the site takes the side of the seller

    @property
    def dated(self) -> bool:
        """Whether the row says anything about years."""
        return bool(self.indexation) or any(v is not None for v in (self.start_from, self.start_to, self.term_years, self.price_year))

    def at_prices_of(self, factor: float) -> Offer:
        """The offer with the prices that indexation changes, multiplied."""
        return self if factor == 1.0 else replace(self, **{c: getattr(self, c) * factor for c in INDEXED})

    @property
    def delivered(self) -> bool:
        return self.kind == DELIVERED

    @property
    def settled(self) -> bool:
        return self.kind == SETTLED

    @property
    def certificate(self) -> bool:
        return self.kind == CERTIFICATE

    @property
    def needs_market_price(self) -> bool:
        return self.structure != FIXED or self.settled or self.excess_share > 0


@dataclass(frozen=True)
class Line:
    """One line of a tariff. ``price`` in currency/MWh (energy), currency/MW/month (demand), currency/month (fixed) or a share (levy)."""

    tariff: str
    name: str
    site: str
    part: str
    price: float
    months: frozenset[int] = frozenset(range(1, 13))
    days: frozenset[int] = frozenset(range(7))
    hours: frozenset[int] = frozenset(range(24))
    choose_one: str = ""
    from_mwh: float = 0.0
    to_mwh: float | None = None
    demand_basis: str = ""
    demand_of: str = ""
    look_back_months: int = 0
    floor_share: float = 0.0
    earlier_peaks: tuple[float, ...] = ()
    levy_on: tuple[str, ...] = ()
    energy: str = POWER
    from_year: int | None = None
    to_year: int | None = None
    change: float = 0.0
    price_year: int | None = None

    @property
    def dated(self) -> bool:
        """Whether the row says anything about years."""
        return bool(self.change) or any(v is not None for v in (self.from_year, self.to_year, self.price_year))

    def holds_in(self, year: int | None) -> bool:
        return year is None or ((self.from_year is None or self.from_year <= year) and (self.to_year is None or year <= self.to_year))

    def years_said(self) -> str:
        """The years it holds in, in words."""
        first, last = self.from_year, self.to_year
        if first is not None and first == last:
            return f"in {first}"
        return " ".join(p for p in (f"from {first}" if first is not None else "", f"to {last}" if last is not None else "") if p)

    def in_year(self, year: int | None) -> Line:
        """The line with its price in a year."""
        base = self.price_year if self.price_year is not None else self.from_year
        return self if not self.change or year is None or base is None else replace(self, price=self.price * (1.0 + self.change) ** (year - base))

    @property
    def tier(self) -> bool:
        return self.from_mwh > 0 or self.to_mwh is not None

    @property
    def always(self) -> bool:
        return len(self.months) == 12 and len(self.days) == 7 and len(self.hours) == 24


@dataclass(frozen=True)
class Target:
    """A renewable target. ``share`` of the power used [-], ``shortfall_price`` in currency/MWh; ``None`` = it must be met."""

    name: str
    site: str
    share: float
    matching: str
    counts: tuple[str, ...]
    shortfall_price: float | None = None
    year: int | None = None


@dataclass(frozen=True)
class Program:
    """A program that pays own equipment. Prices as in :data:`PROGRAM_COLUMNS`; ``penalty`` ``None`` = every call must be met."""

    name: str
    site: str
    call_hours: float
    available_price: float = 0.0
    available_per: str = PER_YEAR
    delivered_price: float = 0.0
    max_mw: float | None = None
    months: frozenset[int] = frozenset(range(1, 13))
    days: frozenset[int] = frozenset(range(7))
    hours: frozenset[int] = frozenset(range(24))
    calls: str = ""
    most_calls: float | None = None
    rest_hours: float = 0.0
    penalty: float | None = None
    equipment: tuple[str, ...] = ()

    @property
    def always(self) -> bool:
        return len(self.months) == 12 and len(self.days) == 7 and len(self.hours) == 24


@dataclass(frozen=True)
class Risk:
    """How the cost of the plan is looked at under risk; columns as in :data:`RISK_COLUMNS`."""

    name: str
    cvar_level: float
    weights: tuple[float, ...] = ()
    most: tuple[float, ...] = ()
    scenarios: int = 0
    seed: int = 7
    block_hours: float = 24.0
    draws: str = ONLY_PRICE
    price_spread: float = 0.0
    gas_price_spread: float = 0.0
    load_spread: float = 0.0
    volume_spread: float = 0.0


@dataclass(frozen=True)
class Case:
    """A scenario the user states."""

    name: str
    price_factor: float = 1.0
    price_adder: float = 0.0
    gas_price_factor: float = 1.0
    gas_price_adder: float = 0.0
    load_factor: float = 1.0
    volume_factor: float = 1.0


@dataclass
class Tables:
    sites: list[Site] = field(default_factory=list)
    offers: list[Offer] = field(default_factory=list)
    lines: list[Line] = field(default_factory=list)
    targets: list[Target] = field(default_factory=list)
    programs: list[Program] = field(default_factory=list)
    risk: Risk | None = None
    cases: list[Case] = field(default_factory=list)
    off: list[str] = field(default_factory=list)  #: names of the rows with active = no
    problems: list[Problem] = field(default_factory=list)


# ── cells ────────────────────────────────────────────────────────────────────

def blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip()) or (isinstance(value, float) and math.isnan(value))


def text(value: Any) -> str:
    return "" if blank(value) else str(value).strip()


def as_number(value: Any) -> float | None:
    """The finite number in a cell; ``None`` when there is none."""
    try:
        found = math.nan if isinstance(value, bool) else float(value)
    except (TypeError, ValueError):
        return None
    return found if math.isfinite(found) else None


def rows_of(model: dict[str, Any] | None, sheet: str) -> list[dict[str, Any]]:
    """The rows of a sheet that hold something."""
    return [r for r in (model or {}).get(sheet) or [] if isinstance(r, dict) and any(not blank(v) for v in r.values())]


def has_rows(model: dict[str, Any] | None) -> bool:
    return any(rows_of(model, sheet) for sheet in COLUMNS)


def names_in(value: Any, known: Iterable[str] = ()) -> tuple[str, ...]:
    """The names in a cell, separated by a comma. A cell that is one known name stays one, whatever it holds."""
    whole = text(value)
    if whole in set(known):
        return (whole,)
    return tuple(dict.fromkeys(part.strip() for part in whole.split(",") if part.strip()))


def number_or_series(value: Any) -> float | str | None:
    """A cell that holds a number or the name of a series."""
    if blank(value):
        return None
    found = as_number(value)
    return text(value) if found is None else found


def _numbers_in(value: Any, low: int, high: int, words: tuple[str, ...] = ()) -> frozenset[int]:
    """The whole numbers in ``1-3, 11``; ``22-6`` goes over the end. ``words`` may stand for numbers. Raises ``ValueError``."""
    def one(part: str) -> int:
        part = part.strip().lower()
        found = words.index(part) if part in words else int(part)
        if not low <= found <= high:
            raise ValueError(part)
        return found

    if blank(value):
        return frozenset(range(low, high + 1))
    if isinstance(value, float) and value == int(value):
        value = int(value)
    out: set[int] = set()
    for part in str(value).split(","):
        ends = [one(e) for e in part.split("-")]
        if len(ends) > 2:
            raise ValueError(part)
        first, last = ends[0], ends[-1]
        out |= set(range(first, last + 1)) if first <= last else {*range(first, high + 1), *range(low, last + 1)}
    return frozenset(out)


# ── one row ──────────────────────────────────────────────────────────────────

class _Row:
    """Reads the cells of a row and keeps what is wrong with them."""

    def __init__(self, sheet: str, row: dict[str, Any], number: int) -> None:
        self.sheet, self.row = sheet, row
        name = text(row.get(NAMES[sheet]))
        self.where = f"{sheet}, {NAMES[sheet]} {name!r}" if name else f"{sheet} row {number}"
        if sheet == TARIFFS and text(row.get("line")):
            self.where += f", line {text(row['line'])!r}"
        self.problems: list[Problem] = []
        if not name:
            self.missing(NAMES[sheet], "a name")
        if "active" in COLUMNS[sheet]:
            self.yes("active")
        known = COLUMNS[sheet]
        for column, value in row.items():
            if blank(value) or column in known:
                continue
            if column in LATER[sheet]:
                self.wrong(f"{column} is entered ({value}), and {LATER[sheet][column]} is not available yet. Clear it.")
            else:
                self.wrong(f"{column} is no column of this table. The columns are {', '.join(known)}.")

    def wrong(self, said: str) -> None:
        self.problems.append(Problem(f"{self.where}: {said}"))

    def missing(self, column: str, what: str = "") -> None:
        self.problems.append(Problem(f"{self.where}: {column} is missing{f' ({what})' if what else ''}.", missing=True))

    def word(self, column: str, allowed: tuple[str, ...], default: str | None = None) -> str:
        found = text(self.row.get(column)).lower()
        if not found:
            if default is None:
                self.missing(column, f"one of {', '.join(allowed)}")
            return default or ""
        if found in allowed:
            return found
        self.wrong(f"{column} is {found!r}, which is not one of {', '.join(allowed)}.")
        return ""

    def yes(self, column: str) -> bool:
        value = self.row.get(column)
        found = text(value).lower()
        if found in ("", "no", "false", "0", "0.0"):
            return False
        if found in ("yes", "true", "1", "1.0"):
            return True
        self.wrong(f"{column} is {value!r}, which is neither yes nor no.")
        return False

    def number(self, column: str, *, needed: bool = False, least: float | None = None, most: float | None = None, above: float | None = None) -> float:
        """The number of a cell, 0 where it is blank."""
        value = self.row.get(column)
        if blank(value):
            if needed:
                self.missing(column, COLUMNS[self.sheet][column])
            return 0.0
        found = as_number(value)
        if found is None:
            self.wrong(f"{column} is {value!r}, which is not a number.")
            return 0.0
        said = [f"at least {least:g}"] if least is not None and found < least else []
        said += [f"at most {most:g}"] if most is not None and found > most else []
        said += [f"above {above:g}"] if above is not None and found <= above else []
        if said:
            self.wrong(f"{column} is {found:g}; it must be {' and '.join(said)}.")
        return found


    def whole_year(self, column: str) -> int | None:
        """A year; ``None`` where the cell is blank or wrong."""
        if blank(self.row.get(column)):
            return None
        found = self.number(column)
        if found != int(found):
            self.wrong(f"{column} is {found:g}; a year is a whole number.")
        return int(found)


def _first_and_last(r: _Row, first: str, last: str) -> tuple[int | None, int | None]:
    """Two columns with the first and the last year of something."""
    a, b = r.whole_year(first), r.whole_year(last)
    if a is not None and b is not None and b < a:
        r.wrong(f"{last} {b} is before {first} {a}.")
    return a, b


def _term(r: _Row, signed: bool) -> dict[str, Any]:
    """The columns of an offer that say when it begins and ends, and how its prices change."""
    first, last = _first_and_last(r, "start_from", "start_to")
    change, base = r.number("indexation", above=-1.0), r.whole_year("price_year")
    if signed and last is not None:
        r.wrong("start_to is entered, and a contract in force has begun already. Clear it; start_from is the year in which it began.")
    if signed and change and first is None and base is None:
        r.missing("price_year", "the contract is in force and its prices change, so the run needs the year for which they are entered, or start_from")
    return {"start_from": first, "start_to": last, "term_years": None if blank(r.row.get("term_years")) else r.number("term_years", above=0.0), "indexation": change, "price_year": base}


def offer_needs(kind: str, structure: str) -> tuple[str, ...]:
    """The columns an offer must state beside ``offer``, ``kind`` and ``structure``."""
    return ("price",) if kind == CERTIFICATE else (*_NEEDS.get(structure, ()), "max_mw")


def _offer(row: dict[str, Any], number: int) -> tuple[Offer | None, list[Problem]]:
    r = _Row(OFFERS, row, number)
    energy = r.word("energy", ENERGIES, POWER)
    kind = r.word("kind", KINDS)
    structure = r.word("structure", STRUCTURES, FIXED if kind == CERTIFICATE else None)
    if kind == CERTIFICATE:
        return _certificate(r, row, structure)
    if not blank(row.get("max_mwh")):
        r.wrong("max_mwh is entered, and only a certificate uses it. Clear it or choose kind certificate.")
    if structure:
        for column in ("price", "cap_price", "margin", "premium"):
            if not blank(row.get(column)) and column not in _USES[structure]:
                r.wrong(f"{column} is entered, and the structure {structure} does not use it. Clear it or choose another structure.")
    if kind == SETTLED:
        if structure == FOLLOWS:
            r.wrong("a settled offer pays the difference from the market price, and an index offer has none. Choose another structure, or kind delivered.")
        for column in _ONLY_DELIVERED:
            if not blank(row.get(column)):
                r.wrong(f"{column} is entered, and a settled offer delivers no energy. Clear it or choose kind delivered.")
    needed = offer_needs(kind, structure)
    values = {c: r.number(c, needed=c in needed) for c in _MONEY}
    values |= {c: r.number(c, needed=c in needed, above=0.0 if c != "min_mw" else None, least=0.0 if c == "min_mw" else None) for c in _SIZES}
    values |= {c: r.number(c, least=0.0, most=1.0) for c in _SHARES}
    if values["max_mw"] > 0 and values["min_mw"] > values["max_mw"]:
        r.wrong(f"min_mw {values['min_mw']:g} is above max_mw {values['max_mw']:g}.")
    if structure == COLLAR and not blank(row.get("price")) and not blank(row.get("cap_price")) and values["price"] > values["cap_price"]:
        r.wrong(f"the floor (price {values['price']:g}) is above the cap (cap_price {values['cap_price']:g}).")
    sold = r.word("side", SIDES, BUY) == SELL
    if sold and kind == DELIVERED:
        r.wrong("side is sell, and only a settled contract can be sold. Power the site sells is its export_price.")
    signed, renewable, known = r.yes("signed"), r.yes("renewable"), r.yes("in_grid")
    if energy == GAS and not blank(row.get("in_grid")):
        r.wrong("in_grid is entered, and it is about power. Leave it blank for gas.")
    if not signed and values["lot_mw"] > values["max_mw"] > 0:
        r.wrong(f"lot_mw {values['lot_mw']:g} is above max_mw {values['max_mw']:g}, so no lot fits.")
    values |= _term(r, signed)
    if r.problems:
        return None, r.problems
    return Offer(name=text(row["offer"]), site=text(row.get("site")), kind=kind, structure=structure, seller=text(row.get("seller")), signed=signed,
                 renewable=renewable, profile=text(row.get("profile")), choose_one=text(row.get("choose_one")), energy=energy, sold=sold, in_grid=None if blank(row.get("in_grid")) else known, **values), []


def _certificate(r: _Row, row: dict[str, Any], structure: str) -> tuple[Offer | None, list[Problem]]:
    if structure and structure != FIXED:
        r.wrong(f"structure is {structure}, and a certificate has a fixed price. Choose fixed or leave it blank.")
    for column in _NO_CERTIFICATE:
        if not blank(row.get(column)):
            r.wrong(f"{column} is entered, and a certificate is no power and does not use it. Clear it{'; its most is max_mwh' if column == 'max_mw' else '; it can be bought from start_from on' if column == 'start_to' else ''}.")
    if r.word("energy", ENERGIES, POWER) == GAS:
        r.wrong("energy is gas, and a certificate counts in a target for power. Leave energy blank.")
    price, signed = r.number("price", needed=True, least=0.0), r.yes("signed")
    most = None if blank(row.get("max_mwh")) else r.number("max_mwh", above=0.0)
    if signed and most is None:
        r.missing("max_mwh", "a certificate contract in force needs its quantity [MWh/year]")
    r.yes("renewable")
    term = _term(r, signed)
    if r.problems:
        return None, r.problems
    return Offer(name=text(row["offer"]), site=text(row.get("site")), kind=CERTIFICATE, structure=FIXED, max_mw=0.0, seller=text(row.get("seller")), signed=signed, price=price, renewable=True, max_mwh=most, **term), []


def _target(row: dict[str, Any], number: int) -> tuple[Target | None, list[Problem]]:
    r = _Row(TARGETS, row, number)
    share, matching = r.number("share", needed=True, least=0.0, most=1.0), r.word("matching", MATCHING)
    counts = tuple(c.lower() for c in names_in(row.get("counts"))) or ((COUNT_OFFERS, COUNT_OWN) if matching == HOUR else (COUNT_OFFERS, COUNT_OWN, CERTIFICATES))
    if wrong := [c for c in counts if c not in COUNTS]:
        r.wrong(f"counts names {', '.join(map(repr, wrong))}, which is not one of {', '.join(COUNTS)}.")
    if matching == HOUR and (papers := [c for c in (CERTIFICATES, COUNT_SOLD) if c in counts]):
        r.wrong(f"counts names {' and '.join(papers)}, and a target by hour is met only by renewable energy that is used in the same hour. Take that out, or choose matching year or month.")
    price = None if blank(row.get("shortfall_price")) else r.number("shortfall_price", least=0.0)
    year = r.whole_year("year")
    if r.problems:
        return None, r.problems
    return Target(text(row["target"]), text(row.get("site")), share, matching, counts, price, year), []


def _line(row: dict[str, Any], number: int, name: str) -> tuple[Line | None, list[Problem]]:
    r = _Row(TARIFFS, row, number)
    energy = r.word("energy", ENERGIES, POWER)
    part = r.word("part", PARTS)
    price = r.number("price", needed=True, least=0.0 if part == DEMAND_PART else None, above=-1.0 if part == LEVY_PART else None)
    for column in dict.fromkeys(c for columns in PART_USES.values() for c in columns):
        if part and column not in PART_USES[part] and not blank(row.get(column)):
            r.wrong(f"{column} is entered, and the part {part} does not use it. Clear it.")
    when = _when(r)
    more: dict[str, Any] = {}
    if part == ENERGY_PART:
        start, end = r.number("from_mwh", least=0.0), None if blank(row.get("to_mwh")) else r.number("to_mwh")
        if end is not None and end <= start:
            r.wrong(f"to_mwh is {end:g}; it must be above from_mwh ({start:g}).")
        more = {"from_mwh": start, "to_mwh": end}
    elif part == DEMAND_PART:
        more = _demand(r)
    elif part == LEVY_PART:
        more = {"levy_on": names_in(row.get("levy_on"))}
    first, last = _first_and_last(r, "from_year", "to_year")
    change, base = r.number("change", above=-1.0), r.whole_year("price_year")
    if change and first is None and base is None:
        r.missing("price_year", "the price changes from year to year, so the run needs the year for which it is entered, or from_year")
    if r.problems:
        return None, r.problems
    return Line(tariff=text(row["tariff"]), name=name, site=text(row.get("site")), part=part, price=price, choose_one=text(row.get("choose_one")), energy=energy, from_year=first, to_year=last, change=change, price_year=base, **when, **more), []


def _when(r: _Row) -> dict[str, frozenset[int]]:
    """The months, days and hours a row holds in."""
    when: dict[str, frozenset[int]] = {}
    for column, low, high, words, like in (("months", 1, 12, (), "1-3, 11"), ("days", 0, 6, DAYS, "mon-fri, sun"), ("hours", 0, 23, (), "9-17 or 22-6")):
        try:
            when[column] = _numbers_in(r.row.get(column), low, high, words)
        except ValueError:
            r.wrong(f"{column} is {r.row.get(column)!r}, which cannot be read. Write it like {like}.")
    return when


def _program(row: dict[str, Any], number: int) -> tuple[Program | None, list[Problem]]:
    r = _Row(PROGRAMS, row, number)
    when, paid = _when(r), not blank(row.get("available_price"))
    if not paid and blank(row.get("delivered_price")):
        r.missing("available_price or delivered_price", "what the program pays")
    per = r.word("available_per", AVAILABLE_PER, None if paid else PER_YEAR)
    if not paid and not blank(row.get("available_per")):
        r.wrong("available_per is entered without available_price. Enter the price, or clear it.")
    most, calls, penalty = (None if blank(row.get(c)) else r.number(c, least=0.0) for c in ("max_mw", "most_calls", "penalty"))
    values = {"call_hours": r.number("call_hours", needed=True, above=0.0), "rest_hours": r.number("rest_hours", least=0.0),
              "available_price": r.number("available_price", least=0.0), "delivered_price": r.number("delivered_price")}
    if r.problems:
        return None, r.problems
    return Program(name=text(row["program"]), site=text(row.get("site")), available_per=per, max_mw=most, most_calls=calls, penalty=penalty, calls=text(row.get("calls")),
                   equipment=names_in(row.get("equipment")), **when, **values), []


def _numbers(r: _Row, column: str, most: float | None = None) -> tuple[float, ...]:
    """One number or several, separated by a comma."""
    value = r.row.get(column)
    if blank(value):
        return ()
    found = [as_number(p) for p in ([value] if as_number(value) is not None else text(value).strip("[]").split(","))]
    if any(f is None or (most is not None and not 0 <= f <= most) for f in found):
        r.wrong(f"{column} is {value!r}; it must be one number or several separated by a comma{'' if most is None else f', each from 0 to {most:g}'}.")
        return ()
    return tuple(dict.fromkeys(f for f in found if f is not None))


def _whole(r: _Row, column: str, default: int, least: float) -> int:
    if blank(r.row.get(column)):
        return default
    found = r.number(column, least=least)
    if found != int(found):
        r.wrong(f"{column} is {found:g}; it must be a whole number.")
    return int(found)


def _risk(row: dict[str, Any], number: int) -> tuple[Risk | None, list[Problem]]:
    r = _Row(RISK, row, number)
    level = r.number("cvar_level", needed=True, least=0.0)
    if level >= 1:
        r.wrong(f"cvar_level is {level:g}; it must be below 1, for the worst part of the scenarios is 1 - cvar_level.")
    found = {
        "weights": _numbers(r, "risk_weight", 1.0), "most": _numbers(r, "cvar_most"), "scenarios": _whole(r, "scenarios", 0, 1), "seed": _whole(r, "seed", 7, 0),
        "block_hours": 24.0 if blank(row.get("block_hours")) else r.number("block_hours", above=0.0), "draws": r.word("draws", DRAWS, ONLY_PRICE),
        **{c: r.number(c, least=0.0) for c in ("price_spread", "gas_price_spread", "load_spread", "volume_spread")},
    }
    if not found["scenarios"]:
        r.problems += [Problem(f"{r.where}: {c} is entered, and no scenarios are drawn. Enter scenarios, or clear it.", missing=True)
                       for c in ("draws", "block_hours", "seed", "price_spread", "gas_price_spread", "load_spread", "volume_spread") if not blank(row.get(c))]
    return (None if r.problems else Risk(text(row["risk"]), level, **found)), r.problems


def _case(row: dict[str, Any], number: int) -> tuple[Case | None, list[Problem]]:
    r = _Row(CASES, row, number)
    found = {c: 1.0 if blank(row.get(c)) else r.number(c, **({} if "price" in c else {"least": 0.0})) for c in ("price_factor", "gas_price_factor", "load_factor", "volume_factor")}
    found |= {c: r.number(c) for c in ("price_adder", "gas_price_adder")}
    return (None if r.problems else Case(text(row["scenario"]), **found)), r.problems


def _read_risk(model: dict[str, Any] | None, out: Tables) -> None:
    """The table of risk and the scenarios the user states."""
    rows, stated = _active(model, RISK, out.off), _active(model, CASES, out.off)
    for i, row in enumerate(stated, start=1):
        case, problems = _case(row, i)
        out.problems += problems
        out.cases += [case] if case else []
    out.problems += _twice([c.name for c in out.cases], CASES, "scenario")
    if len(rows) > 1:
        out.problems.append(Problem(f"{RISK} has {len(rows)} rows, and a run has one. Keep one, or set active = no for the others."))
    if stated and not rows:
        out.problems.append(Problem(f"{RISK} has no row, and {CASES} has scenarios: cvar_level is missing ({RISK_COLUMNS['cvar_level']}).", missing=True))
    for i, row in enumerate(rows[:1], start=1):
        out.risk, problems = _risk(row, i)
        out.problems += problems
        if out.risk and not out.risk.scenarios and not stated:
            out.problems.append(Problem(f"{RISK}, risk {out.risk.name!r}: there are no scenarios. Enter scenarios (how many are drawn), or rows of {CASES}.", missing=True))


def _active(model: dict[str, Any] | None, sheet: str, off: list[str]) -> list[dict[str, Any]]:
    """The rows of a sheet that take part in a run. ``off`` takes the names of the others. A word that is neither yes nor no stays for the reading of the row."""
    out = []
    for row in rows_of(model, sheet):
        if text(row.get("active")).lower() in ("no", "false", "0", "0.0"):
            off.append(text(row.get(NAMES[sheet])) or "a row without a name")
        else:
            out.append(row)
    return out


def _demand(r: _Row) -> dict[str, Any]:
    """The columns of a demand line that say which power is paid."""
    basis, of = r.word("demand_basis", BASES), r.word("demand_of", DEMAND_OF, OF_TARIFF)
    if basis != LAST_MONTHS:
        for column in _LOOK_BACK:
            if basis and not blank(r.row.get(column)):
                r.wrong(f"{column} is entered, and demand_basis {basis} does not use it. Clear it or choose {LAST_MONTHS}.")
        return {"demand_basis": basis, "demand_of": of}
    months, share = r.number("look_back_months", needed=True, least=1.0), r.number("floor_share", needed=True, least=0.0, most=1.0)
    if months != int(months):
        r.wrong(f"look_back_months is {months:g}; it must be a whole number.")
    stated = r.row.get("earlier_peaks")
    peaks = [as_number(p) for p in ([stated] if as_number(stated) is not None else text(stated).strip("[]").split(","))]
    if blank(stated):
        r.missing("earlier_peaks", COLUMNS[TARIFFS]["earlier_peaks"])
    elif any(p is None or p < 0 for p in peaks):
        r.wrong(f"earlier_peaks is {stated!r}; it must be numbers of 0 or more [MW], separated by a comma.")
    elif months >= 1 and len(peaks) not in (1, int(months)):
        r.wrong(f"earlier_peaks has {len(peaks)} values; it needs {int(months)}, one for each month of look_back_months, or one number for all.")
    return {"demand_basis": basis, "demand_of": of, "look_back_months": int(months), "floor_share": share, "earlier_peaks": tuple(p for p in peaks if p is not None)}


def _site(row: dict[str, Any], number: int, buses: Iterable[str]) -> tuple[Site | None, list[Problem]]:
    r = _Row(SITES, row, number)
    found = names_in(row.get("buses"), buses)
    if not found:
        r.missing("buses", "the bus with the meter first")
    run, bus = text(row.get("price_run")), text(row.get("price_bus"))
    if run and not blank(row.get("market_price")):
        r.wrong("market_price and price_run are both entered. Keep one of them.")
    if run and not bus:
        r.missing("price_bus", "the bus of the stored run whose price is taken")
    resampled = r.yes("resampled")
    if r.problems:
        return None, r.problems
    return Site(text(row["site"]), found, number_or_series(row.get("market_price")), number_or_series(row.get("export_price")), run, bus, resampled,
                text(row.get("gas_bus")), number_or_series(row.get("gas_market_price"))), []


def line_names(rows: list[dict[str, Any]]) -> list[str]:
    """The name of each tariff line: its own, else its part and its number within that part of the tariff."""
    seen: dict[tuple[str, str], int] = {}
    out = []
    for row in rows:
        key = (text(row.get("tariff")), text(row.get("part")).lower())
        seen[key] = seen.get(key, 0) + 1
        out.append(text(row.get("line")) or f"{key[1] or 'line'} {seen[key]}")
    return out


# ── all rows ─────────────────────────────────────────────────────────────────

def _twice(names: list[Any], sheet: str, what: str) -> list[Problem]:
    return [Problem(f"{sheet}: {what} {name!r} is there twice. Each needs a name of its own.") for name in dict.fromkeys(n for n in names if names.count(n) > 1)]


def _placed(rows: list[Any], sheet: str, sites: list[str], given: bool) -> tuple[list[Any], list[Problem]]:
    """The rows with their site filled in, and those whose site is not there. ``given``: the sheet of sites has rows, if only unreadable ones."""
    out, problems = [], []
    for row in rows:
        where = f"{sheet}, {NAMES[sheet]} {row.tariff if sheet == TARIFFS else row.name!r}"
        if row.site and row.site not in sites:
            if given and not sites:
                continue  # the row of the site says what is wrong
            problems.append(Problem(f"{where}: the site {row.site!r} is not in {SITES}{f'. Sites: {chr(44).join(sites)}' if sites else ''}."))
        elif not row.site and len(sites) > 1:
            problems.append(Problem(f"{where}: site is missing (there are several: {', '.join(sites)}).", missing=True))
        elif row.site or sites:
            out.append(row if row.site else replace(row, site=sites[0]))
    return out, problems


def read(model: dict[str, Any] | None) -> Tables:
    """Every readable row, and every problem of the others. Nothing is raised: a table is also read while it is being filled."""
    out = Tables()
    buses = [text(r.get("name")) for r in rows_of(model, "buses")]
    site_rows = rows_of(model, SITES)
    for i, row in enumerate(site_rows, start=1):
        site, problems = _site(row, i, buses)
        out.problems += problems
        out.sites += [site] if site else []
    offers: list[Offer] = []
    for i, row in enumerate(_active(model, OFFERS, out.off), start=1):
        offer, problems = _offer(row, i)
        out.problems += problems
        offers += [offer] if offer else []
    rows, lines = [{**r, "line": name} for r, name in zip(rows_of(model, TARIFFS), line_names(rows_of(model, TARIFFS)), strict=True)], []
    rows = _active({TARIFFS: rows}, TARIFFS, out.off)
    for i, (row, name) in enumerate(zip(rows, line_names(rows), strict=True), start=1):
        line, problems = _line(row, i, name)
        out.problems += problems
        lines += [line] if line else []
    out.problems += _twice([text(r.get("site")) for r in site_rows if text(r.get("site"))], SITES, "site")
    out.problems += _twice([o.name for o in offers], OFFERS, "offer")
    targets: list[Target] = []
    for i, row in enumerate(_active(model, TARGETS, out.off), start=1):
        target, problems = _target(row, i)
        out.problems += problems
        targets += [target] if target else []
    out.problems += _twice([t.name for t in targets], TARGETS, "target")
    programs: list[Program] = []
    for i, row in enumerate(_active(model, PROGRAMS, out.off), start=1):
        program, problems = _program(row, i)
        out.problems += problems
        programs += [program] if program else []
    out.problems += _twice([p.name for p in programs], PROGRAMS, "program")
    _read_risk(model, out)
    out.off = list(dict.fromkeys(out.off))
    out.problems += [Problem(f"{TARIFFS}, tariff {t!r}: the line {n!r} is there twice. Give each line a name of its own.")
                     for t, n in dict.fromkeys(k for k in [(x.tariff, x.name) for x in lines] if [(x.tariff, x.name) for x in lines].count(k) > 1)]
    names = list(dict.fromkeys(text(r.get("site")) for r in site_rows if text(r.get("site"))))
    out.offers, wrong_offers = _placed(offers, OFFERS, names, bool(site_rows))
    out.lines, wrong_lines = _placed(lines, TARIFFS, names, bool(site_rows))
    out.targets, wrong_targets = _placed(targets, TARGETS, names, bool(site_rows))
    out.programs, wrong_programs = _placed(programs, PROGRAMS, names, bool(site_rows))
    out.problems += [*wrong_offers, *dict.fromkeys(wrong_lines), *wrong_targets, *wrong_programs]
    owner: dict[str, str] = {}
    for site in out.sites:
        if site.gas_bus in site.buses:
            out.problems.append(Problem(f"{SITES}, site {site.name!r}: gas_bus {site.gas_bus!r} is also one of its buses. Gas needs a bus of its own."))
        for bus in dict.fromkeys(site.named):
            if owner.setdefault(bus, site.name) != site.name:
                out.problems.append(Problem(f"{SITES}: the bus {bus!r} is in two sites, {owner[bus]!r} and {site.name!r}."))
    for group in dict.fromkeys(o.choose_one for o in out.offers if o.choose_one):
        if len(signed := [o.name for o in out.offers if o.choose_one == group and o.signed]) > 1:
            out.problems.append(Problem(f"{OFFERS}: {', '.join(signed)} are signed, and at most one offer of the group {group!r} (choose_one) can be."))
    for name in names:
        of_site = [x for x in out.lines if x.site == name]
        for tariff in dict.fromkeys(x.tariff for x in of_site):
            if len({x.energy for x in of_site if x.tariff == tariff}) > 1:
                out.problems.append(Problem(f"{TARIFFS}, tariff {tariff!r}: some lines are for power and some for gas. Enter the same energy for all, and a tariff of its own for the other."))
        for energy in ENERGIES:
            out.problems += _tariffs_of([x for x in of_site if x.energy == energy], name, energy)
    for site in (s for s in out.sites if not s.gas_bus):
        if rows := [f"tariff {t!r}" for t in dict.fromkeys(x.tariff for x in out.lines if x.site == site.name and x.energy == GAS)] + [f"offer {o.name!r}" for o in out.offers if o.site == site.name and o.energy == GAS]:
            out.problems.append(Problem(f"{SITES}, site {site.name!r}: gas_bus is missing, and {', '.join(rows)} sell{'s' if len(rows) == 1 else ''} gas.", missing=True))
    return out


def _tariffs_of(lines: list[Line], site: str, energy: str) -> list[Problem]:
    """What is wrong between the lines of the tariffs of one site for one energy."""
    out: list[Problem] = []
    tariffs: dict[str, list[Line]] = {}
    for x in lines:
        tariffs.setdefault(x.tariff, []).append(x)
    groups = {t: list(dict.fromkeys(x.choose_one for x in of if x.choose_one)) for t, of in tariffs.items()}
    out += [Problem(f"{TARIFFS}, tariff {t!r}: its lines are in several groups ({', '.join(g)}). Enter one choose_one.") for t, g in groups.items() if len(g) > 1]
    if len(tariffs) > 1 and ([] in groups.values() or len({g[0] for g in groups.values()}) > 1):
        out.append(Problem(f"{TARIFFS}: the site {site!r} has {len(tariffs)} tariffs for {energy} ({', '.join(tariffs)}), and only one can be in force. "
                           "Enter the same choose_one for all of them, and the run takes the cheapest; or keep one.", missing=True))
    for tariff, of in tariffs.items():
        out += _levies(tariff, of)
        out += list(dict.fromkeys(p for first, last in year_spans(of) for p in _tiers(tariff, [x for x in of if x.holds_in(last if first is None else first)])))
    return out


def year_spans(lines: list[Line]) -> list[tuple[int | None, int | None]]:
    """The spans of years in which the same lines hold: ``(first, last)``; ``None`` = no end. One span without an end where no line states a year."""
    cuts = sorted({x.from_year for x in lines if x.from_year is not None} | {x.to_year + 1 for x in lines if x.to_year is not None})
    if not cuts:
        return [(None, None)]
    spans = [(None, cuts[0] - 1), *((a, b - 1) for a, b in pairwise(cuts)), (cuts[-1], None)]
    return [(a, b) for a, b in spans if any(x.holds_in(b if a is None else a) for x in lines)]


def _levies(tariff: str, lines: list[Line]) -> list[Problem]:
    known = {*(PARTS[:-1]), *(x.name for x in lines if x.part != LEVY_PART)}
    return [Problem(f"{TARIFFS}, tariff {tariff!r}, line {x.name!r}: levy_on names {', '.join(map(repr, gone))}, which is no part and no line of this tariff that a levy can be taken on. "
                    f"There are: {', '.join(sorted(known))}.", missing=True)
            for x in lines if x.part == LEVY_PART and (gone := [n for n in x.levy_on if n not in known])]


def tier_stacks(lines: list[Line], month: int) -> list[list[Line]]:
    """The tiers of a month that belong together, lowest first: lines that hold on the same days and in the same hours."""
    found: dict[Any, list[Line]] = {}
    for x in lines:
        if x.part == ENERGY_PART and x.tier and month in x.months:
            found.setdefault((x.days, x.hours), []).append(x)
    return [sorted(s, key=lambda x: x.from_mwh) for s in found.values()]


def _tiers(tariff: str, lines: list[Line]) -> list[Problem]:
    """Gaps and overlaps of the tiers. Lines are one set of tiers when they hold on the same days and in the same hours."""
    said: list[str] = []
    for stack in (s for month in range(1, 13) for s in tier_stacks(lines, month)):
        first, last = stack[0], stack[-1]
        if first.from_mwh > 0:
            said.append(f"no tier has a price below {first.from_mwh:g} MWh, where line {first.name!r} begins. Enter a tier from 0")
        for a, b in pairwise(stack):
            if a.to_mwh is None or a.to_mwh > b.from_mwh:
                said.append(f"the tiers {a.name!r} and {b.name!r} overlap: {a.name!r} ends at {'no quantity' if a.to_mwh is None else f'{a.to_mwh:g} MWh'} and {b.name!r} begins at {b.from_mwh:g} MWh")
            elif a.to_mwh < b.from_mwh:
                said.append(f"no tier has a price between {a.to_mwh:g} MWh, where {a.name!r} ends, and {b.from_mwh:g} MWh, where {b.name!r} begins")
        if last.to_mwh is not None:
            said.append(f"no tier has a price above {last.to_mwh:g} MWh, where line {last.name!r} ends. Leave to_mwh of the last tier blank")
    return [Problem(f"{TARIFFS}, tariff {tariff!r}: {s}. Tiers belong together when they hold in the same months, days and hours.", missing=True) for s in dict.fromkeys(said)]
