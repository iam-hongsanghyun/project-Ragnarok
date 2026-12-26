"""Tests for backend HTTP security guards (:mod:`backend.app.security`).

Covers:
- Default loopback-only CORS policy and ``RAGNAROK_CORS_ORIGINS`` override.
- Optional bearer-token authentication middleware (``RAGNAROK_AUTH_TOKEN``).
- Remote plugin / tab-module upload-install guard (``RAGNAROK_ALLOW_PLUGIN_INSTALL``).
"""
from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.testclient import TestClient

from backend.app import security
from backend.app.main import app


def _run(coro: Any) -> Any:
    return asyncio.run(coro)


async def _request_as(
    client_host: str,
    method: str,
    url: str,
    **kwargs: Any,
) -> httpx.Response:
    transport = httpx.ASGITransport(app=app, client=(client_host, 54321))
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        return await client.request(method, url, **kwargs)


# ── CORS policy ───────────────────────────────────────────────────────────────


def test_cors_default_restricts_external_origins_and_allows_loopback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("RAGNAROK_CORS_ORIGINS", raising=False)
    cfg = security.cors_kwargs()
    assert cfg["allow_origins"] == []
    assert cfg["allow_origin_regex"] == security.DEFAULT_LOOPBACK_ORIGIN_REGEX

    client = TestClient(app)

    for allowed in ("http://localhost:3000", "http://127.0.0.1:8000", "http://[::1]:5173"):
        resp = client.get("/api/health", headers={"Origin": allowed})
        assert resp.status_code == 200
        assert resp.headers.get("access-control-allow-origin") == allowed

    for blocked in ("https://evil.example", "http://localhost.evil.example", "http://127.0.0.1.evil.example"):
        resp = client.get("/api/health", headers={"Origin": blocked})
        assert resp.status_code == 200
        assert "access-control-allow-origin" not in resp.headers


def test_cors_respects_env_override_list_and_wildcard(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RAGNAROK_CORS_ORIGINS", "https://trusted.example, https://second.example ")
    cfg = security.cors_kwargs()
    assert cfg["allow_origins"] == ["https://trusted.example", "https://second.example"]
    assert "allow_origin_regex" not in cfg

    custom_app = FastAPI()
    custom_app.add_middleware(CORSMiddleware, **cfg)

    @custom_app.get("/api/ping")
    def _ping() -> dict[str, bool]:
        return {"ok": True}

    client = TestClient(custom_app)
    ok_resp = client.get("/api/ping", headers={"Origin": "https://trusted.example"})
    assert ok_resp.headers.get("access-control-allow-origin") == "https://trusted.example"
    blocked_resp = client.get("/api/ping", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in blocked_resp.headers

    monkeypatch.setenv("RAGNAROK_CORS_ORIGINS", "*")
    wildcard_cfg = security.cors_kwargs()
    assert wildcard_cfg["allow_origins"] == ["*"]
    wildcard_app = FastAPI()
    wildcard_app.add_middleware(CORSMiddleware, **wildcard_cfg)

    @wildcard_app.get("/api/ping")
    def _ping_any() -> dict[str, bool]:
        return {"ok": True}

    any_resp = TestClient(wildcard_app).get("/api/ping", headers={"Origin": "https://anything.example"})
    assert any_resp.headers.get("access-control-allow-origin") == "*"


# ── Optional Bearer token authentication middleware ───────────────────────────


def test_auth_middleware_disabled_when_token_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("RAGNAROK_AUTH_TOKEN", raising=False)
    client = TestClient(app)
    resp = client.get("/api/identity")
    assert resp.status_code == 200
    assert resp.json()["app"] == "ragnarok"


def test_auth_middleware_enforces_token_and_accepts_bearer_header_and_cookie(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret = "ragnarok-test-secret-token-42"
    monkeypatch.setenv("RAGNAROK_AUTH_TOKEN", secret)
    client = TestClient(app)

    # Missing token -> 401 with exact detail and WWW-Authenticate header.
    no_auth = client.get("/api/identity")
    assert no_auth.status_code == 401
    assert no_auth.json() == {"detail": security.UNAUTHORIZED_DETAIL}
    assert no_auth.headers.get("www-authenticate") == "Bearer"

    # Wrong token via each supported transport -> 401.
    assert client.get("/api/identity", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.get("/api/identity", headers={"Authorization": f"Basic {secret}"}).status_code == 401
    assert client.get("/api/identity", headers={"X-Ragnarok-Token": "wrong"}).status_code == 401
    assert client.get("/api/identity", headers={"Cookie": "ragnarok_token=wrong"}).status_code == 401

    # Valid Authorization: Bearer <token> (case-insensitive scheme) -> 200.
    ok_bearer = client.get("/api/identity", headers={"Authorization": f"Bearer {secret}"})
    assert ok_bearer.status_code == 200
    assert client.get("/api/identity", headers={"Authorization": f"bearer {secret}"}).status_code == 200

    # Valid X-Ragnarok-Token header -> 200.
    ok_header = client.get("/api/identity", headers={"X-Ragnarok-Token": secret})
    assert ok_header.status_code == 200

    # Valid ragnarok_token cookie (alongside unrelated cookies) -> 200.
    ok_cookie = client.get(
        "/api/identity",
        headers={"Cookie": f"theme=dark; ragnarok_token={secret}; other=1"},
    )
    assert ok_cookie.status_code == 200

    # /api/health and OPTIONS preflight remain accessible without credentials.
    assert client.get("/api/health").status_code == 200
    preflight = client.options(
        "/api/identity",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "Authorization",
        },
    )
    assert preflight.status_code == 200
    assert preflight.headers.get("access-control-allow-origin") == "http://localhost:3000"

    # 401 responses still carry loopback CORS headers because CORS is outermost.
    unauth_cors = client.get("/api/identity", headers={"Origin": "http://localhost:3000"})
    assert unauth_cors.status_code == 401
    assert unauth_cors.headers.get("access-control-allow-origin") == "http://localhost:3000"


def test_auth_middleware_leaves_static_spa_routes_accessible(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RAGNAROK_AUTH_TOKEN", "top-secret")
    spa_app = FastAPI()
    security.install_auth_middleware(spa_app)

    @spa_app.get("/")
    def _index() -> dict[str, str]:
        return {"page": "spa"}

    @spa_app.get("/favicon.svg")
    def _favicon() -> dict[str, str]:
        return {"asset": "icon"}

    @spa_app.get("/api/protected")
    def _protected() -> dict[str, bool]:
        return {"secret": True}

    client = TestClient(spa_app)
    assert client.get("/").status_code == 200
    assert client.get("/favicon.svg").status_code == 200
    assert client.get("/api/protected").status_code == 401
    assert client.get("/api/protected", headers={"Authorization": "Bearer top-secret"}).status_code == 200


# ── Plugin / tab-module remote upload-install guard ───────────────────────────


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        ("127.0.0.1", True),
        ("127.0.0.5", True),
        ("::1", True),
        ("[::1]", True),
        ("::ffff:127.0.0.1", True),
        ("localhost", True),
        ("testclient", True),
        ("192.168.1.50", False),
        ("10.0.0.12", False),
        ("203.0.113.10", False),
        ("", False),
        (None, False),
    ],
)
def test_is_loopback_host(host: str | None, expected: bool) -> None:
    assert security.is_loopback_host(host) is expected


@pytest.mark.parametrize(
    ("endpoint", "request_kwargs"),
    [
        ("/api/plugins/install", {"files": {"file": ("bad.zip", b"not-a-zip", "application/zip")}}),
        ("/api/session/frontend-plugins", {"files": {"file": ("bad.zip", b"not-a-zip", "application/zip")}}),
        ("/api/modules/install", {"files": {"file": ("bad.zip", b"not-a-zip", "application/zip")}}),
        ("/api/modules/install-path", {"json": {"path": "/nonexistent-ragnarok-module-dir"}}),
    ],
)
def test_plugin_install_guard_default_allows_loopback_and_blocks_remote(
    monkeypatch: pytest.MonkeyPatch,
    endpoint: str,
    request_kwargs: dict[str, Any],
) -> None:
    monkeypatch.delenv("RAGNAROK_AUTH_TOKEN", raising=False)
    monkeypatch.delenv("RAGNAROK_ALLOW_PLUGIN_INSTALL", raising=False)

    # Loopback client passes the security guard (hits payload validation -> 400, never 403).
    local_resp = _run(_request_as("127.0.0.1", "POST", endpoint, **request_kwargs))
    assert local_resp.status_code == 400, local_resp.text

    # Remote non-loopback client is blocked with 403 explaining RAGNAROK_ALLOW_PLUGIN_INSTALL=1.
    remote_resp = _run(_request_as("192.168.1.50", "POST", endpoint, **request_kwargs))
    assert remote_resp.status_code == 403
    assert "RAGNAROK_ALLOW_PLUGIN_INSTALL=1" in remote_resp.json()["detail"]

    # Spoofing X-Forwarded-For must NOT bypass the loopback check.
    spoofed = _run(
        _request_as(
            "192.168.1.50",
            "POST",
            endpoint,
            headers={"X-Forwarded-For": "127.0.0.1"},
            **request_kwargs,
        )
    )
    assert spoofed.status_code == 403


@pytest.mark.parametrize("allow_value", ["1", "true", "yes"])
def test_plugin_install_guard_allows_remote_when_explicitly_enabled(
    monkeypatch: pytest.MonkeyPatch,
    allow_value: str,
) -> None:
    monkeypatch.delenv("RAGNAROK_AUTH_TOKEN", raising=False)
    monkeypatch.setenv("RAGNAROK_ALLOW_PLUGIN_INSTALL", allow_value)

    resp = _run(
        _request_as(
            "192.168.1.50",
            "POST",
            "/api/plugins/install",
            files={"file": ("bad.zip", b"not-a-zip", "application/zip")},
        )
    )
    assert resp.status_code == 400


@pytest.mark.parametrize("deny_value", ["0", "false", "no"])
def test_plugin_install_guard_blocks_even_loopback_when_explicitly_disabled(
    monkeypatch: pytest.MonkeyPatch,
    deny_value: str,
) -> None:
    monkeypatch.delenv("RAGNAROK_AUTH_TOKEN", raising=False)
    monkeypatch.setenv("RAGNAROK_ALLOW_PLUGIN_INSTALL", deny_value)

    for host in ("127.0.0.1", "::1", "testclient"):
        resp = _run(
            _request_as(
                host,
                "POST",
                "/api/plugins/install",
                files={"file": ("bad.zip", b"not-a-zip", "application/zip")},
            )
        )
        assert resp.status_code == 403
        assert "RAGNAROK_ALLOW_PLUGIN_INSTALL" in resp.json()["detail"]
