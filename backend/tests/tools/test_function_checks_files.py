"""The function checks of project files, sheet edits and the tools that change a model: what is asked for is done, and what cannot be done is said."""
from __future__ import annotations

import asyncio
import io
import sqlite3
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import pandas as pd
import pytest

from backend.app.session import model_store
from backend.tests._function_checks import HOURS, SID, Project, small


@pytest.fixture()
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Project:
    at = Project(tmp_path, monkeypatch)
    at.open(small())
    return at


def refused(answer: Any, *words: str) -> None:
    """The answer is an error of the user's input that has these words."""
    assert answer.status_code == 400, answer.text
    for word in words:
        assert word in answer.json()["detail"], answer.text


def rows(sheet: str) -> list[dict[str, Any]]:
    return (model_store.load_full_model(SID) or {}).get(sheet, [])


# ── the project file ─────────────────────────────────────────────────────────


def test_an_opened_project_belongs_to_its_session_and_a_file_that_cannot_be_read_in_full_is_refused(project: Project, tmp_path: Path) -> None:
    saved = project.client.get("/api/project-file", params={"session_id": SID}).content

    def opened(content: bytes, session: str) -> Any:
        return project.client.post("/api/project-file", params={"session_id": session}, files={"file": ("p.db", content)})

    def changed(sql: str) -> bytes:
        path = tmp_path / "changed.db"
        path.write_bytes(saved)
        with sqlite3.connect(path) as conn:
            conn.execute(sql)
        conn.close()
        return path.read_bytes()

    assert opened(saved, "second").json()["meta"]["sessionId"] == "second"
    refused(opened(changed("UPDATE _project SET v = '99' WHERE k = 'format_version'"), "second"), "version 99")
    with sqlite3.connect(tmp_path / "changed.db") as conn:
        table = conn.execute("SELECT tbl FROM _sheets WHERE name = 'loads'").fetchone()[0]
    conn.close()
    refused(opened(changed(f"DROP TABLE {table}"), "second"), "incomplete", "loads")
    refused(opened(saved, "../second"), "session id")


# ── edits of a sheet ─────────────────────────────────────────────────────────


def test_an_edit_that_cannot_be_made_is_refused_and_changes_nothing(project: Project) -> None:
    def edit(sheet: str, *ops: dict[str, Any]) -> Any:
        return project.client.patch(f"/api/session/sheet/{sheet}", json={"sessionId": SID, "ops": list(ops)})

    before = model_store.load_full_model(SID)
    refused(edit("generators", {"op": "set", "row": 0, "column": "p_nom", "value": 1}, {"op": "set", "row": 7, "column": "p_nom", "value": 1}), "no row 7")
    refused(edit("generators", {"op": "raise", "row": 0}), "unknown op 'raise'")
    refused(edit("generators", {"op": "deleteRows", "rows": [3]}), "no row 3")
    refused(edit("stores", {"op": "set", "row": 0, "column": "e_nom", "value": 1}), "no row 0")
    assert model_store.load_full_model(SID) == before


def test_the_facts_of_a_project_follow_its_edits(project: Project) -> None:
    project.client.patch("/api/session/sheet/snapshots", json={"sessionId": SID, "ops": [{"op": "deleteRows", "rows": [0]}]})
    project.client.patch("/api/session/sheet/stores", json={"sessionId": SID, "ops": [{"op": "addRow", "values": {"name": "s", "bus": "b"}}]})
    meta = model_store.get_meta(SID)
    assert (meta["snapshotCount"], meta["snapshotStart"][:13].replace("T", " "), meta["componentCounts"]["stores"]) == (23, HOURS[1][:13], 1)


# ── what a run reads ─────────────────────────────────────────────────────────


def test_text_in_the_place_of_a_number_stops_the_run_and_a_column_that_is_not_read_is_named(project: Project) -> None:
    model = small(p_nom="1,000", committable="maybe", colour="red")
    model["loads-p_set"][0]["l"] = "ten"
    project.open(model)
    said = project.refusal()
    for words in ("generators.p_nom", "'1,000'", "generators.committable", "'maybe'", "column 'l' is 'ten'", "'ten'"):
        assert words in said
    notes = project.client.post("/api/validate", json={"model": small(colour="red"), "scenario": {}, "options": {}}).json()["notes"]
    assert any("colour" in n and "owner" in n for n in notes)


# ── Forge ────────────────────────────────────────────────────────────────────


def test_an_edit_in_bulk_names_what_is_not_in_the_model(project: Project) -> None:
    def adjust(**line: Any) -> Any:
        return project.client.post("/api/forge/adjust", json={"sessionId": SID, "apply": True, "adjustments": [{"sheet": "generators", "attribute": "p_nom", "action": "multiply", "amount": 50, **line}]})

    def query(edit: dict[str, Any], *filters: dict[str, Any], **body: Any) -> Any:
        return project.client.post("/api/forge/query/apply", json={"sessionId": SID, "target": "generators", "attribute": "p_nom", "edit": edit, "filters": list(filters), **body})

    before, half = rows("generators"), {"op": "multiply", "amount": 0.5}
    refused(adjust(sheet="generator"), "no rows", "'generator'")
    refused(adjust(attribute="p_nomm", action="set"), "no column 'p_nomm'")
    refused(adjust(attribute="name", action="set"), "text")
    refused(adjust(filters=[{"column": "carrier", "value": ""}]), "'carrier' has no value")
    refused(adjust(filters=[{"column": "fuel", "value": "gas"}]), "no column 'fuel'")
    refused(query(half, target="plants"), "'plants'")
    refused(query(half, {"column": "fuel", "op": "eq", "value": "gas"}), "'fuel'")
    refused(query(half, {"column": "p_nom", "op": "gt", "value": "big"}), "'big' is not one")
    refused(query({"op": "derive", "source_attr": "p_max"}), "'p_max'")
    assert rows("generators") == before
    assert query(half, {"column": "carrier", "op": "eq", "value": "gas"}).json()["changed"] == 1
    assert rows("generators")[0]["p_nom"] == 20


# ── series, forecast and the time axis ───────────────────────────────────────


def test_a_change_of_series_or_time_says_what_it_cannot_do_and_what_it_took_out(project: Project) -> None:
    def call(path: str, **body: Any) -> Any:
        return project.client.post(f"/api/{path}", json={"sessionId": SID, **body})

    before, series = model_store.load_full_model(SID), "session/series/loads-p_set/transform"
    refused(call(series, op="scale", factor=2, columns=["m"]), "no column 'm'")
    refused(call(series, op="scale"), "needs factor")
    refused(call(series, op="clip", minValue=5, maxValue=1), "above the upper bound")
    refused(call("session/snapshots/forecast", fromYear=2029, toYear=2032, growthPct=1), "of 2030, not of 2029")
    refused(call("session/snapshots/forecast", fromYear=2030, toYear=2032, growthPct=1, growSheets=["load"]), "'load'")
    refused(call("session/snapshots/retarget", start="2030-01-01", end="2030-01-02", stepHours=0), "stepHours", "above 0")
    refused(call("transform/sample", options={"samplingConfig": {"enabled": True, "mode": "count", "blockSize": 2}}), "samplingConfig.blockCount")
    refused(call("transform/sample", options={"samplingConfig": {"enabled": True, "mode": "zz"}}), "'zz'")
    assert model_store.load_full_model(SID) == before
    done = call("session/snapshots/retarget", start="2030-01-01T00:00", end="2030-01-01T04:00", stepHours=2).json()
    assert done["snapshots"] == 3 and "objective" in done["notes"][0] and "1 h" in done["notes"][1]


# ── the master, other file formats, the journal and the model check ──────────


def test_a_filter_of_the_master_that_matches_nothing_is_refused_and_a_project_file_can_be_the_master(project: Project) -> None:
    saved = project.client.get("/api/project-file", params={"session_id": SID}).content

    def stored(name: str, content: bytes) -> Any:
        return project.client.post("/api/session/master/import", params={"session_id": SID}, files={"file": (name, content)})

    def derived(**flt: Any) -> Any:
        return project.client.post("/api/session/master/derive", json={"sessionId": SID, "mode": "remove", "filters": [flt]})

    refused(stored("x.zip", b"no project"), "is not a project")
    assert stored("master.db", saved).status_code == 200
    refused(derived(sheet="plants", column="name", values=["a"]), "plants")
    refused(derived(sheet="generators", column="colour", values=["a"]), "no column 'colour'")
    refused(derived(sheet="generators", column="name", values=[]), "choose the values")
    refused(derived(sheet="generators", column="name", values=["nobody"]), "nobody")


def test_a_file_that_cannot_hold_or_be_read_as_the_whole_project_says_so(project: Project) -> None:
    workbook = io.BytesIO()
    with pd.ExcelWriter(workbook) as book:
        pd.DataFrame([{"name": "b"}]).to_excel(book, sheet_name="buses", index=False)
        pd.DataFrame([{"name": "g", "bus": "b"}]).to_excel(book, sheet_name="Generators", index=False)
    read = project.client.post("/api/import/project/load", files={"file": ("w.xlsx", workbook.getvalue())})
    assert "Generators" in read.json()["notes"][0]

    plant = {**small()["generators"][0], "forced_outage_rate": 0.1}
    project.open({**small(), "generators": [plant], "notes": [{"text": "kept"}]})
    written = project.client.post("/api/export/pypsa-csv", json={"sessionId": SID})
    missing = unquote(written.headers["X-Ragnarok-Left-Out"])
    assert "the sheets notes" in missing and "forced_outage_rate of generators" in missing


def test_a_matpower_case_names_what_the_model_does_not_take_over(project: Project) -> None:
    case = """mpc.baseMVA = 100;
mpc.bus = [1 3 0 0 0 0 1 1 0 380 1 1.1 0.9; 2 1 50 0 0 0 1 1 0 380 1 1.1 0.9];
mpc.gen = [1 50 0 100 -100 1 100 0 200 10];
mpc.branch = [1 2 0.01 0.1 0 0 0 0 0 0 1 -360 360];
mpc.gencost = [2 0 0 3 0 20 0];"""
    read = project.client.post("/api/import/matpower", files={"file": ("case.m", case.encode())})
    assert read.status_code == 200, read.text
    said = " ".join(read.json()["notes"])
    assert all(word in said for word in ("gencost", "Pmin", "G0", "1-2"))


def test_going_back_to_no_version_is_refused_and_the_model_check_names_what_a_run_is_refused_for(project: Project) -> None:
    gone = project.client.post("/api/session/journal/revert", json={"sessionId": SID, "toVersion": 9999})
    assert gone.status_code == 409 and "9999" in gone.text
    project.open({**small(), "generators": [{**small()["generators"][0], "p_nom": "ten"}]})
    report = project.client.post("/api/model-check", json={"sessionId": SID}).json()
    assert any("p_nom" in message for message in report["errors"]) and "refused" in report["verdict"]


def test_a_tool_of_mcp_refuses_a_name_it_does_not_have_and_a_forecast_needs_its_growth(project: Project) -> None:
    from backend.mcp import server

    with pytest.raises(Exception, match=r"(?s)cagr_pct.*not permitted"):
        asyncio.run(server.mcp.call_tool("forecast_demand", {"from_year": 2030, "to_year": 2031, "cagr_pct": 10}))
    refused(project.client.post("/api/session/snapshots/forecast", json={"sessionId": SID, "fromYear": 2030, "toYear": 2031}), "growthPct")
    refused(project.client.post("/api/transform/slice", json={"sessionId": SID, "buses": ["nowhere"]}), "nowhere")
    refused(project.client.post("/api/transform/slice", json={"sessionId": SID, "start": 0, "end": 9999}), "end 9999")
