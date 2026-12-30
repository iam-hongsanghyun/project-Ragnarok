r"""The yearly flows of the company studies: what the user states about tax, growth, salvage, timing and the loan.

A term that is not stated leaves the flow without it: the same margin every year, no tax, all built in year 0, nothing left at the
end, a level repayment. The lifetime has no default: an asset without one, and without one stated for all, has no cash flow.

Algorithm:
    $$ M_t = M\,(1+g)^{t-1}, \quad D_t = C/n_d \;(t \le n_d), \quad T_t = \tau\,B_t, \quad
       CF_0 = -C, \quad CF_t = M_t - T_t + s\,C\,[t = L] $$
    ASCII: M[t] = M*(1+g)^(t-1); D[t] = C/nd for t <= nd; T[t] = tau*B[t]; CF[0] = -C; CF[t] = M[t] - T[t] + s*C at t = L

    Symbols: M margin of the first year [currency/yr]; g its growth [1/yr] (below 0 = degradation); C overnight investment
    [currency]; n_d years of straight-line depreciation [yr]; D depreciation [currency/yr]; tau tax rate [-]; T tax [currency/yr];
    s salvage share [-]; L lifetime [yr]; B taxable amount: M_t - D_t after the losses of before (carry), M_t - D_t as it is
    (refund), or max(M_t - D_t, 0) (lost). Interest is not deducted: the flow is the one of the project, before finance.
"""
from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from backend.app.hook_registry.table import use

required_inputs = use("required_inputs.package")
is_given = use("required_inputs.is_given")
number = use("utils.number")
capital_recovery_factor = use("discounting.capital_recovery_factor")
present_value = use("discounting.present_value")
internal_rate_of_return = use("discounting.internal_rate_of_return")
payback_years = use("discounting.payback_years")
HOURS_PER_YEAR = use("results_engine.HOURS_PER_YEAR")

LOSSES = ("carry", "refund", "lost")
REPAYMENTS = ("annuity", "equal", "bullet", "sculpted")


@dataclass(frozen=True)
class FinanceTerms:
    """The stated terms (``options.financeConfig``); a field that is not stated has no effect."""

    hours_per_year: float = HOURS_PER_YEAR
    #: Lifetime of an asset without one of its own (yr); ``None`` = not stated.
    default_lifetime: float | None = None
    tax_rate: float = 0.0
    depreciation_years: float | None = None
    tax_losses: str = "carry"
    margin_growth: float = 0.0
    salvage: float = 0.0
    by_build_year: bool = False
    repayment: str = "annuity"
    grace_years: int = 0
    balloon: float = 0.0
    price_column: str = ""
    income_column: str = ""

    @property
    def year_share(self) -> float:
        """What a year of ``hours_per_year`` carries of an amount stated per year of 8760 h: Y / 8760. The solve charges a window of H hours H / 8760 of a
        yearly cost, so with it costs and margins are both those of Y hours."""
        return self.hours_per_year / HOURS_PER_YEAR

    @property
    def level(self) -> bool:
        """Every year has the same margin and no tax, as before there were terms."""
        return not (self.tax_rate or self.margin_growth or self.salvage or self.by_build_year)

    def notes(self) -> list[str]:
        """What the user stated, in words, for the notes of a result."""
        out = []
        if self.hours_per_year != HOURS_PER_YEAR:
            out.append(f"Window totals are made yearly with {self.hours_per_year:g} hours per year, and an amount per year counts for {self.year_share:.4g} of it, as in the solve.")
        if self.tax_rate:
            years = "the lifetime" if self.depreciation_years is None else f"{self.depreciation_years:g} years"
            losses = {"carry": "a loss is carried forward", "refund": "a loss gives tax back", "lost": "a loss gives nothing back"}[self.tax_losses]
            out.append(f"Tax of {self.tax_rate:.4g} of the margin less straight-line depreciation over {years}; {losses}. Interest is not deducted.")
        if self.margin_growth:
            out.append(f"The yearly margin grows by {self.margin_growth:.4g} per year.")
        if self.salvage:
            out.append(f"{self.salvage:.4g} of the investment comes back at the end of the lifetime.")
        if self.by_build_year:
            out.append("Assets are invested in their build_year, counted from the earliest one.")
        return out


def finance_terms(config: dict[str, Any] | None) -> FinanceTerms:
    """The terms of a run's ``financeConfig``. An unknown word is refused: another method is never taken instead."""
    cfg = config or {}
    losses, repayment = str(cfg.get("taxLosses") or "carry"), str(cfg.get("repayment") or "annuity")
    required_inputs.refuse_unknown("financeConfig", cfg)
    hours = number(cfg.get("hoursPerYear"), HOURS_PER_YEAR)
    life = number(cfg["defaultLifetimeYears"]) if is_given(cfg.get("defaultLifetimeYears")) else None
    if hours <= 0 or (life is not None and life <= 0):
        raise ValueError("financeConfig.hoursPerYear and defaultLifetimeYears must be above 0: a yearly flow is divided by them.")
    required_inputs.check("financeConfig", cfg)
    years = cfg.get("depreciationYears")
    return FinanceTerms(
        hours_per_year=hours, default_lifetime=life, tax_rate=number(cfg.get("taxRate")),
        depreciation_years=number(years) if years not in (None, "") and number(years) > 0 else None,
        tax_losses=losses, margin_growth=number(cfg.get("marginGrowth")), salvage=number(cfg.get("salvageShare")),
        by_build_year=bool(cfg.get("byBuildYear")), repayment=repayment, grace_years=max(0, int(number(cfg.get("graceYears")))),
        balloon=number(cfg.get("balloonShare")), price_column=str(cfg.get("priceColumn") or "").strip(),
        income_column=str(cfg.get("incomeColumn") or "").strip(),
    )


@dataclass(frozen=True)
class AssetFlow:
    """One asset: overnight investment, margin of its first year, lifetime, and the years between the earliest build year and its own."""

    capex: float
    margin: float
    life: float
    start: int = 0


def yearly_flows(assets: Iterable[AssetFlow], terms: FinanceTerms, horizon: int) -> list[float]:
    """Flows of the years 0..``horizon`` of the assets together (formula in the module docstring)."""
    flows = [0.0] * (horizon + 1)
    taxable = [0.0] * (horizon + 1)
    for a in assets:
        life = horizon + 1 if math.isinf(a.life) else round(a.life)  # without end: its last year is never reached
        if a.start <= horizon:
            flows[a.start] -= a.capex
        dep_years = terms.depreciation_years or a.life
        for t in range(1, life + 1):
            at = a.start + t
            if at > horizon:
                break
            margin = a.margin * (1.0 + terms.margin_growth) ** (t - 1)
            flows[at] += margin + (terms.salvage * a.capex if t == life else 0.0)
            # The last, part year of a depreciation term that is not whole takes the rest.
            taxable[at] += margin - a.capex / dep_years * min(1.0, max(0.0, dep_years - (t - 1)))
    if terms.tax_rate:
        carried = 0.0
        for t in range(1, horizon + 1):
            base = taxable[t]
            if terms.tax_losses == "carry":
                base += carried
                carried = min(base, 0.0)
            flows[t] -= terms.tax_rate * (base if terms.tax_losses == "refund" else max(base, 0.0))
    return flows


def endless_worth(capex: float, margin: float, rate: float, terms: FinanceTerms) -> tuple[float, float | None, float | None]:
    r"""``(net present value, rate of return, payback in years)`` of an asset without an end of life.

    Algorithm:
        $$ NPV = \frac{M}{r} - C, \qquad IRR = \frac{M}{C}, \qquad n = \frac{C}{M} $$
        ASCII: NPV = M/r - C; IRR = M/C; payback = C/M

        Symbols: C overnight investment [currency]; M yearly margin [currency/yr]; r discount rate [1/yr], above 0; g its growth [1/yr],
        below r; n payback [yr].

    With tax or growth the flows are added up year by year, until what is left is below 1e-12 of the worth: ((1+g)/(1+r))^N < 1e-12. The rate of
    return is then found from the same years, so only where it is not below r; else it is ``None``.

    Raises:
        ValueError: the worth has no finite value: the rate is not above 0, or the margin grows at least as fast as the rate.
    """
    if rate <= 0 or terms.margin_growth >= rate:
        raise ValueError("without a lifetime it earns for ever, which has a finite worth only at a discount rate above 0 and above the growth of the margin")
    if not (terms.tax_rate or terms.margin_growth):
        return margin / rate - capex, margin / capex if capex > 0 and margin > 0 else None, max(capex, 0.0) / margin if margin > 0 else None
    years = max(1, math.ceil(math.log(1e-12) / (math.log1p(max(terms.margin_growth, -0.99)) - math.log1p(rate))))
    if terms.depreciation_years:
        years += math.ceil(terms.depreciation_years)
    flows = yearly_flows([AssetFlow(capex, margin, math.inf)], terms, years)
    worth = present_value(rate, flows)
    irr = internal_rate_of_return(flows, lowest=rate, highest=10.0, highest_tried=1e9, tolerance=1e-6) if worth >= 0 else None
    return worth, irr, payback_years(flows)


def debt_service(principal: float, rate: float, tenor: float, terms: FinanceTerms, available: list[float]) -> list[tuple[float, float]]:
    r"""``(interest, repaid)`` of a loan for the years 1..tenor.

    Algorithm:
        $$ J_t = i\,B_{t-1}, \quad B_t = B_{t-1} - R_t; \qquad
           \text{sculpted: } R_t = \frac{A_t}{d} - J_t, \quad d = \frac{\sum_t A_t (1+i)^{-t}}{P - P_b (1+i)^{-n}} $$
        ASCII: J[t] = i*B[t-1]; B[t] = B[t-1] - R[t]; sculpted: R[t] = A[t]/d - J[t], d = sum A[t]/(1+i)^t / (P - Pb/(1+i)^n)

        Symbols: P principal [currency]; i interest rate [1/yr]; n tenor [yr]; J interest, R repayment [currency/yr]; B balance
        [currency]; P_b = b P balloon due with the last payment [currency]; A flow available for the loan [currency/yr]; d the
        constant cover ratio of a sculpted loan [-]. Annuity and equal repay P - P_b after the grace years; bullet repays P at n.

    Args:
        available: flow of the years 1.. of the borrower (used by ``sculpted`` only).
    """
    n = max(1, round(tenor))
    grace = min(terms.grace_years, n - 1)
    balloon = principal if terms.repayment == "bullet" else terms.balloon * principal
    if terms.repayment == "sculpted":
        flow = [(available[t] if t < len(available) else 0.0) if t >= grace else 0.0 for t in range(n)]
        # In the grace years the loan pays its interest only, so what is sculpted is the principal over the years after them.
        worth = sum(a / (1.0 + rate) ** (t - grace + 1) for t, a in enumerate(flow) if t >= grace)
        owed = principal - balloon / (1.0 + rate) ** (n - grace)
        cover = worth / owed if owed > 0 else math.inf
        if not cover > 0:
            raise ValueError("a sculpted repayment needs a flow with a present value above 0 during the loan; choose another repayment.")
    balance, out = principal, []
    level = (principal - balloon) * capital_recovery_factor(rate, n - grace) if rate > -1 else 0.0
    for t in range(1, n + 1):
        interest = rate * balance
        if t <= grace or terms.repayment == "bullet":
            repaid = 0.0
        elif terms.repayment == "sculpted":
            repaid = flow[t - 1] / cover - interest
        elif terms.repayment == "equal":
            repaid = (principal - balloon) / (n - grace)
        else:
            repaid = level - rate * (balance - balloon)
        if t == n:
            repaid = balance  # the balloon, and the rounding of before
        balance -= repaid
        out.append((interest, repaid))
    return out


def cover_ratios(available: list[float], service: list[tuple[float, float]]) -> list[float]:
    """Flow over interest and repayment, for each year of the loan that has a payment."""
    out = []
    for t, (interest, repaid) in enumerate(service):
        if interest + repaid > 1e-9:
            out.append((available[t] if t < len(available) else 0.0) / (interest + repaid))
    return out
