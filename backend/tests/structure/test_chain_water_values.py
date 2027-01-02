"""Water values from several inflow scenarios, worked by hand.

Two windows of 100 h, load 100 then 200 MW, D at 30/MWh (100 MW), diesel at 200/MWh. R is an empty reservoir (100 MW) with all its inflow in window 1.
Water in window 2 saves diesel, up to 100 MW * 100 h = 10,000 MWh; in window 1 it saves D, up to another 10,000 MWh; more than that is spilled.

* dry, 8,000 MWh: one more MWh saves diesel, 200.
* the model, 12,000 MWh: one more MWh saves D, 30.
* wet, 22,000 MWh: it is spilled, 0.

With 25, 50 and 25 %: mean 0.25*200 + 0.5*30 = 65, standard deviation sqrt(0.25*135^2 + 0.5*35^2 + 0.25*65^2) = sqrt(6225).
ST has 12,000 MWh. The value of 30 makes D and water equal in window 1; at 65 D runs and all water is kept: 2 * 100*100*30 = 600,000.
"""
from __future__ import annotations

import copy
import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.session import model_store
from backend.results.results.history import run_store
from backend.run.engine import plan_paths as paths
from backend.run.engine.results import run_pypsa
from backend.structure.stages.chain import inflow_scenarios, mt_update, report, settings
from backend.structure.stages.chain.water_values import Solved, expected, over_time, table
from backend.tests.structure.test_chain_paths import END, SCENARIO, STAMPS, _energy, _model, _run
from backend.tests.structure.test_chain_run import _chain, _work, store  # noqa: F401 - fixture
from backend.tests.structure.test_chain_stages import _mt, _plan, _prepared

client = TestClient(app)
ON = {"inflowScenarios": "on"}
SHEET, SERIES = inflow_scenarios.SHEET, inflow_scenarios.SERIES
THREE = [{"name": "dry", "probability": 0.25, "factor": 8 / 12}, {"name": "normal", "probability": 0.5}, {"name": "wet", "probability": 0.25, "factor": 22 / 12}]


def _lake(rows: list[dict[str, Any]] | None = None, **sheets: Any) -> dict[str, Any]:
    model = _model(**sheets)
    model["storage_units"] = [{"name": "R", "bus": "b", "carrier": "water", "p_nom": 100.0, "max_hours": 250.0, "p_min_pu": 0.0,
                               "state_of_charge_initial": 0.0, "cyclic_state_of_charge": False}]
    model["storage_units-inflow"] = [{"snapshot": s.isoformat(), "R": 120.0 if i < 100 else 0.0} for i, s in enumerate(STAMPS)]
    if rows is not None:
        model[SHEET] = rows
    return model


def _values(res: dict[str, Any], name: str = "R") -> dict[str, Any]:
    return next(s for s in res["chainPlan"]["water"]["storages"] if s["name"] == name)


# ── the mean ─────────────────────────────────────────────────────────────────


def test_dry_normal_and_wet_give_the_mean_value_worked_by_hand() -> None:
    res = _mt(_lake(THREE), ON)
    found = _values(res)
    dry, normal, wet = (np.array(v[:-1]) for v in found["scenarios"])  # at the end of the run a stored MWh is worth nothing
    assert dry == pytest.approx(200.0, rel=1e-6) and normal == pytest.approx(30.0, rel=1e-6) and wet == pytest.approx(0.0, abs=1e-6)
    assert found["mean"][:-1] == pytest.approx([65.0] * len(dry), rel=1e-6)
    assert found["deviation"][:-1] == pytest.approx([math.sqrt(6225)] * len(dry), rel=1e-6)
    assert (found["low"][0], found["high"][0]) == (pytest.approx(0.0, abs=1e-6), pytest.approx(200.0)) and found["unit"] == "MWh"
    rows = _plan(res, "R")
    assert [r["price"] for r in rows] == found["mean"] and [r["time"] for r in rows] == found["times"] and rows[-1]["time"] == END
    assert [r["value"] for r in rows] == pytest.approx((np.array([0.25, 0.5, 0.25]) @ np.array(found["levels"])).tolist())
    # Only what differs from the inflow of the model is solved again, and each scenario states its cost.
    scenarios = {s["name"]: s for s in res["chainPlan"]["water"]["scenarios"]}
    assert [s["sameAs"] for s in scenarios.values()] == [None, inflow_scenarios.MODEL, None]
    assert scenarios["dry"]["cost"] == pytest.approx(600_000 + 2_000 * 200) and scenarios["wet"]["cost"] == pytest.approx(300_000)


def test_st_keeps_the_water_that_the_mean_value_says_is_worth_more_than_d() -> None:
    model = _lake(THREE)
    made = _mt(model, ON)["chainPlan"]["rows"]
    res = _run({**model, paths.SHEET: [{**r, "method": "price"} for r in made]})
    assert _energy(res, "D", slice(0, 100)) == pytest.approx(10_000, rel=1e-6)
    assert _energy(res, "D") * 30 + _energy(res, "diesel") * 200 == pytest.approx(600_000, rel=1e-6)


@pytest.mark.parametrize("rows", [[{"name": "one"}], [{"name": "a", "probability": 2}, {"name": "b", "probability": 1}]])
def test_scenarios_with_the_inflow_of_the_model_give_exactly_the_mt_of_today(rows: list[dict[str, Any]]) -> None:
    plain, res = _mt(_lake())["chainPlan"], _mt(_lake(rows), ON)["chainPlan"]
    assert res["rows"] == plain["rows"] and res["leftOut"] == plain["leftOut"]
    assert all(s["sameAs"] == inflow_scenarios.MODEL for s in res["water"]["scenarios"])


def test_two_equal_scenarios_give_exactly_the_same_as_one() -> None:
    half = [{"name": "a", "probability": 0.3, "factor": 0.5}, {"name": "b", "probability": 0.7, "factor": 0.5}]
    one = _mt(_lake([{"name": "a", "factor": 0.5}]), ON)["chainPlan"]
    two = _mt(_lake(half), ON)["chainPlan"]
    assert two["rows"] == one["rows"] and two["water"]["scenarios"][1]["sameAs"] == "a"


def test_it_is_off_unless_it_is_set() -> None:
    plain, res = _mt(_lake()), _mt(_lake(THREE))
    assert res["chainPlan"] == plain["chainPlan"] and "water" not in res["chainPlan"]


def test_a_limit_gets_the_mean_use_and_price_too() -> None:
    """C at 10/MWh may give 10,000 MWh and D (50 MW) 10,000 of the 30,000 MWh of load. Without water one more MWh of C saves diesel (190); with 15,000 MWh
    of water D gives the last 5,000, and it saves D (20)."""
    model = _lake([{"name": "none", "factor": 0}, {"name": "much", "factor": 15 / 12}], limit=True)
    model["generators"][0]["p_nom"] = 50.0
    rows = _plan(_mt(model, ON), "C-e_sum_max")
    assert [r["price"] for r in rows] == pytest.approx([(190 + 20) / 2] * len(rows), rel=1e-6)
    assert rows[-1]["value"] == pytest.approx(10_000, rel=1e-6)


def test_a_short_storage_shows_its_value_but_gets_no_plan() -> None:
    model = _lake(THREE)
    model["storage_units"].append({"name": "bat", "bus": "b", "p_nom": 1.0, "max_hours": 4.0, "cyclic_state_of_charge": False})
    res = _mt(model, ON)
    assert not _plan(res, "bat") and any(t.startswith("bat: holds 4 h") for t in res["chainPlan"]["leftOut"])
    assert _values(res, "bat")["reason"].startswith("holds 4 h") and _values(res)["reason"] is None


def test_the_mean_takes_a_storage_that_is_long_enough_in_one_scenario_only() -> None:
    def rows(name: str, price: float, kind: str = "storage_level") -> list[dict[str, Any]]:
        return [{"kind": kind, "name": name, "time": "t", "value": 10 * price, "price": price, "unit": "MWh"}]

    solved = [Solved(0.75, rows("s", 4.0)), Solved(0.25, rows("lim", 8.0, "yearly_limits"), rows("s", 0.0))]
    made = {r["name"]: r for r in expected(solved)}
    assert (made["s"]["price"], made["s"]["value"]) == (3.0, 30.0) and made["lim"]["price"] == 8.0
    (seen,) = table(solved, ["s", "gone"])
    assert seen["scenarios"] == [[4.0], [0.0]] and seen["deviation"] == pytest.approx([math.sqrt(3)])


def test_the_mean_over_time_weights_each_point_by_the_time_it_covers() -> None:
    """A border at 06:00 and a last day of 12 h: 6 h at 10, 18 h at 20 and 12 h at 40 = 25. The end covers no time. A level runs straight: 0 to 6, 6 to 6, 6 to 0 = 4.5."""
    times = ["2030-01-01T00:00:00", "2030-01-01T06:00:00", "2030-01-02T00:00:00", "2030-01-02T12:00:00"]
    assert over_time(times, [10.0, 20.0, 40.0, 0.0]) == pytest.approx((60 + 360 + 480) / 36)
    assert over_time(times, [0.0, 6.0, 6.0, 0.0], level=True) == pytest.approx((18 + 108 + 36) / 36)
    assert over_time(times[:1], [3.0]) == 3.0


def test_a_scenario_without_a_solution_stops_mt_and_is_named() -> None:
    model = _lake([{"name": "ok"}, {"name": "empty", "factor": 0}])
    model["generators"][1]["p_nom"] = 60.0  # without water, 40 MW are missing in window 2
    with pytest.raises(HTTPException, match="inflow scenario 'empty'"):
        _mt(model, ON)


# ── how scenarios are stated ─────────────────────────────────────────────────


@pytest.mark.parametrize("rows,text", [
    ([], "no scenario is stated"),
    ([{"name": "a", "probability": 1}, {"name": "b"}], "every scenario a probability"),
    ([{"name": "a", "probability": -1}], "at least 0"),
    ([{"name": "a", "probability": 0}], "above 0"),
    ([{"name": "a"}, {"name": "a"}], "used twice"),
    ([{"name": "a:b"}], "without ':'"),
    ([{"name": "a", "source": "x"}], "source must be"),
    ([{"name": "a", "factor": "much"}], "at least 0"),
    ([{"name": "a", "source": "year"}], "needs the year"),
    ([{"name": "a", "source": "year", "year": 2031}], "no inflow of R for 200 of 200"),
    ([{"name": "a", "source": "series"}], "a:R"),
])
def test_a_scenario_that_cannot_be_made_is_refused_before_the_solve(rows: list[dict[str, Any]], text: str) -> None:
    with pytest.raises(HTTPException) as caught:
        _prepared(_lake(rows), ON)
    assert caught.value.status_code == 400 and text in caught.value.detail


def test_probabilities_are_divided_by_their_sum_and_a_zero_leaves_a_scenario_out() -> None:
    found = inflow_scenarios.read({SHEET: [{"name": "a", "probability": 1}, {"name": "b", "probability": 3}, {"name": "c", "probability": 0}]})
    assert [(s.name, s.probability) for s in found] == [("a", 0.25), ("b", 0.75)]
    assert [s.probability for s in inflow_scenarios.read({SHEET: [{"name": "a"}, {"name": "b"}]})] == [0.5, 0.5]


def test_another_year_of_the_inflow_sheet_and_a_series_are_read_by_date() -> None:
    days = pd.date_range("2027-01-01", "2028-12-31", freq="D")
    model = {"storage_units": [{"name": "R"}], "storage_units-inflow": [{"snapshot": str(d), "R": float(d.year - 2020) + d.dayofyear / 1000} for d in days],
             SERIES: [{"snapshot": str(d), "own:R": 5.0} for d in days]}
    run = pd.date_range("2028-02-28", periods=3, freq="D")
    inflows = inflow_scenarios.Inflows(model, run)
    past = inflows.of(inflow_scenarios.Scenario("p", 1.0, "year", 2.0, 2027))
    assert past["R"].tolist() == pytest.approx([2 * 7.059, 2 * 7.059, 2 * 7.060])  # 29 February is read from the 28th
    assert inflows.of(inflow_scenarios.Scenario("own", 1.0, "series", 2.0))["R"].tolist() == [10.0] * 3
    seen = inflow_scenarios.Inflows(model, run, run[2]).of(inflow_scenarios.Scenario("own", 1.0, "series"))
    assert seen["R"].tolist() == pytest.approx([8.059, 8.060, 5.0])  # what ST already sees stays that of the model


def test_a_series_with_a_gap_or_an_unknown_name_is_refused() -> None:
    series = [{"snapshot": s.isoformat(), "a:R": 50.0} for s in STAMPS]
    model = _lake([{"name": "a", "source": "series"}])
    assert _prepared({**model, SERIES: series}, ON)["options"]["chainStage"]["inflow"][0]["sameAs"] is None
    for change, text in (([*series[:-1], {"snapshot": series[-1]["snapshot"], "a:R": None}], "no number for 1 of the 200"),
                         ([{**r, "a:S": 1.0} for r in series], "named S"), ([{**r, "b:R": 1.0} for r in series], "'b'")):
        with pytest.raises(HTTPException) as caught:
            _prepared({**model, SERIES: change}, ON)
        assert text in caught.value.detail


def test_the_driving_of_a_vehicle_fleet_is_not_an_inflow() -> None:
    model = _lake(THREE)
    model["storage_units"].append({"name": "cars", "bus": "b", "p_nom": 1.0, "max_hours": 4.0, "inflow": -0.5})
    assert inflow_scenarios.Inflows(model, STAMPS).names == ["R"]


# ── in a chain, and made again during ST ─────────────────────────────────────


def test_a_chain_uses_the_mean_and_shows_the_values(store: Path) -> None:  # noqa: F811
    model = _lake(THREE)
    signal, outcome = _work(store, model, _chain(None, {"quantity": "storage_level", "method": "price"}), chainSettings={"stepHours": 4, **ON})
    assert signal == "ok", outcome
    st = run_store.get_run(outcome["runName"])["result"]
    assert _energy(st, "D") * 30 + _energy(st, "diesel") * 200 == pytest.approx(600_000, rel=1e-6)
    seen = report.compare(outcome["runName"], settings.to_settings({}))
    assert seen["water"]["method"] == "price" and "3 inflow scenario(s)" in seen["about"]
    (lake,) = seen["water"]["storages"]
    assert (lake["mean"], lake["deviation"]) == (pytest.approx(65.0), pytest.approx(math.sqrt(6225))) and lake["scenarios"] == pytest.approx([200.0, 30.0, 0.0], abs=1e-6)
    assert "times" not in lake and lake["largestDeviation"] == pytest.approx(math.sqrt(6225))
    assert [s["cost"] for s in seen["water"]["scenarios"]] == pytest.approx([1_000_000, 540_000, 300_000])
    got = client.get("/api/chain/water-values", params={"run": outcome["runName"], "storage": "R"}).json()
    assert got["run"] == seen["mt"]["run"] and len(got["storages"][0]["mean"]) == len(got["storages"][0]["times"])
    assert client.get("/api/chain/water-values", params={"run": outcome["runName"], "storage": "x"}).status_code == 404
    plan = client.get("/api/chain/plan", params={"run": got["run"]}).json()
    assert plan["hasWaterValues"] and "water" not in plan
    with pytest.raises(HTTPException, match="belong to LT, PASA or MT"):
        report.st_again(outcome["runName"], None, {"inflowScenarios": "off"})


def _updated(model: dict[str, Any], **chain: Any) -> dict[str, Any]:
    return run_pypsa(model, dict(SCENARIO), {
        "snapshotStart": 0, "snapshotCount": len(STAMPS), "snapshotWeight": 1.0, "enableLoadShedding": False,
        "rollingConfig": {"enabled": True, "horizonHours": 100, "overlapHours": 0},
        "chainSettings": {"stepHours": 4, "method": "price", "mtUpdate": "every", "mtUpdateWindows": 1, **chain},
    })


def test_an_update_during_st_solves_the_scenarios_again_from_the_level_st_has() -> None:
    model = _lake(THREE)
    model["storage_units-inflow"] = [{**r, "R": 60.0} for r in model["storage_units-inflow"]]  # 6,000 MWh in each window
    model[paths.SHEET] = [{**r, "method": "price"} for r in _mt(model, ON)["chainPlan"]["rows"]]
    res = _updated(model, **ON)
    (done,) = res[mt_update.UPDATES_KEY]
    assert done["problem"] is None, done["problem"]
    assert done["plans"] == ["R"]
    equal = _updated({**model, SHEET: [{"name": "one"}]}, **ON)
    plain = _updated({k: v for k, v in model.items() if k != SHEET})
    assert equal["outputs"]["series"]["generators-p"] == plain["outputs"]["series"]["generators-p"]


# ── on the screen and in MCP ─────────────────────────────────────────────────


def test_each_investment_period_reads_its_own_inflow_of_another_year() -> None:
    """2030 and 2040 take 2028 from the rows of their own period: 12,000 MWh in the model of 2030, 6,000 in that of 2040, and 1/3 of it in 2028."""
    model = _lake([{"name": "base"}, {"name": "dry", "source": "year", "year": 2028}])
    base, rows = model["storage_units-inflow"], []
    for period, share in ((2030, 1.0), (2040, 0.5)):
        for year, factor in ((period, 1.0), (2028, 1 / 3)):
            rows += [{"snapshot": r["snapshot"].replace("2030", str(year), 1), "period": period, "R": r["R"] * share * factor} for r in base]
    model |= {"storage_units-inflow": rows,
              "snapshots": [{"snapshot": s.isoformat().replace("2030", str(p), 1), "period": p} for p in (2030, 2040) for s in STAMPS]}
    options = {"pathwayConfig": {"enabled": True, "periods": [{"period": p, "objectiveWeight": 1, "yearsWeight": 1} for p in (2030, 2040)]}}
    seen = inflow_scenarios.about(model, options)
    assert seen["problem"] is None and seen["years"] == [2028]
    assert [(r["name"], r["period"], round(r["model"]), {k: round(v) for k, v in r["scenarios"].items()}) for r in seen["inflow"]] == [
        ("R", 2030, 12_000, {"base": 12_000, "dry": 4_000}), ("R", 2040, 6_000, {"base": 6_000, "dry": 2_000})]
    short = inflow_scenarios.about({**model, "storage_units-inflow": rows[:-1]}, options)
    assert "investment period 2040" in short["problem"] and [set(r["scenarios"]) for r in short["inflow"]] == [{"base", "dry"}, {"base"}]


def test_scenarios_are_written_shown_and_checked(store: Path) -> None:  # noqa: F811
    model_store.save_model("default", _lake())
    url = "/api/chain/inflow-scenarios"
    got = client.get(url).json()
    assert got["rows"] == [] and got["years"] == [2030] and got["assets"] == [{"name": "R", "unit": "MW"}]
    preview = client.post(url, json={"rows": THREE, "apply": False}).json()
    assert preview["inflow"][0]["scenarios"] == pytest.approx({"dry": 8_000, "normal": 12_000, "wet": 22_000}) and preview["problem"] is None
    assert client.get(url).json()["rows"] == []
    rows = [*THREE, {"name": "own", "source": "series", "probability": 1}, {"name": " "}]
    waiting = client.post(url, json={"rows": rows}).json()
    assert len(waiting["rows"]) == 4 and "own:R" in waiting["problem"]
    started = client.post(url, json={"startSeries": "own"}).json()
    assert started["problem"] is None and started["columns"] == ["own:R"] and started["inflow"][0]["scenarios"]["own"] == pytest.approx(12_000)
    assert "RAGNAROK_InflowSeries" in {s["name"] for s in model_store.get_meta("default")["sheets"]}
    alone = client.post(url, json={"rows": THREE}).json()
    assert alone["leftover"] == ["own"] and "'own'" in alone["problem"]
    assert client.post(url, json={"removeSeries": ["own"]}).json()["problem"] is None
    shown = client.post("/api/chain/preview", json={"options": {"chainSettings": ON, "rollingConfig": {"enabled": True, "horizonHours": 100, "overlapHours": 0}}}).json()
    assert shown["canRun"], shown["problem"]
    assert shown["mt"]["inflowScenarios"] == 3


def test_the_input_is_not_changed() -> None:
    model = _lake(THREE)
    before = copy.deepcopy(model)
    _mt(model, ON)
    assert json.dumps(model) == json.dumps(before)
