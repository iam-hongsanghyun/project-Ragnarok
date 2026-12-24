"""The API routes and the MCP tool names stay as they are (module map, step 0.4).

The moves of the module map (``docs/module-map.md``) must change no address. This test compares the app's
route list (method, address, and the order the app matches them in) and the MCP tool names in the order the server
lists them with the stored list in ``fixtures/route_list.json``.

Order matters: the first matching route answers. ``/api/scenarios/dsl`` must come before
``/api/scenarios/{scenario_id}``, ``GET /api/backends`` of the session router answers, and the web client
mount comes last.

When a route or tool is added, removed or renamed on purpose, write the list again and commit it with the
change::

    python -m backend.tests.app.test_route_list
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi.routing import iter_route_contexts

from backend.app.main import app
from backend.mcp.server import mcp
from backend.paths import BACKEND_DIR

STORED = BACKEND_DIR / "tests" / "fixtures" / "route_list.json"


def route_list() -> list[str]:
    """Every route in matching order, as ``"METHODS /address"`` (a mount as ``"MOUNT /address"``)."""
    out: list[str] = []
    for rc in iter_route_contexts(app.routes):
        path = rc.path or "/"
        if rc.methods:
            out.append(f"{','.join(sorted(set(rc.methods) - {'HEAD'}))} {path}")
        else:
            out.append(f"MOUNT {path}")
    return out


def mcp_tool_names() -> list[str]:
    """Every MCP tool in the order the server lists them."""
    return [t.name for t in mcp._tool_manager.list_tools()]


def current() -> dict[str, list[str]]:
    return {"routes": route_list(), "mcpTools": mcp_tool_names()}


def _stored() -> dict[str, Any]:
    return json.loads(STORED.read_text(encoding="utf-8"))


def _diff(before: list[str], after: list[str]) -> str:
    import difflib

    return "\n".join(difflib.unified_diff(before, after, "stored", "now", lineterm="", n=1))


def test_the_api_routes_and_their_order_are_unchanged() -> None:
    stored = _stored()["routes"]
    now = route_list()
    assert now == stored, (
        "the API routes changed (method, address or order). If on purpose, run "
        "`python -m backend.tests.app.test_route_list` and commit fixtures/route_list.json.\n" + _diff(stored, now)
    )


def test_the_mcp_tool_names_and_their_order_are_unchanged() -> None:
    stored = _stored()["mcpTools"]
    now = mcp_tool_names()
    assert now == stored, (
        "the MCP tools changed (name or order). If on purpose, run `python -m backend.tests.app.test_route_list` and commit "
        "fixtures/route_list.json.\n" + _diff(stored, now)
    )


@pytest.mark.parametrize(
    ("first", "then"),
    [
        ("GET /api/scenarios/dsl", "GET /api/scenarios/{scenario_id}"),
        ("PUT /api/scenarios/dsl", "PUT /api/scenarios/{scenario_id}"),
        ("GET /api/scenarios/carbon-schedules", "GET /api/scenarios/{scenario_id}"),
    ],
)
def test_a_fixed_address_comes_before_the_template_that_would_take_it(first: str, then: str) -> None:
    routes = route_list()
    assert routes.index(first) < routes.index(then)


def test_each_method_and_address_is_served_once_and_the_web_client_is_last() -> None:
    routes = route_list()
    assert routes[-1].startswith("MOUNT "), "the web client mount must be the last route"
    twice = sorted({r for r in routes if routes.count(r) > 1})
    assert twice == [], f"a second route with the same method and address never runs: {twice}"


def test_an_example_project_opens(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Saved projects name no Python path, so a bundled example opens through the API as before."""
    from fastapi.testclient import TestClient

    from backend.app.session import session_store

    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path / "session")
    client = TestClient(app)
    listed = client.get("/api/examples").json()["examples"]
    assert any(e["id"] == "three_bus" for e in listed)
    loaded = client.post("/api/examples/three_bus/load", params={"session_id": "route-list"})
    assert loaded.status_code == 200, loaded.text
    model = client.get("/api/session/model/full", params={"session_id": "route-list"}).json()["model"]
    assert model and model.get("buses") and model.get("snapshots")
    checked = client.post("/api/validate", json={"model": model})
    assert checked.status_code == 200, checked.text


if __name__ == "__main__":
    STORED.write_text(json.dumps(current(), indent=1) + "\n", encoding="utf-8")
    data = current()
    print(f"wrote {STORED}: {len(data['routes'])} routes, {len(data['mcpTools'])} MCP tools", file=sys.stderr)
