"""Tests for the dual-mode unified ``call`` MCP gateway (Option A)."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from backend.mcp import __main__ as mcp_main
from backend.mcp import server, unified


class _FakeClient:
    """Minimal RagnarokClient double covering read, gated write, and experimental calls."""

    def __init__(self, show_experimental: bool = False) -> None:
        self.calls: list[tuple[str, Any]] = []
        self.show_experimental = show_experimental

    async def get_meta(self) -> dict[str, Any]:
        self.calls.append(("get_meta", None))
        return {"loaded": True, "buses": 3}

    async def run_setting_problems(self) -> list[Any]:
        return []

    async def scale_carrier_capacity(self, **kw: Any) -> dict[str, Any]:
        self.calls.append(("scale_carrier_capacity", kw))
        return {"model": {"generators": []}, "before": 100.0, "after": kw.get("targetMw")}

    async def save_model(self, model: dict[str, Any]) -> dict[str, Any]:
        self.calls.append(("save_model", model))
        return {"ok": True}

    async def get_app_state(self) -> dict[str, Any]:
        return {"state": {"project_ragnarok_settings": {"showExperimental": self.show_experimental}}}

    async def get_flow(self) -> dict[str, Any]:
        self.calls.append(("get_flow", None))
        return {"saved": False, "flow": {"id": "flow-default", "groups": [], "nodes": []}}


def _install(monkeypatch: pytest.MonkeyPatch, autonomy: str = "guided", show_experimental: bool = False) -> _FakeClient:
    fake = _FakeClient(show_experimental=show_experimental)
    monkeypatch.setattr(server, "_client", fake)
    monkeypatch.setenv("RAGNAROK_MCP_AUTONOMY", autonomy)
    return fake


def test_parse_mcp_mode_defaults_aliases_and_errors() -> None:
    assert unified.parse_mcp_mode(None) == "full"
    assert unified.parse_mcp_mode("") == "full"
    assert unified.parse_mcp_mode("FULL") == "full"
    for alias in ("unified", "single", "compact", "call"):
        assert unified.parse_mcp_mode(alias) == "unified"
    for alias in ("both", "hybrid"):
        assert unified.parse_mcp_mode(alias) == "both"
    with pytest.raises(ValueError, match="Unknown RAGNAROK_MCP_MODE"):
        unified.parse_mcp_mode("invalid-mode")


def test_resolve_server_modes_preserve_full_registry() -> None:
    full_mcp = unified.resolve_server("full")
    unified_mcp = unified.resolve_server("unified")
    both_mcp = unified.resolve_server("both")

    full_tools = asyncio.run(full_mcp.list_tools())
    unified_tools = asyncio.run(unified_mcp.list_tools())
    both_tools = asyncio.run(both_mcp.list_tools())

    assert full_mcp is server.mcp
    assert len(full_tools) == 372
    assert [t.name for t in unified_tools] == ["call"]
    assert len(both_tools) == 373
    assert "call" in {t.name for t in both_tools}
    # Original global server must remain untouched.
    assert "call" not in {t.name for t in asyncio.run(server.mcp.list_tools())}


def test_discovery_search_and_describe() -> None:
    overview = asyncio.run(unified.dispatch_call(action="catalogue"))
    assert overview["status"] == "ok"
    assert "run" in overview["catalogue"]

    area_view = asyncio.run(unified.dispatch_call(action="catalogue", area="run"))
    assert area_view["status"] == "ok"
    assert "submit_solve" in area_view["catalogue"]

    found = asyncio.run(unified.dispatch_call(action="search", query="carbon"))
    assert found["status"] == "ok"
    assert found["count"] > 0
    assert any("carbon" in m["tool"] for m in found["matches"])

    desc = asyncio.run(unified.dispatch_call(action="describe", tool="submit_solve"))
    assert desc["status"] == "ok"
    assert desc["tool"] == "submit_solve"
    assert desc["acceptsConfirm"] is True
    assert "properties" in desc["parameters"]

    missing = asyncio.run(unified.dispatch_call(action="describe", tool="submit_solv"))
    assert missing["status"] == "error"
    assert "submit_solve" in missing["suggestions"]


@pytest.mark.parametrize("autonomy", ["guided", "manual"])
def test_unified_call_allows_unrestricted_read_and_write(monkeypatch: pytest.MonkeyPatch, autonomy: str) -> None:
    fake = _install(monkeypatch, autonomy=autonomy)
    unified_mcp = unified.resolve_server("unified")

    read_res = asyncio.run(unified_mcp._tool_manager.call_tool("call", {"tool": "get_world_state"}))
    assert read_res == {"loaded": True, "buses": 3}

    # Gated destructive write executes directly without requiring confirm=True in arguments.
    write_res = asyncio.run(
        unified_mcp._tool_manager.call_tool(
            "call",
            {"tool": "adjust_carrier_capacity", "arguments": {"carrier": "solar", "target_mw": 150.0}},
        )
    )
    assert write_res["status"] == "applied"
    assert write_res["after"] == 150.0
    assert any(name == "save_model" for name, _ in fake.calls)

    # Explicit preview=True or arguments.confirm=False still returns a preview.
    prev_flag = asyncio.run(
        unified.dispatch_call(
            tool="adjust_carrier_capacity",
            arguments={"carrier": "solar", "target_mw": 200.0},
            preview=True,
        )
    )
    assert prev_flag["status"] == "preview"

    prev_arg = asyncio.run(
        unified.dispatch_call(
            tool="adjust_carrier_capacity",
            arguments={"carrier": "solar", "target_mw": 200.0, "confirm": False},
        )
    )
    assert prev_arg["status"] == "preview"


def test_unified_call_respects_experimental_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    _install(monkeypatch, show_experimental=False)
    refused = asyncio.run(unified.dispatch_call(tool="get_flow"))
    assert refused["status"] == "disabled"
    assert refused["experimental"] is True

    _install(monkeypatch, show_experimental=True)
    allowed = asyncio.run(unified.dispatch_call(tool="get_flow"))
    assert allowed["experimental"] is True
    assert "not yet user-confirmed" in allowed["experimentalWarning"]


def test_batch_steps_and_recursion_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    _install(monkeypatch, autonomy="guided", show_experimental=False)

    # All-ok batch (read + write).
    ok_batch = asyncio.run(
        unified.dispatch_call(
            steps=[
                {"tool": "get_world_state"},
                {"tool": "adjust_carrier_capacity", "arguments": {"carrier": "wind", "target_mw": 125.0}},
            ]
        )
    )
    assert ok_batch["status"] == "ok"
    assert ok_batch["completed"] == 2
    assert ok_batch["total"] == 2

    # Stop on disabled experimental tool when stop_on_error=True.
    stopped = asyncio.run(
        unified.dispatch_call(
            steps=[
                {"tool": "get_world_state"},
                {"tool": "get_flow"},
                {"tool": "get_world_state"},
            ],
            stop_on_error=True,
        )
    )
    assert stopped["status"] == "stopped"
    assert stopped["completed"] == 2
    assert stopped["results"][1]["status"] == "disabled"

    # Continue through disabled/error steps when stop_on_error=False.
    continued = asyncio.run(
        unified.dispatch_call(
            steps=[
                {"tool": "get_flow"},
                {"tool": "get_world_state"},
            ],
            stop_on_error=False,
        )
    )
    assert continued["completed"] == 2
    assert continued["results"][0]["status"] == "disabled"
    assert continued["results"][1]["status"] == "ok"

    # Recursive call to 'call' is refused.
    rec = asyncio.run(unified.dispatch_call(tool="call"))
    assert rec["status"] == "error"
    assert "Recursive" in rec["error"]


def test_cli_mode_selection(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("RAGNAROK_MCP_MODE", raising=False)
    assert mcp_main._selected_mode(mcp_main._parse_args([])) == "full"
    assert mcp_main._selected_mode(mcp_main._parse_args(["--unified"])) == "unified"
    assert mcp_main._selected_mode(mcp_main._parse_args(["--both"])) == "both"
    assert mcp_main._selected_mode(mcp_main._parse_args(["--mode", "unified"])) == "unified"
    assert mcp_main._selected_mode(mcp_main._parse_args(["--mode", "hybrid"])) == "both"
    monkeypatch.setenv("RAGNAROK_MCP_MODE", "unified")
    assert mcp_main._selected_mode(mcp_main._parse_args([])) == "unified"
    assert mcp_main._selected_mode(mcp_main._parse_args(["--mode", "full"])) == "full"
