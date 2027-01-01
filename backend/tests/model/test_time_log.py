"""Weightings from the spacing, storage not cyclic and relax maintenance on the log: a repeat replaces, and the originals come back, by route and by MCP tool."""
from __future__ import annotations

import asyncio
import copy
import io
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.session import model_store, session_store
from backend.mcp import server
from backend.mcp.client import Config, RagnarokClient
from backend.tests._base_model import SHEETS, TIMES, WEIGHT

S = "time-log"
WEIGHTS = ("objective", "stores", "generators")
FLAGS = (("storage_units", "cyclic_state_of_charge"), ("storage_units", "cyclic_state_of_charge_per_period"), ("stores", "e_cyclic"))
#: function -> (route, tool, logs it stands in, entries it makes)
STEPS = {
    "weightings": ("/api/model/set-weightings-from-spacing", "set_weightings_from_spacing", ("model",), 3),
    "not cyclic": ("/api/model/make-noncyclic", "make_noncyclic_for_rolling", ("storage",), 3),
    "maintenance": ("/api/model/relax-maintenance", "relax_maintenance", ("generation", "renewables"), 2),
}
Apply = Callable[[str], dict[str, Any]]


def sheets() -> dict[str, Any]:
    """The reference model with wrong weightings, one storage unit and one store that are cyclic and one that is not, and units with maintenance."""
    model = copy.deepcopy(SHEETS)
    model["snapshots"] = [{"snapshot": t, "objective": 1.0 + i} for i, t in enumerate(TIMES)]  # no stores, no generators
    model["generators"][0]["maintainable"] = True
    model["generators"][1]["maintainable"] = False
    model["generators"].append({"name": "breeze", "bus": "grid", "carrier": "wind", "p_nom": 30.0, "maintainable": "true"})  # as a file may say it
    model["storage_units"] = [{"name": "battery", "bus": "grid", "p_nom": 25.0, "max_hours": 3, "cyclic_state_of_charge": True, "cyclic_state_of_charge_per_period": True},
                              {"name": "spare", "bus": "grid", "p_nom": 15.0, "max_hours": 3, "cyclic_state_of_charge": False}]
    model["stores"] = [{"name": "tank", "bus": "grid", "e_nom": 80.0, "e_cyclic": True}]
    return model


def ok(answer: Any) -> Any:
    assert answer.status_code == 200, answer.text
    return answer.json()


@pytest.fixture()
def api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path / "session")
    client = TestClient(app)
    ok(client.post("/api/session/model", json={"model": sheets(), "sessionId": S}))
    ok(client.put("/api/session/app-state", json={"sessionId": S, "state": {"project_ragnarok_settings": '{"showExperimental": true}'}}))  # the maintenance tool is experimental
    yield client


def tool(name: str, **arguments: Any) -> Any:
    """An MCP tool on the app of this process: no port is opened."""
    async def call() -> Any:
        client = RagnarokClient(Config("http://test", S, 60.0), transport=httpx.ASGITransport(app=app))
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(server, "_client", client)
            return await server.mcp._tool_manager.call_tool(name, {**arguments, "confirm": True})

    return asyncio.run(call())


@pytest.fixture(params=["route", "mcp"])
def by(request: pytest.FixtureRequest, api: TestClient) -> Apply:
    if request.param == "route":
        return lambda step: ok(api.post(STEPS[step][0], json={"sessionId": S}))
    return lambda step: tool(STEPS[step][1])


def model() -> dict[str, Any]:
    return {s: rows for s, rows in (model_store.load_full_model(S) or {}).items() if rows and not s.startswith("RAGNAROK_Log")}


def column(sheet: str, name: str) -> list[Any]:
    return [r.get(name) for r in model()[sheet]]


def entries(api: TestClient, function: str) -> list[dict[str, Any]]:
    return ok(api.get("/api/function-log", params={"session_id": S, "function": function}))["entries"]


def all_entries(api: TestClient, step: str) -> list[dict[str, Any]]:
    return [e for function in STEPS[step][2] for e in entries(api, function)]


def reopen(api: TestClient) -> None:
    saved = api.get("/api/project-file", params={"session_id": S})
    ok(api.post("/api/project-file", params={"session_id": S}, files={"file": ("p.db", io.BytesIO(saved.content))}))


def written(step: str) -> bool:
    """Whether the step is done in the model."""
    if step == "weightings":
        return all(column("snapshots", c) == [WEIGHT] * len(TIMES) for c in WEIGHTS)
    if step == "maintenance":
        return column("generators", "maintainable") == [False, False, None, False]
    return all(column(sheet, flag)[0] is False for sheet, flag in FLAGS)


@pytest.mark.parametrize("opened_again", [False, True])
@pytest.mark.parametrize("step", STEPS)
def test_twice_is_once_and_the_original_comes_back(api: TestClient, by: Apply, step: str, opened_again: bool) -> None:
    before = model()
    by(step)
    once, lines = model(), all_entries(api, step)
    assert written(step) and len(lines) == STEPS[step][3]
    by(step)
    again = all_entries(api, step)
    assert model() == once and len(again) == len(lines)
    assert not {e["id"] for e in again} & {e["id"] for e in lines}  # the repeat took their place
    if opened_again:
        reopen(api)
        assert written(step) and [e["text"] for e in all_entries(api, step)] == [e["text"] for e in again]
    for function in STEPS[step][2]:
        tool("go_back_in_log", function=function)
    assert model() == before and all_entries(api, step) == []


@pytest.mark.parametrize("step", STEPS)
def test_removing_one_entry_takes_out_the_step_of_that_part(api: TestClient, by: Apply, step: str) -> None:
    """The columns that one step wrote belong together; what another part has of it stays."""
    before = model()
    by(step)
    part, *others = STEPS[step][2]
    tool("remove_log_entry", function=part, entry_id=entries(api, part)[-1]["id"])
    assert entries(api, part) == []
    for other in others:
        assert len(entries(api, other)) == 1 and column("generators", "maintainable") == [True, False, None, False]
        ok(api.post("/api/function-log/remove", json={"sessionId": S, "function": other, "entry": entries(api, other)[0]["id"]}))
    assert model() == before


def test_the_answers_keep_their_keys(api: TestClient, by: Apply) -> None:
    report = by("weightings")
    assert report == {"changed": 3, "rows": 4, "medianSpacingHours": WEIGHT, "totalHours": 8.0, "notes": []}  # one of the four had 2 already
    assert by("weightings")["changed"] == 0
    flags = [{"sheet": s, "name": n, "attribute": f} for (s, f), n in zip(FLAGS, ("battery", "battery", "tank"), strict=True)]
    assert by("not cyclic") == {"changed": flags, "sheetsWritten": ["storage_units", "stores"]}
    assert by("not cyclic") == {"changed": [], "sheetsWritten": []}
    units = [{"sheet": "generators", "name": n} for n in ("coal", "breeze")]
    assert ok(api.post(STEPS["maintenance"][0], json={"sessionId": S, "apply": False})) == {"changed": units, "sheetsWritten": [], "applied": False}
    assert all_entries(api, "maintenance") == []
    done = by("maintenance")  # over MCP with the note that the tool is experimental
    assert {k: done[k] for k in ("changed", "sheetsWritten", "applied")} == {"changed": units, "sheetsWritten": ["generators"], "applied": True}


def test_only_the_rows_that_change_are_in_the_entries(api: TestClient, by: Apply) -> None:
    by("not cyclic")
    by("maintenance")
    assert [[c["name"] for c in e["cells"]] for e in entries(api, "storage")] == [["battery"], ["battery"], ["tank"]]
    assert [c["name"] for e in all_entries(api, "maintenance") for c in e["cells"]] == ["coal", "breeze"]


def test_a_unit_added_later_joins_the_repeat(api: TestClient, by: Apply) -> None:
    by("not cyclic")
    more = {"name": "late", "bus": "grid", "p_nom": 5.0, "max_hours": 2, "cyclic_state_of_charge": True}
    ok(api.post("/api/session/merge-fragment", json={"sessionId": S, "fragment": {"sheets": {"storage_units": [more]}}, "apply": True}))
    assert [c["name"] for c in by("not cyclic")["changed"]] == ["late"]
    assert len(entries(api, "storage")) == 3 and column("storage_units", "cyclic_state_of_charge") == [False, False, False]
    tool("go_back_in_log", function="storage")
    assert column("storage_units", "cyclic_state_of_charge") == [True, False, True]


def test_labels_that_are_no_times_are_refused_and_nothing_is_written(api: TestClient) -> None:
    ok(api.post("/api/session/model", json={"model": {**sheets(), "snapshots": [{"snapshot": "now"}, {"snapshot": "later"}]}, "sessionId": S}))
    before = model()
    assert api.post(STEPS["weightings"][0], json={"sessionId": S}).status_code == 400
    assert model() == before and all_entries(api, "weightings") == []
