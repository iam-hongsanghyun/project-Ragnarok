"""MT against ST, and ST again on the same plans (models A and B of test_chain_paths).

A, best year: 700,000, which MT finds with blocks of 4 h: C runs from hour 100 on. Its daily points are 0 at hour 96 and 2,000 MWh at
hour 120, so the plan holds 333.3 MWh at hour 100, the end of window 1. With ``hard`` window 1 uses them (saving 30 - 10 each) and window
2 lacks them (200 - 10 each): 700,000 + 333.3 * 170 = 756,667, a gap of 8.095 %. C then runs at full power, 333.3 MWh ahead of the plan.
"""
from __future__ import annotations

import asyncio
import queue
from pathlib import Path
from typing import Any

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.session import model_store, payloads
from backend.results.results.history import run_store
from backend.run.engine import plan_paths as paths
from backend.run.queue import files as queue_files
from backend.run.queue import queue as run_queue
from backend.run.queue import worker
from backend.structure.stages.chain import report, settings
from backend.tests.structure.test_chain_paths import _limit_plan, _model
from backend.tests.structure.test_chain_run import _chain, _work, store  # noqa: F401 - store is a fixture

client = TestClient(app)
START = settings.to_settings({})


def _solve_again(folder: Path, run: str, definition: dict[str, Any] | None = None, **values: Any) -> str:
    """What the queue does with the payload of "Run ST again"."""
    data = report.st_again(run, definition, values)
    job = folder / "again"
    job.mkdir(exist_ok=True)
    queue_files._write_json_atomic(job / "payload.json", queue_files._payload_to_dict(payloads.RunPayload(**data)))
    signal: queue.Queue[Any] = queue.Queue()
    worker._solve_worker(str(job / "payload.json"), signal)  # type: ignore[arg-type]
    status, name = signal.get_nowait()
    assert status == "ok", name
    return name


def test_mt_and_st_side_by_side(store: Path) -> None:  # noqa: F811
    run = _work(store, _model(limit=True), _chain(None, {"quantity": "yearly_limits", "method": "hard"}))[1]["runName"]
    seen = report.compare(run, START)
    assert seen["mt"]["cost"] == pytest.approx(700_000) and seen["mt"]["stepHours"] == 4
    assert seen["gapPercent"] == pytest.approx(100 * (seen["st"]["cost"] - 700_000) / 700_000)
    assert seen["st"]["cost"] == pytest.approx(700_000 + 1000 / 3 * 170, abs=1) and seen["gapPercent"] == pytest.approx(8.095, abs=1e-3)
    (plan,) = seen["plans"]
    assert (plan["name"], plan["method"], plan["unit"], plan["band"]) == ("C-e_sum_max", "hard", "MWh", None)
    assert (plan["end"], plan["plannedEnd"], plan["largest"]) == pytest.approx((10_000, 10_000, 10_000))
    assert (plan["above"], plan["percent"]) == pytest.approx((1000 / 3, 100 / 30))
    assert 0 <= plan["below"] < 1000 / 3  # which hours of window 1 use the 333.3 MWh makes no difference to the cost
    assert seen["st"]["shedMwh"] == seen["mt"]["shedMwh"] == 0 and not any("sheds" in w for w in seen["warnings"])
    (row,) = report.listed()
    assert row["run"] == run and row["mtRun"] == seen["mt"]["run"] and row["about"] == "100 h windows, 0 h look-ahead; yearly limits: hard"


def test_the_thresholds_decide_when_to_warn(store: Path) -> None:  # noqa: F811
    run = _work(store, _model(limit=True))[1]["runName"]
    seen = report.compare(run, settings.to_settings({"gapWarnPct": 0, "planWarnPct": 0}))
    assert seen["gapPercent"] > 0 and seen["plans"][0]["percent"] > 0
    assert len(seen["warnings"]) == 2 and "more than MT" in seen["warnings"][0] and seen["warnings"][1].startswith("C-e_sum_max: ST left")
    assert report.compare(run, settings.to_settings({"gapWarnPct": 100, "planWarnPct": 100}))["warnings"] == []


def test_shed_load_that_mt_did_not_have_is_said(store: Path) -> None:  # noqa: F811
    """Only D and C, 100 MW each, for a load of 100 then 200 MW: C's 10,000 MWh are all needed in window 2. When the
    limit's plan does not pass, each window gets a share by its hours, 5,000 MWh, and window 2 sheds 5,000 MWh."""
    model = _model(limit=True)
    model["generators"].pop(1)
    run = _work(store, model, enableLoadShedding=True, loadSheddingCost=2000)[1]["runName"]
    good = report.compare(run, START)
    assert good["mt"]["shedMwh"] == 0
    again = _solve_again(store, run, _chain(None, {"quantity": "storage_level"}))  # the limit's plan no longer passes
    bad = report.compare(again, START)
    assert bad["plans"] == [] and bad["st"]["shedMwh"] == pytest.approx(5_000)
    assert bad["st"]["sheddingCost"] == pytest.approx(5_000 * 2000) and "ST sheds 5,000 MWh of load, MT 0 MWh" in bad["warnings"][0]


def test_st_again_without_a_change_gives_the_same_and_stays_in_the_chain(store: Path) -> None:  # noqa: F811
    own = [{**r, "method": "price"} for r in _limit_plan(12.0)]
    model = _model(limit=True, reservoir=True, plan=own)
    first = _work(store, model)[1]["runName"]
    runs = len(run_store.list_runs())
    second = _solve_again(store, first)
    a, b = report.compare(first, START), report.compare(second, START)
    assert b["st"] == a["st"] and b["plans"] == a["plans"] and b["mt"] == a["mt"] and b["chain"] == a["chain"]
    assert len(run_store.list_runs()) == runs + 1  # ST only
    assert [p["method"] for p in a["plans"] if p["name"] == "C-e_sum_max"] == ["price"]  # the project's own method was kept
    # Changed twice in a row: the second change starts from the project's plan again, not from the first change.
    hard = _solve_again(store, second, _chain(None, {"quantity": "yearly_limits", "method": "hard"}))
    assert [p["method"] for p in report.compare(hard, START)["plans"]] == ["hard"]
    back = _solve_again(store, hard, _chain())
    assert report.compare(back, START)["plans"] == a["plans"]
    assert "plan" not in run_store.get_run_analytics(back)["options"]["chainRun"]


def test_windows_and_settings_change_and_mt_settings_do_not(store: Path) -> None:  # noqa: F811
    first = _work(store, _model(limit=True), _chain({"windowHours": 50}))[1]["runName"]
    again = _solve_again(store, first, _chain(), band=0.5)  # blank window = the run settings (100 h), not the 50 h of before
    assert report.compare(again, START)["about"] == "100 h windows, 0 h look-ahead; yearly limits: target 0.5; storage level: target 0.5"
    with pytest.raises(HTTPException, match="stepHours belong to LT, PASA or MT"):
        report.st_again(first, None, {"stepHours": 6})


def test_a_renamed_mt_run_is_found_and_a_deleted_one_is_said(store: Path) -> None:  # noqa: F811
    run = _work(store, _model(limit=True))[1]["runName"]
    mt = report.compare(run, START)["mt"]["run"]
    assert run_store.rename_run(mt, "coarse")[1] == ""
    assert report.compare(run, START)["mt"]["run"] == "coarse" and report.listed()[0]["mtRun"] == "coarse"
    run_store.delete_run("coarse")
    seen = report.compare(run, START)
    assert seen["mt"] is None and seen["gapPercent"] is None and not seen["canRerun"] and "no longer in History" in seen["warnings"][0]
    with pytest.raises(HTTPException, match="Run the chain again"):
        report.st_again(run, None, {})
    with pytest.raises(HTTPException) as err:
        report.compare("nope", START)
    assert err.value.status_code == 404


def test_over_http_and_mcp(store: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    from backend.mcp import server
    from backend.mcp.tools.structure import chain as chain_tools

    model_store.save_model("default", _model(limit=True), filename="case.xlsx", scenario_name="")
    assert client.get("/api/chain/runs").json() == {"runs": []} and client.get("/api/chain/runs/compare").status_code == 404
    run = _work(store, _model(limit=True))[1]["runName"]
    client.post("/api/chain/settings", json={"values": {"gapWarnPct": 0}})
    monkeypatch.setattr(queue_files, "_QUEUE_DIR", store / "queue")
    monkeypatch.setattr(run_queue, "_run_queue", [])

    class Direct:
        session_id = "default"

        async def _get(self, path: str, params: dict[str, Any]) -> Any:
            return client.get(path, params=params).json()

        async def _post(self, path: str, body: dict[str, Any]) -> Any:
            res = client.post(path, json=body)
            assert res.status_code == 200, res.text
            return res.json()

    async def follow(submitted: dict[str, Any], **_: Any) -> dict[str, Any]:
        assert submitted["queued"] and submitted["status"] == "queued"
        return {"status": "done", "jobId": submitted["id"], "runName": run}

    monkeypatch.setattr(server, "_client", Direct())
    monkeypatch.setattr(chain_tools, "follow_job", follow)

    async def go() -> None:
        assert [r["run"] for r in (await chain_tools.list_chain_runs())["runs"]] == [run]
        seen = await chain_tools.get_chain_run()
        assert seen["run"] == run and seen["thresholds"]["gapWarnPct"] == 0 and len(seen["warnings"]) >= 1
        done = await chain_tools.rerun_chain_st(run, chain_settings={"band": 0.5}, confirm=True)
        assert done["status"] == "done" and done["run"] == run

    asyncio.run(go())
    (item,) = run_queue._run_queue
    options = queue_files._read_queue_payload(item.payload_path).options
    assert options["chainSettings"]["band"] == 0.5 and options["chainRun"]["plan"] and item.summary["chain"]
    only_said = client.post("/api/chain/runs/st-again", json={"run": run, "apply": False}).json()
    assert not only_said["queued"] and len(run_queue._run_queue) == 1
    assert paths.SHEET not in model_store.load_full_model("default")
