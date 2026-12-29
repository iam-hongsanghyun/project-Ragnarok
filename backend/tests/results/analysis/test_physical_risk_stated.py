"""What the user states about climate risk is what is calculated: hand-computed figures and named stand-ins."""
from __future__ import annotations

import pytest
from numpy.testing import assert_allclose

from backend.physical_risk_worker import _params
from backend.results.analysis.climate_risk import engine, finance, worker
from backend.results.analysis.climate_risk.entities import (
    Asset,
    FinancialProfile,
    HazardOptions,
    PhysicalRunOutput,
    PhysicalRunResult,
    Portfolio,
    ScenarioConfig,
    VulnerabilityOverride,
)
from backend.results.analysis.climate_risk.libraries import load_libraries
from backend.results.analysis.climate_risk.load_library import LIBRARIES, load_into
from backend.results.analysis.climate_risk.seed import portfolio_from_model
from backend.results.analysis.climate_risk.transition import compute_transition_risk

FACTOR = next(s["emission_intensity_tco2e_per_musd"] for s in load_libraries()["sectors"]["sectors"] if s["id"] == "utilities")
PRICES = {int(y): p for y, p in load_libraries()["carbon_prices"]["prices"]["net_zero_2050"].items()}


def _portfolio(currency: str = "KRW", *, value: float = 1.3e9, emissions: float | None = None, **scenario) -> Portfolio:
    asset = Asset(name="gas", lat=37.0, lon=127.0, value=value, annualEmissionsTco2e=emissions, sector="utilities")
    return Portfolio(currency=currency, assets=[asset], scenario=ScenarioConfig(**scenario))


def test_the_exchange_rate_reaches_the_proxy_and_the_price() -> None:
    """1.3e9 KRW at 1300 KRW per USD is one million USD: the factor's tonnes, each at the USD price x 1300."""
    pf = _portfolio()
    with pytest.raises(ValueError, match=r"The KRW for one USD is not given. Enter it in .*usdRate"):
        load_into(pf, "carbon_prices", "net_zero_2050")
    pf.scenario.usdRate = 1300.0
    out = compute_transition_risk(load_into(load_into(pf, "carbon_prices", "net_zero_2050"), "emission_factors"), 0.05)
    assert_allclose(out.perAsset[0].emissionsTco2e, FACTOR, rtol=1e-12)
    first = min(PRICES)
    assert_allclose(out.totalCostByYear[0], FACTOR * PRICES[first] * 1300.0, rtol=1e-12)


def test_no_library_value_is_used_unless_it_was_loaded() -> None:
    pf = _portfolio("USD")
    with pytest.raises(ValueError, match="carbon price"):
        compute_transition_risk(pf, 0.05)
    pf.scenario.carbonPrices = {2030: 100.0}
    with pytest.raises(ValueError, match=r"emission.* are not given. Enter them in"):
        compute_transition_risk(pf, 0.05)


def test_every_library_writes_values_that_can_be_seen() -> None:
    items = {"carbon_prices": "net_zero_2050", "generation": "coal", "vulnerability": "thermal"}
    for library in LIBRARIES:
        pf = _portfolio("USD")
        pf.assets[0].vulnerabilityClass = "gas"
        before = pf.scenario.model_dump()
        assert load_into(pf, library, items.get(library)).scenario.model_dump() != before, library
        assert pf.scenario.model_dump() == before  # the caller saves, nothing is changed on the way
    with pytest.raises(ValueError, match="name one of"):
        load_into(_portfolio("USD"), "everything")


def test_an_own_price_path_and_own_years() -> None:
    """10 t at 100 in 2030 and 200 in 2032: 1000, 1500, 2000, and 2000 held in 2033; NPV at 10 %."""
    out = compute_transition_risk(
        _portfolio(emissions=10.0, carbonPrices={2030: 100.0, 2032: 200.0}, transitionToYear=2033), 0.1
    )
    assert out.years == [2030, 2031, 2032, 2033]
    assert_allclose(out.totalCostByYear, [1000.0, 1500.0, 2000.0, 2000.0], rtol=1e-12)
    assert_allclose(out.totalNpv, 1000 + 1500 / 1.1 + 2000 / 1.21 + 2000 / 1.331, rtol=1e-12)
    assert "After 2032" in out.detail


def test_a_removal_is_an_income_and_a_sector_without_factor_is_named() -> None:
    assert compute_transition_risk(_portfolio("USD", emissions=-5.0, carbonPrices={2030: 100.0}), 0.05).totalNpv < 0
    odd = _portfolio("USD", carbonPrices={2030: 100.0}, sectorFactors={"steel": 1.0})
    odd.assets[0].sector = "space"
    with pytest.raises(ValueError, match=r"The yearly emissions of gas are not given.*sectorFactors"):
        compute_transition_risk(odd, 0.05)
    odd.scenario.sectorFactors = {"space": 2.0}
    assert_allclose(compute_transition_risk(odd, 0.05).perAsset[0].emissionsTco2e, 2600.0, rtol=1e-12)


def _finance(**profile) -> finance.FinanceResult:
    pf = _portfolio("USD", financialProfile=FinancialProfile(**profile))
    run = PhysicalRunOutput(currency="USD", perils=[PhysicalRunResult(peril="tropical_cyclone", perAsset=[{"assetId": pf.assets[0].id, "eai": 0.0}])])
    return finance.compute_finance(pf, run, 0.0)


BASE = {"capex": 1000.0, "annualEbitda": 600.0, "horizonYears": 2, "debtFraction": 0.0, "baselineEquityRate": 0.1,
        "customRatingThresholds": [{"dscrMin": 0.0, "rating": "any"}], "ratingSpreads": {"any": 100.0, "D": 5000.0}}


def test_tax_growth_and_equal_repayment_by_hand() -> None:
    """Two years, D = 500: 600 -> tax 0.25 x 100 = 25 -> 575; 660 -> 0.25 x 160 = 40 -> 620."""
    out = _finance(**BASE, taxRate=0.25, ebitdaGrowth=0.1).portfolio.baseline
    assert_allclose(out.npv, -1000 + 575 / 1.1 + 620 / 1.21, rtol=1e-12)
    # Debt 1000 in two equal parts at 10 % (3 % + 700 bps): 500 + 100, then 500 + 50. EBITDA 600 flat, no tax.
    loan = {**BASE, "debtFraction": 1.0, "debtTenorYears": 2, "riskFreeRate": 0.03, "baselineSpreadBps": 700.0}
    assert_allclose(_finance(**loan, repayment="equal").portfolio.baseline.minDscr, 600 / 600, rtol=1e-12)
    assert_allclose(_finance(**loan).portfolio.baseline.minDscr, 600 / (1000 * 0.1 / (1 - 1.1**-2)), rtol=1e-12)


def test_the_rate_of_return_above_100_percent_and_without_flows() -> None:
    assert_allclose(finance._irr([-100.0, 400.0]), 3.0, rtol=1e-6)
    assert finance._irr([0.0, 0.0]) is None


def test_an_own_rating_scale_needs_its_spreads_and_an_unknown_method_is_refused() -> None:
    grid = {"ratingMethods": ["custom"], "customRatingThresholds": [{"dscrMin": 2.0, "rating": "good"}, {"dscrMin": 0.0, "rating": "poor"}]}
    loan = {**BASE, "debtFraction": 0.7, "debtTenorYears": 2, "riskFreeRate": 0.03, "baselineSpreadBps": 150.0, **grid, "ratingSpreads": {"good": 80.0}}
    with pytest.raises(ValueError, match="credit spread"):
        _finance(**loan)
    out = _finance(**{**loan, "ratingSpreads": {"good": 80.0, "poor": 900.0}})
    assert out.portfolio.baseline.spreadBps in (80.0, 900.0)
    with pytest.raises(ValueError, match="The DSCR-to-rating grid mine is not given"):
        _finance(**{**loan, "ratingMethods": ["mine"]})


@pytest.mark.parametrize("field", ["capex", "annualEbitda", "horizonYears", "debtFraction", "baselineEquityRate"])
def test_a_missing_figure_of_the_project_is_named(field: str) -> None:
    with pytest.raises(ValueError, match=rf"is not given\. Enter it in .*{field}"):
        _finance(**{k: v for k, v in BASE.items() if k != field})


MODEL = {
    "buses": [{"name": "a", "x": 127.0, "y": 37.0}, {"name": "b", "x": 129.0, "y": 35.0}],
    "generators": [{"name": "g", "bus": "a", "carrier": "Kraftwerk", "p_nom": 10, "capital_cost": 5}],
    "lines": [{"name": "l", "bus0": "a", "bus1": "b", "s_nom": 100, "overnight_cost": 3}],
}


def test_the_fleet_is_read_as_stated() -> None:
    pf, notes = portfolio_from_model(MODEL, value_per_mw=7.0, currency="EUR", of_carrier={"Kraftwerk": "thermal"}, components=["generators", "lines"])
    g, line = pf.assets
    assert (g.value, g.vulnerabilityClass) == (50.0, "thermal")
    assert (line.value, line.lat, line.lon) == (300.0, 36.0, 128.0)
    assert line.geometry == {"type": "LineString", "coordinates": [[127.0, 37.0], [129.0, 35.0]]}
    assert any("a yearly cost and not a value" in n for n in notes) and pf.notes == notes
    per_mw, _ = portfolio_from_model(MODEL, value_per_mw=7.0, currency="EUR", basis="per_mw")
    assert [a.value for a in per_mw.assets] == [70.0]
    with pytest.raises(ValueError, match="loads cannot be assets"):
        portfolio_from_model(MODEL, value_per_mw=7.0, currency="EUR", components=["loads"])


def test_an_own_class_and_the_hazard_options_reach_the_worker() -> None:
    pf = _portfolio("USD", hazard=HazardOptions(returnPeriods=[20, 500], exposureRange=0.4), vulnerabilityOverrides={"mine": VulnerabilityOverride(tcVHalf=50.0)})
    pf.assets[0].vulnerabilityClass = "mine"
    scenario = engine.Scenario(rcp="ssp245", horizon=2050)
    pf.scenario.anchorYears = [2050]
    request = worker.build_request("physical", pf, ["tropical_cyclone"], scenario, {})
    assert request["options"] == {"return_periods": [20.0, 500.0]}
    spec = request["assets"][0]
    assert spec["tc_v_half"] == 50.0 and spec["vulnerability_class"] == "mine"
    assert worker.build_request("uncertainty", pf, [], scenario, {})["ranges"] == {"exposure_value": 0.4}
    pf.assets[0].vulnerabilityClass = "unheard of"
    with pytest.raises(ValueError, match=r"The damage curves of .*unheard of"):
        worker.build_request("physical", pf, ["tropical_cyclone"], scenario, {})


def test_what_the_worker_uses_instead_is_named_or_refused() -> None:
    notes: list[str] = []
    assert _params.tc_year(2050, None, notes) == 2040 and _params.rcp_of("ssp245", notes) == "rcp45"
    assert _params.flood_set("rcp45", 2100, None, notes) == ("rcp60", "2070_2090")
    assert len(notes) == 4
    assert _params.tc_year(2050, {"tc_ref_year": 2060}, []) == 2060
    for wrong in (lambda: _params.rcp_of("rcp99", []), lambda: _params.ssp_of("x", []), lambda: _params.tc_year(2050, {"tc_ref_year": 2055}, [])):
        with pytest.raises(ValueError, match="not in the published data"):
            wrong()


def test_the_loss_curve_of_two_countries_together() -> None:
    """Losses 100 (0.01/yr) and 50 (0.09/yr): 50 is exceeded 0.1 times a year (T = 10), 100 every 100 years, a straight line between."""
    assert_allclose(_params.loss_curve([100.0, 50.0], [0.01, 0.09], [5.0, 10.0, 55.0, 100.0, 1000.0]), [50.0, 50.0, 75.0, 100.0, 100.0], rtol=1e-12)
