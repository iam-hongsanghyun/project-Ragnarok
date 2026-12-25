"""The project's date format is used when an agent, not the screen, imports dates written as text."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.app import main
from backend.app.session import model_store, session_store
from backend.run.scenarios.run_settings import SETTINGS_KEY

SID = "dates"
Model = dict[str, list[dict[str, Any]]]


def text_dates(days: list[str]) -> Model:
    return {
        "snapshots": [{"snapshot": d} for d in days],
        "buses": [{"name": "A", "note": "03/04/2030"}],
        "loads": [{"name": "l", "bus": "A"}],
        "loads-p_set": [{"snapshot": d, "l": i} for i, d in enumerate(days)],
    }


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path / "sessions")
    return TestClient(main.app)


def project(client: TestClient, date_format: str) -> None:
    put(client, {"buses": [{"name": "A"}]})
    model_store.set_app_state(SID, {SETTINGS_KEY: json.dumps({"dateFormat": date_format})})


def put(client: TestClient, model: Model) -> None:
    assert client.post("/api/session/model", json={"model": model, "sessionId": SID, "filename": "a.xlsx"}).status_code == 200


def stored(sheet: str = "snapshots") -> list[str]:
    return [r["snapshot"] for r in (model_store.load_full_model(SID) or {})[sheet]]


@pytest.mark.parametrize(("date_format", "expected"), [("dmy", "2030-04-03"), ("mdy", "2030-03-04")])
def test_a_saved_model_is_read_in_the_projects_format(client: TestClient, date_format: str, expected: str) -> None:
    project(client, date_format)
    put(client, text_dates(["03/04/2030 00:00", "03/04/2030 01:00"]))
    want = [f"{expected}T00:00:00", f"{expected}T01:00:00"]
    assert stored() == want and stored("loads-p_set") == want
    assert model_store.load_full_model(SID)["buses"][0]["note"] == "03/04/2030"


def test_auto_reads_a_whole_column_in_one_order(client: TestClient) -> None:
    project(client, "auto")
    put(client, text_dates(["12/04/2030", "13/04/2030"]))
    assert stored() == ["2030-04-12", "2030-04-13"]


@pytest.mark.parametrize(("date_format", "label", "said"), [
    ("auto", "03/04/2030", "can be day-month-year or month-day-year"), ("auto", "13/04/30", "two digits"), ("dmy", "13/04/30", "two digits"),
    ("dmy", "04/13/2030", "stated format day-month-year")])
def test_a_date_that_needs_a_guess_stops(client: TestClient, date_format: str, label: str, said: str) -> None:
    project(client, date_format)
    got = client.post("/api/session/model", json={"model": text_dates([label]), "sessionId": SID, "filename": "a.xlsx"})
    assert got.status_code == 400 and said in got.json()["detail"] and label in got.json()["detail"] and "snapshots.snapshot" in got.json()["detail"]


def test_an_edited_label_is_read_the_same_way(client: TestClient) -> None:
    project(client, "auto")
    put(client, text_dates(["2030-04-13T00:00:00"]))
    ops = [{"op": "set", "row": 0, "column": "snapshot", "value": "03/04/2030"}]
    assert client.patch("/api/session/sheet/snapshots", json={"ops": ops, "sessionId": SID}).status_code == 400
    model_store.set_app_state(SID, {SETTINGS_KEY: json.dumps({"dateFormat": "dmy"})})
    assert client.patch("/api/session/sheet/snapshots", json={"ops": ops, "sessionId": SID}).status_code == 200
    assert stored() == ["2030-04-03"]


def test_the_run_reads_no_label_month_first() -> None:
    from backend.app.utils.date_text import UnclearDateError, read_time
    from backend.app.utils.snapshot_tables import parse_snapshot_labels

    with pytest.raises(UnclearDateError, match="03/04/2030"):
        parse_snapshot_labels(["03/04/2030 00:00", "03/04/2030 01:00"])
    assert parse_snapshot_labels(["12/04/2030", "13/04/2030"])[0].isoformat() == "2030-04-12T00:00:00"
    assert read_time("13/04/2030 05:00 PM").isoformat() == "2030-04-13T17:00:00"
    assert read_time("2030/4/3").isoformat() == "2030-04-03T00:00:00"


def test_other_labels_stay_as_they_are(client: TestClient) -> None:
    project(client, "dmy")
    labels = ["2030-04-03 00:00", "31/02/2030", "t1"]
    put(client, text_dates(labels))
    assert stored() == labels


def test_an_imported_fragment_is_read_before_it_is_merged(client: TestClient) -> None:
    project(client, "dmy")
    put(client, text_dates(["2030-04-03T00:00:00"]))
    got = client.post("/api/session/merge-fragment", json={
        "sessionId": SID, "apply": True, "fragment": {"sheets": text_dates(["03/04/2030 00:00", "03/04/2030 01:00"])}})
    assert got.status_code == 200, got.text
    assert stored() == ["2030-04-03T00:00:00", "2030-04-03T01:00:00"]


def test_a_file_that_brings_its_own_format_is_read_with_it(client: TestClient) -> None:
    from backend.app.project_settings import app_state

    project(client, "mdy")
    put(client, {**text_dates(["03/04/2030"]), app_state.SHEET: app_state.to_rows({SETTINGS_KEY: json.dumps({"dateFormat": "dmy"})})})
    assert stored() == ["2030-04-03"]
