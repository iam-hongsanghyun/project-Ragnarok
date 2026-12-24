"""The log of what is applied: values come from the kept originals, on the reference model with one wind unit more."""
from __future__ import annotations

import copy
import io
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.app.log import store
from backend.app.main import app
from backend.app.session import model_store, session_store
from backend.tests._base_model import LOAD, SHEETS, SIZE

S = "log"


@pytest.fixture()
def api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path / "session")
    model = copy.deepcopy(SHEETS)
    model["generators"].append({"name": "breeze", "bus": "grid", "carrier": "wind", "p_nom": 30.0})
    client = TestClient(app)
    assert client.post("/api/session/model", json={"model": model, "sessionId": S}).status_code == 200
    yield client


def ok(answer: Any) -> Any:
    assert answer.status_code == 200, answer.text
    return answer.json()


def query(api: TestClient, op: str, amount: float, *, name: str | None = None, target: str = "generators", attribute: str = "p_nom", mode: str = "replace", **edit: Any) -> dict[str, Any]:
    filters = [{"column": "name", "op": "eq", "value": name}] if name else []
    return ok(api.post("/api/forge/query/apply", json={"sessionId": S, "target": target, "attribute": attribute, "temporal": target == "loads", "filters": filters, "mode": mode,
                                                       "edit": {"op": op, "amount": amount, **edit}}))


def load(api: TestClient, op: str, amount: float, **more: Any) -> dict[str, Any]:
    return query(api, op, amount, target="loads", attribute="p_set", **more)


def sizes(session: str = S) -> dict[str, Any]:
    return {r["name"]: r.get("p_nom") for r in model_store.get_sheet_page(session, "generators")["rows"]}


def town(session: str = S) -> list[Any]:
    return [r["town"] for r in model_store.get_sheet_page(session, "loads-p_set")["rows"]]


def log(api: TestClient, function: str, session: str = S) -> list[dict[str, Any]]:
    return ok(api.get("/api/function-log", params={"session_id": session, "function": function}))["entries"]


def type_in(name: str, value: Any) -> None:
    row = list(sizes()).index(name)
    model_store.patch_sheet(S, "generators", [{"op": "set", "row": row, "column": "p_nom", "value": value}])


def test_the_same_kind_again_is_computed_from_the_original(api: TestClient) -> None:
    query(api, "multiply", 2, name="coal")
    query(api, "multiply", 4, name="coal")
    assert sizes()["coal"] == 4 * SIZE["coal"]
    query(api, "add", 7, name="coal")
    query(api, "multiply", 3, name="coal", mode="add")
    assert sizes()["coal"] == (4 * SIZE["coal"] + 7) * 3
    assert [e["kind"] for e in log(api, "generation")] == ["multiply", "add", "multiply"]


def test_the_two_forge_routes_share_the_log(api: TestClient) -> None:
    line = {"sheet": "generators", "attribute": "p_nom", "action": "multiply", "amount": 200, "filters": [{"column": "name", "value": "gas"}]}
    first = ok(api.post("/api/forge/adjust", json={"sessionId": S, "adjustments": [line, {**line, "amount": 150}], "apply": True}))
    assert sizes()["gas"] == 3 * SIZE["gas"]  # the lines of one call all act
    query(api, "multiply", 5, name="gas")
    assert sizes()["gas"] == 5 * SIZE["gas"]
    preview = ok(api.post("/api/forge/adjust", json={"sessionId": S, "adjustments": [line]}))
    assert preview["changed"] == 1 and sizes()["gas"] == 5 * SIZE["gas"]
    ok(api.post("/api/forge/adjust/revert", json={"sessionId": S, "adjustments": [line], "baseline": first["baseline"], "apply": True}))
    assert sizes()["gas"] == SIZE["gas"] and log(api, "generation") == []


def test_each_function_has_its_own_entries(api: TestClient) -> None:
    query(api, "multiply", 2)
    query(api, "add", 5, name="breeze")
    query(api, "multiply", 1.5, name="grid", target="buses", attribute="v_nom")
    assert [e["function"] for e in ok(api.get("/api/function-log", params={"session_id": S}))["entries"]] == ["generation", "renewables", "renewables", "network"]
    ok(api.post("/api/function-log/back", json={"sessionId": S, "function": "renewables"}))
    assert sizes() == {**{n: 2 * v for n, v in SIZE.items()}, "breeze": 30}
    entry = log(api, "generation")[0]
    assert api.post("/api/function-log/remove", json={"sessionId": S, "function": "demand", "entry": entry["id"]}).status_code == 404
    assert api.get("/api/function-log", params={"session_id": S, "function": "none"}).status_code == 400


def test_two_functions_on_one_cell(api: TestClient) -> None:
    """Taking one out leaves the other, computed from the original."""
    now = {"parameters": {"amount": 0}, "target": "generators", "source": "check", "time": ""}
    store.change(S, "a", lambda b: b.apply("generation", "multiply", "generators", "p_nom", {"oil": 2}, **now))
    store.change(S, "b", lambda b: b.apply("policy", "add", "generators", "p_nom", {"oil": 9}, **now))
    assert sizes()["oil"] == 2 * SIZE["oil"] + 9
    ok(api.post("/api/function-log/back", json={"sessionId": S, "function": "generation"}))
    assert sizes()["oil"] == SIZE["oil"] + 9 and len(log(api, "policy")) == 1


def test_remove_and_go_back(api: TestClient) -> None:
    query(api, "add", 10, name="coal")
    query(api, "multiply", 2, name="coal")
    query(api, "set", 5, name="coal")
    ids = [e["id"] for e in log(api, "generation")]
    ok(api.post("/api/function-log/back", json={"sessionId": S, "function": "generation", "entry": ids[1]}))
    assert sizes()["coal"] == (SIZE["coal"] + 10) * 2
    ok(api.post("/api/function-log/remove", json={"sessionId": S, "function": "generation", "entry": ids[0]}))
    assert sizes()["coal"] == SIZE["coal"] * 2


def test_a_typed_value_is_the_new_original(api: TestClient) -> None:
    query(api, "multiply", 2)
    type_in("coal", 70)
    line = log(api, "generation")[0]
    assert line["typed"] == ["coal"] and {c["name"] for c in line["cells"]} == {"gas", "oil"}
    query(api, "add", 1)
    assert sizes()["coal"] == 71 and sizes()["gas"] == 2 * SIZE["gas"] + 1
    ok(api.post("/api/function-log/back", json={"sessionId": S, "function": "generation"}))
    assert sizes() == {**SIZE, "coal": 70, "breeze": 61}


def test_a_cell_that_was_absent_is_absent_again(api: TestClient) -> None:
    query(api, "set", 500, name="gas", attribute="p_nom_max")
    ok(api.post("/api/function-log/back", json={"sessionId": S, "function": "generation"}))
    assert all(r.get("p_nom_max") is None for r in model_store.get_sheet_page(S, "generators")["rows"])


def test_a_series_and_an_hour_typed_in_it(api: TestClient) -> None:
    load(api, "multiply", 2)
    load(api, "multiply", 3)
    assert town() == [3 * v for v in LOAD]
    rows = model_store.get_sheet_page(S, "loads-p_set")["rows"]
    rows[1]["town"] = 11
    model_store.merge_series_sheets(S, {"loads-p_set": rows})
    assert log(api, "demand")[0]["typedHours"] == {"town": 1}
    load(api, "add", 5)
    assert town() == [275, 16, 515, 335]
    ok(api.post("/api/function-log/back", json={"sessionId": S, "function": "demand"}))
    assert town() == [90, 11, 170, 110]


def test_energy_is_added_to_the_original(api: TestClient) -> None:
    """LOAD is 1000 MWh over the four snapshots of two hours."""
    load(api, "add", 500, unit="mwh")
    load(api, "add", 250, unit="mwh", scope="total")
    assert town() == pytest.approx([1.25 * v for v in LOAD])
    load(api, "multiply", 2)
    first = log(api, "demand")[0]["id"]
    ok(api.post("/api/function-log/remove", json={"sessionId": S, "function": "demand", "entry": first}))
    assert town() == [2 * v for v in LOAD]


def test_what_is_refused_changes_nothing(api: TestClient) -> None:
    load(api, "multiply", 4)
    load(api, "add", -300)
    assert api.post("/api/function-log/remove", json={"sessionId": S, "function": "demand", "entry": log(api, "demand")[0]["id"]}).status_code == 400
    assert town() == [60, 220, 380, 140] and len(log(api, "demand")) == 2


def test_the_preview_says_what_is_applied(api: TestClient) -> None:
    query(api, "multiply", 2, name="coal")
    query(api, "add", 1, name="coal")
    body = {"sessionId": S, "target": "generators", "attribute": "p_nom", "filters": [], "edit": {"op": "multiply", "amount": 3}}
    seen = ok(api.post("/api/forge/query/preview", json=body))
    assert [e["kind"] for e in seen["applied"]] == ["multiply", "add"] and seen["replaces"] == [seen["applied"][0]["id"]]
    assert seen["sample"][0] == {"name": "coal", "before": 201, "after": 303}
    assert sizes()["coal"] == 201


def test_the_journal_undoes_values_and_log_together(api: TestClient) -> None:
    query(api, "multiply", 2, name="coal")
    query(api, "multiply", 4, name="coal")
    last = ok(api.get("/api/session/journal", params={"session_id": S}))["entries"][0]["id"]
    ok(api.post(f"/api/session/journal/{last}/undo", params={"session_id": S}))
    assert sizes()["coal"] == 2 * SIZE["coal"] and log(api, "generation")[0]["parameters"] == {"amount": 2}


@pytest.mark.parametrize("kind", ["project file", "workbook"])
def test_the_log_travels_with_the_project(api: TestClient, kind: str) -> None:
    query(api, "multiply", 1.5)
    load(api, "add", 125, unit="mwh")
    type_in("oil", 41.5)
    other = "log-copy"
    if kind == "project file":
        found = api.get("/api/project-file", params={"session_id": S})
        back = api.post("/api/project-file", params={"session_id": other}, files={"file": ("p.db", io.BytesIO(found.content))})
    else:
        found = api.post("/api/export/workbook", json={"sessionId": S, "model": model_store.load_full_model(S, static_only=True)})
        back = api.post("/api/import/project/load", files={"file": ("p.xlsx", io.BytesIO(found.content))})
        assert back.status_code == 200, back.text
        back = api.post("/api/session/model", json={"model": back.json()["model"], "sessionId": other})
    assert found.status_code == 200 and back.status_code == 200, back.text
    for function in ("generation", "demand"):
        assert log(api, function, other) == log(api, function)
    for function in ("generation", "renewables", "demand"):
        ok(api.post("/api/function-log/back", json={"sessionId": other, "function": function}))
    assert sizes(other) == {**SIZE, "oil": 41.5, "breeze": 30} and town(other) == list(LOAD)
