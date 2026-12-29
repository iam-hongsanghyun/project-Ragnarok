"""The capacity target of a carrier and rounding on the log: applied again they start from the original values, through the routes and the MCP tools."""
from __future__ import annotations

import asyncio
import copy
import io
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.session import model_store, session_store
from backend.mcp import server
from backend.mcp.client import Config, RagnarokClient
from backend.mcp.tools.model import sheets as sheet_tools
from backend.mcp.tools.tools import forge as forge_tools
from backend.tests._base_model import SHEETS

S = "forge-log"
HOT = 41.5678  # MW, a second gas unit
ONE = 90.123456  # MW of load at the first snapshot


@pytest.fixture()
def api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path / "session")
    model = copy.deepcopy(SHEETS)
    model["generators"].append({"name": "hot", "bus": "grid", "carrier": "gas", "p_nom": HOT, "p_nom_max": 500.0})
    model["generators"].append({"name": "breeze", "bus": "grid", "carrier": "wind", "p_nom": 12.3456})
    model["loads-p_set"][0]["town"] = ONE
    model["snapshots"][0]["objective"] = 1.6
    client = TestClient(app)
    ok(client.post("/api/session/model", json={"model": model, "sessionId": S}))
    monkeypatch.setattr(server, "_client", RagnarokClient(Config(api_base="http://testserver", session_id=S, timeout=30.0), transport=httpx.ASGITransport(app=app)))
    yield client


def ok(answer: Any) -> Any:
    assert answer.status_code == 200, answer.text
    return answer.json()


def post(api: TestClient, path: str, **body: Any) -> dict[str, Any]:
    return ok(api.post(f"/api/{path}", json={"sessionId": S, **body}))


def target_by_route(api: TestClient, mw: float, method: str = "proportional", mode: str = "cap") -> None:
    """As the screen does it: the model of the answer replaces the one of the session."""
    answer = post(api, "transform/scale-carrier-capacity", carrier="gas", component="generators", targetMw=mw, method=method, mode=mode)
    post(api, "session/model", model=answer["model"])


def target_by_tool(_api: TestClient, mw: float, method: str = "proportional", mode: str = "cap") -> None:
    assert asyncio.run(forge_tools.adjust_carrier_capacity("gas", mw, method=method, mode=mode, component="generators", confirm=True))["status"] == "applied"


def round_by_route(api: TestClient, sheet: str, decimals: int, op: str = "round", columns: list[str] | None = None) -> dict[str, Any]:
    return post(api, "forge/round", sheet=sheet, decimals=decimals, op=op, columns=columns, apply=True)


def round_by_tool(_api: TestClient, sheet: str, decimals: int, op: str = "round", columns: list[str] | None = None) -> dict[str, Any]:
    return asyncio.run(sheet_tools.round_values(sheet, decimals, op, columns, confirm=True))


targets = pytest.mark.parametrize("target", [target_by_route, target_by_tool])
rounds = pytest.mark.parametrize("rounding", [round_by_route, round_by_tool])


def rows(sheet: str) -> list[dict[str, Any]]:
    return model_store.get_sheet_page(S, sheet)["rows"]


def model() -> dict[str, Any]:
    return {s: r for s, r in (model_store.load_full_model(S) or {}).items() if r and not s.startswith("RAGNAROK_Log")}


def gas(column: str) -> list[Any]:
    return [r.get(column) for r in rows("generators") if r["carrier"] == "gas"]


def log(api: TestClient, function: str) -> list[dict[str, Any]]:
    return ok(api.get("/api/function-log", params={"session_id": S, "function": function}))["entries"]


def back(api: TestClient, function: str) -> None:
    post(api, "function-log/back", function=function)


def reopen(api: TestClient) -> None:
    saved = api.get("/api/project-file", params={"session_id": S})
    ok(api.post("/api/project-file", params={"session_id": S}, files={"file": ("p.db", io.BytesIO(saved.content))}))


# ── capacity of a carrier ────────────────────────────────────────────────────

@targets
def test_a_target_again_starts_from_the_original(api: TestClient, target: Callable[..., None]) -> None:
    before = model()
    target(api, 50, "equal")
    assert gas("p_nom_max") == gas("p_nom") == [25, 25] and gas("p_nom_extendable") == [True, True]
    target(api, 200)
    total = 60 + HOT
    assert gas("p_nom_max") == pytest.approx([60 * 200 / total, HOT * 200 / total])  # not the equal parts of before
    assert gas("p_nom") == [60, HOT]
    assert [(e["kind"], e["column"]) for e in log(api, "generation")] == [("capacity_target", "p_nom_max"), ("capacity_extendable", "p_nom_extendable")]
    reopen(api)
    back(api, "generation")
    assert model() == before


@targets
def test_a_target_of_the_other_mode_takes_the_place_of_the_first(api: TestClient, target: Callable[..., None]) -> None:
    before = model()
    target(api, 50)
    target(api, 80, "equal", "fix")
    assert gas("p_nom") == [40, 40] and gas("p_nom_extendable") == [False, False]
    assert gas("p_nom_max") == [None, 500]  # the bound of before
    assert {e["column"] for e in log(api, "generation")} == {"p_nom", "p_nom_extendable"}
    post(api, "function-log/remove", function="generation", entry=log(api, "generation")[-1]["id"])  # one operation: all of it goes
    assert log(api, "generation") == [] and model() == before


def test_the_answer_keeps_its_keys_and_writes_nothing(api: TestClient) -> None:
    before = model()
    target_by_route(api, 50)
    now = model()
    answer = post(api, "transform/scale-carrier-capacity", carrier="gas", component="generators", targetMw=70, method="proportional", mode="cap")
    assert {"model", "carrier", "targetMw", "method", "mode", "before", "after", "perUnit", "notes"} <= set(answer)
    assert (answer["before"], answer["after"]) == (pytest.approx(50), pytest.approx(70))  # before: what the model shows
    assert model() == now != before
    assert api.post("/api/transform/scale-carrier-capacity", json={"sessionId": S, "carrier": "gas", "component": "generators", "targetMw": 5, "method": "no", "mode": "cap"}).status_code == 400


def test_another_operation_stays_under_the_target(api: TestClient) -> None:
    post(api, "forge/adjust", adjustments=[{"sheet": "generators", "attribute": "p_nom", "action": "multiply", "amount": 200, "filters": [{"column": "name", "value": "gas"}]}], apply=True)
    target_by_route(api, 10, "equal", "fix")
    target_by_route(api, 120 + HOT, mode="fix")
    assert gas("p_nom") == pytest.approx([120, HOT])  # in proportion to the doubled value
    post(api, "function-log/remove", function="generation", entry=log(api, "generation")[-1]["id"])
    assert gas("p_nom") == [120, HOT]


# ── rounding ─────────────────────────────────────────────────────────────────

@rounds
def test_rounding_again_starts_from_the_original(api: TestClient, rounding: Callable[..., dict[str, Any]]) -> None:
    before = model()
    assert rounding(api, "generators", 0, columns=["p_nom"])["changed"] == 2
    assert [r["p_nom"] for r in rows("generators")][3:] == [42, 12]
    rounding(api, "generators", 2, "floor", ["p_nom"])
    assert [r["p_nom"] for r in rows("generators")][3:] == [41.56, 12.34]  # the digits are back
    assert [e["parameters"] for e in log(api, "generation")] == [e["parameters"] for e in log(api, "renewables")] == [{"decimals": 2, "op": "floor"}]
    reopen(api)
    back(api, "generation")
    assert [r["p_nom"] for r in rows("generators")][3:] == [HOT, 12.34]  # each part has its own log
    back(api, "renewables")
    assert model() == before


@rounds
def test_a_series_and_the_snapshots(api: TestClient, rounding: Callable[..., dict[str, Any]]) -> None:
    before = model()
    rounding(api, "loads-p_set", 1)
    out = rounding(api, "loads-p_set", 3)
    assert (out["columns"], out["changed"]) == (["town"], 1)
    assert [r["town"] for r in rows("loads-p_set")] == [90.123, 130, 170, 110]
    rounding(api, "snapshots", 0)
    assert [r["objective"] for r in rows("snapshots")] == [2, 2, 2, 2]
    assert [e["sheet"] for e in log(api, "model")] == ["snapshots"]
    reopen(api)
    back(api, "demand")
    back(api, "model")
    assert model() == before


def test_large_numbers_lose_their_digits_too(api: TestClient) -> None:
    model_store.patch_sheet(S, "generators", [{"op": "set", "row": 0, "column": "marginal_cost", "value": 5_000_000_000.25}])
    assert round_by_route(api, "generators", 0, columns=["marginal_cost"])["changed"] == 1
    assert rows("generators")[0]["marginal_cost"] == 5_000_000_000
    back(api, "generation")
    assert rows("generators")[0]["marginal_cost"] == 5_000_000_000.25


def test_without_apply_and_refused_nothing_changes(api: TestClient) -> None:
    before = model()
    dry = post(api, "forge/round", sheet="generators", decimals=0, columns=["p_nom"])
    assert (dry["applied"], dry["changed"], dry["examples"][0]) == (False, 2, {"row": "hot", "column": "p_nom", "before": HOT, "after": 42})
    for body in ({"sheet": "nothing"}, {"sheet": "generators", "columns": ["nothing"]}, {"sheet": "generators", "columns": ["name"]}, {"sheet": "RAGNAROK_Log"}):
        assert api.post("/api/forge/round", json={"sessionId": S, "decimals": 0, "apply": True, **body}).status_code == 400
    assert "no column nothing" in round_by_tool(api, "generators", 0, columns=["nothing"])["error"]
    assert "no sheet" in round_by_tool(api, "nothing", 0)["error"]
    assert round_by_tool(api, "generators", 9)["status"] == "nothing to change"
    assert model() == before and log(api, "generation") == []
