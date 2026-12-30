"""The stated terms of the company studies against hand-computed values: tax, growth, salvage, timing and the loan."""
from __future__ import annotations

from typing import Any

import numpy as np
import pytest

from backend.results.analysis.company.cashflow import (
    AssetFlow,
    FinanceTerms,
    cover_ratios,
    debt_service,
    finance_terms,
    yearly_flows,
)
from backend.run.engine.results import run_pypsa
from backend.tests.results.analysis.test_ess import _ARGS, _solved_base


def test_without_terms_the_flow_is_the_level_one() -> None:
    np.testing.assert_allclose(yearly_flows([AssetFlow(100.0, 30.0, 4.0)], FinanceTerms(), 4), [-100, 30, 30, 30, 30], rtol=1e-12)
    assert finance_terms({"gearing": 0.5, "interestRate": 0.05, "tenorYears": 10}) == FinanceTerms() and FinanceTerms().notes() == []
    with pytest.raises(ValueError, match=r"The interest rate of the loan .* is not given. Enter it in"):
        finance_terms({"gearing": 0.5})


def test_tax_growth_and_salvage_by_hand() -> None:
    """C 100, M 30 growing 10 %, 4 years, depreciation 50 a year over 2 years, tax 20 %, salvage 10.

    Margin 30, 33, 36.3, 39.93; taxable -20, -17, 36.3, 39.93; a loss carried: 0, 0, max(36.3-37, 0) = 0, 39.93-0.7 = 39.23.
    """
    terms = {"tax_rate": 0.2, "depreciation_years": 2.0, "margin_growth": 0.1, "salvage": 0.1}
    asset = [AssetFlow(100.0, 30.0, 4.0)]
    np.testing.assert_allclose(yearly_flows(asset, FinanceTerms(**terms), 4), [-100, 30, 33, 36.3, 39.93 + 10 - 0.2 * 39.23], rtol=1e-12)
    np.testing.assert_allclose(yearly_flows(asset, FinanceTerms(**terms, tax_losses="lost"), 4), [-100, 30, 33, 36.3 * 0.8, 39.93 * 0.8 + 10], rtol=1e-12)
    np.testing.assert_allclose(yearly_flows(asset, FinanceTerms(**terms, tax_losses="refund"), 4), [-100, 34, 36.4, 36.3 * 0.8, 39.93 * 0.8 + 10], rtol=1e-12)


def test_a_later_asset_starts_in_its_year() -> None:
    np.testing.assert_allclose(yearly_flows([AssetFlow(10, 6, 2), AssetFlow(20, 9, 2, start=1)], FinanceTerms(), 3), [-10, 6 - 20, 6 + 9, 9], rtol=1e-12)


def test_repayments_by_hand() -> None:
    """A loan of 100 at 10 % over 2 years."""
    def pay(tenor: int = 2, flow: tuple[float, ...] = (), **terms: Any) -> list[tuple[float, float]]:
        return debt_service(100.0, 0.1, tenor, FinanceTerms(**terms), list(flow))

    np.testing.assert_allclose(pay(), [(10, 47.6190476), (5.23809524, 52.3809524)], rtol=1e-8)  # 100*0.1/(1-1.1^-2) = 57.619
    np.testing.assert_allclose(pay(repayment="equal"), [(10, 50), (5, 50)], rtol=1e-12)
    np.testing.assert_allclose(pay(repayment="bullet"), [(10, 0), (10, 100)], rtol=1e-12)
    np.testing.assert_allclose(pay(repayment="equal", balloon=0.4), [(10, 30), (7, 70)], rtol=1e-12)
    np.testing.assert_allclose(pay(3, repayment="equal", grace_years=1), [(10, 0), (10, 50), (5, 50)], rtol=1e-12)
    # Sculpted on 110 and 60.5: present value 100 + 50 = 150, so the cover is 1.5 in both years.
    sculpted = pay(flow=(110.0, 60.5), repayment="sculpted")
    np.testing.assert_allclose(cover_ratios([110.0, 60.5], sculpted), [1.5, 1.5], rtol=1e-12)
    assert sum(repaid for _, repaid in sculpted) == pytest.approx(100.0)


def test_a_word_without_a_method_is_refused() -> None:
    with pytest.raises(ValueError, match="annuity, equal, bullet, sculpted"):
        finance_terms({"repayment": "monthly"})


def _model() -> dict[str, list[dict[str, Any]]]:
    """Gas at 50 sets the price for 4 hours of 100 MW; a wind unit of 40 MW and an electric boiler link (10 MW, efficiency 0.9) have owners."""
    snaps = [f"2030-01-01T0{h}:00:00" for h in range(4)]
    return {
        "buses": [{"name": "b", "carrier": "AC"}, {"name": "heat", "carrier": "heat"}],
        "carriers": [{"name": c} for c in ("gas", "wind", "AC", "heat", "boiler")],
        "snapshots": [{"snapshot": s} for s in snaps],
        "loads": [{"name": "L", "bus": "b", "p_set": 100}, {"name": "H", "bus": "heat", "p_set": 60}],
        "generators": [
            {"name": "gas1", "bus": "b", "carrier": "gas", "p_nom": 300, "marginal_cost": 50},
            {"name": "boil", "bus": "heat", "carrier": "boiler", "p_nom": 100, "marginal_cost": 200},
            {"name": "w", "bus": "b", "carrier": "wind", "p_nom": 40, "marginal_cost": 0, "capital_cost": 10, "lifetime": 20, "owner": "Acme", "ppa": 70, "grant": 1000},
        ],
        "links": [{"name": "hp", "bus0": "b", "bus1": "heat", "carrier": "heat", "p_nom": 10, "efficiency": 0.9, "marginal_cost": 1, "owner": "Warm"}],
    }


def _companies(res: dict[str, Any], key: str) -> dict[str, dict[str, Any]]:
    return {c["company"]: c for c in res[key]["companies"]}


def test_contract_price_other_income_links_and_hours_per_year() -> None:
    res = run_pypsa(_model(), {"discountRate": 0.05}, {"financeConfig": {"hoursPerYear": 4, "priceColumn": "ppa", "incomeColumn": "grant", "defaultLifetimeYears": 25}})
    statement = _companies(res, "companyStatement")
    # 40 MW x 4 h x 70, not made yearly (4 h per year on a window of 4 h).
    assert statement["Acme"]["revenue"] == pytest.approx(40 * 4 * 70) and statement["Acme"]["otherIncome"] == pytest.approx(1000 * 4 / 8760, abs=0.01)
    # The link draws 10 MW at 50, delivers 9 MW at 200, and costs 1 per MWh drawn.
    assert statement["Warm"]["revenue"] == pytest.approx(4 * (9 * 200 - 10 * 50)) and statement["Warm"]["fuelVomCost"] == pytest.approx(40)
    finance = _companies(res, "companyFinance")
    assert finance["Warm"]["annualMargin"] == pytest.approx(4 * 1300 - 40)
    notes = " ".join(res["companyFinance"]["notes"])
    assert "4 hours per year" in notes and "column ppa" in notes and "Lifetime of 25 years, stated for all, used for: hp" in notes
    assert _companies(res, "companies")["Warm"]["converterCount"] == 1


def test_ess_grid_fees_and_one_way_efficiencies() -> None:
    """The case of test_ess with 5 on each MWh bought, 10 off each MWh sold, variable cost 2, efficiencies 1 in and 0.5 out."""
    from backend.results.analysis.company.ess import build_ess_business_case

    out = build_ess_business_case(_solved_base(), **{**_ARGS, "charge_efficiency": 1.0, "discharge_efficiency": 0.5},
                                  buy_adder=5.0, sell_deduction=10.0, variable_cost_per_mwh=2.0, terms=FinanceTerms(hours_per_year=8.0))
    assert out is not None
    row = out["sizes"][0]
    assert row["throughputMWh"] == pytest.approx(20.0) and row["arbitrageRevenue"] == pytest.approx(20 * 140 - 40 * 25)
    assert row["annualMargin"] == pytest.approx(20 * 140 - 40 * 25 - 2 * 20)


def test_studies_run_with_sampled_blocks_and_rolling_prices() -> None:
    model = _model()
    ess = {"enabled": True, "bus": "b", "maxHours": 1, "capitalCostPerMW": 30000, "minSizeMW": 1, "maxSizeMW": 1, "steps": 1, "lifetimeYears": 15}
    sampled = run_pypsa(model, {}, {"essConfig": ess, "bidStrategyConfig": {"enabled": True, "owner": "Acme", "markup": -0.1},
                                    "samplingConfig": {"enabled": True, "mode": "gap", "blockSize": 1, "gapSnapshots": 1}})
    assert sampled["essBusinessCase"] is not None and sampled["bidStrategy"] is not None
    rolling = run_pypsa(model, {}, {"essConfig": ess, "merchantConfig": {"enabled": True, "owner": "Acme", "priceSource": "lmp"},
                                    "rollingConfig": {"enabled": True, "horizonHours": 2, "overlapHours": 0}})
    assert rolling["essBusinessCase"] is not None and rolling["merchant"] is not None
