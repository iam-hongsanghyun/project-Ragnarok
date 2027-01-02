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
from backend.app.setting_defaults import run_settings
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

#: The same, but the folders ``backend/market`` and ``backend/structure`` are not there: the stages of ``structure`` use the market. ``model`` is 1 bus, 1 generator at 20 per MWh, 1 load of 50 MW and 24 hours.
NO_MARKET = """
import sys
from importlib.machinery import PathFinder


class Without(PathFinder):
    @classmethod
    def find_spec(cls, name, path=None, target=None):
        return None if (name + ".").startswith(("backend.market.", "backend.structure.")) else PathFinder.find_spec(name, path, target)


sys.meta_path[:] = [Without if f is PathFinder else f for f in sys.meta_path]

from fastapi.testclient import TestClient
from backend.app.hook_registry import module_hooks as mh
from backend.app.main import app
from backend.run.engine.results import run_pypsa

assert mh.diagnostics() == []
snaps = [f"2030-01-01T{h:02d}:00" for h in range(24)]
model = {"snapshots": [{"snapshot": s} for s in snaps], "buses": [{"name": "b"}], "carriers": [{"name": "gas"}],
         "generators": [{"name": "g", "bus": "b", "carrier": "gas", "p_nom": 100, "marginal_cost": 20}], "loads": [{"name": "l", "bus": "b", "p_set": 50}]}
result = run_pypsa(model, {"discountRate": 0.05}, {"snapshotStart": 0, "snapshotCount": 24, "snapshotWeight": 1})
assert abs(sum(r["g"] for r in result["outputs"]["series"]["generators-p"]) - 50 * 24) < 1e-6
assert abs(sum(r["value"] for r in result["costBreakdown"]) - 50 * 24 * 20) < 1e-6
client = TestClient(app)
assert client.get("/api/health").status_code == 200
assert client.get("/api/chain/runs").status_code == 404

import asyncio
import httpx
from backend.mcp import server
from backend.mcp.client import Config, RagnarokClient
from backend.mcp.tools.run import queue
from backend.app.session import model_store

model_store.save_model("no-market", model, filename="a.xlsx")
server._client = RagnarokClient(Config("http://test", "no-market", 30.0), transport=httpx.ASGITransport(app=app))
options = {"snapshotStart": 0, "snapshotCount": 24, "snapshotWeight": 1, "dryRun": True}
assert asyncio.run(queue.submit_solve(scenario={"discountRate": 0.05}, options=options, confirm=True))["status"] == "checked"
assert not [m for m in sys.modules if m.startswith(("backend.market", "backend.structure"))]
"""


#: Functions that others once needed while their files loaded, and one whose routes ``app/main.py`` takes by name: the rest loads without them.
NO_FUNCTIONS = """
import sys
from importlib.machinery import PathFinder

GONE = ("backend.market.market.capacity.", "backend.results.analysis.company.", "backend.run.flow.")


class Without(PathFinder):
    @classmethod
    def find_spec(cls, name, path=None, target=None):
        return None if (name + ".").startswith(GONE) else PathFinder.find_spec(name, path, target)


sys.meta_path[:] = [Without if f is PathFinder else f for f in sys.meta_path]

from backend.app.hook_registry import module_hooks as mh
from backend.app.main import app

# The folders are only hidden, so the scan still finds their own hooks.py and reports them; nothing else may be reported.
own = tuple(f"No module named '{name[:-1]}" for name in GONE)
failed = {d["module"] for d in mh.diagnostics() if any(o in d["error"] for o in own)}
assert failed <= {"market/capacity", "analysis/company", "run/flow", "flow"}, mh.diagnostics()
assert len(failed) == len(mh.diagnostics()), mh.diagnostics()
"""


@pytest.mark.parametrize("code", [ALONE, NO_MARKET, NO_FUNCTIONS], ids=["nothing registered", "no market and no structure folder", "one function is gone"])
def test_the_core_starts_and_works_with_nothing_registered(tmp_path: Path, code: str) -> None:
    done = subprocess.run([sys.executable, "-X", "utf8", "-c", code], cwd=REPO_ROOT, capture_output=True, encoding="utf-8",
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
