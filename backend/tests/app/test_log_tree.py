"""The points and branches of the log, on the reference model with a wind unit and a battery: what is left behind can be taken up again."""
from __future__ import annotations

import copy
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from backend.app.journal import journal
from backend.app.log import store
from backend.app.log.book import CELLS, LOG, ORIGINALS
from backend.app.log.tree import BRANCHES, CHANGES, TREE, TREE_SHEETS, pack, unpack
from backend.app.session import model_store, session_store
from backend.tests._base_model import LOAD, SHEETS, SIZE
from backend.tests._log_check import Session

BATTERY = 25.0


def model() -> dict[str, Any]:
    out = copy.deepcopy(SHEETS)
    out["generators"].append({"name": "breeze", "bus": "grid", "carrier": "wind", "p_nom": 30.0})
    out["storage_units"] = [{"name": "battery", "bus": "grid", "p_nom": BATTERY, "max_hours": 3}]
    return out


@pytest.fixture()
def s(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Session]:
    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path / "session")

    failed: list[str] = []  # the journal goes on when the log cannot keep an edit; a test must not
    monkeypatch.setattr(journal.logger, "warning", lambda text, *args, **_kw: failed.append(text % args))
    yield Session("tree", model(), monkeypatch)
    assert not failed


def change(s: Session, amount: float, op: str = "multiply", name: str | None = "coal", target: str = "generators", mode: str = "add") -> None:
    s.post("forge/query/apply", target=target, attribute="p_set" if target == "loads" else "p_nom", temporal=target == "loads", mode=mode,
           filters=[{"column": "name", "op": "eq", "value": name}] if name else [], edit={"op": op, "amount": amount} | ({"unit": "mw", "scope": "each"} if target == "loads" and op == "add" else {}))


def part(s: Session, function: str) -> dict[str, Any]:
    answer = s.api.get("/api/function-log/tree", params={"session_id": s.name, "function": function})
    assert answer.status_code == 200, answer.text
    return answer.json()["parts"][0]


def go(s: Session, **places: int) -> dict[str, Any]:
    return s.post("function-log/tree/go", places=[{"function": f, "point": p} for f, p in places.items()])


def coal(s: Session) -> Any:
    return s.cell("generators", "coal", "p_nom")


def battery(s: Session) -> Any:
    return s.cell("storage_units", "battery", "p_nom")


def town(s: Session) -> list[Any]:
    return [r["town"] for r in s.model()["loads-p_set"]]


def patch(s: Session, sheet: str, *ops: dict[str, Any]) -> None:
    assert model_store.patch_sheet(s.name, sheet, list(ops)) is not None


def journal_entries(s: Session) -> list[dict[str, Any]]:
    return s.api.get("/api/session/journal", params={"session_id": s.name}).json()["entries"]


def test_back_and_forward_again(s: Session) -> None:
    before = s.model()
    change(s, 2)
    change(s, 7, "add")
    first, second = (p["id"] for p in part(s, "generation")["points"])
    assert go(s, generation=first)["changed"] == 1
    assert coal(s) == 2 * SIZE["coal"] and len(s.lines("generation")) == 1
    go(s, generation=second)
    assert coal(s) == 2 * SIZE["coal"] + 7
    go(s, generation=0)
    assert s.model() == before
    go(s, generation=second)
    assert coal(s) == 2 * SIZE["coal"] + 7 and len(part(s, "generation")["points"]) == 2


def test_a_change_after_going_back_starts_a_branch(s: Session) -> None:
    change(s, 2)
    change(s, 7, "add")
    first, second = (p["id"] for p in part(s, "generation")["points"])
    go(s, generation=first)
    change(s, 3, "add")
    found = part(s, "generation")
    third = found["here"]
    assert [(p["id"], p["parent"]) for p in found["points"]] == [(first, 0), (second, first), (third, first)]
    assert [(b["start"], b["tip"]) for b in found["branches"]] == [(0, second), (first, third)]
    assert coal(s) == 2 * SIZE["coal"] + 3
    s.post("function-log/tree/go", places=[{"function": "generation", "branch": found["branches"][0]["id"]}])
    assert coal(s) == 2 * SIZE["coal"] + 7
    go(s, generation=third)
    assert coal(s) == 2 * SIZE["coal"] + 3


def test_two_parts_on_different_branches_at_once(s: Session) -> None:
    for name, target in (("coal", "generators"), ("battery", "storage_units")):
        change(s, 2, name=name, target=target)
        change(s, 7, "add", name=name, target=target)
    a, b = [p["id"] for p in part(s, "generation")["points"]], [p["id"] for p in part(s, "storage")["points"]]
    go(s, storage=b[0])
    change(s, 3, "add", name="battery", target="storage_units")
    assert (coal(s), battery(s)) == (2 * SIZE["coal"] + 7, 2 * BATTERY + 3)
    go(s, generation=a[0], storage=b[1])
    assert (coal(s), battery(s)) == (2 * SIZE["coal"], 2 * BATTERY + 7)
    s.open_again()
    assert (part(s, "generation")["here"], part(s, "storage")["here"]) == (a[0], b[1])
    go(s, generation=0)
    assert (coal(s), battery(s)) == (SIZE["coal"], 2 * BATTERY + 7)


def test_taking_out_keeps_the_way_back(s: Session) -> None:
    change(s, 2)
    change(s, 7, "add")
    tip = part(s, "generation")["here"]
    first = s.lines("generation")[0]["id"]
    s.tool("go_back_in_log", function="generation", entry_id=first)
    found = part(s, "generation")
    assert coal(s) == 2 * SIZE["coal"] and found["here"] == found["points"][0]["id"] and len(found["points"]) == 2
    go(s, generation=tip)
    s.tool("remove_log_entry", function="generation", entry_id=first)
    assert coal(s) == SIZE["coal"] + 7 and part(s, "generation")["points"][-1]["kind"] == "taken out"
    go(s, generation=tip)
    assert coal(s) == 2 * SIZE["coal"] + 7


def test_a_hand_edit_is_a_point(s: Session) -> None:
    before = s.model()
    row = [r["name"] for r in before["generators"]].index("coal")
    patch(s, "generators", {"op": "set", "row": row, "column": "marginal_cost", "value": 13})
    patch(s, "generators", {"op": "addRow", "values": {"name": "new", "bus": "grid", "carrier": "gas", "p_nom": 5}})
    change(s, 2)
    patch(s, "generators", {"op": "set", "row": row, "column": "p_nom", "value": 77})  # over a value of the log
    patch(s, "generators", {"op": "deleteRows", "rows": [row]})
    after = s.model()
    points = part(s, "generation")["points"]
    assert [p["kind"] for p in points] == ["typed", "typed", "applied", "typed", "typed"]
    for p in [*reversed(points), {"id": 0}]:
        go(s, generation=p["id"])
    assert s.model() == before
    go(s, generation=points[2]["id"])
    assert coal(s) == 2 * SIZE["coal"]
    go(s, generation=points[3]["id"])
    assert coal(s) == 77
    go(s, generation=points[4]["id"])
    assert s.model() == after


def test_a_typed_series_and_the_log_on_it(s: Session) -> None:
    patch(s, "loads-p_set", {"op": "set", "row": 1, "column": "town", "value": 5})
    change(s, 2, name="town", target="loads")
    typed, doubled = (p["id"] for p in part(s, "demand")["points"])
    assert town(s) == [2 * LOAD[0], 10, 2 * LOAD[2], 2 * LOAD[3]]
    go(s, demand=0)
    assert town(s) == list(LOAD)
    go(s, demand=typed)
    assert town(s) == [LOAD[0], 5, LOAD[2], LOAD[3]]
    go(s, demand=doubled)
    assert town(s) == [2 * LOAD[0], 10, 2 * LOAD[2], 2 * LOAD[3]]


FLEETS = {"fleets": [{"name": "cars", "bus": "grid", "vehicles": 1000, "batteryKWh": 60, "chargerKW": 7, "dailyKWh": 7, "cyclic": True, "driving": [1] * 24}]}
RESPONSE = {"enabled": True, "shiftFraction": 0.1, "maxShiftHours": 1, "elasticEnabled": True, "elasticFraction": 0.1, "wtpMax": 200}


def test_functions_that_move_snapshots_or_make_rows(s: Session) -> None:
    """A forecast that keeps one year of three, on top of it fleets and a demand response with rows of their own: every state comes back whole, in any order."""
    years = {k: [{**r, "snapshot": r["snapshot"].replace("2030", y).replace(" ", "T")} for y in ("2028", "2029", "2030") for r in SHEETS[k]] for k in ("snapshots", "loads-p_set")}
    s.post("session/model", model={**model(), **years})
    states = {0: s.model()}

    def keep() -> None:
        states[part(s, "demand")["here"]] = s.model()

    change(s, 2, name="town", target="loads")
    keep()
    s.post("session/snapshots/forecast", fromYear=2028, toYear=2032, growthPct=3, method="regression")
    keep()
    s.post("ev-fleet/apply", config=FLEETS)
    keep()
    s.post("demand-response/apply", config=RESPONSE)
    keep()
    change(s, 5, "add", name="town", target="loads")  # the sizes of the response follow
    keep()
    assert len(states) == 6
    for point in [*list(states)[::-1], *states, 3, 1, 5, 2, 4]:
        go(s, demand=point)
        assert s.model() == states[point], point
    s.open_again()
    go(s, demand=2)
    s.post("session/snapshots/forecast", fromYear=2032, toYear=2034, growthPct=3)
    go(s, demand=5)
    assert s.model() == states[5]


def test_values_of_other_snapshots_are_refused_and_not_guessed(s: Session) -> None:
    years = {k: [{**r, "snapshot": r["snapshot"].replace("2030", y).replace(" ", "T")} for y in ("2028", "2029", "2030") for r in SHEETS[k]] for k in ("snapshots", "loads-p_set")}
    s.post("session/model", model={**model(), **years, "generators-p_max_pu": [{"snapshot": r["snapshot"], "breeze": 0.5} for r in years["snapshots"]]})
    before = s.model()
    patch(s, "generators-p_max_pu", {"op": "set", "row": 1, "column": "breeze", "value": 0.7})
    s.post("session/snapshots/forecast", fromYear=2028, toYear=2032, growthPct=3, method="regression")
    after = s.model()
    answer = s.api.post("/api/function-log/tree/go", json={"sessionId": s.name, "places": [{"function": "renewables", "point": 0}]})
    assert answer.status_code == 400 and "other snapshots" in answer.json()["detail"] and s.model() == after
    go(s, renewables=0, demand=0)  # the part that changed the snapshots goes first
    assert s.model() == before


def test_an_old_project_with_fleets(s: Session) -> None:
    before = s.model()
    s.post("ev-fleet/apply", config=FLEETS)
    after = s.model()
    old = {k: v for k, v in model_store.load_full_model(s.name).items() if k not in TREE_SHEETS}
    model_store.unjournaled().save_model(s.name, old)
    point = part(s, "demand")["here"]
    go(s, demand=0)
    assert s.model() == before
    go(s, demand=point)
    assert {k: sorted(map(str, v)) for k, v in s.model().items()} == {k: sorted(map(str, v)) for k, v in after.items()}


def test_a_project_of_before_the_tree(s: Session) -> None:
    change(s, 2)
    change(s, 7, "add")
    change(s, 3, name="battery", target="storage_units")
    raw = model_store.unjournaled()
    old = {k: v for k, v in model_store.load_full_model(s.name).items() if k not in TREE_SHEETS}
    raw.save_model(s.name, old)
    assert not store.tree_sheets(s.name) and {LOG, CELLS, ORIGINALS} <= set(old)
    found = part(s, "generation")
    assert len(found["branches"]) == 1 and [p["kind"] for p in found["points"]] == ["applied", "applied"]
    go(s, generation=found["points"][0]["id"])
    assert (coal(s), battery(s)) == (2 * SIZE["coal"], 3 * BATTERY)
    s.open_again()
    go(s, generation=found["points"][1]["id"], storage=0)
    assert (coal(s), battery(s)) == (2 * SIZE["coal"] + 7, BATTERY)


def test_the_journal_stands_on_the_tree(s: Session) -> None:
    change(s, 2)
    patch(s, "storage_units", {"op": "set", "row": 0, "column": "p_nom", "value": 40})
    change(s, 7, "add")
    top = journal_entries(s)
    assert [e["undo"]["strategy"] for e in top[:3]] == ["log"] * 3
    assert not list(session_store.SESSION_DIR.parent.rglob("model.db")) or len(top) == 4  # only the import of the model has a copy
    s.tool("undo_journal_entry", entry_id=top[1]["id"])
    assert (coal(s), battery(s)) == (2 * SIZE["coal"] + 7, BATTERY)
    assert part(s, "storage")["here"] == 0
    s.tool("undo_journal_entry", entry_id=journal_entries(s)[0]["id"])  # do it again
    assert battery(s) == 40
    s.post("session/journal/revert", toVersion=top[2]["id"])
    assert (coal(s), battery(s)) == (2 * SIZE["coal"], BATTERY)


def test_the_screen_sends_its_sheets_back(s: Session) -> None:
    change(s, 2)
    static = {k: v for k, v in model_store.load_full_model(s.name, static_only=True).items()}
    change(s, 7, "add")
    entries = len(journal_entries(s))
    model_store.merge_static_model(s.name, {k: v for k, v in static.items() if k.startswith("RAGNAROK_Log")})
    assert len(s.lines("generation")) == 2 and len(journal_entries(s)) == entries


def test_an_edit_of_the_whole_model_and_other_snapshots(s: Session) -> None:
    change(s, 2)
    whole = model_store.load_full_model(s.name)
    next(r for r in whole["storage_units"] if r["name"] == "battery")["max_hours"] = 9
    model_store.resave_model(s.name, whole)
    assert [p["kind"] for p in part(s, "storage")["points"]] == ["typed"]
    go(s, storage=0)
    assert s.cell("storage_units", "battery", "max_hours") == 3 and coal(s) == 2 * SIZE["coal"]
    s.post("session/snapshots/retarget", start="2030-06-01 00:00", end="2030-06-01 12:00", stepHours=2, fill="tile")
    found = part(s, "generation")
    assert found["points"][-1]["kind"] == "rebuilt"
    refused = s.api.post("/api/function-log/tree/go", json={"sessionId": s.name, "places": [{"function": "generation", "point": found["points"][0]["id"]}]})
    assert refused.status_code == 400 and "journal" in refused.json()["detail"]
    change(s, 7, "add")
    go(s, generation=found["here"])
    assert coal(s) == 2 * SIZE["coal"]


def test_by_tool_and_names(s: Session) -> None:
    change(s, 2)
    change(s, 7, "add")
    tree = s.tool_read("get_log_tree", function="generation")["parts"][0]
    s.tool("go_to_log_point", places=[{"function": "generation", "point": tree["points"][0]["id"]}])
    assert coal(s) == 2 * SIZE["coal"]
    did = s.tool_read("get_log_point", function="generation", point_id=tree["points"][1]["id"])["did"]
    assert did[0]["what"] == "entry" and did[0]["names"] == ["coal"]
    s.tool("name_log_branch", function="generation", branch_id=tree["branches"][0]["id"], name="High coal")
    s.open_again()
    assert part(s, "generation")["branches"][0]["name"] == "High coal"
    for body, status in (({"function": "generation", "point": 99}, 404), ({"function": "generation"}, 400), ({"function": "none", "point": 0}, 400)):
        assert s.api.post("/api/function-log/tree/go", json={"sessionId": s.name, "places": [body]}).status_code == status


def test_a_run_keeps_the_point_of_each_part(s: Session) -> None:
    from backend.app.session.payloads import RunPayload
    from backend.results.results.history import run_store
    from backend.run.queue import submit

    change(s, 2)
    change(s, 7, "add")
    first = part(s, "generation")["points"][0]["id"]
    go(s, generation=first)
    change(s, 3, name="battery", target="storage_units")
    ran = submit._resolve_payload_model(RunPayload(sessionId=s.name, scenario={}, options={}))
    go(s, generation=0)
    meta = run_store.build_run_meta("run", {"model": ran.model, "options": ran.options, "scenario": {}, "result": {}})
    assert {k: (v["label"], v["point"], v["branch"]) for k, v in meta["logPoints"].items()} == {
        "generation": ("Generation", first, "Branch 1"), "storage": ("Storage", part(s, "storage")["here"], "Branch 1")}
    assert "logPoints" not in run_store.build_run_meta("run", {"model": model()})


def test_a_change_fits_the_cells_of_a_workbook() -> None:
    import numpy as np

    change = {"rows": [{"sheet": "loads-p_set", "columns": {"a": [None, list(np.random.default_rng(1).random(8760)), []]}}]}
    pieces = pack(change)
    assert len(pieces) > 1 and max(map(len, pieces)) < 32_767 and unpack(pieces) == change


def test_the_tree_is_not_sent_to_the_screen(s: Session) -> None:
    change(s, 2)
    assert not {TREE, BRANCHES, CHANGES} & set(model_store.load_full_model(s.name, static_only=True))


def sent_on_opening(s: Session) -> dict[str, Any]:
    """What the screen sends when it opens a project: the sheets as the answer gave them, times as ISO, an empty list for each sheet it knows, and its run settings."""
    sheets = s.api.get("/api/session/model/full", params={"session_id": s.name, "staticOnly": True}).json()["model"]
    for row in sheets["snapshots"]:
        row["snapshot"] = str(row["snapshot"]).replace(" ", "T")
    empty = {sheet: [] for sheet in ("shapes", "sub_networks", "stores", "RAGNAROK_Pathway", "RAGNAROK_CustomDSL") if sheet not in sheets}
    return {**empty, **sheets, "RAGNAROK_Rolling": [{"enabled": False, "horizonSnapshots": 168}], "RAGNAROK_Scenarios": [{"id": "base", "label": "Base"}]}


def test_opening_the_screen_is_no_change(s: Session) -> None:
    s.api.post("/api/examples/three_bus/load", params={"session_id": s.name}).raise_for_status()
    before, entries = model_store.load_full_model(s.name), len(journal_entries(s))
    assert before["generators"][0]["p_nom_max"] == float("inf")  # the case: an answer in JSON shows null
    sent = sent_on_opening(s)
    assert sent["generators"][0]["p_nom_max"] is None
    for _again in range(2):
        s.post("session/model/static", model=sent)
        now = model_store.load_full_model(s.name)
        assert {k: now[k] for k in before} == before
        assert set(now) - set(before) == {"RAGNAROK_Rolling", "RAGNAROK_Scenarios"}
        assert not any(p["points"] for p in s.api.get("/api/function-log/tree", params={"session_id": s.name}).json()["parts"])
        assert len(journal_entries(s)) == entries


def test_a_typed_cell_among_the_sheets_of_the_screen(s: Session) -> None:
    s.api.post("/api/examples/three_bus/load", params={"session_id": s.name}).raise_for_status()
    sent = sent_on_opening(s)
    s.post("session/model/static", model=sent)
    unit = sent["generators"][0]
    unit["p_nom"], unit["p_nom_max"] = 1234.0, 5000.0
    sent["RAGNAROK_Rolling"][0]["enabled"] = True
    s.post("session/model/static", model=sent)
    points = {p["id"]: p["points"] for p in s.api.get("/api/function-log/tree", params={"session_id": s.name}).json()["parts"] if p["points"]}
    assert {f: len(found) for f, found in points.items()} == {"generation": 1, "model": 1}
    did = s.api.get("/api/function-log/tree/point", params={"session_id": s.name, "function": "generation", "point": points["generation"][0]["id"]}).json()["did"]
    assert sorted((d["column"], d["before"], d["after"]) for d in did) == [("p_nom", 1000.0, 1234.0), ("p_nom_max", "inf", 5000.0)]
    go(s, generation=0)
    assert s.cell("generators", unit["name"], "p_nom_max") == float("inf")
