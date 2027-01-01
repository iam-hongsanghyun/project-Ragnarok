"""The function checks of project files, sheet edits and the tools that change a model: what is asked for is done, and what cannot be done is said."""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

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
    for words in ("generators.p_nom", "'1,000'", "generators.committable", "'maybe'", "loads-p_set, column 'l'", "'ten'"):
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
