"""The formulas of ``backend/app/core/discounting`` against analytical solutions."""
from __future__ import annotations

import math

import numpy as np
import pytest
from numpy.testing import assert_allclose
from pypsa.costs import annuity as pypsa_annuity

from backend.app.core.discounting import (
    capital_recovery_factor,
    discount_factors,
    internal_rate_of_return,
    level_repayment,
    payback_years,
    present_value,
    weighted_cost_of_capital,
)

EXACT = {"rtol": 1e-12, "atol": 0}


def irr(flows: list[float], times: list[float] | None = None, lowest: float = -0.9, highest: float = 10.0, **more: float) -> float | None:
    return internal_rate_of_return(flows, times, lowest=lowest, highest=highest, **more)


def test_discount_factors_at_any_time() -> None:
    """1 a year ago has grown to 1.21, 1 in two years is worth 1/1.21^2, and half a year is a square root."""
    assert_allclose(discount_factors(0.21, [-1, 0, 0.5, 2]), [1.21, 1, 1 / 1.1, 1 / 1.21**2], **EXACT)


def test_the_time_of_the_first_flow_is_the_callers() -> None:
    """The same flows from year 1 on are worth 1 / (1 + r) of those from year 0 on."""
    from_0, from_1 = present_value(0.07, [5, 6, 7]), present_value(0.07, [5, 6, 7], [1, 2, 3])
    assert_allclose(from_0, 5 + 6 / 1.07 + 7 / 1.07**2, **EXACT)
    assert_allclose(from_1, from_0 / 1.07, **EXACT)


@pytest.mark.parametrize("rate", [-0.02, 0.0, 1e-9, 0.05, 0.12, 1.0])
def test_the_recovery_factor_repays_exactly_what_was_lent(rate: float) -> None:
    pay = capital_recovery_factor(rate, 20)
    assert_allclose(present_value(rate, [pay] * 20, np.arange(1, 21)), 1, **EXACT)


@pytest.mark.parametrize("rate", [-0.02, 0.0, 0.005, 0.07, 0.3])
@pytest.mark.parametrize("years", [0.5, 1, 12.5, 25, 80, math.inf])
def test_the_recovery_factor_is_the_annuity_the_solver_prices_with(rate: float, years: float) -> None:
    assert_allclose(capital_recovery_factor(rate, years), float(pypsa_annuity(rate, years)), rtol=1e-12, atol=1e-300)


def test_the_recovery_factor_at_its_limits() -> None:
    assert capital_recovery_factor(0.0, 20) == 0.05
    assert_allclose(capital_recovery_factor(1e-17, 20), 0.05, **EXACT)
    assert capital_recovery_factor(0.07, 20_000) == 0.07 == capital_recovery_factor(0.07, math.inf)
    assert capital_recovery_factor(-0.5, 20_000) == 0.0
    for years in (0, -1, math.nan):
        with pytest.raises(ValueError, match="above 0"):
            capital_recovery_factor(0.07, years)
    with pytest.raises(ValueError, match="above -1"):
        capital_recovery_factor(-1.0, 20)


@pytest.mark.parametrize("rate", [0.0, 0.1])
def test_a_level_loan_pays_interest_on_what_is_left_and_ends_at_0(rate: float) -> None:
    rows = level_repayment(1000, rate, 3)
    assert_allclose(sum(repaid for _, repaid, _ in rows), 1000, **EXACT)
    assert_allclose([i + p for i, p, _ in rows], [1000 * capital_recovery_factor(rate, 3)] * 3, **EXACT)
    assert_allclose(rows[1][0], rate * rows[0][2], **EXACT)
    assert rows[-1][2] == 0.0


@pytest.mark.parametrize("rate", [-0.6, -0.1, 0.0, 0.08, 1.5])
def test_the_rate_of_return_of_one_payment_back(rate: float) -> None:
    """-100 now and 100 (1 + r)^4 in year 4, also with the money spent half a year earlier."""
    assert_allclose(irr([-100, 100 * (1 + rate) ** 4], [0, 4]), rate, rtol=1e-12, atol=1e-14)
    assert_allclose(irr([-100, 100 * (1 + rate) ** 4.5], [-0.5, 4]), rate, rtol=1e-12, atol=1e-14)


def test_the_rate_of_return_of_a_level_income_and_of_a_perpetuity() -> None:
    assert_allclose(irr([-1 / capital_recovery_factor(0.09, 25)] + [1] * 25), 0.09, **EXACT)
    assert_allclose(irr([-1000] + [150] * 10_000), 0.15, **EXACT)


def test_the_rate_of_return_is_looked_for_in_the_stated_range() -> None:
    assert irr([-1, 100]) is None
    assert_allclose(irr([-1, 100], highest_tried=1e9), 99, **EXACT)
    assert irr([-1, 100], highest_tried=50) is None
    assert irr([-1000] + [20] * 5, lowest=-0.1) is None


def test_flows_without_a_rate_of_return() -> None:
    assert irr([0, 0]) is None and irr([-5, -5]) is None and irr([0, 5]) is None
    assert irr([-100, 230, -132]) is None  # two rates, 10 % and 20 %: the worth is below 0 at both ends


def test_with_several_rates_the_range_decides_which_one() -> None:
    """(1 + r - 1.1)(1 + r - 1.2) = 0: rates of 10 % and 20 %."""
    flows = [-100, 230, -132]
    assert_allclose(irr(flows, highest=0.15), 0.1, **EXACT)
    assert_allclose(irr(flows, lowest=0.15), 0.2, **EXACT)


def test_a_tolerance_in_money_ends_the_search_early() -> None:
    small = [-1e-6] + [2e-7] * 10
    exact = irr(small)
    assert exact is not None and abs(present_value(exact, small)) < 1e-20
    assert irr(small, tolerance=1e-6) == 4.55  # the first middle of -0.9 .. 10


def test_payback_simple_discounted_and_never() -> None:
    assert_allclose(payback_years([-100, 40, 40, 40]), 2.5, **EXACT)
    assert_allclose(payback_years([-100, 110, 0], 0.1), 1, **EXACT)
    assert_allclose(payback_years([-100, 55, 121], 0.1), 1.5, **EXACT)
    assert payback_years([-100, 40, 40]) is None


def test_the_cost_of_capital_before_and_after_tax() -> None:
    assert_allclose(weighted_cost_of_capital(0.7, 0.045, 0.12, tax_rate=0), 0.0675, **EXACT)
    assert_allclose(weighted_cost_of_capital(0.7, 0.045, 0.12, tax_rate=0.2), 0.0612, **EXACT)
