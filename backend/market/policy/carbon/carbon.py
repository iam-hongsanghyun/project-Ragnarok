r"""What a tonne of CO2 costs a plant, how many tonnes it has free, and who is paid: the one place that the dispatch, the finance, the ledger and the
baselines ask. No network and no ledger here.

A policy with only ``carbon_price`` charges every tonne at that price; those projects do not come here (:meth:`Carbon.on` is false for them). The
other instruments of the block add a floor, a share that has to be bought, free allowances and who receives the money.

Algorithm:
    Price of a tonne, with the market price :math:`P` and the floor :math:`F` of the year (currency/t):

    $$ p = \max(P, F), \qquad (a, u) = \begin{cases} (P,\ (F - P)^+) & \text{the floor is a charge on top, paid to its receiver} \\ (\max(P, F),\ 0) & \text{the floor is that of the allowance price} \end{cases} \qquad p = a + u $$
    ASCII: p = max(P, F);  a = P, u = max(F - P, 0) where the floor has a receiver of its own;  else a = max(P, F), u = 0

    A ceiling :math:`K` cuts both: :math:`a \le K` and :math:`u \le K - a`, so :math:`p = \min(\max(P, F), K)`.
    ASCII: p = min(max(P, F), K)

    Over a year, with emissions :math:`E` (t), output :math:`Q` (MWh), the share to be bought :math:`\beta`, a benchmark :math:`b` (t/MWh) and a yearly amount :math:`A` (t):

    $$ N = \begin{cases} (1-\beta)\,(b\,Q + A) & \text{a benchmark or an amount is stated} \\ (1-\beta)\,E & \text{else} \end{cases}, \qquad C = p\,(E - N)^+ - \sigma\,a_s\,(N - E)^+ $$
    ASCII: N = (1-beta)*(b*Q + A), or (1-beta)*E without them;  C = p*max(E-N,0) - sigma*as*max(N-E,0)     sigma = 1 where someone buys what is left, else 0; as = what is paid for it, the price a unless stated

    What a MWh adds to the offered cost (currency/MWh), with emissions :math:`r` (t/MWh) and the counted share :math:`s` of the value of free allowances:

    $$ c = \begin{cases} p\,(r - (1-\beta)\,b)\ \text{ if } r \ge (1-\beta)\,b,\ \text{ else } -\sigma\,a_s\,((1-\beta)\,b - r) & \text{a benchmark or an amount is stated} \\ p\,r\,(\beta + s\,(1-\beta)) & \text{else} \end{cases} $$
    ASCII: c = p*(r-(1-beta)*b), or -sigma*as*((1-beta)*b-r) where that is below 0;  without benchmark and amount c = p*r*(beta + s*(1-beta))

    A benchmark comes with every MWh, so it lowers the cost of one more MWh. A yearly amount :math:`A` does not depend on the output and is not in :math:`c`.
    :math:`s` = 1 is the full price (what the allowance is worth when it is not used), 0 is only what is paid.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable
from dataclasses import dataclass, replace
from typing import Any

import numpy as np

from backend.app.exchange import Row, Tables
from backend.app.hook_registry.table import use

from ..support.policy_reach import Fit, Subject

OUTSIDE = use("exchange.OUTSIDE")
ExchangeError = use("exchange.ExchangeError")
market_value = use("exchange.market_value")
name_of = use("exchange.name_of")
types = use("exchange.types")
choices = use("exchange.choices")
SHEET = use("support.SHEET")
acting = use("support.acting")
blocks = use("support.blocks")
cell = use("support.cell")
entries = use("support.entries")
unit_of = use("support.unit_of")
Reach = use("support.Reach")
leaves_out = use("support.leaves_out")
MANDATORY = use("support.MANDATORY")

BLOCK = PRICE = "carbon_price"
FLOOR, FLOOR_TO, SHARE, BENCHMARK, AMOUNT, TO, BUYER = (
    "carbon_floor", "carbon_floor_receiver", "carbon_paid_share", "carbon_free_benchmark", "carbon_free_amount", "carbon_receiver", "carbon_surplus_buyer")
CEILING, SELL = "carbon_ceiling", "carbon_surplus_price"
#: The instruments read here by these names.
READ = (PRICE, FLOOR, FLOOR_TO, SHARE, BENCHMARK, AMOUNT, TO, BUYER, CEILING, SELL)
#: Market rules: whether free allowances count in the offered cost, and the share that does.
IN_OFFER, OFFER_SHARE = "carbon_in_offer", "carbon_offer_share"
PER_MW = "t/MW/year"


@dataclass(frozen=True)
class Terms:
    """What holds for one plant in one year."""

    price: float = 0.0  # of an allowance (currency/t)
    top_up: float = 0.0  # charge on top, up to the floor (currency/t)
    share: float = 1.0  # that has to be bought (0-1)
    benchmark: float = 0.0  # free, per MWh (t/MWh)
    amount: float = 0.0  # free, per year (t)
    amount_per_mw: float = 0.0  # free, per year and MW (t/MW)
    allotted: bool = False  # a benchmark or an amount is stated, so free allowances do not follow the plant's own emissions
    counted: float | None = 1.0  # share of the value of free allowances that the offered cost holds (0-1); None: the market does not say
    receiver: str = OUTSIDE  # of what allowances cost
    floor_receiver: str = OUTSIDE  # of the charge on top
    buyer: str | None = None  # of allowances that are left; None: they lapse
    market: float = 0.0  # stated market price (currency/t)
    floor: float | None = None  # stated floor (currency/t)
    ceiling: float | None = None  # stated ceiling (currency/t)
    sells_at: float | None = None  # stated price of an allowance that is left (currency/t); None: that of an allowance

    @property
    def paid(self) -> float:
        """What a tonne costs that has no free allowance (currency/t)."""
        return self.price + self.top_up

    @property
    def left_price(self) -> float:
        """What an allowance that is left brings (currency/t); 0 where nobody buys it."""
        return 0.0 if self.buyer is None else self.price if self.sells_at is None else self.sells_at

    @property
    def free_per_mwh(self) -> float:
        """Free allowances that come with a MWh of output (t/MWh)."""
        return (1 - self.share) * self.benchmark

    def yearly(self, mw: float) -> float:
        """Free allowances of a whole year that do not depend on the output (t)."""
        return (1 - self.share) * (self.amount + self.amount_per_mw * mw)

    def free(self, output: float, emissions: float, mw: float = 0.0) -> float:
        """Free allowances of a year (t) for an output (MWh), emissions (t) and a size (MW)."""
        return self.free_per_mwh * output + self.yearly(mw) if self.allotted else (1 - self.share) * emissions

    def cost(self, output: float, emissions: float, mw: float = 0.0) -> float:
        """What a year costs the plant, less what it earns with allowances that are left (currency)."""
        if not self.allotted:
            return self.paid * self.share * emissions
        free = self.free(output, emissions, mw)
        short = emissions - free
        if short >= 0:
            return self.paid * short
        removal = self.paid * min(emissions, 0.0)
        surplus = free - max(emissions, 0.0)
        return removal - self.left_price * surplus

    def edge(self, output: float, rate: float) -> float:
        """What one more MWh costs a plant with this output of a year (MWh) and emissions of ``rate`` (t/MWh); the yearly amount decides whether it buys or sells."""
        if not self.allotted:
            return self.paid * self.share * rate
        short = rate * output - self.free(output, rate * output)
        return (self.paid if short >= 0 else self.left_price) * (rate - self.free_per_mwh)

    def per_mw(self, mw: float) -> Terms:
        """The same for one MW of a plant of ``mw``: its yearly amount is shared over its size."""
        return replace(self, amount=self.amount / mw + self.amount_per_mw, amount_per_mw=0.0)

    def marginal(self, rate: Any) -> Any:
        """What one more MWh costs a plant that has to buy (currency/MWh). ``rate``: emissions (t/MWh), a number or an array."""
        if not self.allotted:
            return self.paid * self.share * rate
        short = rate - self.free_per_mwh
        return np.where(short >= 0, self.paid * short, self.left_price * short)

    def offered(self, rate: Any) -> Any:
        """What the offered cost holds for carbon (currency/MWh)."""
        if self.allotted:
            return self.marginal(rate)
        if self.counted is None:
            raise ExchangeError(f"RAGNAROK_SimMarket: no row named {IN_OFFER} holds, and a policy gives a part of the emissions of a plant free ({SHARE} is {self.share:g}). "
                                "State whether the value of free allowances counts in the offered cost: full, paid or share")
        return self.paid * rate * (self.share + self.counted * (1 - self.share))


class Carbon:
    """The carbon rows of a policy set, by the same rule as every other instrument (:mod:`..support.policy_reach`)."""

    def __init__(self, tables: Tables, policy: object, taken: Collection[str] | None = None) -> None:
        """``taken``: the policies a project has besides the mandatory ones; ``None``: those it was selected with or gets by itself."""
        self._tables = tables
        mandatory = taken is None or Reach(tables).rules(policy).applies(BLOCK) == MANDATORY
        #: Whether the project has the block: ``None`` = as the set says for each subject and year.
        self._has = None if mandatory else BLOCK in taken  # type: ignore[operator]
        self.key = (str(policy), self._has)
        self._rows = {n: rows for n in blocks()[BLOCK] if (rows := acting(tables, policy, n))}
        self._more = [pair for n, rows in self._rows.items() if n != PRICE for pair in rows]
        self._reach, self._known = Reach(tables), {*types(tables), OUTSIDE}
        self._on: dict[Subject, bool] = {}
        self._terms: dict[tuple[Subject, int, str | None], Terms] = {}

    def __bool__(self) -> bool:
        """Whether the set has more than a carbon price."""
        return bool(self._more)

    def on(self, s: Subject) -> bool:
        """Whether an instrument beside ``carbon_price`` is for a subject, in any year: then carbon is booked by itself."""
        if s not in self._on:
            self._on[s] = self._has is not False and any(not leaves_out(r, s) and self._reach.order(i, r, s) is not None for i, r in self._more)
        return self._on[s]

    def held(self, s: Subject, year: int) -> dict[str, Fit]:
        """The row of each instrument that holds for a subject in a year."""
        return {n: f for n, rows in self._rows.items() if (f := self._winner(rows, s, year))}

    def _winner(self, rows: list[tuple[int, Row]], s: Subject, year: int) -> Fit | None:
        return self._reach.winner(rows, s, year) if self._has is None else self._reach.first(rows, s, year) if self._has else None

    def without_price(self, s: Subject, first: int, last: int) -> list[int]:
        """The years from ``first`` to ``last`` in which no row of ``carbon_price`` holds for a subject."""
        return [y for y in range(first, last + 1) if self._winner(self._rows.get(PRICE, []), s, y) is None]

    def _offer_share(self, year: int, day: str | None) -> float | None:
        """Share of the value of free allowances in the offered cost; ``None``: the rule is not stated."""
        at = {"start": day or f"{year:04d}-01-01"}
        rule = market_value(self._tables, "carbon_in_offer", at, choices("carbon_in_offer"), needed=False)
        if rule is None:
            return None
        if rule != "share":
            return 1.0 if rule == "full" else 0.0
        said = market_value(self._tables, "carbon_offer_share", at, needed=False)
        if said is None:
            raise ExchangeError(f"RAGNAROK_SimMarket: {IN_OFFER} is share, and no row named {OFFER_SHARE} (0-1) holds on {at['start']}")
        try:
            value = float(said)
        except ValueError:
            value = -1.0
        if not 0 <= value <= 1:
            raise ExchangeError(f"RAGNAROK_SimMarket: {OFFER_SHARE} is {said}; it must be a number from 0 to 1")
        return value

    def terms(self, s: Subject, year: int, day: str | None = None) -> Terms:
        """What holds for a subject in a year. ``day``: when the market rule is read; blank = the first of January.

        Raises:
            ExchangeError: a value is missing or does not fit; the message names it.
        """
        key = (s, year, day)
        if key not in self._terms:
            self._terms[key] = self._read(s, year, day)
        return self._terms[key]

    def offered(self, s: Subject, year: int, rate: float) -> float:
        """What the running cost of a plant holds for carbon in a year (currency/MWh), with a floor and a paid share or with a price alone. ``rate``: emissions (t/MWh)."""
        if self.on(s):
            return float(self.terms(s, year).offered(rate))
        held = self._winner(self._rows.get(PRICE, []), s, year)
        if held is None:
            return 0.0
        try:
            return float(cell(PRICE, held.row.get("value"), str(held.row.get("unit")))) * rate
        except ValueError as exc:
            raise ExchangeError(f"{SHEET}, row {held.number}: {exc}") from None

    def _read(self, s: Subject, year: int, day: str | None) -> Terms:
        held = self.held(s, year)
        said: dict[str, Any] = {}
        for name, f in held.items():
            try:
                said[name] = cell(name, f.row.get("value"), str(f.row.get("unit")))
            except ValueError as exc:
                raise ExchangeError(f"{SHEET}, row {f.number}: {exc}") from None
            if entries()[name]["kind"] == "actor" and said[name] not in self._known:
                raise ExchangeError(f"{SHEET}, row {f.number}: {name} {said[name]!r} is not in RAGNAROK_SimActors, and is not {OUTSIDE}")
        if PRICE not in said:
            if FLOOR in said:
                raise ExchangeError(f"{SHEET}, row {held[FLOOR].number}: {FLOOR} holds for {s} in {year}, and no row of {PRICE} does. State the market price too")
            return Terms()
        price, floor = float(said[PRICE]), None if FLOOR not in said else float(said[FLOOR])
        gap = 0.0 if floor is None else max(floor - price, 0.0)
        stated, ceiling = price, None if CEILING not in said else float(said[CEILING])
        if ceiling is not None:
            price = min(price, ceiling)
            gap = min(gap, ceiling - price)
        on_top = FLOOR_TO in said
        allotted = BENCHMARK in said or AMOUNT in said
        share = float(said.get(SHARE, 0.0 if allotted else 1.0))
        per_mw = AMOUNT in said and unit_of(held[AMOUNT].row["unit"]) == PER_MW
        amount = float(said.get(AMOUNT, 0.0))
        if TO not in said:
            raise ExchangeError(f"{SHEET}: no row of {TO} holds for {s} in {year}. State who receives what allowances cost: an actor, or {OUTSIDE}")
        counted = self._offer_share(year, day) if share < 1 and not allotted else 1.0
        return Terms(price + (0.0 if on_top else gap), gap if on_top else 0.0, share, float(said.get(BENCHMARK, 0.0)), 0.0 if per_mw else amount, amount if per_mw else 0.0,
                     allotted, counted, str(said[TO]), str(said.get(FLOOR_TO, OUTSIDE)), said.get(BUYER), stated, floor, ceiling,
                     None if SELL not in said else float(said[SELL]))


def subject_of(tables: Tables, name: str, carrier: Any, bus: Any, held: Row | None, project: str = "") -> Subject:
    """A generator as a row of a policy can name it. ``held``: its row in ``state_assets``; a supply of fuel has none, and so no owner."""
    actor = name_of((held or {}).get("actor"))
    return Subject(name, project, actor, name_of(types(tables).get(actor)), name_of(carrier), name_of(bus))


def fuel_terms(carbon: Carbon, supplies: Iterable[Subject], year: int, link: str) -> Terms | None:
    """What holds for a link that burns a fuel: the terms of the supplies of that fuel, which must be the same. ``None``: carbon is in the fuel cost."""
    found = [carbon.terms(s, year) if carbon.on(s) else None for s in supplies]
    if any(f != found[0] for f in found[1:]):
        raise ExchangeError(f"{SHEET}: the supplies of the fuel of {link} have different carbon terms in {year}, so its payment is not certain. Give them the same rows")
    return found[0] if found else None


def on_fuel(terms: Terms, s: Subject) -> Terms:
    """The terms of a supply of fuel, whose plants are links. Free allowances per MWh or per year belong to a plant, and a supply of fuel is none."""
    if terms.allotted:
        raise ExchangeError(f"{SHEET}: {BENCHMARK} or {AMOUNT} holds for {s}, which only supplies fuel to links. Name the carriers or plants that make electricity in "
                            f"applies_to, or give plants that are links a share with {SHARE}")
    return terms
