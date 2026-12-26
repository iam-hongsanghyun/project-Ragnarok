"""No test can reach the server a user works in through the MCP tools (the guard is in ``conftest.py``)."""
from __future__ import annotations

import asyncio

import pytest

from backend.mcp import server
from backend.mcp.client import Config, RagnarokClient
from backend.mcp.tools.structure import chain


@pytest.mark.parametrize("base", [None, "http://127.0.0.1:8000", "http://localhost:8765"])
def test_a_tool_without_a_stand_in_fails_at_once(base: str | None, monkeypatch: pytest.MonkeyPatch) -> None:
    config = Config(api_base=base, session_id="nobody", timeout=5.0) if base else None
    monkeypatch.setattr(server, "_client", RagnarokClient(config))
    with pytest.raises(pytest.fail.Exception, match="would call a real server"):
        asyncio.run(chain.set_chain_settings({"band": 0.5}, confirm=True))
