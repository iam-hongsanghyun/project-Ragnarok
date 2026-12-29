"""Settings -> Thresholds (:mod:`backend.app.project_settings.thresholds`): the screen has the same ones, they are saved in the project and reach a run."""
from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app.project_settings import thresholds
from backend.app.session import model_store, session_store
from backend.app.session.payloads import RunPayload
from backend.paths import REPO_ROOT

SID = "default"


def test_the_screen_has_the_same_thresholds() -> None:
    ts = (REPO_ROOT / "frontend/Ragnarok_default/src/app/project_settings/logic/thresholds.ts").read_text(encoding="utf-8")
    screen = {k: (label, float(start)) for k, label, start in re.findall(r"key: '(\w+)', label: '([^']+)'.*?start: ([\d.e-]+)", ts)}
    assert screen == {k: (v[0], v[2]) for k, v in thresholds.THRESHOLDS.items()}


def test_a_threshold_is_saved_and_reaches_the_check_and_the_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path / "session")
    from backend.app.main import app
    from backend.run.queue.submit import _resolve_payload_model

    model_store.save_model(SID, {"buses": [{"name": "b"}], "generators": [{"name": "g", "bus": "b", "p_nom": 5000}], "snapshots": [{"snapshot": "2030-01-01"}]})
    client = TestClient(app)

    def large() -> bool:
        return any("generators.p_nom: above" in f["message"] for f in client.post("/api/model-check", json={"sessionId": SID}).json()["findings"])

    def of_run(key: str) -> float:
        return thresholds.of_run(_resolve_payload_model(RunPayload(sessionId=SID, scenario={}, options={})).options, key)

    assert not large() and of_run("thresholdCongestedPct") == 80
    r = client.put("/api/session/run-settings", json={"sessionId": SID, "values": {"thresholdValueMax": 1000, "thresholdCongestedPct": 95}})
    assert r.status_code == 200, r.text
    assert large() and of_run("thresholdCongestedPct") == 95
