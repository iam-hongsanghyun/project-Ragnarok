"""MCP tests for Flow tools: Experimental gating (OFF refused, ON warning) and export/import round-trip."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from backend.mcp import experimental as mcp_exp
from backend.mcp import server as mcp_server
from backend.run.flow.schema import default_flow


def _run(coro: Any) -> Any:
    return asyncio.run(coro)


class _FlowStubClient:
    def __init__(self, *, show_experimental: bool) -> None:
        self.show_experimental = show_experimental
        self.flow = default_flow()
        self.calls: list[str] = []

    async def get_app_state(self) -> dict[str, Any]:
        return {"state": {mcp_exp.SETTINGS_KEY: json.dumps({"showExperimental": self.show_experimental})}}

    async def get_flow(self) -> dict[str, Any]:
        self.calls.append("get_flow")
        return {"saved": True, "flow": self.flow, "plan": {"totalSteps": 3}}

    async def save_flow(self, flow: dict[str, Any]) -> dict[str, Any]:
        self.calls.append("save_flow")
        self.flow = flow
        return {"saved": True, "flow": flow}

    async def plan_flow(self, **kw: Any) -> dict[str, Any]:
        self.calls.append("plan_flow")
        return {"totalSteps": len(self.flow["nodes"]), "cachedCount": 0, "staleCount": len(self.flow["nodes"])}

    async def run_flow(self, **kw: Any) -> dict[str, Any]:
        self.calls.append("run_flow")
        return {"dryRun": kw.get("dry_run", False), "submittedJobs": []}

    async def export_flow(self, include_model: bool = False) -> dict[str, Any]:
        self.calls.append("export_flow")
        return {"format": "ragnarok-flow", "version": 1, "mode": "package" if include_model else "template", "flow": self.flow}

    async def import_flow(self, package: dict[str, Any], load_model: bool = False) -> dict[str, Any]:
        self.calls.append("import_flow")
        self.flow = package["flow"]
        return {"flow": self.flow, "modelLoaded": load_model}


@pytest.mark.parametrize("tool_name,args", [
    ("get_flow", {}),
    ("save_flow", {"flow": default_flow(), "confirm": True}),
    ("plan_flow", {}),
    ("run_flow", {"dry_run": True, "confirm": True}),
    ("export_flow", {}),
    ("import_flow", {"path": "x.flow.json", "confirm": True}),
])
def test_flow_mcp_tools_refused_when_experimental_off(
    monkeypatch: pytest.MonkeyPatch, tool_name: str, args: dict[str, Any],
) -> None:
    stub = _FlowStubClient(show_experimental=False)
    monkeypatch.setattr(mcp_server, "_client", stub)

    out = _run(mcp_server.mcp._tool_manager.call_tool(tool_name, args))
    assert out["status"] == "disabled"
    assert out["experimental"] is True
    assert out["tool"] == tool_name
    assert stub.calls == []


def test_flow_mcp_tools_run_with_warning_when_experimental_on(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    stub = _FlowStubClient(show_experimental=True)
    monkeypatch.setattr(mcp_server, "_client", stub)

    got = _run(mcp_server.mcp._tool_manager.call_tool("get_flow", {}))
    assert got["experimental"] is True
    assert "not yet user-confirmed" in got["experimentalWarning"]

    planned = _run(mcp_server.mcp._tool_manager.call_tool("plan_flow", {}))
    assert planned["experimental"] is True
    assert planned["totalSteps"] == 3

    dest = tmp_path / "demo.flow.json"
    exported = _run(mcp_server.mcp._tool_manager.call_tool("export_flow", {"dest": str(dest)}))
    assert exported["status"] == "exported"
    assert exported["experimental"] is True
    assert dest.is_file()

    imported = _run(mcp_server.mcp._tool_manager.call_tool("import_flow", {"path": str(dest), "confirm": True}))
    assert imported["experimental"] is True
    assert imported["flow"]["name"] == "New Flow"
    assert stub.calls == ["get_flow", "plan_flow", "export_flow", "import_flow"]
