"""Loan terms that follow from risk: volatility of the cash flow, chance of a shortfall, spread and required DSCR. No tables here.

Algorithm:
    $$\\sigma_t^2 = a_t^2 c_Q^2 + b_t^2 c_P^2 + 2\\varrho\\,a_t b_t c_Q c_P,\\quad a_t = E(p_t - v_t),\\ b_t = E(1-q_t)P_t,\\quad cv_t = \\eta\\,\\sigma_t / CFADS_t$$
    $$\\chi_t = \\Phi\\Big(-\\frac{1 - 1/DSCR_t}{cv_t}\\Big),\\quad PD = k\\,\\bar\\chi,\\quad s = (1-\\phi)\\,PD\\cdot LGD + m,\\quad DSCR^{req}_t = \\frac{1}{1 + cv_t\\,\\Phi^{-1}(PD^*)}$$
    ASCII: sigma^2 = (a*cQ)^2 + (b*cP)^2 + 2*rho*a*b*cQ*cP; a = E*(p - v); b = E*(1-q)*P; cv = eta*sigma/CFADS;
    chance = PHI(-(1 - 1/DSCR)/cv); PD = k*mean(chance); spread = (1-phi)*PD*LGD + m; DSCR_req = 1/(1 + cv*PHI^-1(PD*))

    Symbols: E energy paid for [MWh/MW/yr]; p mean price of all energy, P market price, v variable cost [currency/MWh]; q contracted share [-]; cQ, cP
    volatility (standard deviation / mean) of output and market price [-]; rho their correlation [-]; eta 1 - tax rate where losses are refunded, else 1 [-];
    chi chance of a shortfall in a year [-]; k calibration factor [-]; PD default rate [1/yr]; LGD loss share [-]; phi guaranteed share [-];
    m margin of the lender, s spread [1/yr]; PD* the chance the bank accepts [-].
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, replace

import numpy as np
from scipy.special import ndtr, ndtri

from backend.app.hook_registry.table import use

from .cashflow import Array, CashFlow, NoAnswer, Terms, cash_flow, needed_price, price_path, root

present_value = use("discounting.present_value")

#: The loan terms stand still when neither the spread nor a yearly 1/DSCR moves by more than this.
SETTLED, MOST_TRIES = 1e-11, 500


class LoanTermsError(ValueError):
    """The loan terms cannot follow from the stated risk: the message says why."""


@dataclass(frozen=True)
class Rate:
    """How the rate of the market loan is put together. All in 1/yr but the share."""

    base: float
    support: float = 0.0
    fee: float = 0.0  # guarantee fee, on all of the domestic market loan
    foreign_share: float = 0.0
    foreign_rate: float = 0.0  # rate abroad and the cost of hedging

    def domestic(self, spread: float) -> float:
        rate = self.base + spread - self.support
        return rate + self.fee if self.fee else rate

    def of(self, spread: float) -> float:
        """``(1 - h) * (base + spread + fee - support) + h * (foreign rate + hedging cost)``."""
        rate = self.domestic(spread)
        return (1 - self.foreign_share) * rate + self.foreign_share * self.foreign_rate if self.foreign_share else rate


@dataclass(frozen=True)
class Volatility:
    """What the volatility of CFADS follows from: stated (uncontracted, contracted), or ``None`` = from price and output."""

    correlation: float = 0.0
    stated_cv: tuple[float, float] | None = None
    price_cv: float = 0.0
    output_cv: float = 0.0


@dataclass(frozen=True)
class EquityRisk:
    """What the required return of equity follows from (:func:`equity_return`)."""

    volatility: Volatility
    risk_free: float  # where the owners start from (1/yr), stated by itself and not the base rate of the loan
    price: float  # of one unit of volatility (1/yr)
    years: str  # operating, first or loan


@dataclass(frozen=True)
class EquityReturn:
    """The required return of equity that follows from risk."""

    rate: float  # 1/yr
    volatility: float  # of the equity cash flow, over ``counted``
    by_year: Array  # the same of each operating year; nan where nothing is left for equity
    counted: Array  # the operating years the one number is taken over


@dataclass(frozen=True)
class Risk:
    """What the loan terms follow from. ``stated_cv`` is the volatility of CFADS (uncontracted, contracted); ``None`` = from price and output."""

    rate: Rate
    calibration: float
    loss_share: float
    margin: float
    correlation: float = 0.0
    stated_cv: tuple[float, float] | None = None
    price_cv: float = 0.0
    output_cv: float = 0.0
    guaranteed: float = 0.0
    accepted: float | None = None  # chance of a shortfall the bank accepts; None = the DSCR is stated


@dataclass(frozen=True)
class Settled:
    """Loan terms that agree with the cash flow they lead to. Arrays run over the operating years."""

    terms: Terms
    flow: CashFlow
    spread: float
    cv: Array  # of CFADS; nan where CFADS is not above 0
    dscr: Array  # expected CFADS / debt service; nan without service
    chance: Array  # of a shortfall; 0 without service
    default_rate: float

    @property
    def paying(self) -> Array:
        return ~np.isnan(self.dscr)


def mixed_cv(uncontracted: float, contracted: float, correlation: float, covered: Array) -> Array:
    """Volatility of CFADS of a project with a part of its energy under a contract, from those of the two pure cases.

    The contracted project has only the risk of output ``o``. The rest of the uncontracted one is the risk of price ``z``, from
    ``u^2 = o^2 + z^2 + 2 rho o z``; a contract for the share ``q`` leaves ``(1 - q) z`` of it. The mean CFADS is taken as the same.
    """
    o, u, r = contracted, uncontracted, correlation
    z = -r * o + float(np.sqrt(max(r * r * o * o + u * u - o * o, 0.0)))
    left = (1 - covered) * z
    return np.sqrt(np.maximum(o * o + left**2 + 2 * r * o * left, 0.0))


def cfads_cv(risk: Risk | Volatility, terms: Terms, flow: CashFlow, market: Array) -> Array:
    """Volatility of the CFADS of each year (standard deviation / mean), nan where the mean is not above 0."""
    covered = terms.by_year(terms.covered)
    if risk.stated_cv is not None:
        return np.where(flow.cfads > 0, mixed_cv(*risk.stated_cv, risk.correlation, covered), np.nan)
    years = np.arange(1, terms.life + 1)
    by_output = terms.energy * (flow.price - terms.index(years) * terms.variable_cost) * risk.output_cv
    if terms.carbon:
        by_output = by_output - terms.energy * terms.index(years) * np.array([c.edge(terms.energy, terms.co2) for c in terms.carbon]) * risk.output_cv
    by_price = terms.energy * (1 - covered) * market * risk.price_cv
    sigma = np.sqrt(np.maximum(by_output**2 + by_price**2 + 2 * risk.correlation * by_output * by_price, 0.0))
    if terms.tax_losses == "refund":
        sigma = sigma * (1 - terms.tax_rate)
    return np.divide(sigma, flow.cfads, out=np.full(terms.life, np.nan), where=flow.cfads > 0)


def _counted(years: str, terms: Terms) -> Array:
    """The operating years over which the volatility of equity is taken: all, the first, or those until the longest loan is paid back."""
    if years == "loan":
        tenor = max((x.tenor for x in terms.loans if x.share > 0), default=0)
        return np.arange(1, terms.life + 1) <= tenor
    return np.arange(1, terms.life + 1) <= (1 if years == "first" else terms.life)


def _left_least(flow: CashFlow) -> float:
    """Equity cash flow of a year at or below this is rounding, not money (currency/MW)."""
    return 1e-9 * max(float(flow.spend.sum()), 1.0)


def equity_return(risk: EquityRisk, terms: Terms, flow: CashFlow, market: Array) -> EquityReturn:
    r"""The required return of equity that follows from the volatility of what is left for equity after debt service.

    Algorithm:
        $$ r_e = r_f + \lambda\,v_E, \qquad v_{E,t} = \frac{\eta\,\sigma_t}{E_t} = cv_t\,\frac{CFADS_t}{E_t}, \qquad E_t = CFADS_t - S_t, \qquad v_E = \frac{1}{|Y|}\sum_{t \in Y} v_{E,t} $$
        ASCII: r_e = r_f + lambda * v_E; v_E,t = eta * sigma_t / E_t = cv_t * CFADS_t / E_t; E_t = CFADS_t - S_t; v_E = mean of v_E,t over the years Y

        Symbols: r_e required return of equity [1/yr]; r_f risk-free rate of the owners [1/yr], ``risk_free_rate``, which is not the base rate of the loan; lambda price of one unit of risk [1/yr per unit of v_E]; v_E volatility of the equity cash
        flow [-]; eta, sigma_t [currency/MW/yr] and cv_t [-] as in this module; S_t debt service, E_t equity cash flow [currency/MW/yr]. Debt service is certain, so
        equity bears the whole sigma_t. Y, by ``years``: ``operating`` every operating year; ``first`` only the first one, so v_E = v_E,1; ``loan`` the operating
        years from the first to the last in which a loan is paid back (its tenor, the longest where there are two).

    Returns:
        ``rate`` and ``volatility`` are nan where E_t of a counted year is not above 0, or no year counts: the ratio has no meaning there.
    """
    left, counted = flow.equity, _counted(risk.years, terms)
    if risk.years == "loan" and flow.drawn <= 0:
        counted = np.zeros(terms.life, dtype=bool)
    sigma = np.nan_to_num(cfads_cv(risk.volatility, terms, flow, market)) * flow.cfads
    each = np.divide(sigma, left, out=np.full(terms.life, np.nan), where=left > _left_least(flow))
    mean = float(each[counted].mean()) if counted.any() else math.nan
    return EquityReturn(risk.risk_free + risk.price * mean, mean, each, counted)


def needed_with_return(terms: Terms, risk: EquityRisk) -> tuple[Terms, float]:
    """The needed price and the required return of equity that agree with each other, for given loan terms.

    One search over the price. The cash flow at a price does not depend on the return, so each price that is tried gives its own debt, E_t, v_E and with them
    r_e, and the equity is worth its NPV at that r_e. The price at which this is 0 is the needed price. A price that leaves a counted year without equity cash
    flow is too low. The search ends: 60 times wider at most, then 500 steps at most.

    Raises:
        NoAnswer: no price pays for the project.
        LoanTermsError: it does not settle, or E_t of a counted year is not above 0 at the price found.
    """
    plain = replace(terms, equity_return=risk.risk_free)
    years = np.arange(1, terms.life + 1)
    if risk.years == "loan" and not any(x.share > 0 for x in terms.loans):
        raise LoanTermsError("equity_risk_years is loan, but the project has no loan, so there are no years to take the volatility of equity over")

    def worth(rate: float, flow: CashFlow) -> float:
        if rate <= -1:
            raise LoanTermsError(f"the required return of equity runs to {rate:g}; it must be above -1")
        return present_value(rate, flow.equity, years) - present_value(rate, flow.spend * (1 - flow.debt_share), flow.spend_times)

    def at(price: float) -> tuple[CashFlow, EquityReturn]:
        path = price_path(plain, price)
        flow = cash_flow(plain, path)
        return flow, equity_return(risk, plain, flow, path)

    def tried(price: float) -> float:
        flow, found = at(price)
        return worth(found.rate, flow) if not math.isnan(found.rate) else -max(float(flow.spend.sum()), 1.0)

    if risk.price == 0:
        price: float | None = needed_price(plain)
    elif terms.energy <= 0:
        raise NoAnswer("it sells no energy, so no price pays for it")
    else:
        guess = float(terms.index(0)) * (terms.variable_cost + (terms.net_investment / terms.life + terms.fixed_cost) / terms.energy)
        try:
            price = root(tried, guess, abs(guess) + 1.0)
        except RuntimeError as why:
            raise LoanTermsError(f"the required return of equity and the needed price do not settle: {why}") from why
    if price is None:
        raise NoAnswer("no price gives the equity its required return")
    flow, found = at(price)
    # a search that ends where a year has nothing left has found that edge and not an answer
    empty = found.counted & ~(flow.equity > 100 * _left_least(flow))
    if math.isnan(found.rate) or empty.any():
        if not found.counted.any():
            raise LoanTermsError("equity_risk_years is loan, but no money is lent at the needed price, so there are no years to take the volatility of equity over")
        t = int(np.argmax(empty))
        raise LoanTermsError(f"the required return of equity cannot follow from risk: in operating year {t + 1} the cash flow left for equity after debt service is "
                             f"{flow.equity[t]:.6g} per MW and must be above 0 (at a price of {price:.6g} per MWh)")
    rest = worth(found.rate, flow)
    if abs(rest) > 1e-6 * max(float(flow.spend.sum()), 1.0):
        raise LoanTermsError(f"the required return of equity and the needed price do not settle: the last values are a price of {price:.6g} per MWh, a return of {found.rate:.6g}, "
                             f"a volatility of equity of {found.volatility:.6g} and a worth of equity of {rest:.6g} per MW, which should be 0")
    return replace(terms, equity_return=found.rate), price


def shortfall_chance(dscr: Array, cv: Array) -> Array:
    """``PHI(-(1 - 1/DSCR) / cv)``. Without volatility the chance is 0 or 1."""
    dscr, cv = np.asarray(dscr, dtype=float), np.asarray(cv, dtype=float)
    cushion = 1 - 1 / dscr
    certain = np.where(cushion >= -1e-9, 0.0, 1.0)
    return np.where(cv > 0, ndtr(-np.divide(cushion, cv, out=np.zeros_like(cushion), where=cv > 0)), certain)


def required_cushion(cv: Array, accepted: float) -> Array:
    """``1 / DSCR = 1 + cv * PHI^-1(accepted)``: the share of CFADS that may serve the loan. Not above 0: no DSCR is enough."""
    return 1 + np.asarray(cv, dtype=float) * float(ndtri(accepted))


def spread_of(risk: Risk, default_rate: float) -> float:
    return (1 - risk.guaranteed) * default_rate * risk.loss_share + risk.margin


def settle(terms: Terms, risk: Risk, priced: Callable[[Terms], tuple[Array, Array]], refuse: bool = True) -> Settled:
    """Loan terms and cash flow that agree with each other.

    Args:
        terms: The project; its market loan gets the rate found here, and the yearly DSCR where a chance is accepted.
        risk: What the terms follow from.
        priced: Price of the energy and market price by year for given loan terms (currency/MWh, as paid).
        refuse: Stop where no DSCR meets the accepted chance. ``False``: such a year carries no debt service.

    Returns:
        The point reached from the cheapest loan upwards. Another one with a higher spread is not looked for.

    Raises:
        LoanTermsError: nothing settles, or the stated risk allows no loan.
    """
    at = np.arange(1, terms.life + 1)
    tenor = max(x.tenor for x in terms.loans if x.share > 0)

    def with_loan(spread: float, cushion: Array) -> Terms:
        rate = risk.rate.of(spread)
        if not -1 < rate < 1e6:
            raise LoanTermsError(f"the loan terms do not settle: the loan rate runs to {rate:g}")
        loans = tuple(replace(x, rate=rate) if x.name == "market" else x for x in terms.loans)
        return replace(terms, loans=loans, cushion=tuple(float(c) for c in cushion) if risk.accepted is not None else ())

    spread, cushion, step, before = risk.margin, np.ones(terms.life), 1.0, np.zeros(terms.life + 1)
    for _ in range(MOST_TRIES):
        now = with_loan(spread, cushion)
        price, market = priced(now)
        flow = cash_flow(now, price)
        cv = cfads_cv(risk, now, flow, market)
        pays = flow.service > 1e-9 * max(float(flow.spend.sum()), 1.0)
        dscr = np.divide(flow.cfads, flow.service, out=np.full(terms.life, np.nan), where=pays)
        chance = np.zeros(terms.life)
        # A year whose CFADS is not above 0 has no debt service when the loan is sized on the same CFADS.
        chance[pays] = np.where(flow.cfads[pays] > 0, shortfall_chance(np.where(flow.cfads[pays] > 0, dscr[pays], 1.0), np.nan_to_num(cv[pays])), 1.0)
        default_rate = risk.calibration * (float(chance[pays].mean()) if pays.any() else 0.0)
        new_spread, new_cushion = spread_of(risk, default_rate), cushion
        needs = np.nan_to_num(cv, nan=np.inf)
        if risk.accepted is not None:
            asked = np.where(np.isfinite(needs), required_cushion(np.where(np.isfinite(needs), needs, 0.0), risk.accepted), 0.0)
            new_cushion = np.maximum(asked, 0.0)
        moved = max(abs(new_spread - spread), float(np.abs(new_cushion - cushion).max()))
        if moved <= SETTLED:
            break
        move = np.concatenate([[new_spread - spread], new_cushion - cushion])
        if float(move @ before) < 0:  # it swings about the answer; going on in one direction is no reason to slow down
            step /= 2
        before = move
        spread, cushion = spread + step * (new_spread - spread), cushion + step * (new_cushion - cushion)
    else:
        raise LoanTermsError(f"the loan terms do not settle in {MOST_TRIES} tries: spread, debt and price keep moving each other (the last move was {moved:g})")
    if risk.accepted is not None and refuse:
        bad = (at <= tenor) & (flow.cfads > 0) & (asked <= 0)
        if bad.any():
            t = int(np.argmax(bad))
            raise LoanTermsError(f"no DSCR keeps the chance of a shortfall at {risk.accepted:g}: with a CFADS volatility of {cv[t]:.4g} in operating year {t + 1}, "
                                 f"1 + cv * PHI^-1 is {asked[t]:.4g} and must be above 0. Accept a higher chance, or lower the volatility")
    if default_rate > 1:
        raise LoanTermsError(f"the default rate is {default_rate:g}, above 1: calibration {risk.calibration:g} times a mean chance of a shortfall of {default_rate / risk.calibration:g}")
    if risk.rate.support and risk.rate.domestic(spread) < 0:
        raise LoanTermsError(f"interest_support takes the loan rate below 0: {risk.rate.domestic(spread):g}")
    return Settled(now, flow, spread, cv, dscr, chance, default_rate)
