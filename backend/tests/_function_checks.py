"""The model and the way into the app of the function checks of results, tools and Flow (docs/plan-values-cleanup.md).

One bus, one generator, one load, 24 hours. The unit ``g`` (40 MW, 10 per MWh, of the company ``me``) serves 30 MW in the first 12 hours, where the
price is its own cost, and falls short of 50 MW in the last 12, where the price is that of unserved load.
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.app import main
from backend.app.session import model_store, session_store
from backend.run.engine.results import run_pypsa
from backend.run.queue import files as queue_files
from backend.run.queue import queue as run_queue
from backend.run.scenarios import run_settings

SID = "checks"
HOURS = [f"2030-01-01 {h:02d}:00:00" for h in range(24)]
LOAD = [30.0] * 12 + [50.0] * 12
SIZE, COST, LOST = 40.0, 10.0, 100.0  # MW, currency/MWh, currency/MWh of unserved load
OUTPUT = [min(mw, SIZE) for mw in LOAD]
PRICE = [COST] * 12 + [LOST] * 12
SHORT = {"loadShedding": True, "loadSheddingCost": LOST}


def small(weight: float = 1.0, **generator: Any) -> dict[str, Any]:
    """The model. ``weight``: hours that each snapshot stands for in the costs; 365 makes the 24 snapshots the year."""
    return {
        "buses": [{"name": "b"}], "carriers": [{"name": "gas"}], "loads": [{"name": "l", "bus": "b"}],
        "snapshots": [{"snapshot": h, "objective": weight, "generators": weight, "stores": 1.0} for h in HOURS],
        "loads-p_set": [{"snapshot": h, "l": mw} for h, mw in zip(HOURS, LOAD)],
        "generators": [{"name": "g", "bus": "b", "carrier": "gas", "owner": "me", "p_nom": SIZE, "marginal_cost": COST, **generator}],
        "RAGNAROK_Schema": [{"ragnarok_schema_version": 4}],
    }


class Project:
    """A project of the app in a folder of the test: what a run or a dry run of it answers, and the result of the run that was queued."""

    def __init__(self, folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(session_store, "SESSION_DIR", folder / "session")
        monkeypatch.setattr(queue_files, "_QUEUE_DIR", folder / "queue")
        monkeypatch.setattr(run_queue, "_enqueue_payload", self._queued)
        self.client, self.sent = TestClient(main.app), []

    def _queued(self, payload: Any) -> Any:
        self.sent.append(payload)
        return SimpleNamespace(id=str(len(self.sent)), status="queued"), 1

    def open(self, model: dict[str, Any], **settings: Any) -> None:
        """Open a project with this model and these project settings."""
        model_store.save_model(SID, model, filename="checks")
        model_store.set_app_state(SID, run_settings.apply({}, {**SHORT, **settings}, labels=HOURS), replace=True)

    def submit(self, **options: Any) -> Any:
        return self.client.post("/api/queue", json={"sessionId": SID, "options": options})

    def refusal(self, **options: Any) -> str:
        """The message that refuses a run, which has to be that of a dry run too, before anything is queued."""
        run, dry = self.submit(**options), self.submit(**options, dryRun=True)
        assert (run.status_code, dry.status_code) == (400, 400), (run.text, dry.text)
        assert run.json()["detail"] == dry.json()["detail"] and self.sent == []
        return str(run.json()["detail"])

    def solve(self, model: dict[str, Any], options: dict[str, Any], **settings: Any) -> dict[str, Any]:
        """The result of the run the app would solve: submitted as any other, taken from the queue and solved here."""
        self.open(model, **settings)
        answer = self.submit(**options)
        assert answer.status_code == 200, answer.text
        payload = self.sent.pop()
        return run_pypsa(payload.model, payload.scenario, payload.options)
