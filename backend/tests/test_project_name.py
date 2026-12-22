"""The project name follows the project that is loaded: an import over MCP brings its own, an edit keeps it."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from backend.app.core.settings import app_state
from backend.app.core.session import model_store, session_store, sqlite_store
from backend.app.main import app
from backend.mcp import server
from backend.mcp.client import Config, RagnarokClient
from backend.mcp.tools.model import project_file as project_file_tools

SID = "named"
CONTROLS = app_state.CONTROLS_KEY


def _model(bus: str) -> dict[str, list[dict[str, Any]]]:
    return {"buses": [{"name": bus}], "snapshots": [{"snapshot": "2030-01-01 00:00"}]}


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> RagnarokClient:
    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path / "session")
    monkeypatch.setattr(server, "_FILE_DIR", tmp_path)
    monkeypatch.setenv("RAGNAROK_MCP_AUTONOMY", "auto")
    c = RagnarokClient(
        Config(api_base="http://testserver", session_id=SID, timeout=30.0), transport=httpx.ASGITransport(app=app),
    )
    monkeypatch.setattr(server, "_client", c)
    model_store.save_model(SID, _model("old"), filename="old_project", scenario_name="old")
    model_store.set_app_state(SID, {CONTROLS: json.dumps({"filename": "old_project", "snapshotEnd": 1})})
    return c


def _name() -> str:
    return model_store.get_meta(SID)["filename"]


def test_workbook_import_brings_its_name_and_an_edit_keeps_it(client, monkeypatch) -> None:
    async def parsed(data: bytes, filename: str, *, persist: bool) -> dict[str, Any]:
        return {"model": _model("new"), "filename": filename}

    monkeypatch.setattr(client, "import_project_file", parsed)
    (server._FILE_DIR / "new_project.xlsx").write_bytes(b"x")
    asyncio.run(project_file_tools.import_project("new_project.xlsx"))
    assert _name() == "new_project.xlsx"

    asyncio.run(client.merge_sheets({"carriers": [{"name": "gas"}]}))
    assert _name() == "new_project.xlsx"


def test_project_file_without_a_name_takes_the_file_name(client, tmp_path) -> None:
    state = {CONTROLS: json.dumps({"filename": "saved_as", "snapshotEnd": 1})}
    sqlite_store.build_file(_model("new"), tmp_path / "unnamed.db", app_state=state)
    out = asyncio.run(project_file_tools.import_project("unnamed.db"))
    assert out["filename"] == _name() == "unnamed.db"
    assert json.loads(model_store.get_app_state(SID)[CONTROLS])["filename"] == "unnamed.db"


def test_own_run_controls_belong_to_the_opened_name_and_carried_ones_do_not(client) -> None:
    own = {CONTROLS: json.dumps({"filename": "saved_as", "snapshotEnd": 1})}
    model_store.save_model(SID, _model("plain"), filename="plain")
    assert json.loads(model_store.get_app_state(SID)[CONTROLS])["filename"] == "old_project"
    model_store.save_model(SID, {**_model("own"), app_state.SHEET: app_state.to_rows(own)}, filename="opened_as")
    assert json.loads(model_store.get_app_state(SID)[CONTROLS]) == {"filename": "opened_as", "snapshotEnd": 1}
