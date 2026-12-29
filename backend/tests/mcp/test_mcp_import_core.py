"""MCP import and settings tools: what an import reports and leaves alone, and settings put back to their default."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from backend.app.main import app
from backend.app.session import session_store
from backend.mcp import server
from backend.mcp.client import Config, RagnarokAPIError, RagnarokClient
from backend.mcp.tools.app import session as session_tools
from backend.mcp.tools.model import project_file as project_file_tools
from backend.mcp.tools.model import pypsa_io as pypsa_io_tools
from backend.mcp.tools.run import live as live_tools
from backend.mcp.tools.run import run_settings as run_settings_tools
from backend.mcp.tools.settings import settings as settings_tools
from backend.mcp.tools.tools import importers as importers_tools

SNAPS = [f"2030-01-01T{h:02d}:00:00" for h in range(4)]


def _model(bus: str) -> dict[str, list[dict[str, Any]]]:
    return {
        "buses": [{"name": bus}],
        "snapshots": [{"snapshot": s} for s in SNAPS],
        "generators": [{"name": f"g_{bus}", "bus": bus, "p_nom": 5.0}],
    }


FETCHED = {
    "iso3": "KOR", "label": "Korea", "dataset_ids": ["plants"], "preview": {"rows": 1},
    "fragment": {"sheets": {"buses": [{"name": "new"}]}, "snapshots": []},
}


@pytest.fixture(autouse=True)
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> RagnarokClient:
    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path / "session")
    monkeypatch.setattr(server, "_FILE_DIR", tmp_path)
    monkeypatch.setenv("RAGNAROK_MCP_AUTONOMY", "guided")
    c = RagnarokClient(Config(api_base="http://testserver", session_id="default", timeout=30.0), transport=httpx.ASGITransport(app=app))
    monkeypatch.setattr(server, "_client", c)
    run(c.save_model(_model("old"), filename="old"))

    async def fetched(*_a: Any, **_k: Any) -> Any:
        return FETCHED

    for name in ("import_dataset", "one_click_model", "build_starter_pack"):
        monkeypatch.setattr(c, name, fetched)
    return c


def run(coro: Any) -> Any:
    return asyncio.run(coro)


def buses() -> list[str]:
    return [r["name"] for r in run(session_tools.read_sheet("buses"))["rows"]]


@pytest.mark.parametrize("fetch", [
    lambda **k: importers_tools.import_dataset("KOR", ["plants"], **k),
    lambda **k: importers_tools.one_click_model("KOR", ["plants"], **k),
    lambda **k: importers_tools.build_starter_pack("KOR", "2030", **k),
])
def test_preview_only_reports_the_data_and_writes_nothing(fetch: Any) -> None:
    out = run(fetch(preview_only=True))
    assert out["rowsPerSheet"] == {"buses": 1} and out["written"] is False
    assert buses() == ["old"]


def test_one_click_model_adds_or_replaces() -> None:
    assert run(importers_tools.one_click_model("KOR", datasets=["plants"], confirm=True, replace=False))["mode"] == "merge"
    assert buses() == ["old", "new"]
    assert run(importers_tools.one_click_model("KOR", datasets=["plants"], confirm=True))["mode"] == "replace"
    assert buses() == ["new"]


def test_a_pack_that_replaces_the_model_brings_its_snapshots(client: RagnarokClient, monkeypatch) -> None:
    # An importer gives its hours as a list beside the sheets.
    async def fetched(*_a: Any, **_k: Any) -> Any:
        sheets = {**_model("new"), "loads": [{"name": "d", "bus": "new"}],
                  "loads-p_set": [{"snapshot": "2024-01-01 00:00", "d": 5.0}, {"snapshot": "2024-01-01 01:00", "d": 6.0}]}
        sheets.pop("snapshots", None)
        return {**FETCHED, "fragment": {"sheets": sheets, "snapshots": ["2024-01-01 00:00", "2024-01-01 01:00"]}}

    monkeypatch.setattr(client, "build_starter_pack", fetched)
    run(importers_tools.build_starter_pack("KOR", "2030", confirm=True))
    assert len(run(session_tools.read_sheet("snapshots"))["rows"]) == 2
    assert buses() == ["new"]


def test_import_project_loads_the_files_run_controls_and_names_its_run(client: RagnarokClient, monkeypatch, tmp_path: Path) -> None:
    async def parsed(data: bytes, filename: str, *, persist: bool) -> dict[str, Any]:
        return {"model": _model("new"), "filename": filename, "scenario": {"carbonPrice": 70, "discountRate": 0.04},
                "options": {"snapshotStart": 1, "snapshotEnd": 3}, "runName": "stored"}

    monkeypatch.setattr(client, "import_project_file", parsed)
    (tmp_path / "p.zip").write_bytes(b"x")
    out = run(project_file_tools.import_project("p.zip", confirm=True))
    assert out["run"] == "stored" and out["runWindow"] == {"snapshotStart": 1, "snapshotEnd": 3, "snapshotCount": 4}
    controls = run(live_tools.get_run_controls())["controls"]
    assert controls["carbonPrice"] == 70 and controls["discountRate"] == 0.04


def test_an_empty_file_does_not_replace_the_model(client: RagnarokClient, monkeypatch, tmp_path: Path) -> None:
    async def empty(*_a: Any, **_k: Any) -> dict[str, Any]:
        return {"model": {"snapshots": [{"snapshot": "now"}], "buses": []}, "runName": None}

    monkeypatch.setattr(client, "import_project_file", empty)
    monkeypatch.setattr(client, "import_network_file", empty)
    for name, tool in (("e.xlsx", project_file_tools.import_project), ("e.nc", pypsa_io_tools.import_network)):
        (tmp_path / name).write_bytes(b"x")
        assert "no component rows" in run(tool(name, confirm=True))["error"]
    assert buses() == ["old"]


def _value(name: str) -> Any:
    return next(r["value"] for r in run(run_settings_tools.get_run_settings())["settings"] if r["setting"] == name)


def test_reset_puts_settings_back_to_their_default() -> None:
    run(run_settings_tools.set_run_settings({"loadSheddingCost": 5, "windowEnd": SNAPS[1], "limitResultRows": 9}, confirm=True))
    assert _value("limitResultRows") == 9
    run(run_settings_tools.set_run_settings(reset=["loadSheddingCost", "windowEnd", "limitResultRows"], confirm=True))
    table = {r["setting"]: r for r in run(run_settings_tools.get_run_settings())["settings"]}
    assert table["loadSheddingCost"]["value"] == table["loadSheddingCost"]["default"]
    assert table["windowEnd"]["value"] == SNAPS[-1] and table["limitResultRows"]["value"] is None
    run(run_settings_tools.set_run_settings({"dateFormat": "dmy", "queuePollSeconds": 9}, confirm=True))
    out = run(run_settings_tools.set_run_settings({"queuePollSeconds": 4}, reset=["dateFormat", "queuePollSeconds"], confirm=True))
    assert out["settings"] and _value("dateFormat") == "auto" and _value("queuePollSeconds") == 4
    with pytest.raises(RagnarokAPIError, match="nope"):
        run(run_settings_tools.set_run_settings(reset=["nope"], confirm=True))
    for call in ({"values": {"enabledModules": "Data"}}, {"reset": ["enabledModules"]}):
        with pytest.raises(RagnarokAPIError, match="all modules are always on"):
            run(run_settings_tools.set_run_settings(**call, confirm=True))


def test_get_app_state_can_be_narrowed(client: RagnarokClient) -> None:
    run(client.set_app_state({"ui:card:a": json.dumps(1), "other": "22"}, replace=False))
    assert run(settings_tools.get_app_state(prefix="ui:card:"))["state"] == {"ui:card:a": "1"}
    assert run(settings_tools.get_app_state(keys=["other"], names_only=True))["state"] == {"other": 2}
