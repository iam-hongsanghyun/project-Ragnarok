r"""The lowest price of a seller and the highest price of a buyer for one ppa, before it is signed.

Algorithm:
    Seller, a project that is not built: :mod:`backend.market.market.companies.project_finance.contract_price`. Seller, a plant that stands (its investment is spent):

    $$ p^{low} = \frac{\sum_y (\pi + r^{o})\,Q^{s}_y - \sum_y (F^0_y + r^{c}\,Q^{tk}_y)}{\sum_y (Q^{s}_y + F^1_y)} $$
    ASCII: p_low = (sum (pi + r_o)*Q_s - sum (F0 + r_c*Q_tk)) / sum (Q_s + F1)

    Buyer:

    $$ p^{high} = \frac{\sum_y v^y \Big[\sum_t h_t\big(x^{on}_t T^{on}_{y,t} + x^{gr}_t (T_{y,t} - g)\big) + (w - o)\,Q^{tk}_y + R_y\Big]}{\sum_y v^y\,Q^{p}_y}, \qquad v = \frac{1}{1+\rho} $$
    ASCII: p_high = sum v^y*[sum h*(x_on*T_on + x_gr*(T - g)) + (w - o)*Q_tk + R] / sum v^y*Q_p

    :math:`\pi`: expected market price, :math:`T`: tariff the buyer no longer pays, :math:`g`: grid charge, :math:`o`: other charge, :math:`w`: value of renewable use (currency/MWh);
    :math:`Q^s`: energy that leaves the market for the contract, :math:`F^0 + F^1 p`: penalties and payments for energy not taken; :math:`x^{on}, x^{gr}`: MW taken at the site and
    through the grid, :math:`h`: hours; :math:`Q^{tk}`: energy taken, :math:`Q^p`: energy the buyer pays for; :math:`R`: penalties, replacement and resale the buyer gets (currency);
    :math:`\pi` and :math:`Q^s` count the hours in which the plant sells. In merit those are the hours with :math:`\pi_t \ge c + c^{CO2}`, with :math:`c^{CO2}` the carbon in its offer
    (:mod:`backend.market.policy.carbon.carbon`: the higher of price and floor, on the paid share).  ASCII: sells in t if price[t] >= c + c_CO2
    :math:`r^o, r^c`: certificate income of the seller per MWh in the market and under the ppa; :math:`\rho`: discount rate of the buyer (1/yr).

Energy and payments of both sides come from one settlement (:mod:`backend.market.market.companies.project_finance.coverage`), the one the ledger uses. The use is today's.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from typing import Any

import numpy as np

from backend.app.exchange import Row, Tables
from backend.app.exchange.lookups import Cells
from backend.app.hook_registry.table import use as from_table
from backend.market.market.companies.project_finance.coverage import Kept, Year
from backend.market.market.companies.project_finance.inputs import Case
from backend.market.market.companies.project_finance.outlook import Expected, History
from backend.market.policy.carbon.carbon import Carbon
from backend.market.policy.support.policy_reach import Subject

from ..contract_terms import COLUMNS, price_in
from ..refund_rules import Worth
from ..tariff_rules import Found
from ..tariffs import Tariffs

discount_factors = from_table("discounting.discount_factors")
ExchangeError = from_table("exchange.ExchangeError")
is_blank = from_table("exchange.is_blank")
Grants = from_table("support.Grants")
is_named = from_table("exchange.is_named")
name_of = from_table("exchange.name_of")
rows_of = from_table("exchange.rows_of")
PolicyCertificates = from_table("support.Certificates")
NoAnswer = from_table("project_finance.NoAnswer")
Income = from_table("project_finance.Income")
lowest_price = from_table("project_finance.lowest_price")
with_contract = from_table("project_finance.with_contract")
by_year = from_table("project_finance.by_year")
to_seller = from_table("project_finance.to_seller")
typical = from_table("project_finance.typical")
CONTRACTS = from_table("project_finance.CONTRACTS")
HOURS = from_table("project_finance.HOURS")
OUTLOOKS = from_table("project_finance.OUTLOOKS")
PROJECTS = from_table("project_finance.PROJECTS")
find = from_table("project_finance.find")
narrowest = from_table("project_finance.narrowest")
policy_rows = from_table("project_finance.policy_rows")
unit_of = from_table("project_finance.unit_of")
NoPrice = from_table("project_finance.NoPrice")
look = from_table("project_finance.look")
prepare = from_table("project_finance.prepare")

OFFERS = "RAGNAROK_SimPpaOffers"
#: The columns of an offer that go into the contract as they are.
TERMS = tuple(c for c in COLUMNS if c != "quantity_form")


@dataclass(frozen=True)
class Plant:
    """What is sold: a project that is not built, or a plant that stands."""

    name: str
    seller: str
    case: Case  # with the tables before the contract
    new: bool
    running: bool = True


@dataclass(frozen=True)
class Seller:
    """The seller's side."""

    price: float  # currency/MWh
    other: float | None  # worth of the other way: currency/MW for a project, currency/MWh for a plant that stands
    from_need: bool  # the other way loses money, so it is the required price under the contract
    market_price: float  # currency/MWh


@dataclass(frozen=True)
class Buyer:
    """The buyer's side: the price, and what it is made of per MWh paid for (currency/MWh)."""

    price: float
    tariff: float
    grid_charge: float
    other_charge: float
    renewable_value: float
    received: float  # penalties, replacement and resale


@dataclass(frozen=True)
class Pair:
    """One seller and one buyer under one offer."""

    offer: str
    seller: str
    buyer: str
    plant: str
    contract: Row  # the row for RAGNAROK_SimContracts, without a price
    mw: float = 0.0  # largest MW taken
    mwh: float = 0.0  # energy taken in the first year
    lowest: Seller | None = None
    highest: Buyer | None = None
    why: str = ""  # why there is no price range
    missing: bool = False  # ``why`` is an input that is missing or wrong, not a pair that does not fit
    notes: tuple[str, ...] = field(default=())

    @property
    def gain(self) -> float:
        """What both gain together in a year (currency)."""
        return (self.highest.price - self.lowest.price) * self.mwh if self.lowest and self.highest else 0.0

    @property
    def fits(self) -> bool:
        return self.lowest is not None and self.highest is not None and self.lowest.price <= self.highest.price


class NoPair(Exception):
    """The two have nothing to sign."""


def _text(value: Any) -> str:
    return "" if is_blank(value) else str(value).strip()


def draft(offer: Cells, plant: Plant, buyer: str) -> Row:
    """The contract row of a pair, without price and quantity. A project counts its years from its start, a running plant from the year of the decision.

    ``quantity_form`` is always stated: the finance of the seller then counts the hours in which the buyer uses the output, not all output up to the quantity.
    """
    years, year = offer.whole("years", 1), plant.case.year
    row: Row = {"contract": f"{offer.row['offer']}: {plant.name} - {buyer} {year}", "kind": "ppa", "seller": plant.seller, "buyer": buyer, "subject": plant.name, "price": 0.0,
                "price_unit": "currency/MWh", "quantity_form": "as_produced"}
    row |= {"from_year": year, "to_year": year + years - 1} if not plant.new and plant.running else {"years": years}
    return row | {c: offer.row[c] for c in TERMS if not is_blank(offer.row.get(c))}


def _outlook(plant: Plant, history: History) -> Expected:
    """What a plant that stands can expect in the market. Where it sells in merit, its running cost holds the carbon of the policy as its offers do."""
    case = plant.case
    row = narrowest(rows_of(case.tables, OUTLOOKS), case.places())
    if row is None:
        raise ExchangeError(f"{OUTLOOKS}: no row for {plant.name}, so what it earns without the contract is not known")
    found = look(case, history, case.project.optional("variable_cost", 0.0), ("nominal" if row.row.get("terms") == "nominal" else "real", 0.0, None), f"{case.year}-01-01",
                 carbon=_carbon(plant, history))
    assert found is not None
    return found


def _carbon(plant: Plant, history: History) -> Callable[[int], float] | None:
    """What the running cost of a plant that stands holds for carbon in a year (currency/MWh); ``None``: no policy."""
    case = plant.case
    if not case.policy:
        return None
    carbon: Carbon = history.once(("carbon", case.policy), lambda: Carbon(case.tables, case.policy))
    subject, rate = _subject(plant), case.project.optional("co2", 0.0, 0)
    return lambda year: carbon.offered(subject, year, rate)


def _named(case: Case) -> str | None:
    """The contract the policy opens for a project."""
    chosen = policy_rows(case).get("long_contract") if case.project.table == PROJECTS else None
    return str(chosen.row["value"]) if chosen else None


def _kept(plant: Plant, row: Row, outlook: Expected, history: History) -> list[Kept]:
    """The contract in each of its years."""
    case = with_contract(plant.case, row, 0.0)
    whole = HOURS * history.yearly_availability(case.project)
    life = case.project.whole("life_years", 1) if plant.new else _years(row)
    found = by_year(case, min(life, _years(row)), outlook.energy, whole * outlook.sold_share * outlook.curtailed_share, outlook.compensated, _named(plant.case), history)
    name = str(row["contract"])
    if any(name not in kept for kept in found):
        raise NoPair("the contract is not in force in all its years")
    return [kept[name] for kept in found]


def _years(row: Row) -> int:
    return int(row["years"]) if "years" in row else int(row["to_year"]) - int(row["from_year"]) + 1


def _with_quantity(offer: Cells, plant: Plant, buyer: str, outlook: Expected, history: History, year: Year) -> tuple[Row, float, float]:
    """The contract with the quantity that output and use allow, its MW and its MWh in the first year.

    A minimum supply is a share of the stated quantity, so the quantity is then the energy of a year; else it is the largest power, a limit.
    """
    row = draft(offer, plant, buyer)
    bare = {k: v for k, v in row.items() if k not in ("take_or_pay", "min_supply", "shortfall_rule", "shortfall_price", "settlement", "untaken", "curtailment_counts", "min_mw")}
    take = _kept(plant, bare, outlook, history)[0].take
    mw, mwh = float(take.taken.max()), year.mwh(take.taken)
    if mwh <= 1e-9:
        raise NoPair("no hour in which the plant has output and the buyer has use left")
    if not is_blank(row.get("min_mw")) and mw < offer.number_in("min_mw", 0):
        raise NoPair(f"{mw:g} MW are left, below min_mw of {offer.number_in('min_mw'):g}")
    quantity = {"quantity": mwh, "quantity_unit": "MWh/year"} if not is_blank(row.get("min_supply")) else {"quantity": mw, "quantity_unit": "MW"}
    return row | quantity, mw, mwh


def _certificates(plant: Plant) -> tuple[float, float]:
    """What a plant that stands earns by certificates per MWh, without a contract and under a ppa (currency/MWh)."""
    case, subject = plant.case, _subject(plant)
    income = Income.of(case, subject)
    if "ppa" in income.lacking:
        raise ExchangeError(income.lacking["ppa"])
    policy = PolicyCertificates(case.tables, case.policy).of(subject, case.year) if case.policy else None
    return policy[0] if policy else income.free, income.ppa


def _seller_certificates(plant: Plant, first: int) -> bool:
    """Whether the seller has the certificates of what it sells under a ppa."""
    s = plant.case.subject() if plant.new else _subject(plant)
    grant = Grants(plant.case.tables).of(s, first)
    return grant is not None and grant.weight > 0 and grant.under("ppa", plant.name) == "seller"


def _subject(plant: Plant) -> Subject:
    row = plant.case.project.row
    return Subject(plant.name, _text(row.get("built_from")), plant.seller, plant.case.actor_type, name_of(row.get("carrier")), name_of(row.get("bus")))


def tariffs_of(tables: Tables, buyer: str, year: Year, of: int, sheet: Tariffs) -> dict[str, np.ndarray]:
    """Demand of a buyer -> its supply tariff in the calendar year ``of``, hour by hour (currency/MWh). A demand without one is named."""
    out: dict[str, np.ndarray] = {}
    demands, found = [d for (actor, _, d) in year.demands if actor == buyer], Found(tables)
    worth = Worth(tables)
    home = {str(d["demand"]): str(d["site"]) for d in tables.get("RAGNAROK_SimDemands") or []}
    for c in rows_of(tables, CONTRACTS):
        if str(c.row["kind"]) != "tariff" or c.row.get("status") == "offered" or not is_named(c.row["buyer"], buyer, year.kinds):
            continue
        if not c.optional("from_year", of) <= of <= c.optional("to_year", of) or unit_of(c.text("price_unit")) != "currency/MWh":
            continue
        for d in demands:
            if d in out or (c.has("subject") and str(c.row["subject"]) in {x for (_, _, x) in year.demands} and str(c.row["subject"]) != d):
                continue
            if c.has("quantity"):
                raise c.stop(f"the tariff has a quantity, so what {buyer} saves by a ppa is not known. Leave quantity blank")
            name = str(c.row["contract"])
            out[d] = sheet.prices(name, year.labels, of) if sheet.has(name) else np.full(len(year.labels), price_in(c.row, c.number, c.number_in("price"), of))
            if found:  # what a tariff that follows cost adds; its capacity part stays with whoever buys a ppa
                out[d] = out[d] + found.of(str(c.row["seller"]), d, home[d], of)[0]
            if worth:  # a refund per MWh goes with the MWh of the tariff; a lump sum is paid either way
                out[d] = out[d] - worth.per_mwh(d, home[d], of, out[d])
    if lost := [d for d in demands if d not in out]:
        raise ExchangeError(f"{CONTRACTS}: no tariff per MWh of {buyer} for {', '.join(lost)} in {of}, so what a ppa saves then is not known")
    return out


def _mean_tariff(year: Year, buyer: str, prices: dict[str, np.ndarray], site: str | None = None, served: tuple[str, np.ndarray] | None = None) -> np.ndarray:
    """The tariff by hour, by the use of each demand. ``served``: a site and the MW of it that are covered already."""
    uses = {d: mw for (actor, s, d), mw in year.demands.items() if actor == buyer and site in (None, s)}
    if served is not None:
        whole = year.uses[buyer, served[0]]
        left = 1 - np.divide(served[1], whole, out=np.zeros(len(whole)), where=whole > 0)
        uses = {d: mw * (left if (buyer, served[0], d) in year.demands else 1.0) for d, mw in uses.items()}
    zero = np.zeros(len(year.labels))
    use = sum(uses.values(), zero)
    plain = sum((prices[d] for d in uses), zero) / max(len(uses), 1)
    return np.divide(sum((prices[d] * mw for d, mw in uses.items()), zero), use, out=plain, where=use > 0)


def seller_lowest(plant: Plant, row: Row, history: History, *, other: float | None = None) -> Seller:
    """The lowest price at which the seller signs the contract ``row`` (its price is not read).

    Args:
        plant: What it sells, with the tables before the contract.
        row: The contract with its quantity and terms.
        history: Hours and past prices of the same tables.
        other: Its best other way of selling, when that is not the market: worth of the equity on the start-up day (currency/MW) of a project,
            income per MWh (currency/MWh) of a plant that stands.
    """
    if plant.new:
        found = lowest_price(plant.case, history, f"{plant.case.year}-01-01", row, other)
        return Seller(found.price, found.other, found.other_loses, found.market_price)
    outlook, size, year = _outlook(plant, history), plant.case.size, typical(history, plant.case.start)
    kept = _kept(plant, row, outlook, history)
    paid = [[to_seller(replace(k, contract=replace(k.contract, row={**k.contract.row, "price": p})), plant.name, size, year) for k in kept] for p in (0.0, 1.0)]
    energy = sum(p.mwh for p in paid[0])
    fixed, slope = sum(p.fixed for p in paid[0]), sum(b.fixed - a.fixed for a, b in zip(*paid, strict=True)) + energy
    if slope <= 0:
        raise NoPair("the contract pays for no energy")
    free, under = _certificates(plant)
    taken = sum(p.taken for p in paid[0])
    worth = outlook.price * energy + free * taken if other is None else other * energy
    return Seller((worth - fixed - under * taken) / slope, worth / energy if energy else outlook.price, False, outlook.price)


def buyer_highest(plant: Plant, row: Row, history: History, *, offer: Cells, inflation: float = 0.0) -> Buyer:
    """The highest price at which the buyer signs the contract ``row`` (its price is not read).

    Args:
        plant: What is sold, with the tables before the contract.
        row: The contract with its quantity and terms.
        history: Hours and past prices of the same tables.
        offer: The row with ``renewable_value`` and ``discount_rate`` of the buyer.
        inflation: Yearly growth of the expected market price, for resale and replacement.
    """
    buyer, year = str(row["buyer"]), typical(history, plant.case.start)
    outlook = prepare(plant.case, history, f"{plant.case.year}-01-01")[1] if plant.new else _outlook(plant, history)
    if outlook is None:
        raise plant.case.project.stop(f"{OUTLOOKS} has no row for {plant.name}")
    sheet = Tariffs(plant.case.tables)
    value = 0.0 if _seller_certificates(plant, plant.case.start) else offer.optional("renewable_value", 0.0)
    parts, paid = [], []
    for t, k in enumerate(_kept(plant, row, outlook, history)):
        of = plant.case.start + t
        prices, due, terms = tariffs_of(plant.case.tables, buyer, year, of, sheet), k.settled.due, k.terms
        through = k.take.taken - k.take.on_site
        served = (terms.on_site, k.take.on_site) if terms.on_site else None
        saved = float((through * _mean_tariff(year, buyer, prices, served=served) * year.hours).sum())
        if terms.on_site:
            saved += float((k.take.on_site * _mean_tariff(year, buyer, prices, terms.on_site) * year.hours).sum())
        market = outlook.price * (1 + inflation) ** t
        got = due.penalty + market * (due.replaced + (due.unused if terms.untaken == "buyer" else 0.0))
        parts.append((saved, -year.mwh(through) * terms.grid_charge, -k.settled.taken * terms.other_charge, k.settled.taken * value, got))
        paid.append(k.settled.taken + due.unused - due.made_up + due.replaced)
    amounts, mwh = np.array(parts), np.array(paid)
    each = np.divide(amounts.sum(axis=1), mwh, out=np.zeros(len(mwh)), where=mwh > 0)
    if offer.has("discount_rate"):
        weight = discount_factors(offer.number_in("discount_rate", 0), np.arange(1.0, len(mwh) + 1))
    elif np.ptp(each) > 1e-9 * max(1.0, float(np.abs(each).max())):
        raise offer.stop(f"discount_rate is blank, and what {buyer} saves differs between the years of the contract")
    else:
        weight = np.ones(len(mwh))
    whole = float((mwh * weight).sum())
    if whole <= 0:
        raise NoPair("the buyer pays for no energy")
    tariff, grid, more, green, got = ((amounts * weight[:, None]).sum(axis=0) / whole).tolist()
    return Buyer(tariff + grid + more + green + got, tariff, 0.0 - grid, 0.0 - more, green, got)


def judge(offer: Cells, plant: Plant, buyer: str, history: History, other: float | None = None) -> Pair:
    """The price range of one pair on what output and use the contracts in force leave. A pair that does not fit, or an input that is missing, is said in ``why``."""
    row = draft(offer, plant, buyer)
    pair = Pair(str(offer.row["offer"]), plant.seller, buyer, plant.name, row)
    try:
        _site_fits(plant, row)
        year = typical(history, plant.case.start)
        outlook = prepare(plant.case, history, f"{plant.case.year}-01-01")[1] if plant.new else _outlook(plant, history)
        if outlook is None:
            raise ExchangeError(f"{OUTLOOKS}: no row for {plant.name}, so what it earns without the contract is not known")
        row, mw, mwh = _with_quantity(offer, plant, buyer, outlook, history, year)
        pair = replace(pair, contract=row, mw=mw, mwh=mwh)
        notes = []
        if offer.optional("renewable_value", 0.0) and _seller_certificates(plant, plant.case.start):
            notes.append("The seller keeps the certificates (under_ppa), so renewable_value is not counted for the buyer")
        return replace(pair, lowest=seller_lowest(plant, row, history, other=other), highest=buyer_highest(plant, row, history, offer=offer, inflation=_inflation(plant)), notes=tuple(notes))
    except (NoPair, NoAnswer, NoPrice) as why:  # without a price nobody can say what it is worth; whoever must have one has stopped before
        return replace(pair, why=str(why))
    except ExchangeError as why:
        return replace(pair, why=str(why), missing=True)


def _inflation(plant: Plant) -> float:
    if not plant.new:
        return 0.0
    return find(plant.case.tables, "RAGNAROK_SimFinance", "finance", plant.case.project.text("finance"), PROJECTS).optional("inflation", 0.0)


def _site_fits(plant: Plant, row: Row) -> None:
    """An on-site ppa is for the owner of the site and a plant at its bus."""
    if is_blank(row.get("on_site")):
        return
    site = find(plant.case.tables, "RAGNAROK_SimSites", "site", row["on_site"], OFFERS)
    if str(site.row["actor"]) != row["buyer"]:
        raise NoPair(f"the site {row['on_site']} belongs to {site.row['actor']}")
    if str(site.row["bus"]) != str(plant.case.project.row["bus"]):
        raise NoPair(f"{plant.name} is at {plant.case.project.row['bus']}, not at the site {row['on_site']} ({site.row['bus']})")


def names(value: Any) -> tuple[str, ...]:
    """The names in a cell, commas between them."""
    return tuple(n for n in (p.strip() for p in _text(value).split(",")) if n)


def offers_in(tables: Tables, year: int, only: Iterable[str] = ()) -> list[Cells]:
    """The offers that can be signed in a year."""
    wanted = set(only)
    return [c for c in rows_of(tables, OFFERS) if (not wanted or str(c.row["offer"]) in wanted) and c.optional("from_year", year) <= year <= c.optional("to_year", year)]
