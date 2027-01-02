"""The MT run: a coarse solve that makes the plans a rolling run follows (models A and B of test_chain_paths, by hand).

A: the best use of C is 10,000 MWh in window 2; one more MWh would save 30 - 10 = 20 in window 1. B: the reservoir stays full
until window 2; one more MWh saves 30 in window 1. Blocks of 4 h fit both windows exactly, so the coarse run finds the same.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.app.hook_registry import module_hooks
from backend.app.main import app
from backend.app.session import model_store, session_store
from backend.app.session.payloads import RunPayload
from backend.component.generation.plants.hydro import WATER_BUS_UNIT
from backend.results.results.history import run_store
from backend.run.engine import plan_paths as paths
from backend.run.engine.network import time_units
from backend.run.engine.results import run_pypsa
from backend.run.queue.submit import _resolve_payload_model
from backend.structure.stages.chain import settings
from backend.tests.structure.test_chain_paths import (
    END,
    SCENARIO,
    STAMPS,
    _cost,
    _energy,
    _model,
    _run,
)

client = TestClient(app)
ROLLING = {"rollingConfig": {"enabled": True, "horizonHours": 100, "overlapHours": 0}}
STEP4 = {"stepHours": 4}


def _prepared(model: dict[str, Any], chain: dict[str, Any] | None = None, **options: Any) -> dict[str, Any]:
    return module_hooks.run_submit({
        "model": model, "scenario": dict(SCENARIO),
        "options": {"snapshotStart": 0, "snapshotCount": len(model["snapshots"]), "snapshotWeight": 1.0, "enableLoadShedding": False,
                    **ROLLING, "chainStage": {"kind": "dispatch"}, "chainSettings": {**STEP4, **(chain or {})}, **options},
    })


def _mt(model: dict[str, Any], chain: dict[str, Any] | None = None, scenario: dict[str, Any] | None = None, **options: Any) -> dict[str, Any]:
    data = _prepared(model, chain, **options)
    return run_pypsa(data["model"], {**data["scenario"], **(scenario or {})}, data["options"])


def _plan(res: dict[str, Any], name: str) -> list[dict[str, Any]]:
    return [r for r in res["chainPlan"]["rows"] if r["name"] == name]


# ── the plan ─────────────────────────────────────────────────────────────────


def test_the_limit_plan_has_the_use_and_the_price_of_the_best_year_and_rolling_then_reaches_it() -> None:
    model = _model(limit=True)
    res = _mt(model)
    (path,) = paths.read_paths({paths.SHEET: res["chainPlan"]["rows"]})
    assert (path.kind, path.name) == ("yearly_limits", "C-e_sum_max")
    assert path.value(STAMPS[0]) == 0.0 and path.value(STAMPS[96]) == pytest.approx(0.0, abs=1e-6)
    assert path.value(STAMPS[-1] + (STAMPS[1] - STAMPS[0])) == pytest.approx(10_000, rel=1e-9)
    assert path.prices == pytest.approx([20.0] * len(path.prices), rel=1e-6)
    assert res["chainPlan"]["rows"][-1]["time"] == END and len(path.times) == 10  # the start, 8 midnights, the end
    assert paths.SHEET not in model and not any("method" in r for r in res["chainPlan"]["rows"])
    # Daily points round the turn at 04:00 of day 5, which costs window 1 the C of those 4 hours: 333 to 400 MWh at 170 each.
    followed = _cost(_run({**model, paths.SHEET: res["chainPlan"]["rows"]}))
    assert 700_000 - 1 <= followed < 775_000  # without a plan: 1,550,000


def test_the_storage_plan_has_the_level_and_the_water_value() -> None:
    res = _mt(_model(reservoir=True))
    rows = _plan(res, "R")
    assert [rows[0][k] for k in ("time", "value")] == [STAMPS[0].isoformat(), 10_000.0]
    assert rows[0]["price"] == pytest.approx(30.0, rel=1e-6) and rows[-1]["price"] == 0.0
    level = {r["time"]: r["value"] for r in rows}
    assert level[STAMPS[96].isoformat()] == pytest.approx(10_000, rel=1e-6) and level[END] == pytest.approx(0.0, abs=1e-3)


@pytest.mark.parametrize("sense,price", [(">=", 170.0), ("==", -170.0)])
def test_floors_and_exact_limits_get_a_price_with_the_right_sign(sense: str, price: float) -> None:
    """Only D and diesel: window 2 needs 10,000 MWh of diesel. A limit of 10,500 forces 500 more in place of D, at 200 - 30 = 170.
    An exact limit has a negative price then: less use would be welcome, but the plan asks for more."""
    total = 10_500.0
    model = _model(RAGNAROK_PeriodBudgets=[{"name": "lim", "measure": "energy", "carrier": "oil", "sense": sense, "value": total}])
    res = _mt(model)
    rows = _plan(res, "lim")
    assert rows[-1]["value"] == pytest.approx(total)
    assert rows[-1]["price"] == pytest.approx(price, rel=1e-6)
    followed = _run({**model, paths.SHEET: res["chainPlan"]["rows"]})
    assert _energy(followed, "diesel") == pytest.approx(total, rel=1e-6)


def test_a_custom_constraint_and_a_co2_cap_are_planned_under_the_name_the_rolling_run_uses() -> None:
    cap = {"constraints": [{"enabled": True, "metric": "carrier_max_gen", "carrier": "coal", "value": 5_000, "label": "coal cap"}]}
    model = _model(limit=True, global_constraints=[{"name": "co2", "type": "primary_energy", "carrier_attribute": "co2_emissions", "sense": "<=", "constant": 8_000.0}])
    model["carriers"] = [{"name": "gas", "co2_emissions": 0.5}, {"name": "oil"}, {"name": "coal"}, {"name": "water"}]
    res = _mt(model, scenario=cap)
    assert {r["name"] for r in res["chainPlan"]["rows"]} == {"C-e_sum_max", "coal cap", "co2"}
    assert {r["unit"] for r in _plan(res, "co2")} == {"tCO2"}
    followed = _run({**model, paths.SHEET: res["chainPlan"]["rows"]}, scenario=cap)
    assert _energy(followed, "C") <= 5_000 * (1 + 1e-6) and _energy(followed, "D") * 0.5 <= 8_000 * (1 + 1e-6)


def test_what_gets_no_plan_is_said() -> None:
    model = _model(limit=True, reservoir=True, RAGNAROK_PeriodBudgets=[
        {"name": "short", "measure": "energy", "carrier": "gas", "sense": "<=", "value": 5_000, "start": STAMPS[0].isoformat(), "end": STAMPS[48].isoformat()},
    ])
    res = _mt(model, {"minStorageHours": 300})
    left = " | ".join(res["chainPlan"]["leftOut"])
    assert "R: holds 200 h, less than the 300 h" in left and "short: its period fits into one rolling window" in left
    assert {r["name"] for r in res["chainPlan"]["rows"]} == {"C-e_sum_max"}


def test_a_water_reservoir_of_a_cascade_gets_no_energy_plan() -> None:
    """Its level is in 1000 m3: written as MWh with a price per MWh, the plan would be wrong. A store of energy keeps its plan."""
    model = _model(
        stores=[{"name": "lake", "bus": "w", "e_nom": 5_000.0, "e_initial": 5_000.0}, {"name": "heat", "bus": "b", "e_nom": 5_000.0, "e_initial": 5_000.0}],
        links=[{"name": "turbine", "bus0": "w", "bus1": "b", "p_nom": 50.0, "efficiency": 0.4}],
    )
    model["buses"] = [{"name": "b"}, {"name": "w", "carrier": "water", "unit": WATER_BUS_UNIT}]
    res = _mt(model)
    assert {r["name"] for r in res["chainPlan"]["rows"]} == {"heat"}
    assert any(t.startswith("lake: holds water") for t in res["chainPlan"]["leftOut"])


def test_a_run_window_that_starts_inside_a_block_is_planned_from_its_own_start() -> None:
    res = _mt(_model(limit=True), snapshotStart=10, snapshotEnd=150, snapshotCount=None)
    rows = _plan(res, "C-e_sum_max")
    assert rows[0] == {**rows[0], "time": STAMPS[10].isoformat(), "value": 0.0}
    assert rows[-1]["time"] == STAMPS[150].isoformat()
    assert sum(r["generators"] for r in _prepared(_model(), snapshotStart=10, snapshotEnd=150)["model"]["snapshots"]) == 140


# ── preparing the run ────────────────────────────────────────────────────────


def test_the_workbook_is_not_changed_and_the_run_is_one_coarse_solve() -> None:
    model = _model(limit=True, plan=[{"kind": "yearly_limits", "name": "gone", "time": END, "value": 1, "price": 1}])
    before = json.dumps(model, default=str)
    data = _prepared(model, essConfig={"enabled": True})
    assert json.dumps(model, default=str) == before
    opts, made = data["options"], data["model"]
    assert len(made["snapshots"]) == 50 and paths.SHEET not in made
    assert not opts["rollingConfig"]["enabled"] and not opts["essConfig"]["enabled"] and opts["chainStage"]["skipped"] == ["essConfig"]
    assert module_hooks.run_submit(data)["options"]["chainStage"] == opts["chainStage"]  # submitted again: not made coarser twice


def test_unit_commitment_is_left_out_or_relaxed() -> None:
    model = _model()
    model["generators"][0].update(committable=True, p_min_pu=0.5, start_up_cost=1000.0, min_up_time=8)
    off, relaxed = _prepared(model), _prepared(model, {"commitment": "relaxed"})
    assert off["model"]["generators"][0]["committable"] is False and off["model"]["generators"][0]["p_min_pu"] == 0.0
    d = relaxed["model"]["generators"][0]
    assert (d["committable"], d["p_min_pu"], d["min_up_time"]) == (True, 0.5, 2) and relaxed["options"]["forceLp"]
    assert "forceLp" not in off["options"]


def test_ramps_per_snapshot_are_scaled_to_the_block() -> None:
    """rho = 0.1 per hour, blocks of 4 h: 0.4. Starting at 0.3, then 3 more hours at 0.1: 0.6."""
    row = {"name": "g", "ramp_limit_up": 0.1, "ramp_limit_start_up": 0.3, "ramp_limit_down": 0.5, "ramp_limit_shut_down": 0.3, "up_time_before": 1}
    out = time_units.loosen({"generators": [row], "generators-ramp_limit_up": [{"snapshot": "t", "g": 0.2, "h": None}]}, 4)
    got = out["generators"][0]
    assert [got[k] for k in ("ramp_limit_up", "ramp_limit_start_up", "ramp_limit_down", "ramp_limit_shut_down")] == pytest.approx([0.4, 0.6, 1.0, 1.0])
    assert got["up_time_before"] == 1 and row["ramp_limit_up"] == 0.1
    assert out["generators-ramp_limit_up"] == [{"snapshot": "t", "g": 0.8, "h": None}]


def test_the_modules_own_hourly_sheets_become_block_means() -> None:
    caps = [{"snapshot": s.isoformat(), "coal": float(i % 4), "gas": None if i == 5 else 1.0} for i, s in enumerate(STAMPS)]
    rows = _prepared(_model(RAGNAROK_CarrierOutputCap=caps))["model"]["RAGNAROK_CarrierOutputCap"]
    assert len(rows) == 50 and rows[0]["coal"] == 1.5 and (rows[0]["gas"], rows[1]["gas"]) == (1.0, None)


@pytest.mark.parametrize("change,says", [
    ({"p_nom_extendable": True}, "capacities must be fixed"), ({"maintainable": True}, "maintenance"),
])
def test_a_model_that_still_decides_capacity_or_maintenance_is_refused(change: dict[str, Any], says: str) -> None:
    model = _model()
    model["generators"][0].update(change)
    with pytest.raises(HTTPException, match=says):
        _prepared(model)


@pytest.mark.parametrize("options", [{"stochasticConfig": {"enabled": True}}, {"chainStage": {"kind": "other"}}, {"chainSettings": {"stepHours": 0}}, {"chainSettings": {"commitment": "full"}}])
def test_a_run_that_cannot_make_a_plan_is_refused(options: dict[str, Any]) -> None:
    with pytest.raises(HTTPException):
        _prepared(_model(), **options)


# ── project, HTTP and MCP ────────────────────────────────────────────────────


def test_from_the_project_to_the_plan_and_back_over_http_and_mcp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.mcp import server
    from backend.mcp.tools.structure import chain as chain_tools

    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path / "session")
    monkeypatch.setattr(run_store, "RUNS_DIR", tmp_path / "runs")
    model_store.save_model("default", _model(limit=True, reservoir=True), filename="case.xlsx", scenario_name="")
    assert client.post("/api/chain/settings", json={"values": STEP4}).status_code == 200
    assert client.get("/api/chain/plan").json() == {"run": None, "paths": [], "leftOut": []}
    asked: dict[str, Any] = {}

    async def solve(scenario: Any, options: Any, **_: Any) -> dict[str, Any]:
        """What the queue does with a submitted run."""
        asked.update(options)
        payload = _resolve_payload_model(RunPayload(sessionId="default", scenario=dict(SCENARIO), options={**options, "enableLoadShedding": False}))
        result = run_pypsa(payload.model, payload.scenario, payload.options)
        stored = run_store.store_run(payload.model, payload.scenario, payload.options, result)
        return {"status": "done", "jobId": "j", "runName": stored["name"]}

    class Direct:
        session_id = "default"

        async def _get(self, path: str, params: dict[str, Any]) -> Any:
            return client.get(path, params=params).json()

        async def _post(self, path: str, body: dict[str, Any]) -> Any:
            res = client.post(path, json=body)
            assert res.status_code == 200, res.text
            return res.json()

    monkeypatch.setattr(server, "_client", Direct())
    monkeypatch.setattr(chain_tools, "submit_solve", solve)

    async def go() -> None:
        made = await chain_tools.build_chain_paths(confirm=True)
        assert asked["chainStage"] == {"kind": "dispatch"}
        assert {p["name"] for p in made["paths"]} == {"C-e_sum_max", "R"} and made["stepHours"] == 4
        assert paths.SHEET not in model_store.load_full_model("default")  # nothing written yet
        assert (await chain_tools.get_built_chain_paths())["run"] == made["run"]
        await chain_tools.set_chain_path("yearly_limits", "C-e_sum_max", rows=[{"time": END, "value": 9_000, "price": 1}], band=0.4, confirm=True)
        await chain_tools.apply_chain_paths(made["run"], names=["C-e_sum_max"], confirm=True)
        (plan,) = (await chain_tools.get_chain_paths())["paths"]
        assert (plan["name"], plan["band"], plan["points"]) == ("C-e_sum_max", 0.4, 10)  # new points, its own band kept
        done = await chain_tools.apply_chain_paths(made["run"], confirm=True)
        assert len(done["paths"]) == 2 and done["warning"] is None

    asyncio.run(go())
    assert client.post("/api/chain/plan/apply", json={"run": client.get("/api/chain/plan").json()["run"], "names": ["x"]}).status_code == 400
    assert client.get("/api/chain/plan", params={"run": "nope"}).status_code == 404
    assert json.loads(model_store.get_app_state("default")[settings.STATE_KEY]) == STEP4
