"""Tests for the experimental-function registry, config bundle, and MCP gating."""
from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from backend.app.project_settings import config_provider
from backend.mcp import experimental as mcp_exp
from backend.mcp import server as mcp_server
from backend.mcp.catalogue import render_catalogue
from backend.mcp.tools.analysis import studies as study_tools


def _run(coro: Any) -> Any:
    return asyncio.run(coro)


class _StubClient:
    """Minimal MCP client stub with configurable ``showExperimental`` app state."""

    def __init__(self, *, show_experimental: bool | None = None) -> None:
        self.show_experimental = show_experimental
        self.calls: list[str] = []

    async def get_app_state(self) -> dict[str, Any]:
        if self.show_experimental is None:
            return {"state": {}}
        return {
            "state": {
                mcp_exp.SETTINGS_KEY: json.dumps({"showExperimental": self.show_experimental}),
            }
        }

    async def physical_risk_libraries(self) -> dict[str, Any]:
        self.calls.append("physical_risk_libraries")
        return {"hazards": ["flood"]}

    async def get_market_rules(self) -> dict[str, Any]:
        self.calls.append("list_market_rules")
        return {"groups": [], "names": [], "rows": [], "missing": []}

    async def _get(self, path: str, params: Any = None) -> dict[str, Any]:
        if path == "/api/chain/runs":
            self.calls.append("list_chain_runs")
            return {"runs": []}
        return {}

    async def get_analytics(self, run_name: str) -> dict[str, Any]:
        self.calls.append(f"get_analytics:{run_name}")
        return {"result": {"adequacy": {"lole": 0.0}, "outageMc": {"meanLole": 1.2}}}

    async def submit_solve(self, scenario: Any, options: Any, *, staged: bool = False) -> dict[str, Any]:
        self.calls.append("submit_solve")
        return {"dryRun": True, "status": "checked", "options": options}


def _patch_client(monkeypatch: pytest.MonkeyPatch, stub: _StubClient) -> None:
    monkeypatch.setattr(mcp_server, "_client", stub)


# ── Registry integrity & config bundle ────────────────────────────────────────


def test_experimental_json_matches_registered_tools_and_studies() -> None:
    cfg = mcp_exp.load_experimental_config()
    entries = cfg["entries"]
    assert len(entries) >= 13
    assert isinstance(cfg.get("confirmed"), list)

    registered_tools = {t.name for t in mcp_server.mcp._tool_manager.list_tools()}
    registered_studies = {s["id"] for s in study_tools.STUDIES}

    seen_ids: set[str] = set()
    for entry in entries:
        assert entry["id"] not in seen_ids, f"duplicate entry id: {entry['id']}"
        seen_ids.add(entry["id"])
        assert entry["function"] and entry["items"] and entry["label"] and entry["reason"]
        for tool_name in entry.get("mcp_tools") or []:
            assert tool_name in registered_tools, f"unknown MCP tool in experimental.json: {tool_name}"
        for study_id in entry.get("studies") or []:
            assert study_id in registered_studies, f"unknown study id in experimental.json: {study_id}"


def test_config_bundle_exposes_experimental_registry() -> None:
    bundle = config_provider.load_bundle()
    payload = bundle.to_json()
    assert "experimental" in payload
    assert payload["experimental"] == mcp_exp.load_experimental_config()


# ── MCP tool gating (OFF -> refused, ON -> warning) ───────────────────────────


@pytest.mark.parametrize("tool_name", ["physical_risk_libraries", "list_market_rules", "list_chain_runs"])
def test_experimental_mcp_tool_refused_when_off(monkeypatch: pytest.MonkeyPatch, tool_name: str) -> None:
    stub = _StubClient(show_experimental=False)
    _patch_client(monkeypatch, stub)

    out = _run(mcp_server.mcp._tool_manager.call_tool(tool_name, {}))
    assert out["status"] == "disabled"
    assert out["experimental"] is True
    assert out["tool"] == tool_name
    assert "Settings" in out["howToEnable"]
    assert stub.calls == [], "underlying client method must not run when disabled"


def test_experimental_mcp_tool_refused_by_default_when_setting_absent(monkeypatch: pytest.MonkeyPatch) -> None:
    stub = _StubClient(show_experimental=None)
    _patch_client(monkeypatch, stub)

    out = _run(mcp_server.mcp._tool_manager.call_tool("physical_risk_libraries", {}))
    assert out["status"] == "disabled"
    assert stub.calls == []


@pytest.mark.parametrize("tool_name", ["physical_risk_libraries", "list_market_rules", "list_chain_runs"])
def test_experimental_mcp_tool_runs_with_warning_when_on(monkeypatch: pytest.MonkeyPatch, tool_name: str) -> None:
    stub = _StubClient(show_experimental=True)
    _patch_client(monkeypatch, stub)

    out = _run(mcp_server.mcp._tool_manager.call_tool(tool_name, {}))
    assert out.get("status") != "disabled"
    assert out["experimental"] is True
    assert "not yet user-confirmed" in out["experimentalWarning"]
    assert stub.calls == [tool_name]


# ── Experimental run options & studies ────────────────────────────────────────


def test_submit_solve_gates_experimental_options(monkeypatch: pytest.MonkeyPatch) -> None:
    off_stub = _StubClient(show_experimental=False)
    _patch_client(monkeypatch, off_stub)

    # Core option passes freely when OFF.
    core = _run(mcp_server.mcp._tool_manager.call_tool(
        "submit_solve", {"options": {"dryRun": True}, "confirm": True},
    ))
    assert core["status"] == "checked"
    assert "experimentalWarning" not in core
    assert off_stub.calls == ["submit_solve"]

    # Experimental option refused when OFF.
    off_stub.calls.clear()
    refused = _run(mcp_server.mcp._tool_manager.call_tool(
        "submit_solve",
        {"options": {"dryRun": True, "outageMcConfig": {"enabled": True}}, "confirm": True},
    ))
    assert refused["status"] == "disabled"
    assert "outageMcConfig" in refused["detail"]
    assert off_stub.calls == []

    # Experimental option succeeds with warning when ON.
    on_stub = _StubClient(show_experimental=True)
    _patch_client(monkeypatch, on_stub)
    allowed = _run(mcp_server.mcp._tool_manager.call_tool(
        "submit_solve",
        {"options": {"dryRun": True, "outageMcConfig": {"enabled": True}}, "confirm": True},
    ))
    assert allowed["status"] == "checked"
    assert allowed["experimental"] is True
    assert "experimentalWarning" in allowed
    assert on_stub.calls == ["submit_solve"]


def test_get_study_result_and_describe_studies_mark_experimental(monkeypatch: pytest.MonkeyPatch) -> None:
    off_stub = _StubClient(show_experimental=False)
    _patch_client(monkeypatch, off_stub)

    # Core study works when OFF.
    core = _run(mcp_server.mcp._tool_manager.call_tool(
        "get_study_result", {"run_name": "r1", "study": "adequacy"},
    ))
    assert core["ran"] is True
    assert "experimentalWarning" not in core

    # Experimental study refused when OFF.
    refused = _run(mcp_server.mcp._tool_manager.call_tool(
        "get_study_result", {"run_name": "r1", "study": "outage-mc"},
    ))
    assert refused["status"] == "disabled"
    assert "outage-mc" in refused["detail"]

    # Experimental study returns warning when ON.
    on_stub = _StubClient(show_experimental=True)
    _patch_client(monkeypatch, on_stub)
    allowed = _run(mcp_server.mcp._tool_manager.call_tool(
        "get_study_result", {"run_name": "r1", "study": "outage-mc"},
    ))
    assert allowed["ran"] is True
    assert allowed["experimental"] is True
    assert "experimentalWarning" in allowed

    # describe_studies flags experimental studies and leaves core studies unmarked.
    described = _run(study_tools.describe_studies())
    by_id = {s["id"]: s for s in described["studies"]}
    assert by_id["outage-mc"].get("experimental") is True
    assert by_id["market-simulation"].get("experimental") is True
    assert by_id["bid-strategy"].get("experimental") is True
    assert by_id["asset-swap"].get("experimental") is True
    assert by_id["ess"].get("experimental") is True
    assert "experimental" not in by_id["adequacy"]
    assert "experimental" not in by_id["merchant"]
    assert "experimental" not in by_id["ppa"]


def test_tool_catalogue_marks_experimental_tools() -> None:
    tools = mcp_server.mcp._tool_manager.list_tools()
    overview = render_catalogue(tools)
    assert "experimental" in overview
    market_text = render_catalogue(tools, "market")
    assert "[R, experimental] list_market_rules:" in market_text
    pr_text = render_catalogue(tools, "physical_risk")
    assert "[R, experimental] physical_risk_libraries:" in pr_text
    comp_text = render_catalogue(tools, "composites")
    assert "experimental]" not in comp_text
