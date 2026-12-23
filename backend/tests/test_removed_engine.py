"""Old projects and stored runs of the engine ``mago``, which Ragnarok no longer has.

They open as they were saved; a run stops and says why; nothing is switched to PyPSA without the user.
"""
from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.app.core.engines import available_backends
from backend.app.core.session import model_store, session_store
from backend.app.core.settings import run_settings
from backend.app.main import app
from backend.app.run.queue import queue as run_queue
from backend.app.run.store import run_store
from backend.pypsa.results import run_pypsa

SID = "old-engine"
SNAPS = [f"2030-01-01T0{h}:00:00" for h in range(4)]
SCENARIO = {"discountRate": 0.0, "carbonPrice": 0.0}
WINDOW: dict[str, Any] = {"snapshotStart": 0, "snapshotCount": 4, "snapshotWeight": 1}
RULES = [{"rule": "offer_at_cost", "values": None, "source": "assumed: Ragnarok's default"}]
PARAMETERS = [{"name": "price_cap", "value": 3000, "unit": "currency/MWh", "source": "ours"}]


def _model(**extra: Any) -> dict[str, list[dict[str, Any]]]:
    return {
        "snapshots": [{"snapshot": s} for s in SNAPS],
        "buses": [{"name": "b", "carrier": "AC"}],
        "carriers": [{"name": "gas"}, {"name": "AC"}],
        "loads": [{"name": "d", "bus": "b", "p_set": 50.0}],
        "generators": [{"name": "g", "bus": "b", "carrier": "gas", "p_nom": 100.0, "marginal_cost": 10.0}],
        "RAGNAROK_MarketRules": RULES,
        "RAGNAROK_MarketParameters": PARAMETERS,
        **extra,
    }


@pytest.fixture()
def client(tmp_path, monkeypatch) -> TestClient:
    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path / "session")
    monkeypatch.setattr(run_store, "RUNS_DIR", tmp_path / "runs")
    return TestClient(app)


@pytest.fixture()
def queued(monkeypatch) -> list[Any]:
    """What reaches the queue; nothing is solved."""
    sent: list[Any] = []

    class Item:
        id, status = "x", "queued"

    monkeypatch.setattr(run_queue, "_enqueue_payload", lambda payload: (sent.append(payload), (Item(), 1))[1])
    return sent


def _open_old_project() -> None:
    model_store.save_model(SID, _model(), filename="case")
    model_store.set_app_state(SID, {run_settings.SETTINGS_KEY: json.dumps({"backend": "mago", "discountRate": 0.0})})


def _engine() -> str:
    return json.loads(model_store.get_app_state(SID)[run_settings.SETTINGS_KEY])["backend"]


def test_only_pypsa_is_an_engine() -> None:
    assert [b["name"] for b in available_backends()] == ["pypsa"]


def test_an_old_project_opens_says_so_and_runs_only_after_the_user_sets_pypsa(client: TestClient, queued: list[Any]) -> None:
    _open_old_project()
    problems = client.get("/api/session/run-settings/problems", params={"session_id": SID}).json()["problems"]
    assert [p["setting"] for p in problems] == ["backend"] and "no longer part of Ragnarok" in problems[0]["reason"]

    run = {"sessionId": SID, "scenario": {}, "options": {}}
    refused = client.post("/api/queue", json=run)
    assert refused.status_code == 400 and problems[0]["reason"] in refused.json()["detail"]
    report = client.post("/api/validate", json=run).json()
    assert report["valid"] is False and report["errors"].count(problems[0]["reason"]) == 1
    assert _engine() == "mago" and not queued

    # Another setting can be written; the engine stays what it was.
    assert client.put("/api/session/run-settings", json={"sessionId": SID, "values": {"carbonPrice": 5}}).status_code == 200
    assert _engine() == "mago"
    assert client.put("/api/session/run-settings", json={"sessionId": SID, "values": {"backend": "mago"}}).status_code == 400

    assert client.put("/api/session/run-settings", json={"sessionId": SID, "values": {"backend": "pypsa"}}).status_code == 200
    assert client.get("/api/session/run-settings/problems", params={"session_id": SID}).json()["problems"] == []
    assert client.post("/api/queue", json=run).status_code == 200
    assert queued[0].options["backend"] == "pypsa"


def test_the_old_market_sheets_stay_in_the_project(client: TestClient) -> None:
    _open_old_project()
    client.put("/api/session/run-settings", json={"sessionId": SID, "values": {"backend": "pypsa"}})
    model = model_store.load_full_model(SID)
    assert model["RAGNAROK_MarketRules"] == RULES and model["RAGNAROK_MarketParameters"] == PARAMETERS


@pytest.mark.parametrize("named", ["mago", " MAGO "])
def test_an_old_workbook_whose_settings_sheet_names_the_engine_opens(client: TestClient, named: str) -> None:
    rows = [{"setting": "backend", "value": named}, {"setting": "carbonPrice", "value": 7}]
    model_store.save_model(SID, _model(RAGNAROK_RunSettings=rows), filename="case.xlsx")
    assert _engine() == "mago"


def test_a_queued_run_of_the_engine_is_refused_when_it_is_started_again(client: TestClient, tmp_path, monkeypatch) -> None:
    class Item:
        id, status, payload_path = "old", "done", tmp_path / "payload"

    from backend.app.core.session.payloads import RunPayload
    from backend.app.run.queue import routes

    Item.payload_path.write_text("{}")
    monkeypatch.setattr(run_queue, "_find_queue_item", lambda _id: Item)
    monkeypatch.setattr(routes, "_read_queue_payload",
                        lambda _p: RunPayload(model=_model(), scenario=SCENARIO, options={**WINDOW, "backend": "mago"}))
    reply = client.post("/api/queue/old/rerun")
    assert reply.status_code == 400 and "no longer part of Ragnarok" in reply.json()["detail"]
    assert Item.status == "done"


def test_a_stored_run_of_the_engine_opens(client: TestClient) -> None:
    """The run file is an ordinary one, with a ``mago`` block beside the usual results."""
    model = _model()
    result = {**run_pypsa(model, SCENARIO, dict(WINDOW)), "mago": {"totals": [{"kind": "unit", "name": "A", "revenue": 1.0}]}}
    name = run_store.store_run(model, SCENARIO, {**WINDOW, "backend": "mago"}, result)["name"]

    assert name in [r["name"] for r in client.get("/api/runs").json()["runs"]]
    stored = client.get(f"/api/runs/{name}")
    assert stored.status_code == 200, stored.text
    assert client.get(f"/api/runs/{name}/analytics").status_code == 200
    bundle = run_store.get_run(name)
    assert [r["g"] for r in bundle["result"]["outputs"]["series"]["generators-p"]] == pytest.approx([50.0] * 4)
    assert bundle["result"]["mago"]["totals"][0]["name"] == "A"
    assert bundle["model"]["RAGNAROK_MarketRules"] == RULES
