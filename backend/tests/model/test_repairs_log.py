"""The repairs of the model check on the log: again is once from the original, and the original comes back, by route and by MCP tool."""
from __future__ import annotations

import asyncio
import copy
import io
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.session import model_store, session_store
from backend.mcp import server
from backend.mcp.client import Config, RagnarokClient
from backend.mcp.tools.app import log as log_tools
from backend.mcp.tools.model import model_check as tools
from backend.tests._base_model import SHEETS

S = "repairs-log"
FILL, CLEAN = "/api/forge/fill-discount-rate", "/api/forge/clean-placeholder-bounds"
RATES = {"coal": None, "gas": 0.03, "oil": None, "breeze": None}  # oil has no overnight cost
BOUNDS = {"coal": 1e12, "gas": 500, "oil": None, "breeze": 1e12}


@pytest.fixture()
def api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path / "session")
    monkeypatch.setenv("RAGNAROK_MCP_AUTONOMY", "guided")
    mcp = RagnarokClient(Config("http://test", S, 30.0), transport=httpx.ASGITransport(app=app))
    monkeypatch.setattr(server, "_client", mcp)
    model = copy.deepcopy(SHEETS)
    model["generators"].append({"name": "breeze", "bus": "grid", "carrier": "wind", "p_nom": 30.0})
    for row in model["generators"]:
        name = row["name"]
        more = {"overnight_cost": None if name == "oil" else 1000.0, "discount_rate": RATES[name], "p_nom_max": BOUNDS[name]}
        row.update({k: v for k, v in more.items() if v is not None})
    model["generators"][0]["lifetime"] = 1e12
    client = TestClient(app)
    ok(client.post("/api/session/model", json={"model": model, "sessionId": S}))
    yield client
    asyncio.run(mcp.aclose())


def ok(answer: Any) -> Any:
    assert answer.status_code == 200, answer.text
    return answer.json()


def post(api: TestClient, path: str, **body: Any) -> dict[str, Any]:
    return ok(api.post(path, json={"sessionId": S, "apply": True, **body}))


def column(name: str) -> dict[str, Any]:
    return {r["name"]: r.get(name) for r in model_store.get_sheet_page(S, "generators")["rows"]}


def type_in(name: str, attribute: str, value: Any) -> None:
    model_store.patch_sheet(S, "generators", [{"op": "set", "row": list(RATES).index(name), "column": attribute, "value": value}])


def log(api: TestClient, function: str) -> list[dict[str, Any]]:
    return ok(api.get("/api/function-log", params={"session_id": S, "function": function}))["entries"]


def back(api: TestClient) -> None:
    for part in ("generation", "renewables"):
        ok(api.post("/api/function-log/back", json={"sessionId": S, "function": part}))


def opened_again(api: TestClient) -> None:
    saved = api.get("/api/project-file", params={"session_id": S})
    ok(api.post("/api/project-file", params={"session_id": S}, files={"file": ("p.db", io.BytesIO(saved.content))}))


def tool(coro: Any) -> Any:
    return asyncio.run(coro)


@pytest.mark.parametrize("again", [False, True])
def test_a_fill_again_replaces_the_fill(api: TestClient, again: bool) -> None:
    assert post(api, FILL, discountRate=0.05)["filled"] == 2
    assert column("discount_rate") == {**RATES, "coal": 0.05, "breeze": 0.05}
    assert post(api, FILL, discountRate=0.05)["applied"] is False  # they have it
    if again:
        opened_again(api)
    second = post(api, FILL, discountRate=0.07)
    assert (second["filled"], second["skipped"], second["sheets"]) == (2, 1, {"generators": 4})
    assert column("discount_rate") == {**RATES, "coal": 0.07, "breeze": 0.07}
    assert [len(log(api, part)) for part in ("generation", "renewables")] == [1, 1]
    if again:
        opened_again(api)
    back(api)
    assert column("discount_rate") == RATES


def test_an_overwritten_rate_comes_back(api: TestClient) -> None:
    for rate in (0.05, 0.07, 0.07):
        done = post(api, FILL, discountRate=rate, overwrite=True)
        assert (done["filled"], done["overwritten"]) == (2, 1)
    assert column("discount_rate") == {"coal": 0.07, "gas": 0.07, "oil": None, "breeze": 0.07}
    (entry,) = log(api, "generation")
    assert entry["kind"] == "fill_rate" and entry["text"] == "discount_rate of generators filled in = 0.07"
    ok(api.post("/api/function-log/remove", json={"sessionId": S, "function": "generation", "entry": entry["id"]}))
    assert column("discount_rate") == {**RATES, "breeze": 0.07}


def test_a_fill_and_other_values(api: TestClient) -> None:
    """A set of the Forge is another line, and a typed rate is one that the row carries."""
    post(api, FILL, discountRate=0.05)
    query = {"target": "generators", "attribute": "discount_rate", "filters": [{"column": "name", "op": "eq", "value": "gas"}], "edit": {"op": "set", "amount": 0.04}}
    ok(api.post("/api/forge/query/apply", json={"sessionId": S, **query}))
    type_in("coal", "discount_rate", 0.06)
    post(api, FILL, discountRate=0.07)
    assert column("discount_rate") == {"coal": 0.06, "gas": 0.04, "oil": None, "breeze": 0.07}
    post(api, FILL, discountRate=0.07, overwrite=True)
    assert "set" in [e["kind"] for e in log(api, "generation")]
    back(api)
    assert column("discount_rate") == {**RATES, "coal": 0.06}


def test_a_preview_and_a_refusal_write_nothing(api: TestClient) -> None:
    assert post(api, FILL, discountRate=0.05, apply=False)["filled"] == 2
    assert post(api, CLEAN, apply=False)["cleaned"] == 3
    assert api.post(FILL, json={"sessionId": S, "discountRate": 5, "apply": True}).status_code == 400
    assert column("discount_rate") == RATES and column("p_nom_max") == BOUNDS and log(api, "generation") == []


@pytest.mark.parametrize("again", [False, True])
def test_cleaned_bounds_come_back(api: TestClient, again: bool) -> None:
    assert post(api, CLEAN)["cleaned"] == 3
    assert column("p_nom_max") == {**BOUNDS, "coal": None, "breeze": None} and column("lifetime")["coal"] is None
    assert post(api, CLEAN)["applied"] is False
    if again:
        opened_again(api)
    entries = log(api, "generation")
    assert {(e["kind"], e["column"]) for e in entries} == {("blank", "p_nom_max"), ("blank", "lifetime")}
    lifetime = next(e for e in entries if e["column"] == "lifetime")
    ok(api.post("/api/function-log/remove", json={"sessionId": S, "function": "generation", "entry": lifetime["id"]}))
    assert column("lifetime")["coal"] == 1e12 and column("p_nom_max")["coal"] is None
    back(api)
    assert column("p_nom_max") == BOUNDS


def test_a_bound_typed_after_the_clean_up_is_cleaned_too(api: TestClient) -> None:
    post(api, CLEAN)
    type_in("coal", "p_nom_max", 2e12)
    assert post(api, CLEAN)["cleaned"] == 1 and column("p_nom_max")["coal"] is None
    assert len([e for e in log(api, "generation") if e["column"] == "p_nom_max"]) == 1
    back(api)
    assert column("p_nom_max")["coal"] == 2e12
    ok(api.post("/api/function-log/typed/remove", json={"sessionId": S, "function": "generation", "sheet": "generators", "column": "p_nom_max", "name": "coal"}))
    assert column("p_nom_max") == BOUNDS


def test_the_mcp_tools(api: TestClient) -> None:
    for rate in (0.05, 0.07):
        assert tool(tools.fill_discount_rate(rate, overwrite=True, confirm=True))["applied"] is True
    assert column("discount_rate") == {"coal": 0.07, "gas": 0.07, "oil": None, "breeze": 0.07}
    assert tool(tools.clean_placeholder_bounds(confirm=True))["cleaned"] == 3
    assert tool(tools.clean_placeholder_bounds(confirm=True))["status"] == "nothing to change"
    found = tool(log_tools.get_function_log("generation"))["entries"]
    assert sorted(e["kind"] for e in found) == ["blank", "blank", "fill_rate"]
    opened_again(api)
    for part in ("generation", "renewables"):
        tool(log_tools.go_back_in_log(part, confirm=True))
    assert column("discount_rate") == RATES and column("p_nom_max") == BOUNDS and column("lifetime")["coal"] == 1e12


def test_two_rows_of_one_name(api: TestClient) -> None:
    """Only the placeholder of the two is blanked."""
    rows = [{"name": "twin", "bus": "grid", "p_nom_max": v} for v in (1e12, 70)]
    ok(api.post("/api/session/model", json={"model": {"buses": SHEETS["buses"], "generators": rows}, "sessionId": S}))
    post(api, CLEAN)
    assert [r.get("p_nom_max") for r in model_store.get_sheet_page(S, "generators")["rows"]] == [None, 70]
