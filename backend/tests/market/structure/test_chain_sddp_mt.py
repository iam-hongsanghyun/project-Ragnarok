"""SDDP water values in MT, and ST that follows the cuts. Worked by hand where the case allows it, else against the LP over the whole tree of inflows.

Two windows of 100 h, load 100 then 200 MW, D at 30/MWh (100 MW), diesel at 200/MWh. R (100 MW) holds 12,000 MWh at the start; its inflow comes in window 2: none
(dry, 25 %) or 22,000 MWh, more than it can use (wet, 75 %, also the inflow of the model).

* Each scenario by itself (``inflowScenarios`` = on): dry keeps 10,000 MWh for diesel, one more MWh saves D: 30. Wet spills: 0. Mean 7.5, below the 30 of D, so ST burns
  the water in window 1: 1,900,000 in a dry year.
* Not knowing: a MWh kept below 10,000 saves 0.25 * 200 = 50 > 30; more than that R cannot use in window 2. So 10,000 are kept, and one more MWh at the start saves D: 30.
  Cost 8,000 * 30 + 10,000 * 30 = 540,000 in either year.
"""
from __future__ import annotations

import asyncio
import copy
import json
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pandas as pd
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.app.session import model_store
from backend.app.main import app
from backend.market.structure.stages.chain import inflow_scenarios, mt_update, plans, report
from backend.results.results.history import run_store
from backend.mcp import server
from backend.mcp.client import Config, RagnarokClient
from backend.mcp.tools.structure import chain as chain_tools
from backend.market.structure.stages.chain import paths, sddp, sddp_model, settings, water_cuts
from backend.run.engine.results import run_pypsa
from backend.tests.market.structure.test_chain_cascade_values import RUN, _river
from backend.tests.market.structure.test_chain_paths import SCENARIO, STAMPS, _energy, _model, _run
from backend.tests.market.structure.test_chain_periods import _years
from backend.tests.market.structure.test_chain_run import _chain, _work, store  # noqa: F401 - fixture
from backend.tests.market.structure.test_chain_stages import _mt, _prepared

client = TestClient(app)
ON = {"inflowScenarios": "on"}
SDDP = {"inflowScenarios": "sddp", "sddpStageHours": 100}
YEARS = [{"name": "dry", "probability": 0.25, "factor": 0}, {"name": "wet", "probability": 0.75}]
MIDDLE = STAMPS[100].isoformat()


def _lake(rows: list[dict[str, Any]] | None = None, inflow: float = 220.0, **row: Any) -> dict[str, Any]:
    model = _model()
    model["storage_units"] = [{"name": "R", "bus": "b", "carrier": "water", "p_nom": 100.0, "max_hours": 250.0, "p_min_pu": 0.0,
                               "state_of_charge_initial": 12_000.0, "cyclic_state_of_charge": False, **row}]
    model["storage_units-inflow"] = [{"snapshot": s.isoformat(), "R": 0.0 if i < 100 else inflow} for i, s in enumerate(STAMPS)]
    model[inflow_scenarios.SHEET] = YEARS if rows is None else rows
    return model


def _money(res: dict[str, Any], rows: slice = slice(None)) -> float:
    return _energy(res, "D", rows) * 30 + _energy(res, "diesel", rows) * 200


def _followed(model: dict[str, Any], made: dict[str, Any], **more: Any) -> dict[str, Any]:
    """The model with the plans and cuts of an MT run applied."""
    sheet, written = plans.apply_rows(model, settings.to_settings({}), made["rows"])
    return {**model, paths.SHEET: sheet, water_cuts.SHEET: plans.apply_cuts(model, sheet, made.get("cuts"), made["rows"], written), **more}


@pytest.fixture
def kept(monkeypatch: pytest.MonkeyPatch) -> list[sddp.Sddp]:
    """Every problem SDDP solves in the test, to hold it against the whole tree."""
    out: list[sddp.Sddp] = []
    init = sddp.Sddp.__init__

    def keep(self: sddp.Sddp, *args: Any, **kwargs: Any) -> None:
        init(self, *args, **kwargs)
        out.append(self)

    monkeypatch.setattr(sddp.Sddp, "__init__", keep)
    return out


# ── the value of water ───────────────────────────────────────────────────────


def test_keeping_water_is_worth_more_when_the_inflow_is_not_known() -> None:
    model = _lake()
    known, found = _mt(model, ON)["chainPlan"], _mt(model, SDDP)["chainPlan"]
    assert next(r for r in known["rows"] if r["name"] == "R")["price"] == pytest.approx(7.5, rel=1e-6)
    seen, rows = found["sddp"], [r for r in found["rows"] if r["name"] == "R"]
    assert rows[0]["price"] == pytest.approx(30.0, rel=1e-6) and {r["method"] for r in rows} == {"cuts"}
    assert seen["bound"] == pytest.approx(540_000, rel=1e-6) and seen["mean"] == pytest.approx(540_000, rel=1e-6)
    assert seen["status"] == "converged" and seen["exact"] and seen["stages"] == 2 and seen["missed"] == pytest.approx(0, abs=1e-6)
    cuts = water_cuts.read({water_cuts.SHEET: found["cuts"]})
    assert cuts is not None and [pd.Timestamp(b.time).isoformat() for b in cuts.borders] == [MIDDLE]
    # Dry from 0: 10,000 MWh of diesel and of D. Wet: D alone.
    (border,) = cuts.borders
    for level, cost in ((0.0, 0.25 * 2_300_000 + 0.75 * 300_000), (10_000.0, 300_000.0)):
        assert border.later_cost(np.array([level])) == pytest.approx(cost, rel=1e-6)
    curve = water_cuts.curve(border, 0, np.array([0.0]), 25_000.0)
    assert (curve[0]["value"], curve[0]["cost"]) == (pytest.approx(50.0), pytest.approx(800_000))
    assert [p["level"] for p in curve][1] == pytest.approx(10_000) and curve[1]["value"] == pytest.approx(0.0, abs=1e-6)


def test_st_with_the_cuts_keeps_the_water_that_the_mean_of_the_scenarios_burns() -> None:
    model = _lake()
    dry = {"storage_units-inflow": [{**r, "R": 0.0} for r in model["storage_units-inflow"]]}  # the year that comes
    price = [{**r, "method": "price"} for r in _mt(model, ON)["chainPlan"]["rows"]]
    assert _money(_run({**model, paths.SHEET: price, **dry})) == pytest.approx(1_900_000, rel=1e-6)
    res = _run(_followed(model, _mt(model, SDDP)["chainPlan"], **dry))
    assert _money(res) == pytest.approx(540_000, rel=1e-6)
    assert any(n.startswith(water_cuts.SHEET) for n in res["narrative"])
    (d,) = res[paths.FOLLOW_KEY]
    assert d["method"] == "cuts" and d["band"] is None


def test_one_certain_inflow_gives_the_values_and_the_cost_of_mt() -> None:
    model = _lake([{"name": "one"}], inflow=110.0, p_nom=150.0, max_hours=200.0)
    plain, found = _mt(model)["chainPlan"], _mt(model, SDDP)["chainPlan"]
    value = {r["time"]: r["price"] for r in found["rows"]}  # it has the border as one more point
    assert all(value[r["time"]] == pytest.approx(r["price"], rel=1e-6) for r in plain["rows"]) and value[STAMPS[0].isoformat()] == pytest.approx(30.0)
    assert found["sddp"]["bound"] == pytest.approx(found["sddp"]["mean"], rel=1e-6)
    assert found["sddp"]["bound"] == pytest.approx(4 * _money(_mt(model)), rel=1e-6)


def test_off_and_on_are_as_they_were() -> None:
    plain, mean = _mt(_lake())["chainPlan"], _mt(_lake(), ON)["chainPlan"]
    assert "sddp" not in plain and "cuts" not in plain and "sddp" not in mean and "cuts" not in mean
    assert all("method" not in r for r in (*plain["rows"], *mean["rows"]))


# ── against the whole tree ───────────────────────────────────────────────────


@pytest.mark.parametrize("persistence", [0.0, 0.6])
def test_several_storages_and_a_limit_agree_with_the_tree(kept: list[sddp.Sddp], persistence: float) -> None:
    model = _lake([{"name": "dry", "factor": 0.2}, {"name": "mid", "factor": 0.6}, {"name": "wet"}], inflow=80.0, state_of_charge_initial=3_000.0)
    model["storage_units"].append({**model["storage_units"][0], "name": "S", "p_nom": 40.0, "max_hours": 100.0, "state_of_charge_initial": 1_000.0, "efficiency_dispatch": 0.9})
    model["storage_units"].append({"name": "bat", "bus": "b", "p_nom": 20.0, "max_hours": 6.0, "efficiency_dispatch": 0.9, "cyclic_state_of_charge": False})
    model["storage_units-inflow"] = [{**r, "R": 40.0 + 30.0 * np.sin(i / 20), "S": 20.0} for i, r in enumerate(model["storage_units-inflow"])]
    model["generators"].append({"name": "C", "bus": "b", "carrier": "coal", "p_nom": 60.0, "marginal_cost": 10.0, "e_sum_max": 4_000.0})
    found = _mt(model, {**SDDP, "sddpStageHours": 48, "sddpWindowEnds": "off", "sddpPersistence": persistence, "sddpTolerancePct": 0.01, "sddpSimulations": 1000})["chainPlan"]
    (problem,) = kept
    cost, _ = sddp.tree(problem)
    seen = found["sddp"]
    assert seen["stages"] == 5 and seen["states"] >= 4 and seen["levelStates"] == 2
    assert seen["bound"] == pytest.approx(cost, rel=1e-3) and seen["bound"] <= cost * (1 + 1e-7)
    assert seen["exact"] and seen["mean"] == pytest.approx(cost, rel=1e-3) and seen["mean"] >= cost * (1 - 1e-7)
    names = {r["name"] for r in found["cuts"]}
    assert names == {"R", "S"}
    assert next(s for s in seen["storages"] if s["name"] == "bat")["reason"].startswith("holds")
    # The sheet is never above the true cost of what comes later, with the other states at their mean.
    border = water_cuts.read({water_cuts.SHEET: found["cuts"]}).borders[1]
    states = problem.states[1]
    level = {name: next(i for i, s in enumerate(states) if s.column >= 0 and np.isclose(problem.upper[0][s.column], high)) for name, high in (("R", 25_000.0), ("S", 4_000.0))}
    mean = np.array([s for s in _mean_state(problem, 1)])
    for r, s in ((0.0, 0.0), (2_000.0, 500.0), (6_000.0, 3_000.0)):
        state = mean.copy()
        state[level["R"]], state[level["S"]] = r, s
        true = sum(chance * sddp.tree(problem, border=1, outcome=j, state=state)[0] for j, chance in enumerate(problem.first))
        assert border.later_cost(np.array([r, s])) <= true * (1 + 1e-6) + 1e-3


def _mean_state(problem: sddp.Sddp, border: int) -> np.ndarray:
    sim = problem.simulate(1000, 43)
    return sim.share @ sim.states[border]


@pytest.mark.parametrize("delay", [0, 5])
def test_dams_in_a_line_agree_with_the_tree_and_st_counts_the_water_of_both(kept: list[sddp.Sddp], delay: int) -> None:
    """The upper dam's water reaches the lower one ``delay`` hours later, also over a border between two stages."""
    model = _river(delay)
    model[inflow_scenarios.SHEET] = [{"name": "dry", "factor": 0.3}, {"name": "normal"}, {"name": "wet", "factor": 2}]
    chain = {"stepHours": 1, "inflowScenarios": "sddp", "sddpStageHours": 12, "sddpTolerancePct": 0.01, "sddpSimulations": 1000}
    rolling = {"rollingConfig": {"enabled": True, "horizonHours": 24, "overlapHours": 0}}
    found = _mt(model, chain, **RUN, **rolling)["chainPlan"]
    (problem,) = kept
    cost, _ = sddp.tree(problem)
    assert found["sddp"]["stages"] == 4 and found["sddp"]["bound"] == pytest.approx(cost, rel=1e-3)
    assert {r["unit"] for r in found["cuts"]} == {paths.WATER_UNIT}
    lake = next(s for s in found["sddp"]["storages"] if s["reason"] is None)
    assert max(lake["valueHigh"]) == pytest.approx(100.0, rel=1e-6)  # 2 MWh of gas for a thousand m3
    res = run_pypsa(_followed(model, found), dict(SCENARIO), {"snapshotStart": 0, "snapshotCount": 48, "snapshotWeight": 1.0, "enableLoadShedding": False, **rolling, "chainSettings": chain})
    assert {d["method"] for d in res[paths.FOLLOW_KEY]} == {"cuts"}


# ── ST ───────────────────────────────────────────────────────────────────────


def test_a_window_that_ends_between_two_borders_takes_both_by_distance() -> None:
    def border(hour: int) -> water_cuts.Border:
        return water_cuts.Border(int(STAMPS[hour].value), np.array([0]), np.array([1.0]), np.array([1.0]), np.zeros((1, 1)), np.zeros((1, 1)))

    cuts = water_cuts.Cuts(["R"], ["MWh"], [border(50), border(100)])
    assert [(round(w, 9), b.time) for w, b in cuts.near(STAMPS[80])] == [(0.4, border(50).time), (0.6, border(100).time)]
    for hour, at in ((10, 50), (50, 50), (100, 100), (150, 100)):
        assert [(w, b.time) for w, b in cuts.near(STAMPS[hour])] == [(1.0, border(at).time)]


def test_the_value_is_capped_below_the_price_of_shedding() -> None:
    """D of 50 MW alone, no inflow: water is short in both windows, so a MWh kept is worth 0.9 * VOLL, as much as one used now. The cap makes using it now the better one."""
    model = _lake([{"name": "dry", "factor": 0}], efficiency_dispatch=0.9)
    model["generators"] = [{**model["generators"][0], "p_nom": 50.0}]
    made = _mt(model, SDDP, enableLoadShedding=True)["chainPlan"]
    assert max(r["value"] for r in made["cuts"]) == pytest.approx(0.9 * 2_000, rel=1e-3)
    res = _run(_followed(model, made), enableLoadShedding=True)
    assert _energy(res, "D", slice(0, 100)) == pytest.approx(5_000, rel=1e-6)
    assert sum(float(r["R"]) for r in res["outputs"]["series"]["storage_units-p"][:100]) == pytest.approx(5_000, rel=1e-6)


def test_a_storage_with_a_method_of_its_own_counts_with_its_plan() -> None:
    model = _lake()
    model["storage_units"].append({**model["storage_units"][0], "name": "S"})
    model["storage_units-inflow"] = [{**r, "S": r["R"]} for r in model["storage_units-inflow"]]
    made = _mt(model, SDDP)["chainPlan"]
    ready = _followed(model, made)
    mixed = [{**r, "method": "hard"} if r["name"] == "S" else r for r in ready[paths.SHEET]]
    res = _run({**ready, paths.SHEET: mixed})
    assert {d["name"]: d["method"] for d in res[paths.FOLLOW_KEY]} == {"R": "cuts", "S": "hard"}
    # Taking over R alone: its cuts then hold S at its planned level.
    sheet, written = plans.apply_rows(model, settings.to_settings({}), made["rows"], ["R"])
    alone = plans.apply_cuts(model, sheet, made["cuts"], made["rows"], written)
    assert {r["name"] for r in alone} == {"R"}
    both, one = (water_cuts.read({water_cuts.SHEET: r}).borders[0] for r in (made["cuts"], alone))
    planned = next(r["value"] for r in made["rows"] if r["name"] == "S" and r["time"] == MIDDLE)
    assert one.later_cost(np.array([4_000.0])) == pytest.approx(both.later_cost(np.array([4_000.0, planned])), rel=1e-9)
    assert _run({**model, paths.SHEET: sheet, water_cuts.SHEET: alone})[paths.FOLLOW_KEY][0]["method"] == "cuts"


def test_a_plan_keeps_the_method_it_states_and_loses_cuts_with_a_plan_without_them() -> None:
    model, chosen = _lake(), settings.to_settings({})
    sddp_made, mean = _mt(model, SDDP)["chainPlan"], _mt(model, ON)["chainPlan"]
    own = {**model, paths.SHEET: [{**r, "method": "price"} for r in mean["rows"]]}
    sheet, _ = plans.apply_rows(own, chosen, sddp_made["rows"])
    assert {r["method"] for r in sheet} == {"price"}
    ready = _followed(model, sddp_made)
    sheet, written = plans.apply_rows(ready, chosen, mean["rows"])
    assert all("method" not in r for r in sheet)
    assert plans.apply_cuts(ready, sheet, None, mean["rows"], written) == []


def test_cuts_that_do_not_fit_stop_the_run_with_the_reason() -> None:
    model = _lake()
    ready = _followed(model, _mt(model, SDDP)["chainPlan"])
    rows = ready[water_cuts.SHEET]
    for change, text in (
        ({water_cuts.SHEET: []}, "the sheet is empty"),
        ({water_cuts.SHEET: [{**r, "name": "X"} for r in rows]}, "no cuts for R"),
        ({water_cuts.SHEET: rows + [{**r, "name": "X"} for r in rows]}, "level of X"),
        ({water_cuts.SHEET: [{**r, "probability": 0.5} for r in rows]}, "add up to 0.5"),
        ({water_cuts.SHEET: [{**r, "value": "a"} for r in rows]}, "value must be a number"),
        ({water_cuts.SHEET: [{k: v for k, v in r.items() if k != "cost"} for r in rows]}, "cost are missing"),
    ):
        with pytest.raises(HTTPException) as caught:
            _run({**ready, **change})
        assert caught.value.status_code == 400 and text in caught.value.detail


# ── what is refused before the run ───────────────────────────────────────────


def test_what_sddp_cannot_do_is_refused_before_the_solve() -> None:
    squared = _lake()
    squared["generators"][0]["marginal_cost_quadratic"] = 0.1
    for model, chain, text in (
        (_lake(cyclic_state_of_charge=True), SDDP, "Cyclic"), (squared, SDDP, "marginal_cost_quadratic"), (_lake([]), SDDP, "no scenario is stated"),
        (_lake(), {"inflowScenarios": "sddp", "sddpStageHours": 500, "sddpWindowEnds": "off"}, "not longer than one stage"),
    ):
        with pytest.raises(HTTPException) as caught:
            _prepared(model, chain)
        assert caught.value.status_code == 400 and text in caught.value.detail


def test_stages_end_after_their_length_and_where_a_window_of_st_ends() -> None:
    stage = _prepared(_lake(), {"inflowScenarios": "sddp", "sddpStageHours": 80}, rollingConfig={"enabled": True, "horizonHours": 100, "overlapHours": 50})["options"]["chainStage"]["sddp"]
    # MT has steps of 4 h: the windows end at 100, 150 and 200, the second one inside a block.
    assert stage["borders"] == [STAMPS[h].isoformat() for h in (80, 100, 152, 160)] and stage["inside"] == [False, True, True, False]
    off = _prepared(_lake(), {"inflowScenarios": "sddp", "sddpStageHours": 80, "sddpWindowEnds": "off"})["options"]["chainStage"]["sddp"]
    assert off["borders"] == [STAMPS[h].isoformat() for h in (80, 160)]


# ── in a chain ───────────────────────────────────────────────────────────────


def test_a_chain_follows_the_cuts_and_shows_them(store: Path) -> None:  # noqa: F811
    model = _lake()
    before = copy.deepcopy(model)
    signal, outcome = _work(store, model, chainSettings={"stepHours": 4, **SDDP})
    assert signal == "ok", outcome
    assert model == before
    run = run_store.get_run(outcome["runName"])
    assert _money(run["result"]) == pytest.approx(540_000, rel=1e-6)
    seen = report.compare(outcome["runName"], settings.to_settings({}))
    assert seen["water"]["method"] == "cuts" and "SDDP over 2 inflow scenario(s)" in seen["about"]
    assert seen["water"]["sddp"]["bound"] == pytest.approx(540_000, rel=1e-6)
    got = client.get("/api/chain/water-values", params={"run": outcome["runName"]}).json()
    (lake,) = got["sddp"]["storages"]
    assert lake["value"][0] == pytest.approx(30.0, rel=1e-6) and len(lake["levelP10"]) == len(lake["times"])
    (at,) = lake["curves"]
    assert at["time"] == MIDDLE and [p["value"] for p in at["points"]][:2] == pytest.approx([50.0, 0.0], abs=1e-6)
    short = client.get("/api/chain/water-values", params={"run": outcome["runName"], "points": False}).json()["sddp"]
    assert "times" not in short["storages"][0] and short["bounds"]
    # Weighted by time: the 0 at the end does not count.
    hours = np.diff(np.array(lake["times"], dtype="datetime64[h]")).astype(float)
    assert short["storages"][0]["value"] == pytest.approx(float(hours @ lake["value"][:-1]) / 200, rel=1e-9)
    assert short["storages"][0]["level"] == pytest.approx(float(np.trapezoid(lake["level"], np.append(0, hours.cumsum()))) / 200, rel=1e-9)
    plan = client.get("/api/chain/plan", params={"run": got["run"]}).json()
    assert plan["paths"][0]["method"] == "cuts" and plan["cuts"] > 0

    # ST again: with the cuts, then with the mean value alone.
    again = report.st_again(outcome["runName"], None, {})
    assert again["options"]["chainRun"]["planCuts"]
    signal, second = _again(store, again)
    assert signal == "ok" and _money(run_store.get_run(second["runName"])["result"]) == pytest.approx(540_000, rel=1e-6)
    with pytest.raises(HTTPException, match="belong to LT, PASA or MT"):
        report.st_again(outcome["runName"], None, {"sddpSeed": 1})
    priced = report.st_again(outcome["runName"], _chain(None, {"quantity": "storage_level", "method": "price"}), {})
    signal, third = _again(store, priced)
    assert signal == "ok" and run_store.get_run(third["runName"])["result"][paths.FOLLOW_KEY][0]["method"] == "price"


def _again(folder: Path, data: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    import queue

    from backend.app.session.payloads import RunPayload
    from backend.run.queue import files as queue_files
    from backend.run.queue import worker

    job = folder / "job"
    queue_files._write_json_atomic(job / "payload.json", queue_files._payload_to_dict(RunPayload(**data)))
    signal: queue.Queue[Any] = queue.Queue()
    worker._solve_worker(str(job / "payload.json"), signal)  # type: ignore[arg-type]
    return signal.get_nowait()[0], json.loads((job / "outcome.json").read_text(encoding="utf-8"))


def test_a_chain_needs_the_levels_to_reach_st() -> None:
    from backend.app.hook_registry import module_hooks
    from backend.tests.market.structure.test_chain_run import BASE

    with pytest.raises(HTTPException, match="no storage levels pass"):
        module_hooks.run_submit({"model": _lake(), "scenario": dict(SCENARIO),
                                 "options": {**BASE, "chainRun": _chain(None, {"quantity": "yearly_limits"}), "chainSettings": SDDP}})


def test_the_plans_and_cuts_go_into_the_project_and_a_run_of_it_follows_them(store: Path) -> None:  # noqa: F811
    model = _lake()
    _, outcome = _work(store, model, chainSettings={"stepHours": 4, **SDDP})
    model_store.save_model("default", model)
    mt = run_store.get_run(outcome["runName"])["options"]["chainRun"]["mtRun"]
    preview = client.post("/api/chain/plan/apply", json={"run": mt, "apply": False}).json()
    assert preview["cuts"] > 0 and not model_store.load_full_model("default").get(water_cuts.SHEET)
    assert client.post("/api/chain/plan/apply", json={"run": mt}).json()["paths"][0]["method"] == "cuts"
    whole = model_store.load_full_model("default")
    assert whole[water_cuts.SHEET] and _money(_run(whole)) == pytest.approx(540_000, rel=1e-6)
    shown = client.post("/api/chain/preview", json={"options": {"chainSettings": SDDP, "rollingConfig": {"enabled": True, "horizonHours": 100, "overlapHours": 0}}}).json()
    assert shown["canRun"], shown["problem"]
    assert shown["mt"]["sddp"] == {"stages": 2, "outcomes": 2}


def test_an_update_during_st_makes_the_cuts_again() -> None:
    model = _lake(inflow=60.0)
    ready = _followed(model, _mt(model, {**SDDP, "sddpStageHours": 50})["chainPlan"])
    res = run_pypsa(ready, dict(SCENARIO), {
        "snapshotStart": 0, "snapshotCount": len(STAMPS), "snapshotWeight": 1.0, "enableLoadShedding": False,
        "rollingConfig": {"enabled": True, "horizonHours": 50, "overlapHours": 0},
        "chainSettings": {"stepHours": 4, "mtUpdate": "every", "mtUpdateWindows": 1, **SDDP, "sddpStageHours": 50},
    })
    done = res[mt_update.UPDATES_KEY]
    assert len(done) == 2 and all(d["problem"] is None and d["plans"] == ["R"] for d in done), done  # the last window has nothing after it


def test_sddp_model_gives_a_scenario_without_inflow_the_same_variables() -> None:
    """PyPSA has no variable for spilled water where there is no inflow."""
    found = _mt(_lake([{"name": "none", "factor": 0}, {"name": "wet"}, {"name": "less", "factor": 0.5}]), SDDP)["chainPlan"]
    assert len(found["sddp"]["outcomes"]) == 3 and sddp_model.LOOSE


def test_a_pathway_solves_each_period_with_its_own_cuts(store: Path) -> None:  # noqa: F811
    years = (2030, 2040)
    model = _years(_lake(), {y: 1.0 for y in years})
    model["storage_units-inflow"] = [{**r, "period": y} for y in years for r in model["storage_units-inflow"]]
    path = {"enabled": True, "periods": [{"period": y, "objectiveWeight": 10, "yearsWeight": 10} for y in years]}
    signal, outcome = _work(store, model, chainSettings={"stepHours": 4, **SDDP}, pathwayConfig=path)
    assert signal == "ok", outcome
    model_store.save_model("default", model)
    made = [m["name"] for m in run_store.list_runs() if m.get("chainStage") == "dispatch"]
    assert len(made) == 2
    for run in made:
        assert client.post("/api/chain/plan/apply", json={"run": run}).json()["cuts"] > 0
    rows = model_store.load_full_model("default")[water_cuts.SHEET]
    assert {paths.period_of(r) for r in rows} == set(years)
    assert all(water_cuts.read({water_cuts.SHEET: rows}, y) is not None for y in years) and water_cuts.read({water_cuts.SHEET: rows}) is None


def test_mcp_sets_checks_and_reads_it_and_the_project_file_brings_it_back(store: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    monkeypatch.setenv("RAGNAROK_MCP_AUTONOMY", "guided")
    monkeypatch.setenv("RAGNAROK_REGISTRY_DIR", str(store / "registry" / "backends"))
    mcp = RagnarokClient(Config(api_base="http://test", session_id="default", timeout=60.0), transport=httpx.ASGITransport(app=app))
    monkeypatch.setattr(server, "_client", mcp)
    model = _lake([])
    model_store.save_model("default", model)

    def ask(call: Any) -> Any:
        return asyncio.run(call)

    stated = {**SDDP, "sddpPersistence": 0.2, "sddpSeed": 7}
    ask(chain_tools.set_inflow_scenarios(rows=YEARS, confirm=True))
    kept = {s["key"]: s["value"] for s in ask(chain_tools.set_chain_settings(stated, confirm=True))["settings"]}
    assert {k: kept[k] for k in stated} == stated
    shown = ask(chain_tools.preview_chain(options={"rollingConfig": {"enabled": True, "horizonHours": 100, "overlapHours": 0}}))
    assert shown["canRun"] and shown["mt"]["sddp"] == {"stages": 2, "outcomes": 2}

    signal, outcome = _work(store, model_store.load_full_model("default"), chainSettings={"stepHours": 4, **stated})
    assert signal == "ok", outcome
    got = ask(chain_tools.get_water_values(run=outcome["runName"], points=True))["sddp"]
    assert got["status"] == "converged" and got["storages"][0]["curves"]
    mt = run_store.get_run(outcome["runName"])["options"]["chainRun"]["mtRun"]
    applied = ask(chain_tools.apply_chain_paths(mt, confirm=True))
    assert applied["cuts"] > 0

    file = client.get("/api/project-file", params={"session_id": "default"})
    assert client.post("/api/project-file", params={"session_id": "other"}, files={"file": ("p.db", file.content)}).status_code == 200
    opened = model_store.load_full_model("other")
    assert len(opened[water_cuts.SHEET]) == applied["cuts"] and [r["name"] for r in opened[inflow_scenarios.SHEET]] == ["dry", "wet"]
    again = {s["key"]: s["value"] for s in client.get("/api/chain/paths", params={"session_id": "other"}).json()["settings"]}
    assert {k: again[k] for k in stated} == stated
    assert _money(_run(opened)) == pytest.approx(_money(_run(model_store.load_full_model("default"))), rel=1e-9)
