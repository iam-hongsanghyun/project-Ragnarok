"""The log of what is applied: values come from the kept originals, on the reference model with one wind unit and one battery more."""
from __future__ import annotations

import copy
import io
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend.app.log import kinds, store
from backend.app.log.book import Book
from backend.app.main import app
from backend.app.session import model_store, session_store
from backend.tests._base_model import LOAD, SHEETS, SIZE

S = "log"
BATTERY = 25.0


@pytest.fixture()
def api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path / "session")
    model = copy.deepcopy(SHEETS)
    model["generators"].append({"name": "breeze", "bus": "grid", "carrier": "wind", "p_nom": 30.0})
    model["storage_units"] = [{"name": "battery", "bus": "grid", "p_nom": BATTERY, "max_hours": 3}]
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
    return query(api, op, amount, target="loads", attribute="p_set", **(({"unit": "mw", "scope": "each"} if op == "add" else {}) | more))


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


# ── going back, through the routes ───────────────────────────────────────────

def battery(session: str = S) -> Any:
    return model_store.get_sheet_page(session, "storage_units")["rows"][0]["p_nom"]


def back(api: TestClient, function: str, entry: int | None = None, session: str = S) -> None:
    ok(api.post("/api/function-log/back", json={"sessionId": session, "function": function, "entry": entry}))


def test_twice_is_one_line_and_a_new_line_is_two(api: TestClient) -> None:
    query(api, "multiply", 2)
    query(api, "multiply", 4)
    assert sizes()["gas"] == 4 * SIZE["gas"] and len(log(api, "generation")) == 1
    back(api, "generation")
    query(api, "multiply", 2)
    query(api, "multiply", 4, mode="add")
    assert sizes()["gas"] == 8 * SIZE["gas"] and len(log(api, "generation")) == 2


@pytest.mark.parametrize("opened_again", [False, True])
def test_going_back(api: TestClient, opened_again: bool) -> None:
    """Take one entry out, back to a point, back to the original of one part: in the project, and in the project saved and opened again."""
    query(api, "multiply", 2)
    query(api, "add", 10)
    query(api, "multiply", 3, mode="add")
    query(api, "multiply", 2, target="storage_units")
    s = S
    if opened_again:
        s = "opened"
        saved = api.get("/api/project-file", params={"session_id": S})
        ok(api.post("/api/project-file", params={"session_id": s}, files={"file": ("p.db", io.BytesIO(saved.content))}))
        for function in ("generation", "storage"):
            assert log(api, function, s) == log(api, function) != []
    gas, ids = SIZE["gas"], [e["id"] for e in log(api, "generation", s)]
    assert sizes(s)["gas"] == (2 * gas + 10) * 3
    ok(api.post("/api/function-log/remove", json={"sessionId": s, "function": "generation", "entry": ids[0]}))
    assert sizes(s)["gas"] == (gas + 10) * 3
    back(api, "generation", ids[1], s)
    assert sizes(s)["gas"] == gas + 10 and [e["id"] for e in log(api, "generation", s)] == [ids[1]]
    back(api, "generation", session=s)
    assert {n: sizes(s)[n] for n in SIZE} == SIZE and log(api, "generation", s) == []
    assert battery(s) == 2 * BATTERY and len(log(api, "storage", s)) == 1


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


def test_a_typed_value_is_seen_and_taken_back(api: TestClient) -> None:
    query(api, "multiply", 2)
    type_in("coal", 70)
    assert log(api, "generation")[0]["earlier"] == {"coal": SIZE["coal"]}
    query(api, "add", 1, name="coal")
    ok(api.post("/api/function-log/back", json={"sessionId": S, "function": "generation"}))
    seen = ok(api.get("/api/function-log", params={"session_id": S, "function": "generation"}))["typed"]
    assert [(t["name"], t["original"], t["value"]) for t in seen] == [("coal", SIZE["coal"], 70)]
    cell = {"sessionId": S, "function": "generation", "sheet": "generators", "column": "p_nom", "name": "coal"}
    assert ok(api.post("/api/function-log/typed/remove", json=cell))["typed"] == [] and sizes()["coal"] == SIZE["coal"]
    assert api.post("/api/function-log/typed/remove", json=cell).status_code == 404


def test_what_was_applied_acts_again_when_a_typed_value_is_taken_back(api: TestClient) -> None:
    load(api, "multiply", 2)
    rows = model_store.get_sheet_page(S, "loads-p_set")["rows"]
    model_store.merge_series_sheets(S, {"loads-p_set": [{**r, "town": 5} for r in rows]})  # the whole series
    load(api, "add", 1)
    assert town() == [6] * 4 and log(api, "demand")[0]["typed"] == ["town"]
    ok(api.post("/api/function-log/typed/remove", json={"sessionId": S, "function": "demand", "sheet": "loads-p_set", "name": "town"}))
    assert town() == [2 * v + 1 for v in LOAD]


def test_the_first_original_outlives_every_entry(api: TestClient) -> None:
    """Entries added, replaced and taken out in any order: back to the original gives the first values."""
    first, draw = sizes(), np.random.default_rng(7)
    for _step in range(12):
        ids = [e["id"] for e in log(api, "generation")]
        if ids and draw.random() < 0.4:
            path = str(draw.choice(["remove", "back"]))
            ok(api.post(f"/api/function-log/{path}", json={"sessionId": S, "function": "generation", "entry": int(draw.choice(ids))}))
        else:
            query(api, str(draw.choice(["multiply", "add", "set"])), float(draw.uniform(0.1, 9)), name=str(draw.choice(["coal", "gas", "oil"])), mode=str(draw.choice(["replace", "add"])))
    query(api, "multiply", 0, name="coal")
    ok(api.post("/api/function-log/back", json={"sessionId": S, "function": "generation"}))
    assert sizes() == first and log(api, "generation") == []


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
    load(api, "add", 250, unit="mwh", scope="total", split="proportional")
    assert town() == pytest.approx([1.25 * v for v in LOAD])
    load(api, "multiply", 2)
    first = log(api, "demand")[0]["id"]
    ok(api.post("/api/function-log/remove", json={"sessionId": S, "function": "demand", "entry": first}))
    assert town() == [2 * v for v in LOAD]


def test_a_series_goes_below_zero_as_stated(api: TestClient) -> None:
    load(api, "multiply", 4)
    load(api, "add", -300)
    ok(api.post("/api/function-log/remove", json={"sessionId": S, "function": "demand", "entry": log(api, "demand")[0]["id"]}))
    assert town() == [v - 300 for v in LOAD] and len(log(api, "demand")) == 1


def test_what_is_refused_changes_nothing(api: TestClient) -> None:
    load(api, "multiply", 4)
    before = town()
    assert api.post("/api/function-log/remove", json={"sessionId": S, "function": "demand", "entry": 999}).status_code >= 400
    assert town() == before and len(log(api, "demand")) == 1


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


# ── operations of a function ─────────────────────────────────────────────────

GENERATION = {"parameters": {"amount": 0.5}, "target": "test", "source": "test", "time": "2030-01-01T00:00:00+00:00"}


@pytest.fixture()
def kind(monkeypatch: pytest.MonkeyPatch) -> None:
    """The operations of these tests are gone after them."""
    monkeypatch.setattr(kinds, "_kinds", dict(kinds._kinds))


def applied(operation: str, sheet: str, column: str, amounts: dict[str, float], **more: Any) -> None:
    store.change(S, "test", lambda book: book.apply("generation", operation, sheet, column, amounts, **{**GENERATION, **more}))


def rows(sheet: str) -> list[dict[str, Any]]:
    return (model_store.get_sheet_page(S, sheet) or {"rows": []})["rows"]


def opened_again(api: TestClient) -> None:
    saved = api.get("/api/project-file", params={"session_id": S})
    ok(api.post("/api/project-file", params={"session_id": S}, files={"file": ("p.db", io.BytesIO(saved.content))}))


def test_an_entry_with_a_given_series(api: TestClient, kind: None) -> None:
    """The series is kept with the entry: other entries act on it, the next one takes its place, and before the first there was no sheet."""
    kinds.register("profile", lambda v, a, p: p["given"] * a, lambda _p: "profile")
    sheet, wind = "generators-p_max_pu", [0.2, 0.4, None, 0.8]

    def profile(values: list[Any]) -> None:
        def write(book: Book) -> None:
            book.open_series(sheet, ["breeze"])
            book.apply("generation", "profile", sheet, "", {"breeze": 1.0}, given={"breeze": values}, **GENERATION)
        store.change(S, "test", write)

    def now() -> list[Any]:
        return [r.get("breeze") for r in rows(sheet)]

    profile([0.1, 0.1, 0.1, 0.1])
    applied("multiply", sheet, "", {"breeze": 0.5})
    assert now() == [0.05] * 4
    profile(wind)
    opened_again(api)
    assert now() == wind and [e["kind"] for e in log(api, "generation")] == ["multiply", "profile"]
    applied("multiply", sheet, "", {"breeze": 0.5})  # computed again from the kept series, now after it
    assert now() == [0.1, 0.2, None, 0.4]
    with pytest.raises(ValueError, match="another number of values"):
        profile([1.0])
    back(api, "generation")
    assert rows(sheet) == [] and sheet not in (model_store.load_full_model(S) or {})
    assert not any(c.startswith("given") for r in rows("RAGNAROK_LogSeries") for c in r)


def test_a_switch_is_written_as_true_and_false(api: TestClient, kind: None) -> None:
    kinds.register("switch", lambda v, a, _p: np.full_like(v, a), lambda _p: "switch", switch=True)
    given = {"coal": True, "gas": "TRUE", "oil": None}

    def now() -> dict[str, Any]:
        return {r["name"]: r.get("committable") for r in rows("generators") if r["name"] in given}

    model_store.patch_sheet(S, "generators", [{"op": "set", "row": i, "column": "committable", "value": v} for i, v in enumerate(given.values()) if v is not None])
    applied("switch", "generators", "committable", dict.fromkeys(given, 0.0))
    assert all(v is False for v in now().values())
    applied("switch", "generators", "committable", {"oil": 1.0})
    opened_again(api)
    assert now() == {"coal": False, "gas": False, "oil": True} and now()["oil"] is True
    assert ok(api.get("/api/function-log", params={"session_id": S}))["typed"] == []  # what the log wrote does not count as typed
    back(api, "generation")
    assert now() == given and now()["coal"] is True


def test_an_operation_that_leaves_blanks(api: TestClient, kind: None) -> None:
    """A cell, some hours and a whole series become blank; the originals come back, also after the project was saved and opened."""
    kinds.register("blank", lambda v, a, _p: np.where(v >= a, np.nan, v), lambda _p: "blank", blanks=True)
    applied("blank", "generators", "p_nom", {"coal": 100.0, "gas": 100.0})
    applied("multiply", "generators", "p_nom", {"coal": 0.5, "gas": 0.5})
    assert (sizes()["coal"], sizes()["gas"]) == (None, SIZE["gas"] / 2)
    for least in (130.0, 0.0):
        applied("blank", "loads-p_set", "", {"town": least})
        opened_again(api)
        assert [r.get("town") for r in rows("loads-p_set")] == [mw if mw < least else None for mw in LOAD]
    assert log(api, "generation")[-1]["cells"][0]["value"] is None
    back(api, "generation")
    assert {n: sizes()[n] for n in SIZE} == SIZE and town() == list(LOAD)


def test_snapshots_are_called_by_place(api: TestClient) -> None:
    """Another number of snapshots leaves no place for an entry; its values stay, as for a series."""
    first = [r.get("objective") for r in rows("snapshots")]
    applied("set", "snapshots", "objective", {f"#{i + 1}": 3.0 for i in range(4)})
    back(api, "generation")
    assert [r.get("objective") for r in rows("snapshots")] == first
    applied("set", "snapshots", "objective", {"#2": 3.0})
    model_store.patch_sheet(S, "snapshots", [{"op": "deleteRows", "rows": [0]}])
    entry = log(api, "generation")[0]
    assert (entry["cells"], entry["typed"]) == ([], ["#2"]) and rows("snapshots")[0]["objective"] == 3
