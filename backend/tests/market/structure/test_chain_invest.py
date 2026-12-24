r"""LT: capacities chosen on coarse steps, fixed for PASA, MT and ST (docs/optimisation-chain.md, step b).

Model S, by hand (screening curve). 200 h: 100 MW, then 200 MW from hour 100. ``base``: 2,000 per MW for the run, 10/MWh; ``peak``:
500 per MW, 40/MWh. A MW that runs all 200 h: base 2,000 + 200*10 = 4,000, peak 500 + 200*40 = 8,500. One that runs 100 h: base 3,000, peak
4,500. So base 200 MW, peak 0: 400,000 + 30,000 MWh * 10 = 700,000. With base at 4,000 per MW: 6,000 against 8,500, and 5,000 against
4,500, so base 100, peak 100: 400,000 + 50,000 + 200,000 + 400,000 = 1,050,000.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.app.session import model_store
from backend.results.results.history import run_store
from backend.market.structure.stages.chain import capacities, definition, report
from backend.app.main import app
from backend.market.structure.stages.chain import settings
from backend.run.engine.results import run_pypsa
from backend.tests.market.structure.test_chain_paths import SCENARIO, _energy, _model
from backend.tests.market.structure.test_chain_run import _chain, _work, store  # noqa: F401
from backend.tests.market.structure.test_chain_stages import _prepared

START = settings.to_settings({})


def _sized(base: float = 4_000.0, **sheets: Any) -> dict[str, Any]:
    model = _model(**sheets)
    extra = {"bus": "b", "p_nom": 0.0, "p_nom_extendable": True}
    model["generators"] = [
        {"name": "base", "carrier": "coal", "capital_cost": base, "marginal_cost": 10.0, **extra},
        {"name": "peak", "carrier": "gas", "capital_cost": 500.0, "marginal_cost": 40.0, **extra},
    ]
    return model


def _lt(model: dict[str, Any], step: float, **options: Any) -> dict[str, Any]:
    data = _prepared(model, {"ltStepHours": step}, chainStage={"kind": "invest"}, **options)
    return run_pypsa(data["model"], data["scenario"], data["options"])


def _capacity(result: dict[str, Any]) -> dict[str, float]:
    return {r["name"]: r["value"] for r in result["chainCapacities"]["rows"]}


def _total(result: dict[str, Any]) -> float:
    return sum(c["value"] for c in result["costBreakdown"])


@pytest.mark.parametrize("base,mix,cost", [(2_000.0, (200, 0), 700_000), (4_000.0, (100, 100), 1_050_000)])
def test_the_screening_curve_mix(base: float, mix: tuple[float, float], cost: float) -> None:
    res = _lt(_sized(base), 4)
    assert tuple(_capacity(res)[k] for k in ("base", "peak")) == pytest.approx(mix, abs=1e-3)
    assert _total(res) == pytest.approx(cost, rel=1e-6)
    assert res["chainCapacities"]["investment"] == pytest.approx(mix[0] * base + mix[1] * 500, rel=1e-6)


def test_lt_never_costs_more_than_the_full_solve() -> None:
    model = _sized()
    for i, row in enumerate(model["loads-p_set"]):
        row["L"] = 100.0 + 12.0 * (i % 24) + (90.0 if i % 24 == 19 else 0.0)
    full = run_pypsa(model, dict(SCENARIO), {"snapshotStart": 0, "snapshotCount": 200, "snapshotWeight": 1.0})
    costs = [_total(_lt(model, step)) for step in (1, 2, 4, 8)]
    assert costs[0] == pytest.approx(_total(full), rel=1e-6)
    assert costs == sorted(costs, reverse=True) and costs[-1] < costs[0]  # each block length divides the next


def test_a_chain_builds_then_runs_on_what_it_built(store: Path) -> None:  # noqa: F811
    model = _sized()
    before = json.dumps(model)
    signal, outcome = _work(store, model)
    assert signal == "ok" and json.dumps(model) == before, outcome
    st = run_store.get_run(outcome["runName"])
    gens = {g["name"]: g for g in st["model"]["generators"]}
    assert [gens[g]["p_nom"] for g in ("base", "peak")] == pytest.approx([100, 100], abs=1e-3) and not any(g["p_nom_extendable"] for g in gens.values())
    assert _energy(st["result"], "peak") == pytest.approx(10_000, rel=1e-4)
    seen = report.compare(outcome["runName"], START)
    lt = seen["lt"]
    assert lt["investment"] == pytest.approx(450_000, rel=1e-5) and lt["chainCost"] == pytest.approx(1_050_000, rel=1e-5)
    assert lt["cost"] == pytest.approx(1_050_000, rel=1e-5) and lt["atMostPercent"] == pytest.approx(0, abs=1e-3)
    assert seen["gapPercent"] == pytest.approx(0, abs=1e-3) and seen["warnings"] == []
    metas = {(m["chain"]["stage"], m["tags"][0]) for m in run_store.list_runs()}
    assert metas == {("lt", "LT capacities"), ("mt", "MT plan"), ("st", "ST on an MT plan")}
    # ST again keeps the capacities, and does not solve LT.
    again = report.st_again(outcome["runName"], None, {})
    assert capacities.free(again["model"]) == [] and again["options"]["chainRun"]["capacities"]["rows"] == lt["capacities"]


def test_limits_hold_in_lt_and_investment_limits_do_not_stop_the_later_stages(store: Path) -> None:  # noqa: F811
    """At most 60 MW of base: peak is 140. A CO2 cap passes on through MT's plan."""
    caps = [{"name": "cap", "type": "tech_capacity_expansion_limit", "carrier_attribute": "coal", "sense": "<=", "constant": 60.0}]
    outcome = _work(store, _sized(2_000.0, global_constraints=caps))[1]
    st = run_store.get_run(outcome["runName"])
    assert {g["name"]: round(g["p_nom"], 2) for g in st["model"]["generators"]} == {"base": 60, "peak": 140}
    assert st["model"].get("global_constraints") in ([], None)


def test_a_fixed_model_skips_lt_and_a_chain_without_lt_refuses_a_free_one(store: Path) -> None:  # noqa: F811
    run = _work(store, _model(limit=True))[1]["runName"]
    assert report.compare(run, START)["lt"] is None and len(run_store.list_runs()) == 2
    without = _chain()
    without["stages"] = [s for s in without["stages"] if s["kind"] != "invest"]
    without["links"] = definition.plan_links(without)
    with pytest.raises(HTTPException, match="Extendable: generators base.*chain with LT"):
        _work(store, _sized(), without)
    with pytest.raises(HTTPException, match="nothing to choose"):
        _lt(_model(), 4)
    with pytest.raises(HTTPException, match="line impedances"):
        _work(store, _sized(), iterativeExpansion={"enabled": True})


def test_lt_comes_before_pasa(store: Path) -> None:  # noqa: F811
    """PASA sees the MW that LT chose, and LT does not place maintenance itself."""
    model = _sized()
    model["generators"][0] |= {"maintainable": True, "maintenance_duration": 24.0}
    run = _work(store, model, enableLoadShedding=True, loadSheddingCost=3000)[1]["runName"]
    seen = report.compare(run, START)
    (unit,) = seen["maintenance"]["units"]
    assert unit["mw"] == pytest.approx(100, abs=1e-3) and unit["outages"][0]["start"] < "2030-01-05"
    assert seen["st"]["shedMwh"] == pytest.approx(0, abs=1e-3)  # 100 MW of peak carry the first days


def test_a_peak_that_lt_cannot_see_is_said(store: Path) -> None:  # noqa: F811
    model = _sized()
    model["loads-p_set"][101]["L"] = 280.0  # mean of its 4 h block: 220
    run = _work(store, model, enableLoadShedding=True, loadSheddingCost=3000)[1]["runName"]
    seen = report.compare(run, START)
    assert seen["st"]["shedMwh"] == pytest.approx(60, abs=0.1) and any("capacities LT chose" in w for w in seen["warnings"])
    assert seen["lt"]["atMostPercent"] > 0
    _, outcome = _work(store, model)
    seen = report.compare(outcome["runName"], START)  # without shedding ST stops at window 2: half a year is not compared
    assert "window 2 of 2" in seen["warnings"][0] and "shorter time step of the LT run" in seen["warnings"][0]
    assert seen["gapPercent"] is seen["lt"]["chainCost"] is seen["lt"]["atMostPercent"] is None


def test_capacities_go_into_the_project_only_when_asked(store: Path) -> None:  # noqa: F811
    client = TestClient(app)
    run = _work(store, _sized())[1]["runName"]
    model_store.save_model("default", _sized(), filename="case.xlsx", scenario_name="")

    def rows() -> dict[str, Any]:
        return {g["name"]: g for g in model_store.load_full_model("default")["generators"]}

    body = {"run": run, "names": ["base"]}
    seen = client.post("/api/chain/capacities/apply", json={**body, "apply": False}).json()
    assert [r["name"] for r in seen["capacities"]] == ["base"] and capacities.is_on(rows()["base"]["p_nom_extendable"])
    assert client.post("/api/chain/capacities/apply", json=body).json()["applied"]
    assert float(rows()["base"]["p_nom"]) == pytest.approx(100, abs=1e-3) and not capacities.is_on(rows()["base"]["p_nom_extendable"])
    assert capacities.is_on(rows()["peak"]["p_nom_extendable"])
    assert client.post("/api/chain/capacities/apply", json={"run": run, "names": ["x"]}).status_code == 400
    model_store.save_model("default", _model(), filename="case.xlsx", scenario_name="")
    assert "has no generators base" in client.post("/api/chain/capacities/apply", json=body).json()["detail"]


def test_every_sizeable_component_is_fixed() -> None:
    model = {s: [{"name": "x", a: 1.0, f"{a}_extendable": "True"}, {"name": "y", a: 2.0}] for s, a in capacities.NOMINAL.items()}
    rows = [{"component": s, "name": "x", "value": 5.0} for s in capacities.NOMINAL]
    out = capacities.fix(model, rows)
    assert capacities.free(out) == [] and len(capacities.free(model)) == 7
    assert all(out[s][0][a] == 5.0 and out[s][1] == model[s][1] for s, a in capacities.NOMINAL.items())
