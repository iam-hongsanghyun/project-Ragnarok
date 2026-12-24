"""Pivot table of a stored run: the numbers of the screen's pivot card, the route and the MCP tool.

``fixtures/pivot_parity.json`` holds one small run and the tables of 27 cards. ``pivotParity.test.ts`` computes the
same cards with the screen's own code, so equal here and there means the server and the screen agree.
"""
from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend.results.results.history import run_store
from backend.results.results.analytics.pivot import pivot
from backend.results.results.analytics.assets.time_window import time_bucket
from backend.paths import BACKEND_DIR

FIXTURE = json.loads((BACKEND_DIR / "tests" / "fixtures" / "pivot_parity.json").read_text(encoding="utf-8"))
CASES = {c["name"]: c for c in FIXTURE["cases"]}


@pytest.fixture()
def client(tmp_path, monkeypatch) -> tuple[TestClient, str]:
    """The fixture's run in the run store."""
    from backend.app.main import app

    monkeypatch.setattr(run_store, "RUNS_DIR", tmp_path / "runs")
    result = {"summary": [], **json.loads(json.dumps(FIXTURE["results"]))}
    meta = run_store.store_run(FIXTURE["model"], {"label": "pivot"}, {"runLabel": "pivot"}, result)
    assert meta is not None
    return TestClient(app), meta["name"]


def _same(got: Any, want: Any, at: str = "") -> None:
    """Equal structure and text, numbers to 1e-12."""
    if isinstance(want, dict):
        assert set(got) == set(want), at
        for key in want:
            _same(got[key], want[key], f"{at}.{key}")
    elif isinstance(want, list):
        assert len(got) == len(want), at
        for i, item in enumerate(want):
            _same(got[i], item, f"{at}[{i}]")
    elif isinstance(want, (int, float)) and not isinstance(want, bool):
        np.testing.assert_allclose(got, want, rtol=1e-12, atol=1e-12, err_msg=at)
    else:
        assert got == want, at


@pytest.mark.parametrize("name", list(CASES))
def test_a_stored_run_gives_the_numbers_of_the_card(client, name: str) -> None:
    http, run = client
    case = CASES[name]
    reply = http.post(f"/api/runs/{run}/pivot", json={**case["config"], "period": 2030})
    assert reply.status_code == 200, reply.text
    body = reply.json()
    assert (body.pop("run"), body.pop("sheet"), body.pop("period")) == (run, "generators", 2030)
    assert body.pop("chartType") == case["config"]["chartType"]
    _same(body, case["expected"])


def test_a_sum_over_time_is_energy(client) -> None:
    """By hand: wind on the first three snapshots, which stand for 1, 5 and 2.5 hours."""
    http, run = client
    rows = FIXTURE["results"]["outputs"]["series"]["generators-p"][:3]
    by_hand = sum((r["g1"] + r["g2"]) * h for r, h in zip(rows, (1, 5, 2.5)))
    body = http.post(f"/api/runs/{run}/pivot", json={
        "sheet": "generators", "valueAttribute": "p", "groupBy": ["carrier"], "timeframe": "aggregated", "startIndex": 0, "endIndex": 2,
    }).json()
    assert body["unit"] == "MWh"
    np.testing.assert_allclose(body["rows"][0]["wind"], by_hand, rtol=1e-12)


def test_without_a_window_the_whole_run_is_used(client) -> None:
    http, run = client
    body = http.post(f"/api/runs/{run}/pivot", json={"sheet": "generators", "valueAttribute": "p"}).json()
    assert len(body["rows"]) == 14 and [s["key"] for s in body["series"]] == ["g1", "g2", "g3", "g4", "g5"]


@pytest.mark.parametrize(("change", "status", "words"), [
    ({"sheet": "plants"}, 400, "generators"),
    ({"valueAttribute": "power"}, 400, "p_nom_opt"),
    ({"groupBy": ["region"]}, 400, "carrier"),
    ({"aggregate": "median"}, 400, "mean"),
    ({"timeframe": "quarterly"}, 400, "monthly"),
    ({"chartType": "pie"}, 400, "donut"),
    ({"chartType": "scatter"}, 400, "scatterYAttribute"),
    ({"filters": [{"scope": "component", "field": "carrier", "op": "like"}]}, 400, "op is one of"),
    ({"startIndex": 5, "endIndex": 2}, 400, "before"),
    ({"startIndex": 99}, 400, "past the last snapshot (13)"),
    ({"period": 2055}, 400, "2040"),
    ({"valueAttribute": "q"}, 404, "generators-q"),
])
def test_a_wrong_request_names_what_is_valid(client, change: dict[str, Any], status: int, words: str) -> None:
    http, run = client
    reply = http.post(f"/api/runs/{run}/pivot", json={"sheet": "generators", "valueAttribute": "p", **change})
    assert reply.status_code == status and words in reply.json()["detail"]


def test_a_missing_run_is_404(client) -> None:
    assert client[0].post("/api/runs/none/pivot", json={"sheet": "generators", "valueAttribute": "p"}).status_code == 404


def test_group_names_are_written_as_the_browser_writes_them() -> None:
    assert [pivot._text(v) for v in (5.0, True, None, 0.1, 1e-7, 0.00001, "x")] == ["5", "true", "", "0.1", "1e-7", "0.00001", "x"]


def test_a_week_is_named_after_its_monday() -> None:
    assert time_bucket("2030-01-06T23:00:00", "weekly") == "2029-W12-31"
    assert time_bucket("2030-01-07T00:00:00", "weekly") == "2030-W01-07"
    assert time_bucket("t0", "weekly") == "t0"


def test_the_tool_sends_the_card(monkeypatch) -> None:
    from backend.mcp.client import Config, RagnarokClient
    from backend.mcp.tools.results import results as tools

    sent: list[tuple[str, str, dict[str, Any]]] = []

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append((request.method, request.url.path, json.loads(request.content)))
        return httpx.Response(200, json={"rows": []})

    fake = RagnarokClient(Config(api_base="http://x", session_id="s1", timeout=5), transport=httpx.MockTransport(answer))
    monkeypatch.setattr(tools, "get_client", lambda: fake)
    asyncio.run(tools.get_run_pivot("r1", "generators", ["p"], group_by=["carrier"], timeframe="monthly", end=23))
    assert sent == [("POST", "/api/runs/r1/pivot", {
        "sheet": "generators", "valueAttributes": ["p"], "groupBy": ["carrier"], "timeframe": "monthly", "endIndex": 23})]


def test_a_unit_the_run_added_keeps_its_carrier() -> None:
    component = {"list_name": "generators", "attributes": [{"attribute": "p", "unit": "MW"}, {"attribute": "carrier"}],
                 "output_attributes": ["p"], "temporal_attributes": ["p"]}
    outputs = {"series": {"generators-p": [{"snapshot": "2030-01-01T00:00:00", "g1": 5.0, "shed": 2.0}]},
               "added": {"generators": {"shed": {"carrier": "Load shedding"}}}}
    spec = pivot.PivotSpec(sheet="generators", values=["p"], group_by=["carrier"])
    model = {"generators": [{"name": "g1", "carrier": "gas"}]}

    row = pivot.Pivot(spec, component, model, outputs, None, 1.0).over_time("p", "hourly")["rows"][0]
    assert row["gas"] == 5.0 and row["Load shedding"] == 2.0 and "Unknown" not in row
