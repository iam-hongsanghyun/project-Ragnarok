"""A plant with operating configurations beside maintenance, pollutants, co-firing and the chain."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from numpy.testing import assert_allclose

from backend.market.structure.stages.chain import definition
from backend.results.results.history import run_store

from backend.tests._plants_fixtures import add_plant, grid, series, stamps
from backend.tests.market.structure.test_chain_run import _work, store  # noqa: F401  (store is a fixture)
from backend.tests.component.generation.test_plants_configurations import solve, spec_of
from backend.tests.component.generation.test_plants_configurations_runs import GAS, case_of, model_of, on, paid, run


def test_maintenance_takes_the_best_hours_as_if_they_were_stated() -> None:
    """Full maintenance of 2 h in one event: the cost is that of the best of all places it can have."""
    case = case_of()
    model = model_of(case)
    size = len(case.load)
    costs = []
    for first in range(size - 1):
        off = [{"snapshot": s, "ccgt": 0.0 if first <= i < first + 2 else 1.0} for i, s in enumerate(stamps(size))]
        costs.append(solve({**model, "links-p_max_pu": off})[1])
    model["links"][0].update(maintainable=True, maintenance_duration=2, maintenance_pu=1.0, maintenance_events=1)
    n, cost, _ = solve(model)
    assert_allclose(cost, min(costs), rtol=1e-6)
    away = n.links_t.maintenance["ccgt"].to_numpy() > 0.5
    assert away.sum() == 2 and np.abs(n.links_t.p1["ccgt"].to_numpy()[away]).max() < 1e-6


def test_pollutants_follow_the_fuel_burnt() -> None:
    model = model_of(case_of())
    model["RAGNAROK_Pollutants"] = [{"name": "NOx", "price": 1000.0}]
    model["RAGNAROK_EmissionFactors"] = [{"pollutant": "NOx", "carrier": "gas", "factor": 0.2, "unit": "kg/MWh_fuel"}]
    res = run(model)
    burnt = sum(series(res, "links-p0", "ccgt"))
    nox = next(p for p in res["pollutants"]["pollutants"] if p["name"] == "NOx")
    # 0.2 kg/MWh_th at 1,000 per t is 0.2 per MWh_th
    assert burnt > 0 and nox["tonnes"] == pytest.approx(burnt * 0.2 / 1000, abs=0.01)
    dearer = {**model_of(case_of()), "generators": [{**g, "marginal_cost": GAS + 0.2} if g["name"] != "backstop" else g for g in model["generators"]]}
    assert_allclose(burnt, sum(series(run(dearer), "links-p0", "ccgt")), rtol=1e-6)


def test_cofiring_plant_switches_and_keeps_its_blend() -> None:
    case = case_of()
    model = grid(len(case.load))
    model["loads-p_set"] = [{"snapshot": s, "demand": v} for s, v in zip(stamps(len(case.load)), case.load)]
    model["generators"] = [{"name": "backstop", "bus": "grid", "carrier": "AC", "p_nom": 1e4, "marginal_cost": case.backstop},
                           {"name": "h2_src", "bus": "h2", "carrier": "H2", "p_nom": 1e4, "marginal_cost": 1.0}]
    model["buses"].append({"name": "h2", "carrier": "H2"})
    model["carriers"].append({"name": "H2", "co2_emissions": 0.0})
    spec = {**spec_of(case), "plantId": "mix", "h2Bus": "h2", "blendMax": 0.3, "blendUnit": "energy"}
    model, _ = add_plant(model, "cofiring_network", spec)
    res = run(model)
    sheets = res["outputs"]["series"]
    turbine = next(name for name in sheets["links-config_mw"][0] if name != "snapshot")
    fuel, out = np.array(series(res, "links-p0", turbine)), np.array(series(res, "links-config_mw", turbine))
    h2 = np.array(series(res, "generators-p", "h2_src"))
    assert_allclose(h2, 0.3 * fuel, rtol=1e-6)                       # hydrogen is the cheaper fuel, so the limit binds in every hour
    assert_allclose(-np.array(series(res, "links-p1", turbine)), out, atol=1e-6)
    assert_allclose(out + np.array(series(res, "generators-p", "backstop")) if "backstop" in sheets["generators-p"][0] else out, case.load, atol=1e-6)
    assert sum(series(res, "links-config_on_2", turbine)) > 0


def test_mt_plan_and_rolling_stage_of_the_chain(store: Path) -> None:  # noqa: F811
    """MT in steps of 4 h, then windows of 24 h. The plant switches in ST, which costs no less than one solve of all hours."""
    day = [50.0] * 8 + [180.0] * 12 + [50.0] * 4
    case = case_of(day * 2)
    model = model_of(case)
    size = len(case.load)
    model["snapshots"] = [{"snapshot": s} for s in stamps(size)]
    chain = definition.standard()
    signal, outcome = _work(store, model, chain, snapshotCount=size, rollingConfig={"enabled": True, "horizonHours": 24, "overlapHours": 0, "terminalSoc": False})
    assert signal == "ok", outcome
    st = run_store.get_run(outcome["runName"])
    mt = run_store.get_run(st["options"]["chainRun"]["mtRun"])
    assert sum(on(st["result"], 1)) > 0 and sum(on(st["result"], 2)) > 0
    assert st["result"]["commitment"]["generators"][0]["starts"] == 0      # in a configuration from the start to the end
    # MT decides no on/off for any plant, so it takes the plant at its rated efficiency, and says so
    assert "links-config_mw" not in mt["result"]["outputs"]["series"]
    assert any("configurations are not used" in x for x in mt["result"]["narrative"])
    whole = paid(case, run(model))          # one solve of all hours; that is checked against trying every path elsewhere
    assert whole - 1e-6 <= paid(case, st["result"]) <= whole * 1.02
