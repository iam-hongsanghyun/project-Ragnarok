"""No window and no block length of the app's own: a run or a chain that rolls or samples states them, or is refused by name."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.session import model_store, session_store
from backend.run.engine.results import run_pypsa

SID = "windows-stated"
HOURS = ("2030-01-01T00:00:00", "2030-01-01T01:00:00")
MODEL: dict[str, Any] = {
    "buses": [{"name": "b"}], "snapshots": [{"snapshot": t} for t in HOURS], "loads": [{"name": "l", "bus": "b", "p_set": 5.0}],
    "generators": [{"name": "g", "bus": "b", "p_nom": 10.0, "marginal_cost": 20.0}],
}
ALL = {"snapshotStart": 0, "snapshotCount": 2, "snapshotWeight": 1.0}
SCENARIO = {"label": "case", "carbonPrice": 0, "discountRate": 0.05, "constraints": []}


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> TestClient:
    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path / "session")
    model_store.save_model(SID, MODEL, filename="case.xlsx", scenario_name="")
    return TestClient(app)


def _dry_run(client: TestClient, **options: Any) -> Any:
    return client.post("/api/queue", json={"sessionId": SID, "scenario": SCENARIO, "options": {**ALL, **options, "dryRun": True}})


def test_sampling_switched_on_without_its_values_is_refused_by_name(client: TestClient) -> None:
    said = _dry_run(client, samplingConfig={"enabled": True})
    assert said.status_code == 400
    for key in ("mode", "blockSize"):
        assert f"samplingConfig.{key}" in said.json()["detail"]
    checked = client.post("/api/validate", json={"sessionId": SID, "scenario": SCENARIO, "options": {**ALL, "samplingConfig": {"enabled": True, "mode": "count", "blockSize": 1}}})
    assert any("samplingConfig.blockCount" in e for e in checked.json()["errors"])


def test_sampling_with_its_values_runs() -> None:
    result = run_pypsa(MODEL, SCENARIO, {**ALL, "samplingConfig": {"enabled": True, "mode": "count", "blockSize": 1, "blockCount": 1}})
    assert result["runMeta"]["sampling"]["sampledSnapshots"] == 1


def test_rolling_switched_on_without_its_window_names_it_once(client: TestClient) -> None:
    said = client.post("/api/validate", json={"sessionId": SID, "scenario": SCENARIO, "options": {**ALL, "rollingConfig": {"enabled": True}}}).json()["errors"]
    about = [e for e in said if "window" in e.lower() or e.startswith("Rolling")]
    assert len(about) == 2 and all("is not given" in e for e in about), said


def test_a_chain_without_a_window_is_refused_by_name(client: TestClient) -> None:
    shown = client.post("/api/chain/preview", json={"sessionId": SID, "scenario": SCENARIO, "options": ALL}).json()
    assert shown["canRun"] is False
    sent = _dry_run(client, chainRun=True)
    assert sent.status_code == 400
    for said in (str(shown["problem"]), sent.json()["detail"]):
        assert "windowHours" in said and "overlapHours" in said and "chain page" in said


def test_a_chain_with_its_window_may_run(client: TestClient) -> None:
    rolling = {"rollingConfig": {"enabled": True, "horizonHours": 1, "overlapHours": 0}, "chainSettings": {"stepHours": 1}}
    shown = client.post("/api/chain/preview", json={"sessionId": SID, "scenario": SCENARIO, "options": {**ALL, **rolling}}).json()
    assert shown["canRun"] is True, shown["problem"]
    assert _dry_run(client, chainRun=True, **rolling).status_code == 200
