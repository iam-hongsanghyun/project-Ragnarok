"""Seasonal line rating on the log of the network: the rule of PyPSA, computed from the original limits, through the route and the MCP tool."""
from __future__ import annotations

import asyncio
import copy
import io
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pandas as pd
import pypsa
import pytest
from fastapi.testclient import TestClient

from backend.app.log.book import Book
from backend.app.main import app
from backend.app.session import model_store, session_store
from backend.component.network.line_rating import on_log
from backend.mcp import server
from backend.mcp.client import Config, RagnarokClient
from backend.mcp.tools.app import log as log_tools
from backend.mcp.tools.network import line_rating as tools
from backend.tests._base_model import SHEETS, TIMES

S, SHEET = "rating-log", "lines-s_max_pu"
S_NOM, STATIC = 20.0, 0.7
SUMMER = [4, 5, 6, 7, 8, 9]
FIRST, SECOND = {"wire": {"summer": 16, "winter": 18}}, {"wire": {"summer": 12, "winter": 18}}


def two_buses() -> dict[str, Any]:
    model = copy.deepcopy(SHEETS)
    model["buses"].append({"name": "far", "carrier": "AC", "v_nom": 380, "x": 128, "y": 36})
    model["lines"] = [{"name": n, "bus0": "grid", "bus1": "far", "x": 0.2, "s_nom": S_NOM, "s_max_pu": STATIC} for n in ("wire", "other")]
    return model


@pytest.fixture()
def api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path / "session")
    monkeypatch.setenv("RAGNAROK_MCP_AUTONOMY", "auto")
    monkeypatch.setattr(server, "_client", RagnarokClient(Config(api_base="http://testserver", session_id=S, timeout=30.0), transport=httpx.ASGITransport(app=app)))
    client = TestClient(app)
    ok(client.post("/api/session/model", json={"model": two_buses(), "sessionId": S}))
    yield client


def ok(answer: Any) -> Any:
    assert answer.status_code == 200, answer.text
    return answer.json()


def by_route(api: TestClient, ratings: dict[str, Any], **more: Any) -> dict[str, Any]:
    return ok(api.post("/api/transform/seasonal-rating", json={"sessionId": S, "ratings": ratings, "summerMonths": SUMMER, **more}))


def by_tool(_api: TestClient, ratings: dict[str, Any], **more: Any) -> dict[str, Any]:
    return asyncio.run(tools.apply_seasonal_rating(ratings, **{"summer_months": SUMMER, **more}))


def limits(line: str = "wire", session: str = S) -> list[Any] | None:
    page = model_store.get_sheet_page(session, SHEET)
    return None if page is None or not page["rows"] else [r.get(line) for r in page["rows"]]


def lines(api: TestClient, session: str = S) -> list[dict[str, Any]]:
    return ok(api.get("/api/function-log", params={"session_id": session, "function": "network"}))["entries"]


def back(api: TestClient, session: str = S) -> None:
    ok(api.post("/api/function-log/back", json={"sessionId": session, "function": "network"}))


@pytest.mark.parametrize("compose", [True, False])
@pytest.mark.parametrize("before", [None, [0.9, None, 0.8, 0.6]])
def test_it_is_the_rule_of_pypsa(compose: bool, before: list[Any] | None) -> None:
    times = ["2030-01-10 00:00:00", "2030-04-01 00:00:00", "2030-09-30 22:00:00", "2030-10-01 00:00:00"]
    model = {**two_buses(), "snapshots": [{"snapshot": t} for t in times]}
    n = pypsa.Network()
    n.set_snapshots(pd.DatetimeIndex(times))
    n.add("Bus", ["grid", "far"])
    n.add("Line", "wire", bus0="grid", bus1="far", x=0.2, s_nom=S_NOM, s_max_pu=STATIC)
    if before:
        model[SHEET] = [{"snapshot": t, "wire": v} for t, v in zip(times, before)]
        n.lines_t.s_max_pu = pd.DataFrame({"wire": np.array(before, dtype=float)}, index=n.snapshots)
    n.c.lines.apply_seasonal_rating(pd.DataFrame(FIRST).T, compose=compose)
    book = Book(model.get, model)
    on_log.rate(book, FIRST, SUMMER, compose, "replace")
    np.testing.assert_allclose([r["wire"] for r in book.rows(SHEET) or []], n.lines_t.s_max_pu["wire"], rtol=1e-12)


@pytest.mark.parametrize("send", [by_route, by_tool])
def test_applied_twice_is_applied_once_from_the_original(api: TestClient, send: Any) -> None:
    send(api, FIRST)
    answer = send(api, SECOND)
    assert limits() == pytest.approx([STATIC * 12 / S_NOM] * 4)
    assert (answer["lines"], answer["summerMonths"], answer["compose"], answer["snapshots"]) == (["wire"], [4, 5, 6, 7, 8, 9], True, 4)
    entry, = lines(api)
    assert (entry["kind"], entry["source"]) == ("seasonal_rating", "Seasonal line rating")
    send(api, FIRST, compose=False)
    assert limits() == pytest.approx([16 / S_NOM] * 4) and len(lines(api)) == 1
    asyncio.run(log_tools.go_back_in_log("network"))
    assert limits() is None and lines(api) == []


def test_the_summer_months_are_asked_for_where_they_are_needed(api: TestClient) -> None:
    def said(ratings: dict[str, Any], months: list[int] | None) -> str:
        r = api.post("/api/transform/seasonal-rating", json={"sessionId": S, "ratings": ratings, "summerMonths": months})
        return "" if r.status_code == 200 else str(r.json()["detail"])

    assert "Which months are summer is not stated" in said(FIRST, None) and "summerMonths" in said(FIRST, [])
    assert "1 to 12" in said(FIRST, [13]) and limits() is None
    assert said({"wire": {str(m): 10 for m in range(1, 13)}}, None) == ""  # a rating for each month needs no summer


def test_on_top_of_it_and_one_taken_out(api: TestClient) -> None:
    by_route(api, FIRST)
    by_tool(api, SECOND, mode="add")
    assert limits() == pytest.approx([STATIC * 0.8 * 0.6] * 4)
    asyncio.run(log_tools.remove_log_entry("network", lines(api)[0]["id"]))
    assert limits() == pytest.approx([STATIC * 0.6] * 4)


def test_the_limits_there_were_come_back(api: TestClient) -> None:
    ok(api.post("/api/session/model", json={"model": {**two_buses(), SHEET: [{"snapshot": t, "wire": 0.9, "other": 0.5} for t in TIMES]}, "sessionId": S}))
    by_route(api, FIRST)
    by_route(api, SECOND)
    assert limits() == pytest.approx([0.9 * 0.6] * 4) and limits("other") == [0.5] * 4
    back(api)
    assert limits() == [0.9] * 4 and limits("other") == [0.5] * 4


def test_the_model_of_the_answer_can_be_saved_without_losing_the_log(api: TestClient) -> None:
    by_route(api, FIRST)
    model = by_route(api, SECOND)["model"]
    assert {"RAGNAROK_Log", "RAGNAROK_LogCells", "RAGNAROK_LogOriginals", "RAGNAROK_LogSeries"} <= set(model)
    ok(api.post("/api/session/model", json={"model": model, "sessionId": S}))
    assert limits() == pytest.approx([STATIC * 0.6] * 4) and len(lines(api)) == 1
    back(api)
    assert limits() is None


def test_saved_and_opened_again(api: TestClient) -> None:
    by_route(api, FIRST)
    by_route(api, SECOND)
    saved = api.get("/api/project-file", params={"session_id": S})
    ok(api.post("/api/project-file", params={"session_id": "again"}, files={"file": ("p.db", io.BytesIO(saved.content))}))
    assert limits(session="again") == pytest.approx([STATIC * 0.6] * 4) and len(lines(api, "again")) == 1
    ok(api.post("/api/transform/seasonal-rating", json={"sessionId": "again", "ratings": FIRST, "summerMonths": SUMMER}))
    assert limits(session="again") == pytest.approx([STATIC * 0.8] * 4) and len(lines(api, "again")) == 1
    back(api, "again")
    assert limits(session="again") is None


@pytest.mark.parametrize("ratings, said", [({}, "empty"), ({"nope": FIRST["wire"]}, "nope"), ({"wire": {"summer": 5}}, "winter"), ({"wire": {"summer": 0, "winter": 5}}, "above zero")])
def test_what_is_refused_changes_nothing(api: TestClient, ratings: dict[str, Any], said: str) -> None:
    answer = api.post("/api/transform/seasonal-rating", json={"sessionId": S, "ratings": ratings})
    assert answer.status_code == 400 and said in answer.json()["detail"]
    assert limits() is None and lines(api) == []
