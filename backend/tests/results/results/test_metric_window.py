"""``start`` and ``timeframe`` of ``GET /api/runs/{name}/metrics``: the numbers of the chart card, and no change without them.

``metricWindowParity.test.ts`` reduces the same rows with the screen's own code.
"""
from __future__ import annotations

import json

import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend.results.results.history import run_store
from backend.results.results.analytics.assets.time_window import window_metric_rows
from backend.paths import BACKEND_DIR

FIXTURES = BACKEND_DIR / "tests" / "fixtures"
WINDOWS = json.loads((FIXTURES / "metric_window_parity.json").read_text(encoding="utf-8"))
RUN = json.loads((FIXTURES / "pivot_parity.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", WINDOWS["cases"], ids=lambda c: f"{c['timeframe']}-{c['reducer']}-{c['start']}-{c['end']}")
def test_rows_are_reduced_as_on_the_card(case) -> None:
    end = case["end"]
    got = window_metric_rows(WINDOWS["rows"][:end], WINDOWS["series"], case["reducer"], WINDOWS["hours"][:end], case["start"], case["timeframe"])
    assert [(r["label"], r["timestamp"]) for r in got] == [(r["label"], r["timestamp"]) for r in case["rows"]]
    for key in ("a", "b"):
        np.testing.assert_allclose([r.get(key, np.nan) for r in got], [r.get(key, np.nan) for r in case["rows"]], rtol=1e-12, atol=1e-12)


@pytest.fixture()
def metrics(tmp_path, monkeypatch):
    """``metrics(**query)`` of g1, a generator of the small stored run."""
    from backend.app.main import app
    from backend.results.results.analytics.stored_run import stored_run

    monkeypatch.setattr(run_store, "RUNS_DIR", tmp_path / "runs")
    monkeypatch.setattr(stored_run, "run_stats", lambda name, period=None: None)  # the rows need no PyPSA totals
    meta = run_store.store_run(RUN["model"], {"label": "m"}, {"runLabel": "m"}, {"summary": [], **json.loads(json.dumps(RUN["results"]))})
    http = TestClient(app)
    return lambda **query: http.get(f"/api/runs/{meta['name']}/metrics", params={"focus": "generator", "keys": "g1", **query})


def test_without_the_new_parameters_the_reply_is_unchanged(metrics) -> None:
    whole = metrics().json()
    assert whole == metrics(start=0, timeframe="hourly").json()
    assert max(len(i["rows"]) for i in whole["items"]) == 14


def test_a_window_of_a_period_uses_the_hours_of_its_own_snapshots(metrics) -> None:
    series = RUN["results"]["outputs"]["series"]["generators-p"]
    hours = RUN["results"]["runMeta"]["snapshotWeights"]
    hourly = {i["key"]: i for i in metrics(period=2040).json()["items"]}
    for item in metrics(period=2040, start=1, end=4, timeframe="aggregated").json()["items"]:
        if not hourly[item["key"]]["rows"]:
            assert item["rows"] == []  # needs prices, which this run does not store
            continue
        column = item["series"][0]["key"]
        values, weights = [r[column] for r in hourly[item["key"]]["rows"][1:4]], hours[10:13]
        assert item["rows"][0]["timestamp"] == series[12]["snapshot"]
        want = {"sum": np.dot(values, weights), "mean": np.mean(values), "last": values[-1]}[item["reducer"]]
        np.testing.assert_allclose(item["rows"][0][column], want, rtol=1e-12, atol=1e-12)


def test_hours_that_fit_no_row_count_as_their_mean() -> None:
    rows = [{"timestamp": f"2030-01-0{d}", "a": 1.0} for d in (1, 2)]
    assert window_metric_rows(rows, [{"key": "a"}], "sum", [1, 2, 6], 0, "aggregated")[0]["a"] == 6.0


def test_a_wrong_window_is_refused(metrics) -> None:
    assert "monthly" in metrics(timeframe="quarterly").json()["detail"]
    late = metrics(start=14)
    assert late.status_code == 400 and "13" in late.json()["detail"]
