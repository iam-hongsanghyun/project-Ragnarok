r"""Money at different times: discount factors, present value, capital recovery factor, level loans, rate of return, payback and WACC.

The one place of these formulas. Company accounts, project cash flows, grid finance and climate losses build their own cash
flows and call this module. Nothing here knows a model, a sheet or a currency.

Conventions, the same for every function:

* A rate is a fraction per year (0.05 = 5 %), above -1. Real flows need a real rate and nominal flows a nominal one; nothing here converts.
* The time of a flow is stated by the caller in years from the day the value is for. It can be negative (money spent before that
  day) and need not be whole (-0.5 = the middle of the year before). Without times the first flow is at time 0, then one a year.
* No default stands for an input that is missing.
"""
from __future__ import annotations

import math
from collections.abc import Sequence

import numpy as np

Flows = Sequence[float] | np.ndarray


def _checked(rate: float) -> float:
    if not rate > -1:
        raise ValueError(f"a rate must be above -1 (-100 % a year), got {rate}")
    return float(rate)


def discount_factors(rate: float, times: Flows | float) -> np.ndarray:
    r"""Worth today of 1 paid at each time.

    Algorithm:
        $$ v_t = (1+r)^{-t} $$
        ASCII: v[t] = (1 + r)^-t

        Symbols: v discount factor [-]; r rate [1/yr]; t time from the day of the value [yr].
    """
    return np.asarray((1 + _checked(rate)) ** -np.asarray(times, dtype=float))


def present_value(rate: float, flows: Flows, times: Flows | None = None) -> float:
    r"""Present value of cash flows; with the investment among them, the net present value.

    Algorithm:
        $$ PV = \sum_k F_k\,(1+r)^{-t_k} $$
        ASCII: PV = sum over k of F[k] * (1 + r)^-t[k]

        Symbols: PV present value [currency]; F flow [currency]; r rate [1/yr]; t time of the flow [yr], 0, 1, 2, ... where not stated.
    """
    flows = np.asarray(flows, dtype=float)
    return float((flows * discount_factors(rate, np.arange(len(flows)) if times is None else times)).sum())


def capital_recovery_factor(rate: float, years: float) -> float:
    r"""Level payment at the end of each year that repays 1 with interest: the annuity of an investment or a loan.

    Algorithm:
        $$ c(r, n) = \frac{r}{1-(1+r)^{-n}}, \qquad c(0, n) = \frac1n, \qquad c(r, \infty) = \max(r, 0) $$
        ASCII: c = r / (1 - (1 + r)^-n); c = 1/n where r = 0; c = max(r, 0) where n is infinite

        Symbols: c capital recovery factor [1/yr]; r rate [1/yr]; n years of payment [yr], which need not be whole. For whole n,
        1 / c is the worth of 1 at the end of each year, sum of (1 + r)^-t for t = 1..n.

    The same formula as ``pypsa.costs.annuity``, with which the solver prices ``overnight_cost``; a test holds the two together.
    ``expm1`` and ``log1p`` keep it exact near a rate of 0 and finite for a life of thousands of years.

    Raises:
        ValueError: ``years`` is not above 0, or ``rate`` is not above -1.
    """
    rate = _checked(rate)
    if not years > 0:
        raise ValueError(f"the years of payment must be above 0, got {years}")
    if math.isinf(years):
        return max(rate, 0.0)
    if rate == 0:
        return 1.0 / years
    try:
        return rate / -math.expm1(-years * math.log1p(rate))
    except OverflowError:  # a negative rate over very many years: the limit
        return 0.0


def level_repayment(principal: float, rate: float, years: int) -> list[tuple[float, float, float]]:
    r"""Interest, repayment and balance of a loan paid back in equal yearly amounts, year by year.

    Algorithm:
        $$ S = c(r, n)\,D_0, \qquad J_t = r\,D_{t-1}, \qquad D_t = D_{t-1} - (S - J_t) $$
        ASCII: S = c(r, n) * D[0]; J[t] = r * D[t-1]; D[t] = D[t-1] - (S - J[t]); D[n] = 0

        Symbols: S yearly payment [currency/yr]; c capital recovery factor [1/yr]; D balance at the end of a year [currency];
        J interest [currency/yr]; r rate [1/yr]; n term [yr].

    Returns:
        ``(interest, repaid, balance)`` for the years 1..n. The last balance is exactly 0.
    """
    pay, left, out = principal * capital_recovery_factor(rate, years), principal, []
    for t in range(1, years + 1):
        interest = rate * left
        left = left - (pay - interest) if t < years else 0.0
        out.append((interest, pay - interest, left))
    return out


def internal_rate_of_return(
    flows: Flows, times: Flows | None = None, *, lowest: float, highest: float, highest_tried: float | None = None, tolerance: float = 0.0,
) -> float | None:
    r"""The rate at which the flows are worth nothing, by bisection.

    Algorithm:
        $$ r^*:\ \sum_k F_k\,(1+r^*)^{-t_k} = 0, \qquad r^* \in [r_{lo}, r_{hi}] $$
        ASCII: find r with PV(r) = 0 between lowest and highest

        Symbols: r* rate of return [1/yr]; F flow [currency]; t time [yr]; r_lo, r_hi the ends of the search [1/yr].

    A project that costs first and earns after has one such rate. Flows that change sign several times can have several, or none:
    then the answer is one of them, or None, and depends on the range. PV is taken on the day of the last flow for a negative rate,
    which changes no sign and cannot overflow.

    Args:
        flows: Cash flows [currency].
        times: Their times [yr]; 0, 1, 2, ... where not stated.
        lowest: Lower end of the search [1/yr], above -1.
        highest: Upper end of the search [1/yr].
        highest_tried: Where both ends have the same sign, the upper end is raised tenfold at a time up to this rate [1/yr]. None = not raised.
        tolerance: Stop where the present value is nearer to 0 than this [currency]. 0 = as exact as a float can hold.

    Returns:
        The rate, or None where there is no outflow or no inflow, or the present value has the same sign at both ends.
    """
    flows = np.asarray(flows, dtype=float)
    times = np.arange(len(flows), dtype=float) if times is None else np.asarray(times, dtype=float)
    if not ((flows < 0).any() and (flows > 0).any()):
        return None

    def worth(rate: float) -> float:
        day = float(times.max()) if rate < 0 else 0.0
        return present_value(rate, flows, times - day)

    def near(rate: float, value: float) -> bool:
        if value == 0 or tolerance <= 0:
            return value == 0
        day = float(times.max()) if rate < 0 else 0.0
        return math.log(abs(value)) - day * math.log1p(rate) < math.log(tolerance)

    low, high = _checked(lowest), highest
    at_low, at_high = worth(low), worth(high)
    if at_low == 0:
        return low
    while at_high != 0 and (at_low < 0) == (at_high < 0):
        if highest_tried is None or high >= highest_tried:
            return None
        high = min(high * 10, highest_tried)
        at_high = worth(high)
    while True:
        middle = 0.5 * (low + high)
        if middle in (low, high):  # no float is left between the two
            return middle
        at_middle = worth(middle)
        if near(middle, at_middle):
            return middle
        if (at_low < 0) != (at_middle < 0):
            high = middle
        else:
            low = middle


def payback_years(flows: Flows, rate: float = 0.0) -> float | None:
    r"""Years until the flows of year 0, 1, 2, ... have paid back what was spent; discounted where ``rate`` is not 0.

    Algorithm:
        $$ C_t = \sum_{s \le t} F_s\,(1+r)^{-s}, \qquad T = \tau - 1 + \frac{-C_{\tau-1}}{C_\tau - C_{\tau-1}}, \quad \tau = \min\{t \ge 1 : C_t \ge 0\} $$
        ASCII: C[t] = running sum of F[s] * (1 + r)^-s; T = tau - 1 + (-C[tau-1]) / (C[tau] - C[tau-1]) with tau the first year with C >= 0

        Symbols: C value so far [currency]; F flow [currency]; r rate [1/yr], 0 = simple payback; T payback [yr]. Within the year tau
        the money is taken to come evenly.

    Returns:
        The years, or None where it is not paid back within the flows.
    """
    flows = np.asarray(flows, dtype=float)
    before = 0.0
    for t, value in enumerate(np.cumsum(flows * discount_factors(rate, np.arange(len(flows))))):
        if t and value >= 0:
            gained = value - before
            part = -before / gained if gained > 1e-12 else 0.0
            return float(t - 1 + max(0.0, min(1.0, part)))
        before = value
    return None


def weighted_cost_of_capital(debt_share: float, debt_rate: float, equity_rate: float, *, tax_rate: float) -> float:
    r"""Weighted average cost of capital.

    Algorithm:
        $$ w = d\,r_d\,(1-\theta) + (1-d)\,r_e $$
        ASCII: w = d * r_d * (1 - tax) + (1 - d) * r_e

        Symbols: w WACC [1/yr]; d share of debt in the investment [-]; r_d rate of the debt [1/yr]; r_e return of equity [1/yr];
        theta tax rate [-], 0 for flows before tax.
    """
    return debt_share * debt_rate * (1 - tax_rate) + (1 - debt_share) * equity_rate
