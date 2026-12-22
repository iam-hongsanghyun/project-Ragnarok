"""Frontend plug-ins of a project: the route and the MCP tools change the string the browser keeps, and run no code."""
from __future__ import annotations

import asyncio
import io
import json
import zipfile
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import HTTPException

from backend.app.core.extensions import frontend_plugins as fp
from backend.app.core.session import model_store, session_store
from backend.app.main import app
from backend.mcp import server
from backend.mcp.client import Config, RagnarokAPIError, RagnarokClient
from backend.mcp.tools.core import extensions as tools

MANIFEST = {"id": "demo", "name": "Demo", "version": "1.0"}


def package(files: dict[str, str | bytes], folder: str = "") -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, body in files.items():
            archive.writestr(folder + name, body)
    return buffer.getvalue()


def run(coro: Any) -> Any:
    return asyncio.run(coro)


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> RagnarokClient:
    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path / "session")
    monkeypatch.setenv("RAGNAROK_MCP_AUTONOMY", "auto")  # even then a new package is shown first
    monkeypatch.setattr(server, "_FILE_DIR", tmp_path)
    c = RagnarokClient(Config(api_base="http://testserver", session_id="plug", timeout=30.0), transport=httpx.ASGITransport(app=app))
    monkeypatch.setattr(server, "_client", c)
    return c


@pytest.mark.parametrize("folder", ["", "demo-1.0/"])
def test_a_package_is_stored_as_the_browser_stores_it(folder: str) -> None:
    parsed = fp.parse_package(package({"module.json": "\ufeff" + json.dumps(MANIFEST), "index.js": "module.exports = {};", "lib/a.js": "1"}, folder))
    assert parsed == {"id": "demo", "name": "Demo", "version": "1.0", "manifest": MANIFEST,
                      "files": {"module.json": json.dumps(MANIFEST), "index.js": "module.exports = {};", "lib/a.js": "1"}}


@pytest.mark.parametrize(("files", "word"), [
    ({"index.js": ""}, "module.json"),
    ({"module.json": "{"}, "not valid JSON"),
    ({"module.json": "[]"}, "object"),
    ({"module.json": "{}", "index.js": ""}, '"id"'),
    ({"module.json": json.dumps(MANIFEST)}, "index.js"),
    ({"module.json": json.dumps(MANIFEST), "plugin.py": ""}, "backend plug-in"),
])
def test_a_package_that_could_not_run_is_refused(files: dict[str, str | bytes], word: str) -> None:
    with pytest.raises(HTTPException, match=".") as err:
        fp.parse_package(package(files))
    assert err.value.status_code == 400 and word in err.value.detail
    with pytest.raises(HTTPException):
        fp.parse_package(b"no zip")


def test_tools_preview_then_change_the_project(client: RagnarokClient, tmp_path: Path) -> None:
    folder = tmp_path / "demo"
    folder.mkdir()
    (folder / "module.json").write_text(json.dumps(MANIFEST), encoding="utf-8")
    (folder / "index.js").write_text("throw new Error('ran');", encoding="utf-8")
    with pytest.raises(RagnarokAPIError, match="No project"):
        run(tools.list_frontend_plugins())
    model_store.save_model("plug", {"buses": [{"name": "b"}]})
    mine = {"id": "mine", "name": "Mine", "manifest": {"id": "mine"}, "files": {"index.js": ""}}
    model_store.set_app_state("plug", {fp.KEY: json.dumps([mine]), "ui:x": "1"})

    shown = run(tools.install_frontend_plugin("demo"))
    assert shown["status"] == "preview" and shown["replaces"] is None and set(shown["plugin"]["files"]) == {"index.js", "module.json"}
    assert [p["id"] for p in run(tools.list_frontend_plugins())["plugins"]] == ["mine"]
    assert run(tools.install_frontend_plugin("demo", confirm=True))["installed"] is True
    assert run(tools.install_frontend_plugin("demo"))["replaces"]["version"] == "1.0"

    state = model_store.get_app_state("plug") or {}
    stored = json.loads(state[fp.KEY])  # the string the browser reads
    assert stored[0] == mine and stored[1]["files"]["index.js"].startswith("throw") and state["ui:x"] == "1"
    assert run(tools.list_frontend_plugins("demo"))["plugin"] == stored[1]
    assert run(tools.uninstall_frontend_plugin("mine", confirm=True)) == {"id": "mine", "removed": True}
    assert [p["id"] for p in run(tools.list_frontend_plugins())["plugins"]] == ["demo"]
    with pytest.raises(RagnarokAPIError, match="demo"):
        run(tools.uninstall_frontend_plugin("mine", confirm=True))
