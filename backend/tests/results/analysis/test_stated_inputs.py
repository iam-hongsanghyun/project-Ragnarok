"""The results studies on the smallest model there is (1 bus, 1 generator, 1 load, 1 hour).

A: a study in use without a value it needs stops with the name of the value and where to enter it. B: without the studies the model solves and asks for
nothing. C: with only what is required, the empty ones have their neutral meaning or the default of their setting.
"""
from __future__ import annotations

from typing import Any

import numpy as np
import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from backend.app.required_inputs import is_given, missing, required
from backend.results.analysis.bidding.strategic import highest_level
from backend.results.analysis.climate_risk import worker
from backend.results.analysis.climate_risk.entities import (
    Asset,
    PhysicalRunOutput,
    PhysicalRunResult,
    Portfolio,
    Scenario,
    ScenarioConfig,
)
from backend.results.analysis.climate_risk.finance import compute_finance
from backend.results.analysis.climate_risk.seed import portfolio_from_model
from backend.results.analysis.climate_risk.transition import compute_transition_risk
from backend.results.analysis.company.company_statement import build_company_statement
from backend.results.analysis.company.comparison import compare_companies
from backend.results.analysis.company.finance import build_company_finance
from backend.results.analysis.contracts.procurement.routes import OptimizeRequest, optimize
from backend.results.results.reporting import _section_finance
from backend.run.engine.results import run_pypsa
from backend.tests.results.analysis.test_ess import _solved_base

SCENARIO = {"discountRate": 0.05, "carbonPrice": 0.0}
ESS = {"enabled": True, "bus": "b", "maxHours": 1, "minSizeMW": 0, "maxSizeMW": 6, "capitalCostPerMW": 1000}
SWAP = {"enabled": True, "removeFilters": [{"field": "carrier", "values": ["gas"]}], "addCarrier": "wind", "addCapitalCost": 10, "addMarginalCost": 5}
RATES = {"enabled": True, "forcedOutageRate": 0.05, "mttrHours": 48}


def _model() -> dict[str, list[dict[str, Any]]]:
    return {
        "buses": [{"name": "b"}],
        "carriers": [{"name": "gas"}],
        "snapshots": [{"snapshot": "2030-01-01T00:00:00"}],
        "loads": [{"name": "L", "bus": "b", "p_set": 100}],
        "generators": [{"name": "g1", "bus": "b", "carrier": "gas", "p_nom": 300, "marginal_cost": 50, "owner": "Acme"}],
    }


def _without(cfg: dict[str, Any], *keys: str) -> dict[str, Any]:
    return {k: v for k, v in cfg.items() if k not in keys}


@pytest.mark.parametrize(
    ("options", "name", "field"),
    [
        ({"outageMcConfig": {"enabled": True}}, "The forced outage rate (share of time, 0 = never out) of g1", "outageMcConfig.forcedOutageRate"),
        ({"outageMcConfig": {"enabled": True, "forcedOutageRate": 0.05}}, "The mean time to repair", "outageMcConfig.mttrHours"),
        ({"correlatedSamplingConfig": {"enabled": True}}, "Any sensitivity or spread", "correlatedSamplingConfig"),
        ({"elccConfig": {"enabled": True, "carriers": ["gas"]}}, "The forced outage rate (share of time, 0 = never out) of g1", "elccConfig.forcedOutageRate"),
        ({"convergenceConfig": {"enabled": True, "forcedOutageRate": 0.05, "mttrHours": 48, "maintenanceEnabled": True}}, "maintenance", "convergenceConfig.maintenanceWeeks"),
        *(({"essConfig": _without(ESS, k)}, "", f"essConfig.{k}") for k in ("maxHours", "minSizeMW", "maxSizeMW", "capitalCostPerMW")),
        *(({"assetSwapConfig": _without(SWAP, k)}, "", f"assetSwapConfig.{k}") for k in ("addCapitalCost", "addMarginalCost")),
        ({"assetSwapConfig": {**SWAP, "addStorageMW": 5}}, "The duration of the paired storage", "assetSwapConfig.addStorageHours"),
        ({"financeConfig": {"enabled": True, "gearing": 0.5}}, "The interest rate of the loan", "financeConfig.interestRate"),
        ({"merchantConfig": {"enabled": True, "owner": "Acme", "priceSource": "series"}}, "The price the assets sell at", "merchantConfig.flatPrice"),
        ({"bidStrategyConfig": {"enabled": True, "owner": "Acme"}}, "The markup", "bidStrategyConfig.markup"),
        ({"bidStrategyConfig": {"enabled": True, "owner": "Acme", "mode": "optimal"}}, "The highest markup", "bidStrategyConfig.maxMarkup"),
        ({"ppaConfig": {"enabled": True, "owner": "Acme"}}, "The strike price", "ppaConfig.strikePrice"),
        ({"ppaConfig": {"enabled": True, "owner": "Acme", "volumeType": "flat", "strikePrice": 50}}, "The block of the contract", "ppaConfig.flatMW"),
        ({"lmpDecompositionConfig": {"enabled": True, "referenceMode": "bus"}}, "The reference bus", "lmpDecompositionConfig.referenceBus"),
    ],
)
def test_a_missing_input_is_named_with_its_place(options: dict[str, Any], name: str, field: str) -> None:
    with pytest.raises(HTTPException) as stop:
        run_pypsa(_model(), SCENARIO, options)
    detail = str(stop.value.detail)
    assert stop.value.status_code == 400 and name in detail and field in detail and "not given. Enter" in detail


STUDIES = ("outageMc", "elcc", "convergenceSampling", "correlatedSampling", "essBusinessCase", "assetSwap", "merchant", "bidStrategy", "optimalBid", "ppa",
           "ppaExplorer", "lmpDecomposition")
BLOCKS = ("outageMcConfig", "elccConfig", "convergenceConfig", "correlatedSamplingConfig", "essConfig", "assetSwapConfig", "financeConfig", "merchantConfig",
          "bidStrategyConfig", "ppaConfig", "lmpDecompositionConfig")


@pytest.mark.parametrize("options", [{}, {block: {"enabled": False} for block in BLOCKS}], ids=["absent", "switched off"])
def test_without_the_studies_the_model_solves_and_asks_for_nothing(options: dict[str, Any]) -> None:
    res = run_pypsa(_model(), SCENARIO, options)
    assert all(res[study] is None for study in STUDIES)
    assert res["runMeta"]["totalCost"] == 5000.0 and res["carrierMix"][0]["value"] == 100.0  # 100 MWh at 50
    assert not [n for n in res["narrative"] if "could not" in n]


def _run(**options: Any) -> dict[str, Any]:
    return run_pypsa(_model(), SCENARIO, options)


def test_the_defaults_of_the_reliability_studies() -> None:
    """Members, seed, bins and precision are settings with a default; planned outages, spreads and uplift are none."""
    out = _run(outageMcConfig=RATES)["outageMc"]
    assert (out["nMembers"], out["seed"], len(out["eueHistogram"]), out["upliftApplied"]) == (200, 42, 12, {})
    credit = _run(elccConfig={**RATES, "carriers": ["gas"]})["elcc"]
    assert (credit["nMembers"], credit["seed"]) == (200, 42)
    level = _run(convergenceConfig=RATES)["convergenceSampling"]
    assert (level["targetMetric"], level["tolerance"], level["trace"][0]["members"]) == ("eue", 0.05, 50) and level["achievedMembers"] <= 2000
    assert "95% CI" in str(level["summary"])
    drawn = _run(correlatedSamplingConfig={"enabled": True, "loadStd": 0.05})["correlatedSampling"]
    assert (drawn["nMembers"], drawn["seed"]) == (200, 42)
    assert [d["meanMultiplier"] for d in drawn["driverSummary"][1:]] == [1.0, 1.0]  # no spread of renewables and inflow was stated


def test_the_defaults_of_the_company_studies() -> None:
    ess = _run(essConfig=ESS)["essBusinessCase"]
    assert (ess["roundTripEfficiency"], ess["standingLoss"], ess["discountRate"]) == (1.0, 0.0, 0.05)  # the rate of the project
    assert [z["sizeMW"] for z in ess["sizes"]] == pytest.approx([1.2, 2.4, 3.6, 4.8, 6.0])  # six steps from 0 to 6; 0 MW is no storage
    assert ess["lifetimeYears"] is None  # not stated: no end of life
    res = _run(assetSwapConfig=SWAP)
    assert res["assetSwap"] is not None and res["assetSwap"].get("paybackYears") is None  # no lifetime stated: no payback time
    # No lifetime anywhere: Acme, the only company, is left out and named; the run itself is not refused.
    empty = _run(financeConfig={"enabled": True})["companyFinance"]
    assert empty["companies"] == [] and any("financeConfig.defaultLifetimeYears" in n for n in empty["notes"])
    stated = _run(financeConfig={"enabled": True, "defaultLifetimeYears": 20})["companyFinance"]["companies"][0]
    assert stated["horizonYears"] == 20 and stated["dscr"] is None  # no loan


def test_the_defaults_of_the_bids_the_contract_and_the_prices() -> None:
    own = _run(merchantConfig={"enabled": True, "owner": "Acme", "priceSource": "series", "flatPrice": 60})["merchant"]
    assert own["priceStats"]["mean"] == 60.0
    assert _run(bidStrategyConfig={"enabled": True, "owner": "Acme", "markup": 0.1})["bidStrategy"]["markupType"] == "percent"
    best = _run(bidStrategyConfig={"enabled": True, "owner": "Acme", "mode": "optimal", "maxMarkup": 1})["optimalBid"]
    assert len(best["curve"]) == 9  # none, and eight steps
    res = _run(ppaConfig={"enabled": True, "owner": "Acme", "strikePrice": 55})
    assert (res["ppa"]["volumeType"], res["ppa"]["structure"], res["ppa"]["sellerNet"]) == ("generation", "cfd", 500.0)
    assert not any("Peak" in shape["shape"] for shape in res["ppaExplorer"]["shapes"])
    _run(lmpDecompositionConfig={"enabled": True})  # with one bus there is nothing to split


def test_a_company_without_a_lifetime_is_named() -> None:
    notes: list[str] = []
    model = {"generators": [{"name": "base1", "owner": "Acme"}]}
    out = build_company_finance(_solved_base(), model, owner_column="owner", discount_rate=0.05, currency="€", run_notes=notes)
    assert out is not None and out["companies"] == []
    for said in (notes, out["notes"]):  # the run and the result of the study
        assert any("The lifetime (years) of base1" in n and "financeConfig.defaultLifetimeYears" in n for n in said), said
    block = _section_finance({"result": {"companyFinance": out}, "currency": "€"})[0]
    assert "npv" not in [m["key"] for m in compare_companies({"companyFinance": out})["metrics"]]  # no column without a figure
    assert block["type"] == "unavailable" and "financeConfig.defaultLifetimeYears" in block["requires"]
    assert build_company_finance(_solved_base(), {"generators": [{"name": "base1"}]}, owner_column="owner", discount_rate=0.05, currency="€") is None  # nobody owns anything


def test_a_statement_without_a_loan_has_no_interest() -> None:
    out = build_company_statement(_solved_base(), {"generators": [{"name": "base1", "owner": "Acme"}]}, owner_column="owner", currency="€", emissions_factors={}, debt={})
    assert out is not None and out["companies"][0]["interest"] == 0.0


def test_the_ranges_of_the_strategic_study_are_stated() -> None:
    with pytest.raises(ValueError, match=r"The highest adder on the bids .* is not given. Enter it in"):
        highest_level({})
    assert highest_level({"maxAdder": 0}) == 0.0


@pytest.mark.parametrize("forward", [{"enabled": True, "maxMw": 1}, {"enabled": True, "price": 25}])
def test_the_procurement_has_no_price_of_its_own(forward: dict[str, Any]) -> None:
    with pytest.raises(ValidationError, match="prices"):
        OptimizeRequest(loadMw=[1.0, 1.0])
    with pytest.raises(HTTPException) as stop:
        optimize(OptimizeRequest(prices=[10.0, 20.0], loadMw=[1.0, 1.0], forward=forward, alpha=0.0, bootstrap=0))
    assert stop.value.status_code in (400, 422) and "not given. Enter it in" in str(stop.value.detail)


def test_zero_is_a_value_and_blank_is_none() -> None:
    assert is_given(0) and is_given(0.0) and not is_given(None) and not is_given("")
    np.testing.assert_allclose(required(0, "x", "y"), 0.0)
    assert str(missing("The rates", "the sheet", "are")) == "The rates are not given. Enter them in the sheet."


# ── climate risk ─────────────────────────────────────────────────────────────


NO_DAMAGE = PhysicalRunOutput(currency="USD", perils=[PhysicalRunResult(peril="tropical_cyclone", perAsset=[{"assetId": "g1", "eai": 0.0}])])


def _portfolio(**scenario: Any) -> Portfolio:
    asset = Asset(id="g1", name="g1", lat=37.0, lon=127.0, value=1e6, vulnerabilityClass="gas", sector="utilities")
    return Portfolio(currency="USD", assets=[asset], scenario=ScenarioConfig(**scenario))


def _request(kind: str, peril: str, options: dict[str, Any] | None = None, **scenario: Any) -> dict[str, Any]:
    pf = _portfolio(**scenario)
    return worker.build_request(kind, pf, [peril], Scenario(rcp=pf.scenario.climate, horizon=pf.scenario.horizonYear), options or {})


WIND = {"climate": "rcp45", "horizonYear": 2050, "vulnerabilityOverrides": {"gas": {"tcVHalf": 60.0}}}
FIRE = {**WIND, "vulnerabilityOverrides": {"gas": {"wfMaxMdd": 0.5}}, "hazard": {"wfSteepness": 0.02, "wfMidpointK": 400.0}}


@pytest.mark.parametrize(
    ("kind", "peril", "scenario", "options", "field"),
    [
        ("physical", "tropical_cyclone", _without(WIND, "vulnerabilityOverrides"), {}, "vulnerabilityOverrides"),
        ("physical", "tropical_cyclone", _without(WIND, "climate"), {}, "climate"),
        ("physical", "tropical_cyclone", _without(WIND, "horizonYear"), {}, "horizonYear"),
        ("physical", "wildfire", _without(FIRE, "hazard"), {}, "wfSteepness"),
        ("physical", "hail", _without(FIRE, "hazard"), {}, "catalogCurves"),
        ("uncertainty", "tropical_cyclone", WIND, {}, "exposureRange"),
        ("cost-benefit", "tropical_cyclone", WIND, {"discountRate": 0.05}, "measures"),
        ("supply-chain", "tropical_cyclone", WIND, {}, "supplierCountry"),
        ("supply-chain", "tropical_cyclone", {**WIND, "supplierCountry": "DEU"}, {}, "mriotType"),
    ],
)
def test_a_climate_risk_run_names_what_is_missing(kind: str, peril: str, scenario: dict[str, Any], options: dict[str, Any], field: str) -> None:
    with pytest.raises(ValueError, match=r"not given\. Enter (it|them) in Results > Climate risk") as stop:
        _request(kind, peril, options, **scenario)
    assert field in str(stop.value) and "library" not in str(stop.value)


def test_the_portfolio_the_carbon_cost_and_the_finance_name_what_is_missing() -> None:
    model = {**_model(), "buses": [{"name": "b", "x": 127.0, "y": 37.0}]}
    with pytest.raises(ValueError, match=r"The value at risk of g1 is not given\. Enter it in .*defaultValuePerMw"):
        portfolio_from_model(model, currency="USD")
    assert portfolio_from_model(model, currency="USD", value_per_mw=10.0)[0].assets[0].value == 3000.0
    with pytest.raises(ValueError, match=r"The carbon price by year is not given"):
        compute_transition_risk(_portfolio(), 0.05)
    with pytest.raises(ValueError, match=r"The yearly emissions of g1 are not given"):
        compute_transition_risk(_portfolio(carbonPrices={2030: 100.0}), 0.05)
    with pytest.raises(ValueError, match=r"not given\. Enter it in Results > Climate risk > Finance"):
        compute_finance(_portfolio(financialProfile={"capex": 1e6, "annualEbitda": 2e5}), NO_DAMAGE, 0.0)


def test_the_defaults_of_the_climate_risk_analyses() -> None:
    """Empty options stay with the worker's neutral ones; the sample count is a setting; no tax, no growth, no loan and no channel in the finance."""
    asked = _request("physical", "tropical_cyclone", **WIND)
    assert not {"catalog_curves", "wf_steepness", "sea_level_rise_m"} & {k for k, v in asked.items() if v not in (None, {}, [])}
    assert "options" not in asked or not any(asked["options"].values())
    assert _request("uncertainty", "tropical_cyclone", **WIND, hazard={"exposureRange": 0.2})["n_samples"] == 50
    out = compute_transition_risk(_portfolio(carbonPrices={2030: 100.0}, sectorFactors={"utilities": 10.0}), 0.05)
    assert out.years == [2030] and out.totalCostByYear == pytest.approx([1000.0])  # 1e6 x 10 per million x 100
    profile = {"capex": 1e6, "annualEbitda": 2e5, "horizonYears": 10, "debtFraction": 0.0, "baselineEquityRate": 0.1,
               "customRatingThresholds": [{"dscrMin": 0.0, "rating": "any"}], "ratingMethods": ["custom"], "ratingSpreads": {"any": 100.0}}
    found = compute_finance(_portfolio(financialProfile=profile), NO_DAMAGE, 0.0).portfolio
    npv = 2e5 * (1 - 1.1**-10) / 0.1 - 1e6
    assert found.crpBps == 0.0 and found.baseline.npv == pytest.approx(npv) and found.stressed.npv == pytest.approx(npv)
