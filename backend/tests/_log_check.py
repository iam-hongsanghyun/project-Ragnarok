"""What the tests of a function on the log share: a session with the app, the same function by route and by MCP tool, and the project opened again."""
from __future__ import annotations

import asyncio
import io
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.session import model_store
from backend.mcp import server
from backend.mcp.client import Config, RagnarokClient


class Session:
    """A session whose functions are called by route (:meth:`post`) or by tool (:meth:`tool`)."""

    def __init__(self, name: str, model: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
        self.name, self.api, self._patch = name, TestClient(app), monkeypatch
        self.post("session/model", model=model)

    def post(self, path: str, **body: Any) -> dict[str, Any]:
        answer = self.api.post(f"/api/{path}", json={"sessionId": self.name, **body})
        assert answer.status_code == 200, answer.text
        return answer.json()

    def tool(self, name: str, /, **arguments: Any) -> Any:
        """Call a tool that changes something, confirmed."""
        return self.tool_read(name, **arguments, confirm=True)

    def tool_read(self, name: str, /, **arguments: Any) -> Any:
        async def call() -> Any:
            client = RagnarokClient(Config(api_base="http://testserver", session_id=self.name, timeout=30.0), transport=httpx.ASGITransport(app=app))
            self._patch.setattr(server, "_client", client)
            return await server.mcp._tool_manager.get_tool(name).fn(**arguments)

        return asyncio.run(call())

    def model(self) -> dict[str, Any]:
        """The model without the log."""
        return {s: rows for s, rows in (model_store.load_full_model(self.name) or {}).items() if rows and not s.startswith("RAGNAROK_Log")}

    def cell(self, sheet: str, name: str, column: str) -> Any:
        return next(r for r in self.model()[sheet] if r["name"] == name).get(column)

    def lines(self, function: str) -> list[dict[str, Any]]:
        """What the Log page of a part shows."""
        return self.api.get("/api/function-log", params={"session_id": self.name, "function": function}).json()["entries"]

    def open_again(self) -> None:
        """Save the project and open the file."""
        saved = self.api.get("/api/project-file", params={"session_id": self.name})
        answer = self.api.post("/api/project-file", params={"session_id": self.name}, files={"file": ("p.db", io.BytesIO(saved.content))})
        assert answer.status_code == 200, answer.text
