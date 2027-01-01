"""A dry run in the queue: the problem the run would solve is built, with the project's settings, and not solved."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.app import main
from backend.app.session import model_store, session_store
from backend.run.queue import files as queue_files
from backend.run.queue import queue as run_queue
from backend.run.queue import routes as queue_routes
from backend.run.scenarios import run_settings as rs

SID = "dry"
HOURS = [f"2030-01-01 {h:02d}:00:00" for h in range(4)]


def grid() -> dict[str, list[dict[str, Any]]]:
    return {
        "snapshots": [{"snapshot": s} for s in HOURS],
        "carriers": [{"name": "gas"}, {"name": "coal"}, {"name": "AC"}],
        "buses": [{"name": "A", "carrier": "AC", "v_nom": 100}, {"name": "B", "carrier": "AC", "v_nom": 100}],
        "lines": [{"name": "L1", "bus0": "A", "bus1": "B", "x": 0.1, "r": 0.01, "s_nom": 100}],
        "generators": [
            {"name": "g1", "bus": "A", "carrier": "gas", "p_nom": 200, "marginal_cost": 50},
            {"name": "g2", "bus": "A", "carrier": "coal", "p_nom": 200, "marginal_cost": 20},
        ],
        "loads": [{"name": "d", "bus": "B", "p_set": 50}],
    }


def store(controls: dict[str, Any], model: dict[str, Any] | None = None) -> None:
    model_store.save_model(SID, model or grid(), filename="dry")
    model_store.set_app_state(SID, {rs.CONTROLS_KEY: json.dumps(controls)})


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path / "session")
    monkeypatch.setattr(queue_files, "_QUEUE_DIR", tmp_path / "queue")
    monkeypatch.setenv("RAGNAROK_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(run_queue, "_enqueue_payload", _never)
    run_queue._run_queue.clear()
    return TestClient(main.app)


def _never(_payload: Any) -> Any:
    raise AssertionError("a dry run was put in the queue")


def submit(client: TestClient, **body: Any) -> Any:
    return client.post("/api/queue", json={"sessionId": SID, **body})


def test_a_dry_run_builds_the_problem_and_solves_nothing(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from linopy import Model

    monkeypatch.setattr(Model, "solve", lambda *_a, **_k: pytest.fail("a dry run was solved"))
    store({"dryRun": True, "snapshotStart": 0, "snapshotEnd": 3})
    out = submit(client).json()
    assert (out["id"], out["status"], out["dryRun"]) == (None, "checked", True)
    assert "not solved" in out["message"]
    assert out["built"]["snapshots"] == 3 and out["built"]["components"]["generators"] == 2
    assert out["built"]["variables"] > 0 and out["built"]["constraints"] > 0
    assert queue_routes.get_queue()["jobs"] == []
    # the same with the modes that solve in another way
    for options in (
        {"securityConstrainedConfig": {"enabled": True}},
        {"rollingConfig": {"enabled": True, "horizonSnapshots": 2, "overlapSnapshots": 0}},
        {"twoStage": True},
        {"mgaConfig": {"enabled": True, "slack": 0.05}},
    ):
        got = submit(client, options=options)
        assert got.status_code == 200 and got.json()["built"]["variables"] > 0, (options, got.text)
    for options in ({"powerFlowConfig": {"enabled": True}}, {"contingencyConfig": {"enabled": True}}, {"marketSimConfig": {"enabled": True}}):
        got = submit(client, options=options)
        assert got.status_code == 200 and got.json()["built"]["variables"] is None, (options, got.text)


def test_a_dry_run_gives_the_reason_the_run_would_fail_for(client: TestClient) -> None:
    store({"dryRun": True})
    got = submit(client, options={"contingencyConfig": {"enabled": True}, "powerFlowConfig": {"enabled": True}})
    assert got.status_code == 400
    # found only when the network is built
    model = grid()
    model["storage_units"] = [{"name": "s", "bus": "A", "p_nom": 10, "max_hours": 4, "cyclic_state_of_charge": True}]
    store({"dryRun": True, "rollingConfig": {"enabled": True, "horizonSnapshots": 2, "overlapSnapshots": 0}}, model)
    got = submit(client)
    assert got.status_code == 400 and got.json()["detail"].startswith("Dry run:") and "cyclic" in got.json()["detail"]


def test_a_chain_builds_its_first_stage(client: TestClient) -> None:
    store({"dryRun": True})
    got = submit(client, options={"chainRun": True, "enableLoadShedding": True, "rollingConfig": {"horizonHours": 2, "overlapHours": 0}})
    assert got.status_code == 200, got.text
    assert got.json()["built"]["variables"] > 0 and "first stage" in got.json()["message"]


def test_dry_run_false_from_the_submitter_wins(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[Any] = []
    item = type("Item", (), {"id": "1", "status": "queued"})()
    monkeypatch.setattr(run_queue, "_enqueue_payload", lambda p: (sent.append(p), (item, 1))[1])
    store({"dryRun": True})
    assert submit(client, options={"dryRun": False}).json()["status"] == "queued"
    assert len(sent) == 1


def test_an_agent_is_told_that_nothing_was_solved(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio

    import httpx

    from backend.mcp import server
    from backend.mcp.client import Config, RagnarokClient
    from backend.mcp.tools.run.queue import submit_solve

    monkeypatch.setattr(server, "_client", RagnarokClient(Config(api_base="http://x", session_id=SID, timeout=30), transport=httpx.ASGITransport(app=main.app)))
    store({"dryRun": True})
    for staged in (False, True):
        out = asyncio.run(submit_solve(confirm=True, staged=staged))
        assert out["status"] == "checked" and "not solved" in out["message"] and out["built"]["snapshots"] == 4
