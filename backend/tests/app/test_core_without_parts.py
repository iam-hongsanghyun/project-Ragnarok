"""``backend/app`` runs when no part has registered: run settings, health and stored runs are asked for, never imported."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.app.composites import stored_run
from backend.app.composites.routes import get_plant_results
from backend.app.hook_registry import module_hooks as mh
from backend.app.project_settings import run_settings
from backend.paths import REPO_ROOT

#: Runs in a process of its own, where the scan finds the folder ``app`` only and no part was imported before.
ALONE = """
import sys
import backend.paths
backend.paths.PART_FOLDERS = ("app",)

from fastapi import FastAPI
from fastapi.testclient import TestClient
from backend.app.hook_registry import module_hooks as mh
from backend.app.project_settings import dates, limits
from backend.app.retirement_view import routes as retirement
from backend.app.server import routes as server
from backend.app.session import model_store

settings = [{"setting": "carbonPrice", "value": 7}]
model = {"buses": [{"name": "b"}], "snapshots": [{"snapshot": "2030-01-01T00:00"}], "generators": [{"name": "g", "bus": "b", "p_nom": 5}]}
model_store.save_model("alone", {**model, "RAGNAROK_RunSettings": settings}, filename="a.xlsx")
assert model_store.load_full_model("alone")["RAGNAROK_RunSettings"] == settings
model_store.merge_static_model("alone", {"RAGNAROK_RunSettings": [*settings, *settings]})
assert model_store.load_full_model("alone")["RAGNAROK_RunSettings"] == [*settings, *settings]
state = {"ragnarok:session:controls": '{"snapshotStart": 0, "snapshotEnd": 1}'}
model_store.set_app_state("alone", state)
model_store.save_model("alone", model, filename="b.xlsx")
assert model_store.get_app_state("alone") == state

assert dates.format_of(state) == "auto"
assert limits.of_session("alone", "limitResultRows") is None

app = FastAPI()
app.include_router(server.router)
app.include_router(retirement.router)
client = TestClient(app)
assert list(client.get("/api/health").json()["checks"]) == ["store", "solver", "disk", "version"]
assert client.post("/api/retirement/units", json={"sessionId": "alone"}).status_code == 200

assert mh.diagnostics() == []
parts = ("backend.run.scenarios", "backend.run.queue", "backend.results", "backend.plugins")
assert not [m for m in sys.modules if m.startswith(parts)]
"""


def test_the_core_starts_and_works_with_nothing_registered(tmp_path: Path) -> None:
    done = subprocess.run([sys.executable, "-X", "utf8", "-c", ALONE], cwd=REPO_ROOT, capture_output=True, encoding="utf-8",
                          env={**os.environ, "RAGNAROK_DATA_DIR": str(tmp_path)})
    assert done.returncode == 0, done.stderr


def test_the_parts_register_what_the_core_asks_for() -> None:
    model = {"RAGNAROK_RunSettings": [{"setting": "carbonPrice", "value": 7}], "buses": []}
    rest, values = run_settings.reader().split_from_model(model)
    assert rest == {"buses": []} and values == {"carbonPrice": 7}
    assert [h.hook_id for h in mh.hooks("health")] == ["runs", "queue", "plugins"]


def test_health_shows_the_blocks_of_the_parts_in_their_order() -> None:
    from backend.app.main import app

    client = TestClient(app)
    names = ["store", "runs", "queue", "plugins", "solver", "disk", "version"]
    assert list(client.get("/api/health").json()["checks"]) == names
    with mh.isolated():
        mh.register("health", "b", lambda: ("second", {"n": 2}, True), module="m", order=2)
        mh.register("health", "a", lambda: ("first", {"n": 1}, False), module="m", order=1)
        said = client.get("/api/health").json()
    assert list(said["checks"]) == ["store", "first", "second", "solver", "disk", "version"]
    assert "second" in said["problems"] and "first" not in said["problems"]


def test_the_results_of_a_plant_open_the_run_the_part_gives(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[str] = []

    def opener(name: str) -> dict[str, Any] | None:
        asked.append(name)
        return None

    for registered in (opener, None):
        monkeypatch.setattr(stored_run, "_opener", registered)
        with pytest.raises(HTTPException) as refused:
            get_plant_results("r1", None, None, True, None)
        assert refused.value.status_code == 404
    assert asked == ["r1"]
