"""The run window belongs to its model: another project's model does not inherit it."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.app import main
from backend.app.session import model_store, session_store
from backend.app.session.payloads import RunPayload
from backend.app.session.timeseries import snapshot_labels
from backend.results.results.history import run_store
from backend.run.queue import queue as run_queue
from backend.run.queue import routes as queue_routes
from backend.run.scenarios import run_settings

SID = "window"


def model(start: int, n: int = 4) -> dict[str, list[dict[str, Any]]]:
    hours = [f"20{start}-01-01T{h:02d}:00:00" for h in range(n)]
    return {
        "snapshots": [{"snapshot": s} for s in hours],
        "buses": [{"name": "A"}],
        "generators": [{"name": "g", "bus": "A", "p_nom": 100, "marginal_cost": 10}],
        "loads": [{"name": "l", "bus": "A", "p_set": 50}],
    }


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path / "sessions")
    http = TestClient(main.app)
    put(http, model(30), "first.xlsx")
    state = run_settings.apply({}, {"windowStart": "2030-01-01T01:00:00", "windowEnd": "2030-01-01T02:00:00", "carbonPrice": 7},
                               labels=snapshot_labels(model(30)), step_hours=1, filename="first.xlsx")
    model_store.set_app_state(SID, state)
    assert window() == (1, 3)
    return http


def put(http: TestClient, body: dict[str, Any], filename: str) -> None:
    got = http.post("/api/session/model", json={"model": body, "sessionId": SID, "filename": filename})
    assert got.status_code == 200, got.text


def window() -> tuple[int, int] | None:
    """The window a run of the session would get (``None`` = the whole model)."""
    options = run_settings.payload_defaults(model_store.get_app_state(SID))[1]
    found = [options.get(k) for k in ("snapshotStart", "snapshotEnd", "snapshotCount")]
    return None if found == [None] * 3 else (found[0], found[1])


def test_another_project_opens_with_its_whole_window_and_the_other_settings_stay(client: TestClient) -> None:
    put(client, model(31, 6), "second.xlsx")
    assert window() is None
    controls = json.loads(model_store.get_app_state(SID)[run_settings.CONTROLS_KEY])
    assert controls["carbonPrice"] == 7
    put(client, model(30), "first.xlsx")
    assert window() is None


def test_an_edit_of_the_same_project_keeps_a_window_that_fits(client: TestClient) -> None:
    edited = model(30)
    edited["buses"].append({"name": "B"})
    model_store.resave_model(SID, edited)
    assert window() == (1, 3)
    model_store.resave_model(SID, model(30, 2))
    assert window() is None


def test_a_model_saved_without_a_name_is_judged_by_its_snapshots(client: TestClient) -> None:
    put(client, model(30), "")
    assert window() == (1, 3)
    put(client, model(32), "")
    assert window() is None


def test_a_model_with_its_own_window_keeps_it(client: TestClient) -> None:
    from backend.app.project_settings import app_state

    own = {**model(31, 6), app_state.SHEET: app_state.to_rows(
        {run_settings.CONTROLS_KEY: json.dumps({"snapshotStart": 2, "snapshotEnd": 5, "filename": "x"})})}
    put(client, own, "second.xlsx")
    assert window() == (2, 5)


def test_promoting_a_run_of_another_project(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(run_store, "get_run_model", lambda name: {"model": model(31, 6), "filename": "second.xlsx", "options": {}, "scenario": {}})
    assert client.post("/api/runs/r/promote", json={"sessionId": SID}).status_code == 200
    assert window() is None


def test_importing_a_queued_model_of_another_project(client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class Item:
        payload_path = tmp_path / "p.json"
        label = "second.xlsx"

    Item.payload_path.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(run_queue, "_find_queue_item", lambda _id: Item)
    monkeypatch.setattr(queue_routes, "_read_queue_payload", lambda _p: RunPayload(model=model(31, 6), options={}, scenario={}))
    assert client.post("/api/queue/q1/import", params={"session_id": SID}).status_code == 200
    assert window() is None
