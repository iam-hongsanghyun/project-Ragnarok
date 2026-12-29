"""Tests that Mago is cleanly separated and defaults to OFF."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.project_settings import mago_gate
from backend.app.project_settings.config_provider import load_bundle, reset_cache
from backend.app.session import model_store, session_store
from backend.market.structure.stages.market_clock import pack
from backend.mcp.client import RagnarokAPIError
from backend.mcp.tools.structure import market_clock as mcp_clock
from backend.mcp.tools.structure import market_game as mcp_game
from backend.paths import REPO_ROOT
from backend.run.engine.results import run_pypsa
from backend.tests._market_example import sheets


def test_requirements_txt_has_no_private_mago_url_or_sha() -> None:
    text = (REPO_ROOT / "backend" / "requirements.txt").read_text(encoding="utf-8")
    assert "git+https://github.com/iam-hongsanghyun/mago" not in text
    assert "6647aaa06aec942c3843c09ee53e0c5fea790ce5" not in text
    assert "df635cc841a9c347529f3300a47968b26a1e9eb6" not in text
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        assert "MAGOHalmi" not in stripped
        assert "mago-ragnarok" not in stripped
    example = (REPO_ROOT / "backend" / "requirements-mago.txt.example").read_text(encoding="utf-8")
    assert "iam-hongsanghyun" not in example
    assert "<owner>" in example
    gitignore = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
    assert "backend/requirements-mago.txt" in gitignore


def test_default_mago_capability_is_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("RAGNAROK_ENABLE_MAGO", raising=False)
    reset_cache()
    cap = mago_gate.mago_capability()
    assert cap["enabled"] is False
    assert cap["active"] is False
    assert "RAGNAROK_ENABLE_MAGO" in cap["reason"]
    assert pack.unavailable() == cap["reason"]

    bundle = load_bundle()
    assert isinstance(bundle.capabilities, dict)
    assert bundle.capabilities["mago"]["active"] is False

    client = TestClient(app)
    resp = client.get("/api/config")
    assert resp.status_code == 200
    body = resp.json()
    assert body["capabilities"]["mago"]["enabled"] is False
    assert body["capabilities"]["mago"]["active"] is False


def test_enabled_without_installed_packages_stays_inactive(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RAGNAROK_ENABLE_MAGO", "1")
    monkeypatch.setattr(mago_gate.importlib.util, "find_spec", lambda _name: None)
    cap = mago_gate.mago_capability()
    assert cap["enabled"] is True
    assert cap["installed"] is False
    assert cap["active"] is False
    assert "not installed" in cap["reason"]


def test_enabled_with_incompatible_pack_stays_inactive(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    class _Spec:
        submodule_search_locations = (str(tmp_path),)

    monkeypatch.setenv("RAGNAROK_ENABLE_MAGO", "1")
    monkeypatch.setattr(mago_gate.importlib.util, "find_spec", lambda _name: _Spec())
    cap = mago_gate.mago_capability()
    assert cap["enabled"] is True
    assert cap["installed"] is False
    assert cap["active"] is False
    assert "older than" in cap["reason"]


def test_pypsa_optimize_and_app_boot_work_with_mago_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("RAGNAROK_ENABLE_MAGO", raising=False)
    snaps = ["2025-01-01T00:00:00", "2025-01-01T01:00:00"]
    model = {
        "buses": [{"name": "b0", "v_nom": 1.0}],
        "carriers": [{"name": "gas", "co2_emissions": 0.4}],
        "snapshots": [{"snapshot": s} for s in snaps],
        "generators": [{"name": "g", "bus": "b0", "carrier": "gas", "p_nom": 100.0, "marginal_cost": 10.0}],
        "loads": [{"name": "load", "bus": "b0", "p_set": 50.0}],
        "loads-p_set": [{"snapshot": s, "load": 50.0} for s in snaps],
    }
    result = run_pypsa(model, {"discountRate": 0.0, "carbonPrice": 0.0}, {})
    assert result["summary"]
    assert result["generatorEnergy"]


def test_mago_http_endpoints_return_501_when_default_off(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("RAGNAROK_ENABLE_MAGO", raising=False)
    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path / "sessions")
    monkeypatch.setenv("RAGNAROK_DATA_DIR", str(tmp_path))
    sid = "mago-off-http"
    model_store.save_model(sid, sheets("zonal"))
    client = TestClient(app)

    # /api/market/check and /api/market/runs refuse actors="mago" with 501.
    for path in ("/api/market/check", "/api/market/runs"):
        resp = client.post(path, json={"sessionId": sid, "settings": {"actors": "mago"}})
        assert resp.status_code == 501, (path, resp.status_code, resp.text)
        assert "RAGNAROK_ENABLE_MAGO" in resp.json()["detail"]

    # Non-Mago actors="table" check still works (not 501).
    table_resp = client.post(
        "/api/market/check",
        json={"sessionId": sid, "settings": {"fromYear": 2030, "toYear": 2030, "days": "all", "seed": 7, "actors": "table"}},
    )
    assert table_resp.status_code == 200, table_resp.text

    # All /api/market/games/* endpoints return 501 when Mago is inactive.
    checks = [
        ("POST", "/api/market/games/settings", {"sessionId": sid, "settings": {}}),
        ("POST", "/api/market/games/check", {"sessionId": sid, "day": "2030-01-01"}),
        ("GET", "/api/market/games", None),
        ("POST", "/api/market/games", {"sessionId": sid, "day": "2030-01-01"}),
        ("GET", "/api/market/games/g1", None),
        ("POST", "/api/market/games/g1/stop", None),
        ("POST", "/api/market/games/g1/continue", None),
        ("DELETE", "/api/market/games/g1", None),
    ]
    for method, path, payload in checks:
        resp = client.request(method, path, json=payload)
        assert resp.status_code == 501, (method, path, resp.status_code, resp.text)
        assert "RAGNAROK_ENABLE_MAGO" in resp.json()["detail"]


def test_mcp_market_game_and_mago_clock_return_disabled_dict(monkeypatch: pytest.MonkeyPatch) -> None:
    class _DisabledClient:
        def _err(self, method: str, path: str) -> RagnarokAPIError:
            return RagnarokAPIError(501, "Mago backend is disabled (RAGNAROK_ENABLE_MAGO=0).", method=method, path=path)

        async def check_market_game(self, _req: dict[str, Any]) -> Any:
            raise self._err("POST", "/api/market/games/check")

        async def set_market_game_settings(self, _settings: dict[str, Any]) -> Any:
            raise self._err("POST", "/api/market/games/settings")

        async def start_market_game(self, _req: dict[str, Any]) -> Any:
            raise self._err("POST", "/api/market/games")

        async def list_market_games(self) -> Any:
            raise self._err("GET", "/api/market/games")

        async def get_market_game(self, _game: str) -> Any:
            raise self._err("GET", "/api/market/games/g1")

        async def stop_market_game(self, _game: str) -> Any:
            raise self._err("POST", "/api/market/games/g1/stop")

        async def continue_market_game(self, _game: str) -> Any:
            raise self._err("POST", "/api/market/games/g1/continue")

        async def delete_market_game(self, _game: str) -> Any:
            raise self._err("DELETE", "/api/market/games/g1")

        async def check_market_inputs(self, _settings: dict[str, Any]) -> Any:
            raise self._err("POST", "/api/market/check")

        async def start_market_run(self, _title: str, _settings: dict[str, Any]) -> Any:
            raise self._err("POST", "/api/market/runs")

    dummy = _DisabledClient()
    monkeypatch.setattr(mcp_game, "get_client", lambda: dummy)
    monkeypatch.setattr(mcp_clock, "get_client", lambda: dummy)

    calls = [
        mcp_game.check_market_game("2030-01-01"),
        mcp_game.set_market_game_settings({}),
        mcp_game.start_market_game("2030-01-01", confirm=False),
        mcp_game.start_market_game("2030-01-01", confirm=True),
        mcp_game.get_market_game(),
        mcp_game.get_market_game("g1"),
        mcp_game.stop_market_game("g1"),
        mcp_game.continue_market_game("g1"),
        mcp_game.delete_market_game("g1", confirm=False),
        mcp_game.delete_market_game("g1", confirm=True),
        mcp_clock.check_market_inputs({"actors": "mago"}),
        mcp_clock.start_market_run(settings={"actors": "mago"}, confirm=False),
        mcp_clock.start_market_run(settings={"actors": "mago"}, confirm=True),
    ]
    for coro in calls:
        result = asyncio.run(coro)
        assert result["disabled"] is True
        assert result["status"] == 501
        assert result["error"] == "mago_disabled"
        assert "RAGNAROK_ENABLE_MAGO" in result["reason"]
