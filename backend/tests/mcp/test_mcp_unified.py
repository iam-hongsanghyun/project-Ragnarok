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
    assert unified.parse_mcp_mode(None) == "unified"
    assert unified.parse_mcp_mode("") == "unified"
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
    assert len(full_tools) == 381
    assert [t.name for t in unified_tools] == ["call"]
    assert len(both_tools) == 382  # and call
    assert "call" in {t.name for t in both_tools}
    # Original global server must remain untouched.
    assert "call" not in {t.name for t in asyncio.run(server.mcp.list_tools())}


def test_discovery_search_and_describe(monkeypatch: pytest.MonkeyPatch) -> None:
    class Project:
        async def get_app_state(self) -> dict[str, Any]:
            return {"state": {}}

    monkeypatch.setattr(server, "_client", Project())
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
    assert mcp_main._selected_mode(mcp_main._parse_args([])) == "unified"
    assert mcp_main._selected_mode(mcp_main._parse_args(["--full"])) == "full"
    assert mcp_main._selected_mode(mcp_main._parse_args(["--unified"])) == "unified"
    assert mcp_main._selected_mode(mcp_main._parse_args(["--both"])) == "both"
    assert mcp_main._selected_mode(mcp_main._parse_args(["--mode", "unified"])) == "unified"
    assert mcp_main._selected_mode(mcp_main._parse_args(["--mode", "full"])) == "full"
    assert mcp_main._selected_mode(mcp_main._parse_args(["--mode", "hybrid"])) == "both"
    monkeypatch.setenv("RAGNAROK_MCP_MODE", "full")
    assert mcp_main._selected_mode(mcp_main._parse_args([])) == "full"
    assert mcp_main._selected_mode(mcp_main._parse_args(["--unified"])) == "unified"


class _FakeSession:
    def __init__(self, *, fail: bool = False) -> None:
        self.count = 0
        self.fail = fail

    async def send_tool_list_changed(self) -> None:
        self.count += 1
        if self.fail:
            raise RuntimeError("client disconnected")


class _FakeContext:
    def __init__(self, *, fail: bool = False) -> None:
        self.session = _FakeSession(fail=fail)


def test_list_changed_capability_and_ctx_hidden_from_schema() -> None:
    from mcp.server.lowlevel.server import NotificationOptions

    unified_mcp = unified.resolve_server("unified")
    both_mcp = unified.resolve_server("both")

    for srv in (unified_mcp, both_mcp):
        opts = srv._mcp_server.create_initialization_options()
        assert opts.capabilities.tools is not None
        assert opts.capabilities.tools.listChanged is True

        custom = srv._mcp_server.create_initialization_options(
            NotificationOptions(prompts_changed=True, tools_changed=False)
        )
        assert custom.capabilities.prompts is not None
        assert custom.capabilities.prompts.listChanged is True
        assert custom.capabilities.tools is not None
        assert custom.capabilities.tools.listChanged is True

    tools = asyncio.run(unified_mcp.list_tools())
    assert [t.name for t in tools] == ["call"]
    props = tools[0].inputSchema.get("properties", {})
    assert "ctx" not in props
    assert "mode" in props
    assert "tools" in props


def test_runtime_exposure_switching_both_unified_and_full(monkeypatch: pytest.MonkeyPatch) -> None:
    _install(monkeypatch)
    unified_mcp = unified.resolve_server("unified")
    call_obj = unified_mcp._tool_manager._tools["call"]
    ctx = _FakeContext()

    initial = asyncio.run(
        unified.dispatch_call(action="mode", target_server=unified_mcp, call_tool_obj=call_obj, ctx=ctx)
    )
    assert initial["status"] == "ok"
    assert initial["mode"] == "unified"
    assert initial["callExposed"] is True
    assert initial["exposedCount"] == 1
    assert initial["individualExposedCount"] == 0
    assert initial["totalAvailable"] == 381
    assert initial["listChangedSupported"] is True
    assert ctx.session.count == 0

    # Expand to 'both' (all 381 individual tools + call)
    expanded = asyncio.run(
        unified.dispatch_call(
            action="expose",
            mode="both",
            target_server=unified_mcp,
            call_tool_obj=call_obj,
            ctx=ctx,
        )
    )
    assert expanded["status"] == "ok"
    assert expanded["mode"] == "both"
    assert expanded["previousMode"] == "unified"
    assert expanded["changed"] is True
    assert expanded["notified"] is True
    assert expanded["exposedCount"] == 382
    assert ctx.session.count == 1
    assert len(asyncio.run(unified_mcp.list_tools())) == 382

    # Invoke a newly exposed individual tool directly on the server.
    world = asyncio.run(unified_mcp._tool_manager.call_tool("get_world_state", {}))
    assert world == {"loaded": True, "buses": 3}

    # No-op switch does not send redundant notification.
    noop = asyncio.run(
        unified.dispatch_call(
            action="expose",
            mode="both",
            target_server=unified_mcp,
            call_tool_obj=call_obj,
            ctx=ctx,
        )
    )
    assert noop["changed"] is False
    assert noop["notified"] is False
    assert ctx.session.count == 1

    # Collapse back to 'unified'
    collapsed = asyncio.run(
        unified.dispatch_call(
            action="collapse",
            target_server=unified_mcp,
            call_tool_obj=call_obj,
            ctx=ctx,
        )
    )
    assert collapsed["mode"] == "unified"
    assert collapsed["changed"] is True
    assert collapsed["notified"] is True
    assert ctx.session.count == 2
    assert [t.name for t in asyncio.run(unified_mcp.list_tools())] == ["call"]

    # Switch to 'full' (381 individual tools, 'call' removed)
    full_res = asyncio.run(
        unified.dispatch_call(
            action="expose",
            mode="full",
            target_server=unified_mcp,
            call_tool_obj=call_obj,
            ctx=ctx,
        )
    )
    assert full_res["mode"] == "full"
    assert full_res["callExposed"] is False
    assert full_res["exposedCount"] == 381
    assert full_res["notified"] is True
    assert "call" not in {t.name for t in asyncio.run(unified_mcp.list_tools())}
    assert "reconnect or restart" in full_res["note"]

    # Global server.mcp remains untouched.
    assert "call" not in {t.name for t in asyncio.run(server.mcp.list_tools())}
    assert len(asyncio.run(server.mcp.list_tools())) == 381


def test_runtime_selective_exposure_hide_and_errors() -> None:
    unified_mcp = unified.resolve_server("unified")
    call_obj = unified_mcp._tool_manager._tools["call"]
    ctx = _FakeContext()

    # Expose by area='run'
    area_res = asyncio.run(
        unified.dispatch_call(
            action="expose",
            area="run",
            target_server=unified_mcp,
            call_tool_obj=call_obj,
            ctx=ctx,
        )
    )
    assert area_res["status"] == "ok"
    assert area_res["mode"] == "partial"
    assert "run" in area_res["exposedAreas"]
    names = {t.name for t in asyncio.run(unified_mcp.list_tools())}
    assert "call" in names
    assert "submit_solve" in names

    # Additive merge by tools=[...]
    add_res = asyncio.run(
        unified.dispatch_call(
            action="expose",
            tools=["get_analytics"],
            target_server=unified_mcp,
            call_tool_obj=call_obj,
            ctx=ctx,
        )
    )
    assert add_res["status"] == "ok"
    names = {t.name for t in asyncio.run(unified_mcp.list_tools())}
    assert {"call", "submit_solve", "get_analytics"} <= names

    # Replace existing selective tools
    rep_res = asyncio.run(
        unified.dispatch_call(
            action="expose",
            tools=["submit_solve", "get_analytics"],
            arguments={"replace": True},
            target_server=unified_mcp,
            call_tool_obj=call_obj,
            ctx=ctx,
        )
    )
    assert rep_res["status"] == "ok"
    assert rep_res["individualExposedCount"] == 2
    assert {t.name for t in asyncio.run(unified_mcp.list_tools())} == {"call", "submit_solve", "get_analytics"}

    # Hide one tool (call always stays)
    hide_res = asyncio.run(
        unified.dispatch_call(
            action="hide",
            tools=["get_analytics", "call"],
            target_server=unified_mcp,
            call_tool_obj=call_obj,
            ctx=ctx,
        )
    )
    assert hide_res["status"] == "ok"
    assert hide_res["callExposed"] is True
    assert {t.name for t in asyncio.run(unified_mcp.list_tools())} == {"call", "submit_solve"}

    # Hide last tool returns mode='unified'
    hide_last = asyncio.run(
        unified.dispatch_call(
            action="hide",
            tools=["submit_solve"],
            target_server=unified_mcp,
            call_tool_obj=call_obj,
            ctx=ctx,
        )
    )
    assert hide_last["mode"] == "unified"
    assert [t.name for t in asyncio.run(unified_mcp.list_tools())] == ["call"]

    # Error handling: unknown area, unknown tool with suggestions, invalid mode, empty hide, no target_server
    bad_area = asyncio.run(
        unified.dispatch_call(action="expose", area="nope", target_server=unified_mcp, call_tool_obj=call_obj)
    )
    assert bad_area["status"] == "error"
    assert "validAreas" in bad_area

    bad_tool = asyncio.run(
        unified.dispatch_call(
            action="expose", tools=["submit_solv"], target_server=unified_mcp, call_tool_obj=call_obj
        )
    )
    assert bad_tool["status"] == "error"
    assert "submit_solve" in bad_tool["suggestions"]["submit_solv"]

    bad_mode = asyncio.run(
        unified.dispatch_call(action="expose", mode="bogus", target_server=unified_mcp, call_tool_obj=call_obj)
    )
    assert bad_mode["status"] == "error"
    assert "validModes" in bad_mode

    empty_hide = asyncio.run(
        unified.dispatch_call(action="hide", target_server=unified_mcp, call_tool_obj=call_obj)
    )
    assert empty_hide["status"] == "error"

    no_srv = asyncio.run(unified.dispatch_call(action="mode"))
    assert no_srv["status"] == "error"

    # Notification failures are non-fatal.
    failing_ctx = _FakeContext(fail=True)
    res = asyncio.run(
        unified.dispatch_call(
            action="expose",
            tools=["submit_solve"],
            target_server=unified_mcp,
            call_tool_obj=call_obj,
            ctx=failing_ctx,
        )
    )
    assert res["status"] == "ok"
    assert res["changed"] is True
    assert res["notified"] is False
    assert "client disconnected" in res["notifyError"]
