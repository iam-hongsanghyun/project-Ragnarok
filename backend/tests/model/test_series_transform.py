"""Transform a series on the log: what each transform does, and that a repeat starts from the original series, through the route and the MCP tool."""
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

from backend.app.log.book import Book
from backend.app.main import app
from backend.app.session import model_store, session_store
from backend.mcp import server
from backend.mcp.client import Config, RagnarokClient
from backend.mcp.tools.app import log as log_tools
from backend.mcp.tools.app import session as session_tools
from backend.model.editor.series_transform import on_log
from backend.tests._base_model import LOAD, SHEETS, TIMES

S = "series-log"
BODY = {"value": 0.0, "factor": 1.0, "delta": 0.0, "shift": 0, "wrap": True, "minValue": None, "maxValue": None, "growthPct": 0.0}


@pytest.fixture()
def api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path / "session")
    monkeypatch.setenv("RAGNAROK_MCP_AUTONOMY", "auto")
    monkeypatch.setattr(server, "_client", RagnarokClient(Config(api_base="http://testserver", session_id=S, timeout=30.0), transport=httpx.ASGITransport(app=app)))
    client = TestClient(app)
    model = copy.deepcopy(SHEETS)
    model["generators"].append({"name": "breeze", "bus": "grid", "carrier": "wind", "p_nom": 30.0})
    model["generators-p_max_pu"] = [{"snapshot": t, "coal": 0.9, "breeze": 0.5} for t in TIMES]
    ok(client.post("/api/session/model", json={"model": model, "sessionId": S}))
    yield client


def ok(answer: Any) -> Any:
    assert answer.status_code == 200, answer.text
    return answer.json()


def by_route(api: TestClient, op: str, **body: Any) -> dict[str, Any]:
    return ok(api.post("/api/session/series/loads-p_set/transform", json={"sessionId": S, "op": op, **body}))


def by_tool(_api: TestClient, op: str, **body: Any) -> dict[str, Any]:
    names = {"minValue": "min_value", "maxValue": "max_value", "growthPct": "growth_pct"}
    return asyncio.run(session_tools.transform_series("loads-p_set", op, **{names.get(k, k): v for k, v in body.items()}))


def series(asset: str = "town", sheet: str = "loads-p_set", session: str = S) -> list[Any]:
    return [r.get(asset) for r in model_store.get_sheet_page(session, sheet)["rows"]]


def lines(api: TestClient, function: str = "demand", session: str = S) -> list[dict[str, Any]]:
    return ok(api.get("/api/function-log", params={"session_id": session, "function": function}))["entries"]


# ── what each transform does ─────────────────────────────────────────────────

@pytest.mark.parametrize("op, body, before, after", [
    ("scale", {"factor": 1.5}, [10, 20, None, 40], [15, 30, None, 60]),
    ("offset", {"delta": -15}, [10, 20, None, 40], [-5, 5, None, 25]),
    ("set", {"value": 7.5}, [10, None, 30, 40], [7.5] * 4),
    ("shift", {"shift": 1, "wrap": True}, [10, 20, None, 40], [40, 10, 20, None]),
    ("shift", {"shift": 1, "wrap": False}, [10, 20, 30, 40], [10, 10, 20, 30]),
    ("shift", {"shift": -1, "wrap": False}, [10, 20, 30, 40], [20, 30, 40, 40]),
    ("interpolate", {}, [None, 10, None, 40], [10, 10, 25, 40]),
    ("grow", {"growthPct": 30}, [10, 20, 30, 40], [10, 22, 36, 52]),
    ("clip", {"minValue": 15, "maxValue": 35}, [10, 20, None, 40], [15, 20, None, 35]),
    ("clip", {"maxValue": 35}, [10, 20, 30, 40], [10, 20, 30, 35]),
])
def test_what_each_transform_does(op: str, body: dict[str, Any], before: list[Any], after: list[Any]) -> None:
    sheets = {**copy.deepcopy(SHEETS), "loads-p_set": [{"snapshot": t, "town": v, "other": 3} for t, v in zip(TIMES, before)]}
    book = Book(sheets.get, sheets)
    done = on_log.transform(book, "loads-p_set", op, BODY | body, ["town", "nobody"], "replace")
    rows = book.rows("loads-p_set") or []
    assert [r.get("town") for r in rows] == [v if v is None else pytest.approx(v) for v in after]
    assert [r["other"] for r in rows] == [3] * 4 and [r["snapshot"] for r in rows] == list(TIMES)
    assert done["total"] == 4 and len(done["ids"]) == 1
    book.remove("demand", done["ids"])
    assert [r.get("town") for r in rows] == before


# ── again, and back ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("op, first, second", [
    ("scale", {"factor": 2}, {"factor": 4}), ("offset", {"delta": 5}, {"delta": 7}), ("grow", {"growthPct": 10}, {"growthPct": 20}), ("shift", {"shift": 1}, {"shift": 2}),
    ("shift", {"shift": 1, "wrap": False}, {"shift": 2, "wrap": False}), ("clip", {"maxValue": 100}, {"maxValue": 150}), ("set", {"value": 3}, {"value": 4}),
])
def test_each_kind_again_starts_from_the_original(op: str, first: dict[str, Any], second: dict[str, Any]) -> None:
    def town(*bodies: dict[str, Any]) -> tuple[Book, list[Any]]:
        sheets = copy.deepcopy(SHEETS)
        book = Book(sheets.get, sheets)
        for body in bodies:
            on_log.transform(book, "loads-p_set", op, BODY | body, None, "replace")
        return book, [r["town"] for r in book.rows("loads-p_set") or []]

    book, twice = town(first, second)
    assert twice == town(second)[1] != list(LOAD) and len(book.entries) == 1
    book.back_to("demand", None)
    assert [r["town"] for r in book.rows("loads-p_set") or []] == list(LOAD)


@pytest.mark.parametrize("send", [by_route, by_tool])
def test_applied_twice_is_applied_once_from_the_original(api: TestClient, send: Any) -> None:
    op, first, second = "shift", {"shift": 1, "wrap": False}, {"shift": 2, "wrap": False}
    send(api, op, **first)
    answer = send(api, op, **second)
    assert series() == [90, 90, 90, 130]
    assert set(answer) == {"name", "kind", "total", "columns", "log"} and answer["columns"] == ["snapshot", "town"]
    entry, = lines(api)
    assert [e["id"] for e in answer["log"]] == [entry["id"]]
    asyncio.run(log_tools.remove_log_entry("demand", entry["id"]))
    assert series() == list(LOAD) and lines(api) == []


def test_different_transforms_all_act_and_one_goes_out_alone(api: TestClient) -> None:
    by_route(api, "scale", factor=2)
    by_route(api, "clip", maxValue=300)
    by_route(api, "shift", shift=1)
    assert series() == [220, 180, 260, 300]
    ok(api.post("/api/function-log/remove", json={"sessionId": S, "function": "demand", "entry": lines(api)[0]["id"]}))
    assert series() == [110, 90, 130, 170]


def test_on_top_of_it(api: TestClient) -> None:
    by_route(api, "shift", shift=1)
    by_tool(api, "shift", shift=1, mode="add")
    assert series() == [170, 110, 90, 130]
    asyncio.run(log_tools.go_back_in_log("demand"))
    assert series() == list(LOAD)


def test_blanks_that_were_filled_or_moved_come_back(api: TestClient) -> None:
    model_store.patch_sheet(S, "loads-p_set", [{"op": "set", "row": 1, "column": "town", "value": None}])
    by_route(api, "interpolate")
    assert series() == [90, 130, 170, 110]
    by_route(api, "shift", shift=2)
    ok(api.post("/api/function-log/remove", json={"sessionId": S, "function": "demand", "entry": lines(api)[0]["id"]}))
    assert series() == [170, 110, 90, None]
    ok(api.post("/api/function-log/back", json={"sessionId": S, "function": "demand"}))
    assert series() == [90, None, 170, 110]


def test_each_part_has_the_line_of_its_assets(api: TestClient) -> None:
    ok(api.post("/api/session/series/generators-p_max_pu/transform", json={"sessionId": S, "op": "scale", "factor": 0.5}))
    (coal,), (breeze,) = lines(api, "generation"), lines(api, "renewables")
    assert ([c["name"] for c in coal["cells"]], [c["name"] for c in breeze["cells"]]) == (["coal"], ["breeze"])
    ok(api.post("/api/function-log/back", json={"sessionId": S, "function": "renewables"}))
    assert series("coal", "generators-p_max_pu") == [0.45] * 4 and series("breeze", "generators-p_max_pu") == [0.5] * 4


def test_the_columns_of_a_sheet_without_assets_stand_in_the_log_of_the_model(api: TestClient) -> None:
    prices = [{"snapshot": t, **{f"fuel{i}": 20.0 for i in range(5)}} for t in TIMES]  # more columns than rows
    model_store.merge_series_sheets(S, {"RAGNAROK_FuelPrices": prices})
    ok(api.post("/api/session/series/RAGNAROK_FuelPrices/transform", json={"sessionId": S, "op": "scale", "factor": 3}))
    assert series("fuel4", "RAGNAROK_FuelPrices") == [60.0] * 4 and len(lines(api, "model")) == 1


def test_the_log_itself_cannot_be_transformed(api: TestClient) -> None:
    by_route(api, "scale", factor=2)
    assert api.post("/api/session/series/RAGNAROK_LogSeries/transform", json={"sessionId": S, "op": "scale", "factor": 2}).status_code == 400


def test_saved_and_opened_again(api: TestClient) -> None:
    by_route(api, "scale", factor=2)
    by_route(api, "shift", shift=1)
    by_route(api, "scale", factor=4)
    now = series()
    saved = api.get("/api/project-file", params={"session_id": S})
    assert saved.status_code == 200
    ok(api.post("/api/project-file", params={"session_id": "again"}, files={"file": ("p.db", io.BytesIO(saved.content))}))
    assert series(session="again") == now
    ok(api.post("/api/session/series/loads-p_set/transform", json={"sessionId": "again", "op": "scale", "factor": 3}))
    assert len(lines(api, session="again")) == 2
    ok(api.post("/api/function-log/back", json={"sessionId": "again", "function": "demand"}))
    assert series(session="again") == list(LOAD)
