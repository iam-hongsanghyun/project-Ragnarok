"""The function checks of the results studies that are part of a run (docs/plan-values-cleanup.md). A new study is one more row of ``STUDIES``.

1 without the study the model runs and nothing is asked; 2 a value that is missing is named, by a run and by its dry run alike; 3 the required values are
enough; 4 the result is that of the formula beside it; 5 a value of another part arrives and is used. The model is in ``_function_checks``.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from numpy.testing import assert_allclose

from backend.app.hook_registry import module_hooks as mh
from backend.results.analysis.climate_risk import store as risk_store
from backend.results.analysis.climate_risk.entities import (
    Asset,
    Portfolio,
    Scenario,
    ScenarioConfig,
)
from backend.run.engine.results import run_pypsa
from backend.run.scenarios import presets
from backend.tests import _fake_climada
from backend.tests._function_checks import COST, HOURS, LOAD, LOST, OUTPUT, PRICE, SIZE, Project, small

Result = dict[str, Any]
Q, P, L = np.array(OUTPUT), np.array(PRICE), np.array(LOAD)  # output of g (MW), price (currency/MWh), demand (MW), by hour
MARGIN = float((Q * (P - COST)).sum())  # what g earns in the 24 hours
YEAR = 365.0  # weight that makes the 24 snapshots the year
RATE = 0.05  # the discount rate of the project
#: With a repair time of one step and out half of the time, a unit is up and down by turns: every sample has g down in 12 of the 24 hours,
#: 6 with the low and 6 with the high demand. So one sample gives the exact value.
TURNS = {"forcedOutageRate": 0.5, "mttrHours": 1}
HOURS_SHORT = 12 + 6  # the hours of high demand, and the hours of low demand with g down
UNSERVED = 6 * 30 + 6 * (50 - SIZE) + 6 * 50  # MWh


def crf(rate: float, years: float) -> float:
    """Capital recovery factor r / (1 - (1 + r)^-L)."""
    return rate / (1 - (1 + rate) ** -years)


@dataclass(frozen=True)
class Study:
    """One function. ``block``: its options with everything it needs. ``needs``: what to leave out -> words of the message."""

    block: str
    given: dict[str, Any]
    read: Callable[[Result], Any]
    expected: Callable[[], Any]
    needs: dict[str, tuple[str, ...]] = field(default_factory=dict)
    more: dict[str, Any] = field(default_factory=dict)  # neutral settings that only make the check exact or short
    model: Callable[[], dict[str, Any]] = small
    key: str = ""  # result key; a study that cannot be switched off by its block has its own check below
    switch: dict[str, Any] = field(default_factory=lambda: {"enabled": True})
    other: dict[str, Any] = field(default_factory=dict)  # options beside the block

    def options(self, without: str = "", full: bool = True) -> dict[str, Any]:
        given = {k: v for k, v in {**self.given, **(self.more if full else {})}.items() if k != without}
        return {**self.other, self.block: {**self.switch, **given}}


def two_buses() -> dict[str, Any]:
    """The unit at ``a``, the demand at ``b``, a line of 20 MW between them, which is full in every hour."""
    model = small()
    return {**model, "buses": [{"name": "a"}, {"name": "b"}], "generators": [{**model["generators"][0], "bus": "a"}],
            "lines": [{"name": "x", "bus0": "a", "bus1": "b", "x": 0.1, "r": 0.01, "s_nom": 20}]}


def half_available() -> dict[str, Any]:
    """The unit has a profile: all of it in the first 12 hours, half of it in the last."""
    return {**small(), "generators-p_max_pu": [{"snapshot": h, "g": 1.0 if i < 12 else 0.5} for i, h in enumerate(HOURS)]}


def a_year(**generator: Any) -> dict[str, Any]:
    return small(YEAR, capital_cost=5000.0, **generator)


def npv(life: int, margin: float = MARGIN * YEAR, rate: float = RATE) -> float:
    """-C + sum M/(1+r)^t, t = 1..L, with C = a/CRF(r, L), so (M - a)/CRF."""
    return (margin - 5000.0 * SIZE) / crf(rate, life)


_RATES = {"forcedOutageRate": ("The forced outage rate", "forced_outage_rate", "forcedOutageRate"), "mttrHours": ("The mean time to repair", "mttrHours")}
_ESS = {"maxHours": 1, "minSizeMW": 1, "maxSizeMW": 1, "capitalCostPerMW": 50}
_SWAP = {"removeCarrier": "gas", "addCarrier": "wind", "addCapitalCost": 0, "addMarginalCost": 5}
_STORAGE = {"addStorageMW": 1, "addStorageHours": 1, "addStorageCapexPerMW": 0}
_LOAN = {"gearing": 0.5, "interestRate": 0.04, "tenorYears": 2, "defaultLifetimeYears": 2}
_CONTRACT = {"owner": "me", "strikePrice": 60}

STUDIES: dict[str, Study] = {
    # LOLE = hours of g + spare < demand, EUE = their sum of (demand - available); a year of 24 h
    "outage Monte Carlo": Study("outageMcConfig", TURNS, lambda r: [r["outageMc"]["loleDistribution"]["mean"], r["outageMc"]["eueDistribution"]["mean"]],
                                lambda: [HOURS_SHORT, UNSERVED], _RATES, {"nMembers": 1, "hoursPerYear": 24}, key="outageMc"),
    # the firm MW that keep the hours of loss of load at 18: 30 MW serve the low demand, less does not
    "ELCC": Study("elccConfig", {**TURNS, "carriers": ["gas"]}, lambda r: [r["elcc"]["byCarrier"][0]["elccMw"], r["elcc"]["byCarrier"][0]["elccPct"]],
                  lambda: [30, 100 * 30 / SIZE], {**_RATES, "carriers": ("The carriers to credit", "elccConfig.carriers")}, {"nMembers": 1}, key="elcc"),
    # every sample is alike, so the spread is 0 and the mean of the four is the value
    "convergence": Study("convergenceConfig", TURNS, lambda r: [r["convergenceSampling"][k] for k in ("estimate", "ciLow", "ciHigh", "achievedMembers", "converged")],
                         lambda: [UNSERVED * YEAR] * 3 + [4, True], _RATES, {"batchSize": 2, "minMembers": 4, "maxMembers": 4}, key="convergenceSampling"),
    "planned maintenance": Study("convergenceConfig", {**TURNS, "maintenanceEnabled": True, "maintenanceWeeks": 0}, lambda r: r["convergenceSampling"]["estimate"],
                                 lambda: UNSERVED * YEAR, {"maintenanceWeeks": ("The weeks of planned maintenance", "maintenanceWeeks")},
                                 {"batchSize": 2, "minMembers": 4, "maxMembers": 4}, key="convergenceSampling"),
    # one sample with the multiplier m of the demand: EUE = sum max(m L - P, 0)
    "correlated sampling": Study("correlatedSamplingConfig", {"loadSensitivity": 0.1}, lambda r: r["correlatedSampling"]["eueDistribution"]["mean"]
                                 - np.maximum(L * r["correlatedSampling"]["driverSummary"][0]["meanMultiplier"] - SIZE, 0).sum(), lambda: 0.0,
                                 {"loadSensitivity": ("Any sensitivity or spread", "loadSensitivity")}, {"nMembers": 1}, key="correlatedSampling", other={"outageMcConfig": {"hoursPerYear": 24}}),
    # profit = revenue - cost at the price of the run, and at a price of its own
    "merchant at the prices of the run": Study("merchantConfig", {"owner": "me", "priceSource": "lmp"}, lambda r: r["merchant"]["totals"]["profit"], lambda: MARGIN,
                                               {"priceSource": ("Where the price comes from", "lmp", "series", "merchantConfig.priceSource")}, key="merchant"),
    "merchant at a price of its own": Study("merchantConfig", {"owner": "me", "priceSource": "series", "flatPrice": 60}, lambda r: r["merchant"]["totals"]["profit"],
                                            lambda: 24 * SIZE * (60 - COST), {"flatPrice": ("The price the assets sell at", "merchantConfig.flatPrice")}, key="merchant"),
    # an offer of c (1 + m) sets the price of the 12 hours in which g is the marginal unit
    "bid strategy": Study("bidStrategyConfig", {"owner": "me", "markup": 0.1}, lambda r: r["bidStrategy"]["deltaProfit"], lambda: 12 * 30 * COST * 0.1,
                          {"markup": ("The markup", "bidStrategyConfig.markup")}, key="bidStrategy"),
    "best bid": Study("bidStrategyConfig", {"owner": "me", "mode": "optimal", "maxMarkup": 1}, lambda r: [r["optimalBid"]["optimalMarkup"], r["optimalBid"]["deltaProfit"]],
                      lambda: [1, 12 * 30 * COST], {"maxMarkup": ("The highest markup", "bidStrategyConfig.maxMarkup")}, {"steps": 1}, key="optimalBid"),
    # one cycle from 10 to 100 with 1 MWh, for ever: NPV = (M - a P) / r
    "storage business case": Study("essConfig", _ESS, lambda r: r["essBusinessCase"]["bestNpv"], lambda: (90 * YEAR - 50) / RATE,
                                   {"maxHours": ("The storage duration", "essConfig.maxHours"), "minSizeMW": ("The smallest size", "essConfig.minSizeMW"),
                                    "maxSizeMW": ("The largest size", "essConfig.maxSizeMW"), "capitalCostPerMW": ("The capital cost of the storage", "essConfig.capitalCostPerMW")},
                                   {"steps": 1}, key="essBusinessCase"),
    # the replacement serves the same energy at 5 instead of 10
    "asset swap": Study("assetSwapConfig", _SWAP, lambda r: r["assetSwap"]["delta"]["operatingCost"], lambda: Q.sum() * (5 - COST),
                        {"addCapitalCost": ("The capital cost of the replacement", "assetSwapConfig.addCapitalCost"),
                         "addMarginalCost": ("The marginal cost of the replacement", "assetSwapConfig.addMarginalCost")}, key="assetSwap"),
    # and 1 MWh of storage, filled at 5, saves that much unserved load once
    "asset swap with storage": Study("assetSwapConfig", {**_SWAP, **_STORAGE}, lambda r: r["assetSwap"]["delta"]["operatingCost"], lambda: Q.sum() * (5 - COST) + 5 - LOST,
                                     {"addStorageHours": ("The duration of the paired storage", "addStorageHours"),
                                      "addStorageCapexPerMW": ("The capital cost of the paired storage", "addStorageCapexPerMW")}, key="assetSwap"),
    # S = sum q (K - p)
    "contract for difference": Study("ppaConfig", _CONTRACT, lambda r: r["ppa"]["sellerNet"], lambda: (Q * (60 - P)).sum(),
                                     {"strikePrice": ("The strike price", "ppaConfig.strikePrice")}, key="ppa"),
    # S = -sum q max(p - C, 0)
    "cap": Study("ppaConfig", {"owner": "me", "structure": "cap", "capPrice": 80}, lambda r: r["ppa"]["sellerNet"], lambda: -(Q * np.maximum(P - 80, 0)).sum(),
                 {"capPrice": ("The cap price", "ppaConfig.capPrice")}, key="ppa"),
    "contract settled at a bus": Study("ppaConfig", {**_CONTRACT, "settlement": "bus", "settlementBus": "b"}, lambda r: r["ppa"]["sellerNet"], lambda: (Q * (60 - P)).sum(),
                                       {"settlementBus": ("The bus the contract is settled at", "ppaConfig.settlementBus")}, key="ppa"),
    "contract for a block": Study("ppaConfig", {"volumeType": "flat", "flatMW": 5, "strikePrice": 60}, lambda r: r["ppa"]["sellerNet"], lambda: (5 * (60 - P)).sum(),
                                  {"flatMW": ("The block of the contract", "ppaConfig.flatMW")}, key="ppa"),
    # congestion = price - price of the reference bus; rent = the difference of the prices x flow
    "price decomposition": Study("lmpDecompositionConfig", {"referenceMode": "bus", "referenceBus": "a"},
                                 lambda r: [next(b["congestion"] for b in r["lmpDecomposition"]["buses"] if b["bus"] == "b"), r["lmpDecomposition"]["totals"]["congestionRent"]],
                                 lambda: [LOST - COST, 24 * 20 * (LOST - COST)], {"referenceBus": ("The reference bus", "lmpDecompositionConfig.referenceBus")}, model=two_buses, key="lmpDecomposition"),
    # NPV of the company, and the cover of the loan M / (annuity of half of C over the tenor)
    "company finance": Study("financeConfig", _LOAN, lambda r: [r["companyFinance"]["companies"][0][k] for k in ("npv", "dscr")],
                             lambda: [npv(2), MARGIN * YEAR / (0.5 * 5000 * SIZE / crf(RATE, 2) * crf(0.04, 2))],
                             {"interestRate": ("The interest rate of the loan", "financeConfig.interestRate"), "tenorYears": ("The tenor of the loan", "financeConfig.tenorYears")},
                             model=a_year, switch={}),
}
NEEDS = [pytest.param(name, key, id=f"{name}: {key}") for name, study in STUDIES.items() for key in study.needs]
#: Studies that every run has; they ask for nothing and are read below.
ALWAYS = ("adequacy", "companies", "companyFinance", "companyStatement", "priceFormation")


@pytest.fixture()
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Project:
    monkeypatch.setattr(risk_store, "DATA_DIR", tmp_path / "risk")
    return Project(tmp_path, monkeypatch)


# ── 1: without the function ──────────────────────────────────────────────────


def test_without_the_studies_the_model_solves_and_asks_for_nothing(project: Project) -> None:
    off = {study.block: {"enabled": False} for study in STUDIES.values()}
    result = project.solve(small(owner=None), off)  # an owner is what puts the company studies in use
    assert [study.key for study in STUDIES.values() if study.key and result[study.key] is not None] == []
    assert_allclose(result["runMeta"]["totalCost"], Q.sum() * COST + (L - Q).sum() * LOST, rtol=1e-9)
    assert not [n for n in result["narrative"] if "not given" in n or "could not" in n or "no result" in n]


def test_the_core_solves_with_the_studies_not_loaded() -> None:
    with mh.isolated(empty=True):
        bare = run_pypsa(small(), {"discountRate": RATE}, {"enableLoadShedding": True, "loadSheddingCost": LOST})
    assert_allclose(bare["runMeta"]["totalCost"], Q.sum() * COST + (L - Q).sum() * LOST, rtol=1e-9)
    assert not {study.key for study in STUDIES.values() if study.key} & set(bare) and not set(ALWAYS) & set(bare)


# ── 2: a required value is missing ───────────────────────────────────────────


@pytest.mark.parametrize(("name", "key"), NEEDS)
def test_a_missing_value_is_named_by_the_run_and_the_dry_run(project: Project, name: str, key: str) -> None:
    study = STUDIES[name]
    project.open(study.model())
    said = project.refusal(**study.options(without=key))
    assert all(word in said for word in study.needs[key]) and "not given. Enter" in said, said


def test_a_source_of_the_price_that_does_not_exist_is_refused(project: Project) -> None:
    project.open(small())
    said = project.refusal(merchantConfig={"enabled": True, "owner": "me", "priceSource": "market"})
    assert "is 'market', which is not one of lmp, series" in said and "Results > Bidding > Merchant" in said


def test_a_merchant_study_switched_on_as_the_scenario_ships_it_asks_where_the_price_comes_from(project: Project) -> None:
    project.open(small())
    said = project.refusal(merchantConfig={**presets.config_blocks()["merchantConfig"][0](), "enabled": True, "owner": "me"})
    assert "Where the price comes from" in said and "merchantConfig.priceSource" in said and "not given. Enter" in said, said


# ── 3: only what is required ─────────────────────────────────────────────────


@pytest.mark.parametrize("name", STUDIES)
def test_the_required_values_are_enough(project: Project, name: str) -> None:
    study = STUDIES[name]
    result = project.solve(study.model(), study.options(full=False), discountRate=RATE)
    assert result[study.key or "companyFinance"], [n for n in result["narrative"] if "no result" in n or "could not" in n]


# ── 4: the result ────────────────────────────────────────────────────────────


@pytest.mark.parametrize("name", STUDIES)
def test_the_result_is_that_of_the_formula(project: Project, name: str) -> None:
    study = STUDIES[name]
    result = project.solve(study.model(), study.options(), discountRate=RATE)
    assert_allclose(study.read(result), study.expected(), rtol=1e-4, atol=0.05)


def test_convergence_does_not_converge_on_nothing(project: Project) -> None:
    """A unit that is never out and is large enough: no sample has a shortfall, which is said, and is no estimate that has settled."""
    options = {"convergenceConfig": {"enabled": True, "forcedOutageRate": 0, "mttrHours": 1, "batchSize": 2, "minMembers": 2, "maxMembers": 4}}
    found = project.solve(small(p_nom=60), options)["convergenceSampling"]
    assert (found["converged"], found["achievedMembers"], found["estimate"]) == (False, 4, 0)
    assert "no shortfall" in str(found).lower()


def test_convergence_without_a_unit_that_fails_says_that_it_has_no_result(project: Project) -> None:
    model = small(carrier="wind")
    model["carriers"] = [{"name": "wind"}]
    result = project.solve(model, {"convergenceConfig": {"enabled": True, "forcedOutageRate": 0, "mttrHours": 1, "maxMembers": 4}})
    assert result["convergenceSampling"] is None and "Convergence-controlled sampling has no result" in str(result)


def test_the_readouts_of_every_run(project: Project) -> None:
    """Adequacy of a profile without a spread, the companies, the statement and the unit that sets the price."""
    result = project.solve(half_available(), {"outageMcConfig": {"hoursPerYear": 24, "readoutMembers": 1}})
    assert_allclose([result["adequacy"]["lole"], result["adequacy"]["eens"]], [12, 12 * (50 - 20)], rtol=1e-9)
    assert project.solve(half_available(), {"adequacyReadout": False})["adequacy"] is None
    result = project.solve(a_year(), {})
    assert_allclose(result["companies"]["companies"][0]["revenue"], (Q * P).sum() * YEAR, rtol=1e-9)
    # net = revenue - cost - yearly capital, without a loan
    assert_allclose(result["companyStatement"]["companies"][0]["netMargin"], MARGIN * YEAR - 5000 * SIZE, rtol=1e-9)
    setters = {row["carrier"]: (row["hours"], row["avgPrice"]) for row in result["priceFormation"]["setterSummary"]}
    assert setters == {"gas": (12 * YEAR, COST), "LoadShedding": (12 * YEAR, LOST)}
    assert result["companies"]["untaggedCount"] == 0 and result["summary"][0]["detail"].startswith("1 generators") and result["runMeta"]["componentCounts"]["generators"] == 1  # unserved load is no plant


def test_the_average_price_of_the_bid_study_is_that_of_the_run(project: Project) -> None:
    """20 MW leave bus a at 10, 50 MW are served at bus b at 100: the average weighted by the power, not by the bus."""
    result = project.solve(two_buses(), {"bidStrategyConfig": {"enabled": True, "owner": "me", "markup": 0.1}})
    seen = result["bidStrategy"]["systemAvgPrice"]["baseline"]
    assert_allclose([seen, result["runMeta"]["averageSystemPrice"]], [(24 * 20 * COST + L.sum() * LOST) / (24 * 20 + L.sum())] * 2, atol=0.01)


# ── 5: values of another part ────────────────────────────────────────────────


@pytest.mark.parametrize("name", ["merchant at the prices of the run", "contract for difference", "storage business case"])
def test_the_prices_of_the_run_are_used(project: Project, name: str) -> None:
    """Unserved load at 200 instead of 100 doubles the price of the last 12 hours."""
    study, p = STUDIES[name], np.array([COST] * 12 + [200.0] * 12)
    expected = {"merchant at the prices of the run": (Q * (p - COST)).sum(), "contract for difference": (Q * (60 - p)).sum(), "storage business case": (190 * YEAR - 50) / RATE}[name]
    assert_allclose(study.read(project.solve(small(), study.options(), loadSheddingCost=200.0, discountRate=RATE)), expected, rtol=1e-6)


@pytest.mark.parametrize("rate", [0.05, 0.1])
def test_the_discount_rate_of_the_project_is_used(project: Project, rate: float) -> None:
    company = project.solve(a_year(), {"financeConfig": {"defaultLifetimeYears": 2}}, discountRate=rate)["companyFinance"]["companies"][0]
    assert_allclose(company["npv"], npv(2, rate=rate), rtol=1e-6)
    ess = project.solve(small(), STUDIES["storage business case"].options(), discountRate=rate)["essBusinessCase"]
    assert_allclose([ess["discountRate"], ess["bestNpv"]], [rate, (90 * YEAR - 50) / rate], rtol=1e-6)


@pytest.mark.parametrize("name", ["outage Monte Carlo", "ELCC", "convergence"])
def test_the_outage_data_of_the_unit_come_before_those_of_the_study(project: Project, name: str) -> None:
    """The unit states that it is never out: what is left is the demand above its size, whatever the study says."""
    study = STUDIES[name]
    result = project.solve(small(forced_outage_rate=0.0, mean_time_to_repair=1.0), study.options())
    found = {"outageMc": lambda: result["outageMc"]["eueDistribution"]["mean"], "elcc": lambda: result["elcc"]["baselineLoleHrs"], "convergenceSampling": lambda: result["convergenceSampling"]["estimate"]}
    assert_allclose(found[study.key](), {"outageMc": 120.0, "elcc": 12 * YEAR, "convergenceSampling": 120 * YEAR}[study.key], rtol=1e-6)


def test_the_lifetime_and_the_hours_of_the_finance_settings_are_read_by_the_others(project: Project) -> None:
    """The lifetime of the unit comes before that of the setting; the hours of the year are those of the storage case too."""
    company = project.solve(a_year(lifetime=4.0), {"financeConfig": {"defaultLifetimeYears": 2}}, discountRate=RATE)["companyFinance"]["companies"][0]
    assert_allclose(company["npv"], npv(4), rtol=1e-6)
    ess = project.solve(small(), {**STUDIES["storage business case"].options(), "financeConfig": {"hoursPerYear": 24}}, discountRate=RATE)["essBusinessCase"]
    assert_allclose(ess["bestNpv"], (90 - 50 * 24 / 8760) / RATE, rtol=1e-6)


@pytest.mark.parametrize("cost", [{"capital_cost": 5000.0 * 24 / 8760}, {"overnight_cost": 5000.0 / crf(RATE, 10), "discount_rate": RATE}], ids=["cost of the window", "overnight cost"])
@pytest.mark.parametrize("hours", [8760, 24])
def test_a_unit_of_the_least_cost_size_earns_its_capital_charge_whatever_the_hours_per_year(project: Project, cost: dict[str, float], hours: int) -> None:
    """Zero profit of the least-cost size: sum w p (price - c) = a H / 8760. So margin and charge are equal, NPV = 0 and IRR = the discount rate, both for a
    year of 8760 h and for one of the 24 h of the window; a of 24 h = 5000 x 50 MW x 24 / 8760."""
    options = {"financeConfig": {"hoursPerYear": hours}}
    result = project.solve(small(p_nom_extendable=True, lifetime=10, **cost), options, discountRate=RATE)
    line, company = result["companyStatement"]["companies"][0], result["companyFinance"]["companies"][0]
    charge = 5000 * 50 * hours / 8760
    assert_allclose([line["grossMargin"], line["capexAnnual"], line["ebit"]], [charge, charge, 0], rtol=1e-6, atol=0.02)
    assert_allclose([company["annualMargin"], company["npv"], company["irr"]], [charge, 0, RATE], rtol=1e-4, atol=0.05)


def test_the_carbon_price_and_the_owner_column_of_the_project_arrive(project: Project) -> None:
    model = small(company="other")
    model["carriers"] = [{"name": "gas", "co2_emissions": 0.5}]
    # E = output x factor (efficiency 1); the cost of the hours g sets the price includes it, so the margin of these is still 0
    row = project.solve(model, {}, carbonPrice=20.0, ownerColumn="company")["companyStatement"]["companies"][0]
    assert row["company"] == "other"
    assert_allclose(row["carbonCost"], Q.sum() * 0.5 * 20 * YEAR, rtol=1e-6)


def test_the_climate_damage_of_a_unit_raises_its_outage_rate(project: Project, monkeypatch: pytest.MonkeyPatch) -> None:
    """A damage of half the value of g a year is an outage rate of 0.5 on top of the 0 the study states; on top of 0.5 g is always out and the limit is asked for."""
    monkeypatch.setitem(_fake_climada.FACTOR, "tropical_cyclone", 0.5)
    _fake_climada.install(monkeypatch)
    portfolio = Portfolio(currency="USD", assets=[Asset(name="g", lat=37.0, lon=127.0, value=1e6, vulnerabilityClass="gas")], scenario=ScenarioConfig())
    risk_store.store.create_session(portfolio)
    done = risk_store.store.submit_run(portfolio.sessionId, "physical", ["tropical_cyclone"], Scenario(rcp="rcp45", horizon=2050), {})
    assert done is not None and _fake_climada.wait(risk_store.store, portfolio.sessionId, done.id).status == "done"
    asked = {"enabled": True, "forcedOutageRate": 0, "mttrHours": 1, "nMembers": 1, "hoursPerYear": 24, "physicalRiskUplift": True, "physicalRiskSessionId": portfolio.sessionId}
    project.open(small())
    said = project.refusal(outageMcConfig={**asked, "forcedOutageRate": 0.5})
    assert "highest total outage rate" in said and "outageMcConfig.maxTotalOutageRate" in said
    found = project.solve(small(), {"outageMcConfig": asked})["outageMc"]
    assert found["upliftApplied"] == {"g": 0.5}
    assert_allclose(found["eueDistribution"]["mean"], UNSERVED, rtol=1e-6)


def test_a_value_that_a_study_cannot_use_is_refused_by_name_before_the_solve(project: Project) -> None:
    """Words for numbers, values without a meaning, names that are not in the model and fields that do not exist: never read as 0, clipped or left out."""
    project.open(small())
    drawn = {"enabled": True, "forcedOutageRate": 0.5, "mttrHours": 1.0}
    said = project.refusal(
        outageMcConfig={**drawn, "nMembers": "many", "nMember": 3}, convergenceConfig={**drawn, "forcedOutageRate": 1.5, "batchSize": 2.5},
        bidStrategyConfig={"enabled": True, "owner": "zz", "mode": "optimal", "minMarkup": 2, "maxMarkup": 1}, zzConfig={},
        merchantConfig={"enabled": True, "priceSource": "series", "priceSeries": [1.0, 2.0]}, essConfig={"enabled": True, "maxHours": 1, "minSizeMW": 1, "maxSizeMW": 2, "capitalCostPerMW": 1, "bus": "zz"},
        ppaConfig={"enabled": True, "owner": "me", "strikePrice": 1, "settlement": "bus", "settlementBus": "zz"}, elccConfig={**drawn, "carriers": ["zz"]},
        financeConfig={"depreciationYears": -2, "priceColumn": "zz"},
    )
    for part in ("outageMcConfig.nMembers is 'many', which is no number", "outageMcConfig has no field nMember", "is 1.5: it must be 0 or more and below 1", "batchSize is 2.5, which is no whole number",
                 "minMarkup is 2, above bidStrategyConfig.maxMarkup (1)", "unknown option(s) zzConfig", "The owner whose assets are analysed is not given", "has 2 values and the run 24 snapshots",
                 "The bus 'zz' of the ESS", "The settlement bus 'zz'", "No unit of the model has the carrier zz", "depreciationYears is -2"):
        assert part in said, (part, said)
    assert "The owner 'zz' is in no row of the column owner (generators). It has: me." in project.refusal(bidStrategyConfig={"enabled": True, "owner": "zz", "markup": 1})
    assert "No row of generators has the column 'zz'" in project.refusal(financeConfig={"priceColumn": "zz"})
    assert "No generator matches what the asset swap is to retire" in project.refusal(assetSwapConfig={"enabled": True, "removeCarrier": "zz", "addCarrier": "wind", "addCapitalCost": 0, "addMarginalCost": 0})
