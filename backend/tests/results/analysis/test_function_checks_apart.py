"""The function checks of the studies that are made apart from a run: procurement and climate risk, and strategic bidding in the market simulation.

The checks are those of ``test_function_checks``. These studies have no dry run: check 2 is that they are refused before anything is calculated or
queued. CLIMADA itself is replaced by ``_fake_climada`` (a damage of value x factor); what is checked is all that the app does around it.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pytest
from numpy.testing import assert_allclose

from backend.app.session import model_store
from backend.results.analysis.climate_risk import store as risk_store
from backend.results.analysis.climate_risk import worker
from backend.tests import _fake_climada
from backend.tests._function_checks import COST, LOAD, PRICE, SID, SIZE, Project, small

RISK = "/api/physical-risk"
HEADERS = {"X-Ragnarok-Session": SID}
RATE = 0.05
WORTH = 1e6 * SIZE  # value of g at 1e6 per MW
PEOPLE = {"supplierCountry": "KOR", "mriotType": "WIOD16", "mriotYear": 2010}
WIND = {"climate": "rcp45", "horizonYear": 2050, "perils": ["tropical_cyclone"], "vulnerabilityOverrides": {"gas": {"tcVHalf": 60.0}}}
#: All equity at the rate RATE for two years, so NPV = sum E/(1+r)^t - CAPEX.
PROFILE = {"capex": 1e6, "annualEbitda": 2e6, "horizonYears": 2, "debtFraction": 0.0, "baselineEquityRate": RATE,
           "ratingGrids": {"own": {"thresholds": [{"dscrMin": 0.0, "rating": "any"}]}}, "ratingSpreads": {"any": 0.0}}
CARBON = {"carbonPrices": {"2030": 10.0, "2032": 30.0}, "sector": "power", "sectorFactors": {"power": 100.0}}
EMISSIONS = WORTH / 1e6 * 100  # t a year


@pytest.fixture()
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Project:
    """A project whose only bus has a place, and no result of an earlier study."""
    monkeypatch.setattr(risk_store, "DATA_DIR", tmp_path / "risk")
    _fake_climada.install(monkeypatch)
    at = Project(tmp_path, monkeypatch)
    at.client.headers.update(HEADERS)
    at.open({**small(), "buses": [{"name": "b", "x": 127.0, "y": 37.0}]}, discountRate=RATE)
    return at


def seed(project: Project, **scenario: Any) -> str:
    """A portfolio made of the model, with this scenario; its id."""
    made = project.client.post(f"{RISK}/seed-from-model", json={"sessionId": SID, "defaultValuePerMw": 1e6})
    assert made.status_code == 200, made.text
    portfolio = made.json()
    portfolio["scenario"].update(scenario)
    saved = project.client.put(f"{RISK}/session/{portfolio['sessionId']}", json=portfolio)
    assert saved.status_code == 200, saved.text
    return str(portfolio["sessionId"])


def run(project: Project, sid: str, kind: str = "physical", **body: Any) -> Any:
    asked = project.client.post(f"{RISK}/session/{sid}/run", json={"kind": kind, "perils": ["tropical_cyclone"], **body})
    assert asked.status_code == 200, asked.text
    done = _fake_climada.wait(risk_store.store, sid, asked.json()["id"])
    assert done.status == "done", done.error
    return done


def post(project: Project, sid: str, path: str, **body: Any) -> dict[str, Any]:
    answer = project.client.post(f"{RISK}/session/{sid}/{path}", json=body)
    assert answer.status_code == 200, answer.text
    return answer.json()


# ── climate risk ─────────────────────────────────────────────────────────────

MEASURE = {"name": "wall", "cost": 5.0, "damageReduction": 0.5}
KINDS: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {  # kind -> (scenario, body) that are required
    "physical": (WIND, {}),
    "uncertainty": ({**WIND, "hazard": {"exposureRange": 0.2}}, {}),
    "cost-benefit": (WIND, {"measures": [MEASURE]}),
    "supply-chain": ({**WIND, **PEOPLE}, {}),
}
MISSING = [
    ("physical", "vulnerabilityOverrides"), ("physical", "climate"), ("physical", "horizonYear"), ("uncertainty", "hazard"), ("cost-benefit", "measures"),
    ("supply-chain", "supplierCountry"), ("supply-chain", "mriotType"), ("supply-chain", "mriotYear"),
]
PLACE = {"hazard": "exposureRange"}


@pytest.mark.parametrize(("kind", "key"), MISSING)
def test_a_climate_run_names_what_is_missing_before_it_is_queued(project: Project, kind: str, key: str) -> None:
    scenario, body = ({k: v for k, v in part.items() if k != key} for part in KINDS[kind])
    sid = seed(project, **scenario)
    refused = project.client.post(f"{RISK}/session/{sid}/run", json={"kind": kind, "perils": ["tropical_cyclone"], **body})
    assert refused.status_code == 400
    said = refused.json()["detail"]
    assert "not given. Enter" in said and "Results > Climate risk" in said and PLACE.get(key, key) in said


@pytest.mark.parametrize("kind", KINDS)
def test_a_climate_run_needs_no_more_than_the_required_values_and_asks_the_model_with_them(project: Project, kind: str, monkeypatch: pytest.MonkeyPatch) -> None:
    scenario, body = KINDS[kind]
    sid = seed(project, **scenario)
    result = run(project, sid, kind, **body).result.model_dump()
    loss = WORTH * _fake_climada.FACTOR["tropical_cyclone"]
    found = {"physical": lambda: result["perils"][0]["aaiAgg"], "uncertainty": lambda: result["perils"][0]["aaiMean"], "cost-benefit": lambda: result["totClimateRisk"] / 10,
             "supply-chain": lambda: result["totalDirect"]}[kind]()
    assert_allclose(found, loss, rtol=1e-9)
    # what CLIMADA is asked is what was entered: the value and the curve of the unit, the climate, the rate of the project Settings
    portfolio = risk_store.store.get_session(sid)
    assert portfolio is not None
    asked = worker.build_request(kind, portfolio, ["tropical_cyclone"], risk_store.Scenario(rcp="rcp45", horizon=2050), {**body, "discountRate": RATE, "limits": {}})
    assert (asked["assets"][0]["value"], asked["assets"][0]["tc_v_half"]) == (WORTH, 60.0)


def test_the_portfolio_follows_the_model(project: Project) -> None:
    """Value = size x value per MW; without a value the unit is named."""
    assert risk_store.store.get_session(seed(project)).assets[0].value == WORTH  # type: ignore[union-attr]
    refused = project.client.post(f"{RISK}/seed-from-model", json={"sessionId": SID})
    assert refused.status_code == 400 and " g " in f" {refused.json()['detail']} " and "Enter" in refused.json()["detail"]
    project.open({**small(p_nom=10), "buses": [{"name": "b", "x": 127.0, "y": 37.0}]})
    assert risk_store.store.get_session(seed(project)).assets[0].value == 1e7  # type: ignore[union-attr]


@pytest.mark.parametrize("rate", [0.05, 0.1])
def test_the_carbon_cost_is_that_of_the_formula_at_the_rate_of_the_project(project: Project, rate: float) -> None:
    """C(t) = E p(t) with the price between two years on the line, NPV = sum C(t)/(1+r)^(t-t0)."""
    model_store.set_app_state(SID, {})
    project.open({**small(), "buses": [{"name": "b", "x": 127.0, "y": 37.0}]}, discountRate=rate)
    found = post(project, seed(project, **CARBON), "transition")
    cost = EMISSIONS * np.array([10.0, 20.0, 30.0])
    assert_allclose(found["totalCostByYear"], cost, rtol=1e-9)
    assert_allclose(found["totalNpv"], (cost / (1 + rate) ** np.arange(3)).sum(), rtol=1e-9)


@pytest.mark.parametrize("key", ["carbonPrices", "sectorFactors"])
def test_the_carbon_cost_names_what_is_missing(project: Project, key: str) -> None:
    sid = seed(project, **{k: v for k, v in CARBON.items() if k != key})
    refused = project.client.post(f"{RISK}/session/{sid}/transition", json={})
    assert refused.status_code == 400 and "not given. Enter" in refused.json()["detail"] and key in refused.json()["detail"]


@pytest.mark.parametrize("key", ["capex", "annualEbitda", "horizonYears", "debtFraction", "baselineEquityRate", "ratingGrids"])
def test_the_climate_finance_names_what_is_missing(project: Project, key: str) -> None:
    sid = seed(project, **WIND, financialProfile={k: v for k, v in PROFILE.items() if k != key})
    done = run(project, sid)
    refused = project.client.post(f"{RISK}/session/{sid}/finance", json={"runId": done.id})
    assert refused.status_code == 400 and "not given. Enter" in refused.json()["detail"] and key in refused.json()["detail"], refused.text


def test_the_damage_and_the_carbon_cost_arrive_in_the_climate_finance(project: Project) -> None:
    """NPV = sum (E - damage - carbon)/(1+r)^t - CAPEX, with the damage of the run and the carbon cost given; the report takes that of the horizon year."""
    sid = seed(project, **WIND, **CARBON, financialProfile=PROFILE)
    done = run(project, sid)
    years = 1 / 1.05 + 1 / 1.05**2
    damage = WORTH * _fake_climada.FACTOR["tropical_cyclone"]
    for carbon, found in ((0.0, post(project, sid, "finance", runId=done.id)), (1e5, post(project, sid, "finance", runId=done.id, transitionCost=1e5)),
                          (EMISSIONS * 30, project.client.get(f"{RISK}/session/{sid}/report").json()["finance"])):
        assert_allclose(found["portfolio"]["baseline"]["npv"], 2e6 * years - 1e6, rtol=1e-9)
        assert_allclose(found["portfolio"]["stressed"]["npv"], (2e6 - damage - carbon) * years - 1e6, rtol=1e-9)


# ── procurement ──────────────────────────────────────────────────────────────

BUY: dict[str, Any] = {"prices": PRICE, "loadMw": LOAD, "bootstrap": 0}
HEDGE = {"forward": {"enabled": True, "price": 50}, "ppa": {"enabled": True, "strike": 60}, "retail": {"enabled": True, "price": 70}}


@pytest.mark.parametrize(("name", "key"), [("forward", "The price of the forward"), ("ppa", "The strike price of the PPA"), ("retail", "The price of the retail tariff")])
def test_procurement_names_a_missing_price(project: Project, name: str, key: str) -> None:
    refused = project.client.post("/api/procurement/optimize", json={**BUY, name: {"enabled": True}})
    assert refused.status_code == 422 and "not given. Enter" in refused.json()["detail"] and key in refused.json()["detail"], refused.text


@pytest.mark.parametrize("name", ["none", *HEDGE])
def test_procurement_costs_the_energy_and_takes_the_cheapest_hedge(project: Project, name: str) -> None:
    """Without a hedge the cost is sum L P. A contract of x MW adds x sum (K - P), so it is taken up to the lowest limit, retail sum L (R - P)."""
    price, load = np.array(PRICE), np.array(LOAD)
    limit = 5.0
    asked = {} if name == "none" else {name: {**HEDGE[name], **({} if name == "retail" else {"maxMw": limit})}}
    answer = project.client.post("/api/procurement/optimize", json={**BUY, **asked})
    assert answer.status_code == 200, answer.text
    adds = {"none": 0.0, "forward": limit * (50 - price).sum(), "ppa": limit * (60 - price).sum(), "retail": (load * (70 - price)).sum()}[name]
    assert_allclose((answer.json()["optimal"] or answer.json()["baseline"])["expectedCost"], (load * price).sum() + min(adds, 0), rtol=1e-6)


def test_the_prices_of_a_run_are_what_procurement_pays(project: Project) -> None:
    """The screen posts the price series of a run: with lost load at 200 the last 12 hours cost twice as much."""
    series = project.solve(small(), {}, loadSheddingCost=200.0)["systemPriceSeries"]
    answer = project.client.post("/api/procurement/optimize", json={**BUY, "prices": [row["value"] for row in series]}).json()
    assert_allclose(answer["baseline"]["expectedCost"], (12 * 30 * COST + 12 * 50 * 200), rtol=1e-6)


# ── strategic bidding ────────────────────────────────────────────────────────

SIMULATED = {"enabled": True, "pricing": "uniform", "voll": 100}


@pytest.mark.parametrize(("strategy", "key"), [("markup", "maxAdder"), ("withhold", "maxWithholdPct")])
def test_strategic_bidding_names_how_far_to_search(project: Project, strategy: str, key: str) -> None:
    said = project.refusal(marketSimConfig={**SIMULATED, "strategic": {"enabled": True, "owner": "me", "strategy": strategy}})
    assert "not given. Enter" in said and key in said


def test_strategic_bidding_gains_the_adder_where_the_owner_sets_the_price(project: Project) -> None:
    """Profit + X x 30 MW x 12 h: in the other hours the price is that of lost load, whatever the bid."""
    strategic = {"enabled": True, "owner": "me", "strategy": "markup", "maxAdder": 5}
    assert project.solve(small(), {"marketSimConfig": SIMULATED})["strategicBidding"] is None
    best = project.solve(small(), {"marketSimConfig": {**SIMULATED, "strategic": strategic}})["strategicBidding"]
    assert_allclose([best["baseline"]["profit"], best["best"]["level"], best["best"]["profitUplift"]], [(np.minimum(LOAD, SIZE) * (np.array(PRICE) - COST)).sum(), 5, 5 * 30 * 12], rtol=1e-9)
