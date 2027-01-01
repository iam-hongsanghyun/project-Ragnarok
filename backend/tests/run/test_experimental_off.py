"""With the switch of the experimental functions off there is no way round it: not a sheet that is in the model already, and not a route of the app."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from backend import experimental
from backend.app.main import app
from backend.app.session import model_store, session_store
from backend.mcp import client as mcp_client
from backend.mcp import server as mcp_server

SID = "switch-off"
MODEL: dict[str, Any] = {
    "buses": [{"name": "b"}], "carriers": [{"name": "gas"}], "snapshots": [{"snapshot": "2030-01-01T00:00:00"}], "loads": [{"name": "l", "bus": "b", "p_set": 5.0}],
    "generators": [{"name": "g", "bus": "b", "carrier": "gas", "p_nom": 10.0, "marginal_cost": 20.0, "efficiency": 0.5}],
}
FUEL = {"RAGNAROK_FuelPrices": [{"snapshot": "2030-01-01T00:00:00", "gas": 30.0}]}
# What a project may hold without the switch: a sheet without rows, one that says it is off, a reserve, a CO2 cap and a carbon price.
PLAIN = {"RAGNAROK_Pollutants": [], "RAGNAROK_Abatement": [{"carrier": "", "pollutant": None}], "RAGNAROK_Rolling": [{"enabled": False, "horizonSnapshots": 24}]}
SCENARIO = {"label": "case", "carbonPrice": 10, "discountRate": 0.05, "constraints": [{"id": "c", "enabled": True, "metric": "co2_cap", "value": 9, "unit": "tCO2/MWh"}]}
OPTIONS = {"snapshotStart": 0, "snapshotCount": 1, "snapshotWeight": 1.0, "dryRun": True, "reserveConfig": {"enabled": True, "requirementType": "fixed", "requirementMw": 1}}
ROUTE = ("/api/fuel-costs/price/set", {"carrier": "gas", "price": 30.0, "unit": "MWh_th"})


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> TestClient:
    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path / "session")
    return TestClient(app)


def _store(sheets: dict[str, Any], on: bool) -> None:
    model_store.save_model(SID, {**MODEL, **sheets}, filename="case.xlsx", scenario_name="")
    _switch(on)


def _switch(on: bool) -> None:
    model_store.set_app_state(SID, {experimental.SETTINGS_KEY: json.dumps({"showExperimental": on})}, replace=False)


def _ask(client: TestClient, path: str) -> Any:
    return client.post(path, json={"sessionId": SID, "scenario": SCENARIO, "options": OPTIONS})


def test_a_sheet_of_an_experimental_function_refuses_the_run_while_the_switch_is_off(client: TestClient) -> None:
    _store(FUEL, on=False)
    sent = _ask(client, "/api/queue")
    assert sent.status_code == 400
    exported = client.post("/api/optimise/export-lp", json={"sessionId": SID, "scenario": SCENARIO, "options": OPTIONS, "path": "case.lp"})
    assert exported.status_code == 400
    for said in (sent.json()["detail"], exported.json()["detail"], *_ask(client, "/api/validate").json()["errors"][:1]):
        for words in ("Fuel costs and fuel contracts", "sheet RAGNAROK_FuelPrices", "Settings > Project defaults > Experimental", "remove the rows"):
            assert words in said, said


def test_the_same_run_starts_while_the_switch_is_on(client: TestClient) -> None:
    _store(FUEL, on=True)
    answer = _ask(client, "/api/queue")
    assert answer.status_code == 200, answer.text


def test_inputs_that_are_not_experimental_run_with_the_switch_off(client: TestClient) -> None:
    _store(PLAIN, on=False)
    answer = _ask(client, "/api/queue")
    assert answer.status_code == 200, answer.text


def test_a_route_of_an_experimental_function_follows_the_switch(client: TestClient) -> None:
    """Refused through the one check of the app; reading stays. The MCP tool gives the same answer before it asks the app."""
    _store({}, on=False)
    path, body = ROUTE
    said = client.post(path, json={"sessionId": SID, **body})
    assert said.status_code == 400 and said.json()["detail"].startswith("Fuel costs and fuel contracts is an experimental function"), said.text
    assert client.get("/api/fuel-costs/inputs", params={"session_id": SID}).status_code == 200
    _switch(True)
    assert client.post(path, json={"sessionId": SID, **body}).status_code == 200


def test_the_mcp_answer_names_the_sheet(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    _store(FUEL, on=False)
    desk = mcp_client.RagnarokClient(mcp_client.Config(api_base="http://test", session_id=SID, timeout=30.0), transport=httpx.ASGITransport(app=app))
    monkeypatch.setattr(mcp_server, "_client", desk)
    try:
        answer = str(asyncio.run(mcp_server.mcp._tool_manager.call_tool("submit_solve", {"options": {"dryRun": True}, "confirm": True})))
    except Exception as exc:  # noqa: BLE001 - a refusal may reach the caller as an error of the tool
        answer = str(exc)
    assert "sheet RAGNAROK_FuelPrices" in answer, answer


def test_every_route_in_the_register_is_a_route_of_the_app() -> None:
    from backend.tests.app.test_route_list import route_list

    stated = {r for e in experimental.load_experimental_config()["entries"] for r in e.get("routes", [])}
    assert stated and not stated - set(route_list())
