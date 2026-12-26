"""Water values and plans of hydro cascades, worked by hand.

Two dams in a line, 1 kWh/m3 at each, so a thousand m3 in the upper reservoir gives 2 MWh. Load 100 MW for 48 h = 4,800 MWh, gas at 50/MWh.

* the model: 10 m3/s = 36 thousand m3/h, 3,456 MWh in all. Gas gives the rest: a thousand m3 saves 2 * 50 = 100.
* wet, twice that: 6,912 MWh, more than the load. It is spilled: 0.
"""
from __future__ import annotations

from typing import Any

import pytest

from backend.component.generation.plants import hydro_solve
from backend.market.structure.stages.chain import inflow_scenarios, mt_update, plans
from backend.market.structure.stages.chain import paths
from backend.run.engine.network import build_network
from backend.run.engine.results import run_pypsa

from backend.tests._plants_fixtures import SCENARIO, add_plant, grid, series
from backend.tests.market.structure.test_chain_stages import _mt, _plan

RUN = {"snapshotCount": 48, "enableLoadShedding": False}
CASCADE = {"stepHours": 1, "cascadePlans": "on"}
WET = {"inflowScenarios": "on"}


def _river(delay: int = 0, **upper: Any) -> dict[str, Any]:
    base = grid(48, load_mw=100.0)
    base["generators"] = [{"name": "gas", "bus": "grid", "p_nom": 500, "marginal_cost": 50.0}]
    top = {"name": "upper", "downstream": "lower", "turbineMw": 72, "energyPerWaterKwhM3": 1.0, "inflowM3s": 10.0, "reservoirM3": 1e7, "travelTimeH": delay, **upper}
    model = add_plant(base, "hydro_cascade", {"plantId": "c", "dams": [top, {"name": "lower", "turbineMw": 72, "energyPerWaterKwhM3": 1.0}]})[0]
    model[inflow_scenarios.SHEET] = [{"name": "normal"}, {"name": "wet", "factor": 2}]
    return model


def test_the_value_of_water_counts_every_dam_below_and_is_the_mean_of_the_scenarios() -> None:
    res = _mt(_river(), {**CASCADE, **WET}, **RUN)
    (lake,) = res["chainPlan"]["water"]["storages"]
    normal, wet = lake["scenarios"]
    assert lake["unit"] == paths.WATER_UNIT and lake["reason"] is None
    assert normal[:-1] == pytest.approx([100.0] * (len(normal) - 1), rel=1e-6) and wet[:-1] == pytest.approx([0.0] * (len(wet) - 1), abs=1e-6)
    rows = _plan(res, lake["name"])
    assert {r["unit"] for r in rows} == {"1000 m3"} and rows[0]["price"] == pytest.approx(50.0, rel=1e-6)


def test_without_the_setting_the_values_are_shown_and_no_plan_is_made() -> None:
    res = _mt(_river(), {"stepHours": 1, **WET}, **RUN)
    assert not res["chainPlan"]["rows"]
    (lake,) = res["chainPlan"]["water"]["storages"]
    assert lake["reason"].startswith("holds water") and lake["mean"][0] == pytest.approx(50.0, rel=1e-6)


def test_more_water_than_the_model_expects_can_leave() -> None:
    """The upper dam has no limit on spilling or releasing, so its spillway and river grow with the inflow; a stated release stays the same flow."""
    model = _river(minReleaseM3s=5.0)
    old = {r["name"]: r for r in model["links"]}
    rows = [{"snapshot": r["snapshot"], "wet:c_upper_inflow": 72.0} for r in model["snapshots"]]
    made = inflow_scenarios.model_of({**model, inflow_scenarios.SERIES: rows}, "wet")
    new = {r["name"]: r for r in made["links"]}
    assert next(r for r in made["generators"] if r["name"] == "c_upper_inflow")["p_nom"] == pytest.approx(72.0)
    for name in ("c_upper_spill", "c_upper_river", "c_lower_spill"):
        assert new[name]["p_nom"] == pytest.approx(old[name]["p_nom"] + 36.0)
    assert new["c_upper_river"]["p_min_pu"] * new["c_upper_river"]["p_nom"] == pytest.approx(5.0 * 3.6)
    limited = _river(maxSpillM3s=1.0, maxReleaseM3s=30.0)
    kept = inflow_scenarios.model_of({**limited, inflow_scenarios.SERIES: rows}, "wet")
    same = {r["name"]: r["p_nom"] for r in limited["links"]}
    assert all(r["p_nom"] == same[r["name"]] for r in kept["links"] if r["name"].startswith("c_upper"))


def test_a_price_on_water_is_capped_by_the_energy_on_the_way_down() -> None:
    model = _river()
    n, _ = build_network(model, dict(SCENARIO), {})
    lake = next(str(s) for s in n.stores.index)
    assert paths.energy_of_water(n, n.stores.at[lake, "bus"]) == pytest.approx(2.0)
    assert plans.candidates(model)[paths.STORAGE] == [{"name": lake, "unit": "1000 m3", "source": "stores"}]


@pytest.mark.parametrize("delay", [0, 5])
def test_st_follows_the_plan_of_a_reservoir_and_makes_it_again(delay: int) -> None:
    model = _river(delay)
    model[paths.SHEET] = [{**r, "method": "price"} for r in _mt(model, {**CASCADE, **WET}, **RUN)["chainPlan"]["rows"]]
    res = run_pypsa(model, dict(SCENARIO), {
        "snapshotStart": 0, "snapshotCount": 48, "snapshotWeight": 1.0, "enableLoadShedding": False,
        "rollingConfig": {"enabled": True, "horizonHours": 24, "overlapHours": 0},
        "chainSettings": {**CASCADE, **WET, "mtUpdate": "every", "mtUpdateWindows": 1},
    })
    (done,) = res[mt_update.UPDATES_KEY]
    assert done["problem"] is None, done["problem"]
    assert done["plans"] and {d["unit"] for d in res[paths.FOLLOW_KEY]} == {"1000 m3"}
    # All the water that can reach both turbines within the run is used: at 50 per thousand m3 it is cheaper than gas.
    assert sum(series(res, "links-p0", "c_upper_turbine")) == pytest.approx(1_728, rel=1e-4)


def test_a_new_mt_starts_with_the_water_that_is_in_the_river() -> None:
    model = _river(3)
    n, _ = build_network(model, dict(SCENARIO), {})
    plan = hydro_solve.resolve_plan(model)
    river = plan["reaches"][0]["link"]
    n.links_t.p0[river] = [float(i) for i in range(48)]
    assert hydro_solve.last_releases(n, plan, 24) == {river: pytest.approx((21 + 22 + 23) / 3)}
    plan["reaches"][0]["before"] = 7.0
    assert hydro_solve.last_releases(n, plan, 1) == {river: pytest.approx((7 + 7 + 0) / 3)}  # two of the three hours lie before the run
