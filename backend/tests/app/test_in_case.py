"""A page that edits a case of a Flow reaches the copy of that case and nothing else (``backend/app/session/in_case.py``)."""
from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.session import in_case, model_store
from backend.tests.app.test_route_list import route_list

PLACE = f"{model_store.PLACE_PREFIX}abc"
HEADERS = {in_case.HEADER: PLACE}
MODEL = {"buses": [{"name": "b"}], "snapshots": [{"snapshot": "2030-01-01 00:00"}]}


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr(model_store.session_store, "SESSION_DIR", tmp_path)
    for session in ("default", PLACE):
        model_store.save_model(session, MODEL, filename=session)
    return TestClient(app)


def test_every_refusal_is_of_a_route_that_exists() -> None:
    routes = [tuple(r.split(" ", 1)) for r in route_list()]
    for methods, address, _why in in_case.REFUSED:
        for method in methods.split("|"):
            assert any(method in m.split(",") and re.fullmatch(address, re.sub(r"\{[^}]+\}", "x", path)) for m, path in routes), (method, address)


@pytest.mark.parametrize(("method", "path", "body"), [
    ("GET", "/api/session/meta", None),
    ("GET", "/api/session/meta?session_id=default", None),
    ("PATCH", "/api/session/sheet/buses", {"ops": [{"op": "deleteRows", "rows": [0]}]}),
    ("PATCH", "/api/session/sheet/buses", {"sessionId": "default", "ops": [{"op": "deleteRows", "rows": [0]}]}),
    ("PUT", "/api/session/app-state", {"state": {"ui:x": "1"}, "replace": False}),
    ("GET", "/api/physical-risk/session/default", None),
])
def test_a_request_of_a_case_for_the_project_is_refused(client: TestClient, method: str, path: str, body: dict | None) -> None:
    answer = client.request(method, path, json=body, headers=HEADERS)
    assert answer.status_code == 409 and "while it edits a case" in answer.json()["detail"], answer.text
    assert len(model_store.load_full_model("default")["buses"]) == 1 and not model_store.get_app_state("default")


def test_a_case_uses_the_uploaded_files_of_its_project_and_cannot_change_them(client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("RAGNAROK_DATA_DIR", str(tmp_path / "data"))
    assert model_store.files_session(PLACE) == PLACE
    model_store.mark_place(PLACE, "default")
    assert model_store.files_session(PLACE) == "default" == model_store.files_session("default")
    answer = client.delete("/api/siting/potentials/sp_1", params={"session_id": PLACE}, headers=HEADERS)
    assert answer.status_code == 409 and "kept with the project" in answer.json()["detail"]


def test_what_a_case_can_do_and_what_not(client: TestClient) -> None:
    gone = {"sessionId": PLACE, "ops": [{"op": "deleteRows", "rows": [0]}]}
    assert client.patch("/api/session/sheet/buses", json=gone, headers=HEADERS).status_code == 200
    assert client.get("/api/session/meta", params={"session_id": PLACE}, headers=HEADERS).status_code == 200
    run = client.post("/api/queue", json={"sessionId": PLACE}, headers=HEADERS)
    assert run.status_code == 409 and "a run is started from the Flow" in run.json()["detail"]
    assert client.get("/api/session/meta").status_code == 200  # the project itself is asked as ever
