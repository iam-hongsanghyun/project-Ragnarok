"""Yearly cash flow of one project per MW: loan, tax, equity, WACC and needed price. No tables here.

Time 0 is the start-up day, the first day of the start-up year. A flow of operating year ``t`` falls on its last day.
Money of the inputs is of the first day of ``money_year``; with ``inflation`` it grows from there. A price per MWh is
stated in money of the start-up day. With ``inflation = 0`` (real terms) all of it is the same money.

Algorithm:
    $$CFADS_t = R_t - O_t - T_t,\\quad D_0 = \\min\\Big(\\delta I\\bar g,\\ \\sum_{t \\le N}\\frac{CFADS^{P90}_t / DSCR_t}{(1+r_d)^t}\\Big),\\quad
      p^* : -E_0(1+r_e) + \\sum_t \\frac{CFADS_t - S_t}{(1+r_e)^t} = 0$$
    ASCII: CFADS = revenue - operating cost - tax; D0 = min(share * I * g, sum CFADS_P90 / DSCR / (1 + r_d)^t);
    p* is the price at which equity spent, grown at r_e to time 0, equals the equity cash flow discounted at r_e.

    With ``before_tax`` the return r_e is one on the equity cash flow before tax: T_t is added back to CFADS_t - S_t in the line of p*.
    ASCII: -E0 * (1 + r_e) + sum (CFADS + T - S) / (1 + r_e)^t = 0. The loan is still sized on the cash flow after tax.

    O holds what carbon costs in the year (:mod:`backend.market.policy.carbon.carbon`), or its price in the variable cost.
    Symbols: R revenue, O operating cost, T tax, S debt service [currency/MW/yr]; I net investment [currency/MW]; delta most debt
    share [-]; g growth of the drawn loan by interest during building [-]; r_d loan rate, r_e return of equity [1/yr]; N tenor [yr].

The formulas of discounting, annuity and WACC are in ``backend/app/discounting``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np
from scipy.optimize import brentq

from backend.app.hook_registry.table import use
from backend.market.policy.carbon.carbon import Terms as Carbon

capital_recovery_factor = use("discounting.capital_recovery_factor")
discount_factors = use("discounting.discount_factors")
present_value = use("discounting.present_value")
weighted_cost_of_capital = use("discounting.weighted_cost_of_capital")

Array = np.ndarray


class NoAnswer(ValueError):
    """The project has no needed price or no rate: the message says why."""


@dataclass(frozen=True)
class Loan:
    """One part of the debt: its share of the money lent, its yearly rate and its tenor in years."""

    name: str
    share: float
    rate: float
    tenor: int


@dataclass(frozen=True)
class Terms:
    """All that decides the cash flow of one MW. Money is of ``money_year`` (currency/MW, currency/MWh)."""

    capex: float
    connection: float
    subsidy: float
    fixed_cost: float
    variable_cost: float
    energy: float  # MWh paid for per MW and year
    life: int
    building_years: int
    equity_return: float
    tax_rate: float
    max_debt_share: float = 0.0
    debt_energy: float = 1.0
    dscr: float = 1.0
    contract_dscr: float = 1.0
    loans: tuple[Loan, ...] = ()
    covered: tuple[float, ...] = ()  # share of the energy under a contract, by operating year; empty = none
    capacity_income: tuple[float, ...] = ()  # currency/MW by operating year, as paid; empty = none
    depreciation_years: int = 1
    tax_losses: str = "none"
    inflation: float = 0.0
    years_to_start: int = 0  # start-up year minus money_year
    cushion: tuple[float, ...] = ()  # 1 / DSCR by operating year; empty = from dscr and contract_dscr
    carbon: tuple[Carbon, ...] = ()  # what carbon costs one MW, by operating year; empty = it is in variable_cost
    co2: float = 0.0  # t/MWh, used with ``carbon``
    before_tax: bool = False  # ``equity_return`` is a return on the equity cash flow before tax

    @property
    def net_investment(self) -> float:
        """Investment and connection less the subsidy, before interest (currency/MW in money of ``money_year``)."""
        return self.capex + self.connection - self.subsidy

    def index(self, t: Any) -> Any:
        """Money of time ``t`` per money of ``money_year``."""
        return (1 + self.inflation) ** (self.years_to_start + np.asarray(t, dtype=float))

    def carbon_cost(self, energy: float) -> Array:
        """What carbon costs for ``energy`` MWh/MW, by operating year (currency/MW in money of ``money_year``)."""
        return np.array([c.cost(energy, self.co2 * energy) for c in self.carbon]) if self.carbon else np.zeros(self.life)

    @property
    def variable_level(self) -> float:
        """Variable cost with carbon in money of the start-up day (currency/MWh): the one price worth as much as the cost by year at the return of equity."""
        own = self.variable_cost * float(self.index(0))
        if not self.carbon or self.energy <= 0:
            return own
        years = np.arange(1.0, self.life + 1)
        worth = discount_factors(self.equity_return, years)
        return own + float((self.index(years) * self.carbon_cost(self.energy) * worth).sum() / ((1 + self.inflation) ** years * worth).sum()) / self.energy

    def by_year(self, values: tuple[float, ...]) -> Array:
        return np.asarray(values, dtype=float) if values else np.zeros(self.life)


@dataclass(frozen=True)
class CashFlow:
    """The project at one price path. Arrays run over the operating years 1..life, currency/MW as paid."""

    price: Array
    revenue: Array
    operating_cost: Array
    depreciation: Array
    tax: Array
    cfads: Array
    interest: Array
    repaid: Array
    service: Array
    equity: Array
    balances: dict[str, Array]  # by loan: balance at time 0, 1, .. life
    services: dict[str, Array]
    spend_times: Array  # time of each part of the investment, <= 0
    spend: Array
    drawn: float  # money lent, without interest during building
    building_interest: float
    npv_equity: float
    limited_by: str  # "share", "dscr" or "none"
    lowest_dscr: float | None

    @property
    def debt(self) -> float:
        """Debt on the start-up day, interest during building included."""
        return self.drawn + self.building_interest

    @property
    def debt_share(self) -> float:
        total = float(self.spend.sum())
        return self.drawn / total if total else 0.0


def _tax(profit: Array, rate: float, losses: str) -> Array:
    if losses == "refund":
        return rate * profit
    if losses != "carry":
        return rate * np.maximum(profit, 0)
    out, pool = np.zeros_like(profit), 0.0
    for t, x in enumerate(profit):
        used = min(pool, max(x, 0.0))
        out[t] = rate * (max(x, 0.0) - used)
        pool += max(-x, 0.0) - used
    return out


def _depreciation(base: float, years: int, life: int) -> Array:
    """Straight line; what is left in the last year of a shorter life is written off there."""
    out = np.where(np.arange(1, life + 1) <= years, base / years, 0.0)
    out[-1] += base - out.sum()
    return out


def _pv(flows: Array, rate: float) -> float:
    return present_value(rate, flows, np.arange(1, len(flows) + 1))


def _services(capacity: Array, loans: list[Loan], shares: list[float]) -> tuple[list[Array], float]:
    """The largest debt whose service fits under ``capacity``, with each loan its share of the opening balance.

    Two loans split the capacity in one fixed proportion while both run; then the longer one has all of it.
    """
    def until(tenor: int) -> Array:
        return np.where(np.arange(1, len(capacity) + 1) <= tenor, capacity, 0.0)

    if len(loans) == 1:
        flows = until(loans[0].tenor)
        return [flows], _pv(flows, loans[0].rate)
    short, long = sorted((0, 1), key=lambda k: loans[k].tenor)
    share = shares[long]
    both = until(loans[short].tenor)
    after = until(loans[long].tenor) - both
    a, tail, c = _pv(both, loans[long].rate), _pv(after, loans[long].rate), _pv(both, loans[short].rate)
    if c <= 0:
        return [np.zeros_like(capacity)] * 2, 0.0
    w, k = (share * c - (1 - share) * tail) / ((1 - share) * a + share * c), 1.0
    if w < 0:  # the years after the short loan carry more than the long loan's share
        w, k = 0.0, share / (1 - share) * c / tail
    out: list[Array] = [both, both]
    out[long], out[short] = w * both + k * after, (1 - w) * both
    return out, sum(_pv(out[i], loans[i].rate) for i in (0, 1))


def cash_flow(terms: Terms, price: Array) -> CashFlow:
    """The project when the energy of operating year ``t`` is paid ``price[t]`` (currency/MWh, as paid)."""
    years = np.arange(1, terms.life + 1)
    index = terms.index(years)
    other = terms.by_year(terms.capacity_income)
    revenue = price * terms.energy + other
    cost = index * (terms.fixed_cost + terms.variable_cost * terms.energy)
    lent_energy = terms.debt_energy * terms.energy
    margin_debt = price * lent_energy + other - index * (terms.fixed_cost + terms.variable_cost * lent_energy)

    if terms.carbon:
        cost = cost + index * terms.carbon_cost(terms.energy)
        margin_debt = margin_debt - index * terms.carbon_cost(lent_energy)

    n = terms.building_years
    times = -(np.arange(n, 0, -1) - 0.5) if n else np.zeros(1)
    spend = terms.net_investment / len(times) * terms.index(times)
    total = float(spend.sum())

    loans = [x for x in terms.loans if x.share > 0]
    borrows = bool(loans) and terms.max_debt_share > 0 and total > 0
    growth = [present_value(x.rate, spend, times) / total for x in loans] if borrows else []
    opening = [x.share * g for x, g in zip(loans, growth)]
    covered = terms.by_year(terms.covered)
    cushion = np.asarray(terms.cushion) if terms.cushion else covered / terms.contract_dscr + (1 - covered) / terms.dscr

    interest = np.zeros(terms.life)
    drawn, limited = 0.0, "none"
    services: list[Array] = [np.zeros(terms.life) for _ in loans]
    balances: list[Array] = [np.zeros(terms.life + 1) for _ in loans]
    if borrows:
        lines = [o / sum(opening) for o in opening]
        # Interest lowers tax, tax changes CFADS, CFADS sets the debt: repeat until the interest stands still.
        for _ in range(1000):
            wear = _depreciation(total + drawn * (sum(opening) - 1), terms.depreciation_years, terms.life)
            cfads = margin_debt - _tax(margin_debt - wear - interest, terms.tax_rate, terms.tax_losses)
            unit, most = _services(np.maximum(cfads, 0) * cushion, loans, lines)
            by_share = terms.max_debt_share * total * sum(opening)
            limited = "share" if by_share <= most else "dscr"
            size = min(by_share, most)
            scale = size / most if most > 0 else 0.0
            services = [scale * s for s in unit]
            for k, loan in enumerate(loans):
                balances[k][0] = lines[k] * size
                for t in range(terms.life):
                    balances[k][t + 1] = balances[k][t] * (1 + loan.rate) - services[k][t]
            new = sum(loan.rate * balances[k][:-1] for k, loan in enumerate(loans))
            moved = float(np.abs(new - interest).max()) + abs(size / sum(opening) - drawn)
            interest, drawn = new, size / sum(opening)
            if moved <= 1e-13 * total:
                break
        else:
            raise NoAnswer("the size of the loan does not settle: the tax saved by interest grows with the loan")
    building_interest = drawn * (sum(opening) - 1) if borrows else 0.0
    wear = _depreciation(total + building_interest, terms.depreciation_years, terms.life)
    tax = _tax(revenue - cost - wear - interest, terms.tax_rate, terms.tax_losses)
    cfads = revenue - cost - tax
    service = sum(services, np.zeros(terms.life))
    equity = cfads - service
    own = spend * (1 - drawn / total) if total else spend
    paying = service > 1e-9 * max(total, 1.0)
    return CashFlow(
        price=price, revenue=revenue, operating_cost=cost, depreciation=wear, tax=tax, cfads=cfads, interest=interest,
        repaid=service - interest, service=service, equity=equity,
        balances={x.name: b for x, b in zip(loans, balances)}, services={x.name: s for x, s in zip(loans, services)},
        spend_times=times, spend=spend, drawn=drawn, building_interest=building_interest,
        npv_equity=present_value(terms.equity_return, equity + tax if terms.before_tax else equity, years) - present_value(terms.equity_return, own, times),
        limited_by=limited, lowest_dscr=float((cfads[paying] / service[paying]).min()) if paying.any() else None,
    )


def price_path(terms: Terms, price: float) -> Array:
    """A price in money of the start-up day, year by year as paid."""
    return price * (1 + terms.inflation) ** np.arange(1, terms.life + 1)


def root(f: Any, middle: float, width: float) -> float | None:
    """The root of a rising function, searched outwards from ``middle``."""
    for _ in range(60):
        low, high = middle - width, middle + width
        if f(low) <= 0 <= f(high):
            return float(brentq(f, low, high, xtol=1e-11, rtol=1e-14, maxiter=500))
        width *= 2
    return None


def needed_price(terms: Terms) -> float:
    """The price in money of the start-up day at which the equity earns exactly its required return (currency/MWh)."""
    if terms.energy <= 0:
        raise NoAnswer("it sells no energy, so no price pays for it")
    yearly = terms.net_investment / terms.life + terms.fixed_cost
    guess = float(terms.index(0)) * (terms.variable_cost + yearly / terms.energy)
    found = root(lambda p: cash_flow(terms, price_path(terms, p)).npv_equity, guess, abs(guess) + 1.0)
    if found is None:
        raise NoAnswer("no price gives the equity its required return")
    return found


def _rate(times: Array, flows: Array) -> float | None:
    """The discount rate at which the flows are worth 0, looked for from -50 %.

    Not ``internal_rate_of_return``: where the flows have several rates, that one can pick another of them than this search does.
    """
    if not ((flows < 0).any() and (flows > 0).any()):
        return None
    high = 1.0
    while present_value(high, flows, times) > 0:
        high *= 2
        if high > 1e6:
            return None
    low = -0.5
    return float(brentq(lambda r: present_value(r, flows, times), low, high, xtol=1e-14)) if present_value(low, flows, times) > 0 else None


@dataclass(frozen=True)
class Wacc:
    """The cost of capital that follows from the needed price; none of these is an input."""

    after_tax: float | None  # discount rate of the after-tax cash flow without loans that gives the needed price
    before_tax: float | None  # the same with the cash flow before tax
    first_year: float  # the usual formula with the debt share of the start-up day; before tax where the return of equity is
    parts: dict[str, float] = field(default_factory=dict)


def wacc(terms: Terms, flow: CashFlow) -> Wacc:
    """WACC of the project at the needed price ``flow`` was made with."""
    years = np.arange(1, terms.life + 1)
    margin = flow.revenue - flow.operating_cost
    free = margin - _tax(margin - _depreciation(float(flow.spend.sum()), terms.depreciation_years, terms.life), terms.tax_rate, terms.tax_losses)
    times = np.concatenate([flow.spend_times, years])
    d = flow.debt_share
    rate = sum(x.share * x.rate for x in terms.loans) if d else 0.0
    return Wacc(
        after_tax=_rate(times, np.concatenate([-flow.spend, free])), before_tax=_rate(times, np.concatenate([-flow.spend, margin])),
        first_year=weighted_cost_of_capital(d, rate, terms.equity_return, tax_rate=0.0 if terms.before_tax else terms.tax_rate), parts={"debt_share": d, "loan_rate": rate},
    )


def yearly_cost(terms: Terms, price: float) -> float:
    """Yearly cost of one MW, fixed cost included, that gives ``price`` in a capacity optimisation (currency/MW/yr, start-up money).

    It is found backwards from the needed price: ``(p* - variable cost) * energy``.
    """
    return (price - terms.variable_level) * terms.energy


def yearly_cost_by_annuity(terms: Terms, rate: float) -> float:
    """What the annuity of a fixed rate gives instead, for comparison (currency/MW/yr, start-up money)."""
    return float(terms.index(0)) * (terms.net_investment * capital_recovery_factor(rate, terms.life) + terms.fixed_cost)
