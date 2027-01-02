"""A name that a block of a run's options or scenario does not have is refused, by every way in; what the app and the screen write passes."""
from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.project_settings import limits
from backend.app.session import model_store, session_store
from backend.app.setting_defaults.thresholds import THRESHOLDS
from backend.mcp import server
from backend.mcp.client import Config, RagnarokAPIError, RagnarokClient
from backend.mcp.tools.run import queue
from backend.run.queue.options.guards import run_input_problems
from backend.run.scenarios import presets

client = TestClient(app)
MODEL: dict[str, Any] = {
    "snapshots": [{"snapshot": "2030-01-01 00:00"}], "buses": [{"name": "b"}], "RAGNAROK_Schema": [{"ragnarok_schema_version": 5}],
    "generators": [{"name": "g", "bus": "b", "carrier": "gas", "p_nom": 100, "marginal_cost": 10}], "loads": [{"name": "l", "bus": "b", "p_set": 50}],
}


@pytest.fixture
def session(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[str]:
    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path / "session")
    sid = "test-unknown-names"
    model_store.save_model(sid, MODEL, filename="names.xlsx")
    yield sid
    model_store.clear(sid)


def _errors(options: dict[str, Any], scenario: dict[str, Any] | None = None) -> list[str]:
    return client.post("/api/validate", json={"model": MODEL, "scenario": scenario or {}, "options": options}).json()["errors"]


def test_a_block_names_what_it_does_not_have_switched_on_or_not() -> None:
    errors = _errors({"reserveConfig": {"enabled": True, "requirementType": "fixed", "requirementMw": 5, "shortfalPrice": 9}, "rollingConfig": {"enabled": False, "horizn": 4}},
                     {"carbonPrise": 5})
    for start, fields in (("reserveConfig has no field shortfalPrice.", "shortfallPrice"), ("rollingConfig has no field horizn.", "horizonHours"), ("scenario has no field carbonPrise.", "carbonPrice")):
        said = next(e for e in errors if e.startswith(start))
        assert "Its fields: " in said and fields in said


def test_the_row_of_a_list_in_a_block() -> None:
    errors = _errors({"reserveConfig": {"enabled": False, "products": [{"name": "up", "regions": [{"region": "a", "fracton": 0.1}]}]}})
    assert any(e.startswith("reserveConfig.products[0].regions[0] has no field fracton. ") for e in errors)


def test_a_chain_names_the_wrong_field_of_a_stage_and_a_setting() -> None:
    chain = {"version": 1, "stages": [{"id": "MT", "kind": "dispatch", "setings": {}}, {"id": "ST", "kind": "rolling"}], "links": []}
    said = client.post("/api/queue", json={"model": MODEL, "scenario": {}, "options": {"chainRun": chain}})
    assert said.status_code == 400 and "chainRun.stages[0] has no field setings" in said.json()["detail"]
    said = client.post("/api/queue", json={"model": MODEL, "scenario": {}, "options": {"chainStage": {"kind": "dispatch", "knd": 1}}})
    assert said.status_code == 400 and "chainStage has no field knd" in said.json()["detail"]


def test_over_mcp(session: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RAGNAROK_MCP_AUTONOMY", "auto")
    monkeypatch.setattr(server, "_client", RagnarokClient(Config("http://test", session, 30.0), transport=httpx.ASGITransport(app=app)))
    with pytest.raises(RagnarokAPIError, match="rollingConfig has no field horizn"):
        asyncio.run(queue.submit_solve(scenario={}, options={"rollingConfig": {"horizn": 4}}, confirm=True))


def test_what_the_screen_sends_passes() -> None:
    """Every block that the screen sends, with a row in each list; names that only the user knows are not looked into."""
    preset = presets.build_scenario_preset({"id": "s", "label": "s", "snapshotStart": 0, "snapshotEnd": 1, "snapshotWeight": 1, "carbonPrice": 0, "discountRate": 0.05,
                                            "carbonPriceSchedule": [], "constraints": [], "modelOverrides": [], "forceLp": False, "enableLoadShedding": False, "loadSheddingCost": None, "notes": ""})
    body = presets.build_run_payload(preset, {**presets.UI_RUN_DEFAULTS, "filename": "m.xlsx", "scenarioLabel": "s"}, [
        {"id": "gen(gas) <= 100", "lhs": [{"coef": 1, "kind": "gen", "carrier": "gas", "column": "carrier", "values": ["gas"]}], "sense": "<=", "rhs": [{"coef": 100, "kind": "const"}]}])
    options = body["options"]
    options["reserveConfig"]["carrierErrors"] = {"my carrier": 0.1}
    options["transmissionLosses"] = {"mode": "secants", "atol": 1}
    options["networkConfig"] = {"xTol": 1e-6, "slackWeights": "p_set", "kmeansSeed": 42}
    options["limits"], options["thresholds"] = dict.fromkeys(limits.every(), 5), {key: row[2] for key, row in THRESHOLDS.items()}
    options["solverOptions"] = {"my_option": 1}
    assert [p for p in run_input_problems(MODEL, body["scenario"], options) if "has no field" in p or "unknown option" in p] == []


def test_what_older_versions_wrote_is_dropped_when_the_project_is_opened(session: str) -> None:
    old = {"rollingConfig": {"enabled": False, "horizonSnapshots": 4, "stepPolicy": "x", "preserveTerminalState": True, "selectedWindow": 1},
           "pathwayConfig": {"enabled": False, "periods": [], "overridePolicy": "x"}}
    model_store.save_model(session, {**MODEL, "RAGNAROK_Scenarios": [{"id": "s", "label": "s", "json": json.dumps({**old, "mine": 1})}]}, filename="names.xlsx")
    model_store.set_app_state(session, {"ragnarok:session:controls": json.dumps({**old, "scenario": old, "stepPolicy": "kept"})})
    controls = json.loads(model_store.get_app_state(session)["ragnarok:session:controls"])
    new = {"rollingConfig": {"enabled": False, "horizonSnapshots": 4}, "pathwayConfig": {"enabled": False, "periods": []}}
    assert controls == {**new, "scenario": new, "stepPolicy": "kept"}
    assert json.loads(model_store.load_full_model(session)["RAGNAROK_Scenarios"][0]["json"]) == {**new, "mine": 1}
