"""HTTP security guards for the Ragnarok backend.

Provides three defense-in-depth controls designed to keep single-user local
operation frictionless while protecting LAN/server deployments:

1. **CORS policy** (:func:`cors_kwargs`): defaults to loopback origins only
   (``localhost``, ``127.0.0.1``, ``[::1]`` on any port). Same-origin LAN
   access (the SPA served from the same host/port) requires no CORS header and
   continues to work without configuration. Override with
   ``RAGNAROK_CORS_ORIGINS`` (comma-separated origins, or ``*``).
2. **Optional bearer-token authentication** (:func:`install_auth_middleware`):
   controlled by ``RAGNAROK_AUTH_TOKEN`` (read per request so runtime/test
   toggles take effect immediately). Disabled when unset or empty; when set,
   every ``/api/*`` request (except ``OPTIONS`` preflight and ``/api/health``)
   must present a constant-time matching token via ``Authorization: Bearer``,
   ``X-Ragnarok-Token``, or the ``ragnarok_token`` cookie. Static SPA routes
   remain accessible.
3. **Plugin / tab-module install guard** (:func:`require_plugin_install_allowed`):
   backend plugins run uploaded Python in-process (and frontend plugins / tab
   modules inject executable JavaScript). Controlled by
   ``RAGNAROK_ALLOW_PLUGIN_INSTALL``:
   - ``0`` / ``false`` / ``no``: always refuse (HTTP 403).
   - ``1`` / ``true`` / ``yes``: allow all clients.
   - unset (default): allow loopback clients only; refuse non-loopback clients
     with HTTP 403.
"""
from __future__ import annotations

import hmac
import ipaddress
import logging
import os
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

logger = logging.getLogger(__name__)

ENV_CORS_ORIGINS = "RAGNAROK_CORS_ORIGINS"
ENV_AUTH_TOKEN = "RAGNAROK_AUTH_TOKEN"
ENV_ALLOW_PLUGIN_INSTALL = "RAGNAROK_ALLOW_PLUGIN_INSTALL"

DEFAULT_LOOPBACK_ORIGIN_REGEX = r"^https?://(localhost|127\.0\.0\.1|\[::1\])(:\d+)?$"

TOKEN_HEADER = "X-Ragnarok-Token"
TOKEN_COOKIE = "ragnarok_token"
PUBLIC_API_PATHS = frozenset({"/api/health"})
UNAUTHORIZED_DETAIL = "Authentication required. Provide Authorization: Bearer <token>."

_TRUTHY = frozenset({"1", "true", "yes", "on"})
_FALSY = frozenset({"0", "false", "no", "off"})
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost", "testclient"})


# ── CORS policy ───────────────────────────────────────────────────────────────


def cors_kwargs(raw_origins: str | None = None) -> dict[str, Any]:
    """Build keyword arguments for FastAPI's :class:`CORSMiddleware`.

    Args:
        raw_origins: Optional explicit origin specification overriding
            ``RAGNAROK_CORS_ORIGINS`` (comma-separated list, or ``*``). When
            ``None``, reads ``RAGNAROK_CORS_ORIGINS`` from the environment.

    Returns:
        Dictionary of keyword arguments suitable for
        ``app.add_middleware(CORSMiddleware, **cors_kwargs())``.
    """
    raw = os.environ.get(ENV_CORS_ORIGINS) if raw_origins is None else raw_origins
    origins = [item.strip() for item in (raw or "").split(",") if item.strip()]
    if origins:
        return {
            "allow_origins": origins,
            "allow_methods": ["*"],
            "allow_headers": ["*"],
            "expose_headers": ["Content-Disposition", "X-Ragnarok-Left-Out"],
        }
    return {
        "allow_origins": [],
        "allow_origin_regex": DEFAULT_LOOPBACK_ORIGIN_REGEX,
        "allow_methods": ["*"],
        "allow_headers": ["*"],
        "expose_headers": ["Content-Disposition", "X-Ragnarok-Left-Out"],
    }


# ── Optional bearer-token authentication ──────────────────────────────────────


def configured_auth_token() -> str:
    """Return the active ``RAGNAROK_AUTH_TOKEN`` (empty string when disabled)."""
    return (os.environ.get(ENV_AUTH_TOKEN) or "").strip()


def _header(scope: dict[str, Any], name: bytes) -> str:
    for k, v in scope.get("headers") or ():
        if k.lower() == name:
            return v.decode("latin-1").strip()
    return ""


def _extract_bearer(auth_header: str) -> str:
    parts = auth_header.strip().split(None, 1)
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1].strip()
    return ""


def _extract_cookie(cookie_header: str, name: str) -> str:
    if not cookie_header:
        return ""
    for part in cookie_header.split(";"):
        key, sep, val = part.partition("=")
        if sep and key.strip() == name:
            value = val.strip()
            if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
                value = value[1:-1]
            return value
    return ""


def _constant_time_match(candidate: str, expected: str) -> bool:
    if not candidate or not expected:
        return False
    return hmac.compare_digest(candidate.encode("utf-8"), expected.encode("utf-8"))


class BearerAuthMiddleware:
    """Pure ASGI middleware enforcing optional ``RAGNAROK_AUTH_TOKEN`` on ``/api/*``.

    Implemented as a pure ASGI middleware (rather than ``BaseHTTPMiddleware``)
    so Server-Sent Events streams (``/api/events``) are never buffered.
    """

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        expected = configured_auth_token()
        if not expected:
            await self.app(scope, receive, send)
            return

        method = str(scope.get("method", "")).upper()
        if method == "OPTIONS":
            await self.app(scope, receive, send)
            return

        path = str(scope.get("path", ""))
        if not (path == "/api" or path.startswith("/api/")) or path in PUBLIC_API_PATHS:
            await self.app(scope, receive, send)
            return

        candidates = (
            _extract_bearer(_header(scope, b"authorization")),
            _header(scope, b"x-ragnarok-token"),
            _extract_cookie(_header(scope, b"cookie"), TOKEN_COOKIE),
        )
        if any(_constant_time_match(candidate, expected) for candidate in candidates):
            await self.app(scope, receive, send)
            return

        logger.warning("Rejected unauthorized API request: %s %s", method, path)
        response = JSONResponse(
            status_code=401,
            content={"detail": UNAUTHORIZED_DETAIL},
            headers={"WWW-Authenticate": "Bearer"},
        )
        await response(scope, receive, send)


def install_auth_middleware(app: FastAPI) -> None:
    """Install :class:`BearerAuthMiddleware` on ``app``."""
    app.add_middleware(BearerAuthMiddleware)


# ── Plugin / tab-module install guard ─────────────────────────────────────────


def is_loopback_host(host: str | None) -> bool:
    """Return ``True`` when ``host`` refers to the local machine or ASGI test client."""
    if not host:
        return False
    cleaned = host.strip().lower()
    if cleaned.startswith("[") and cleaned.endswith("]"):
        cleaned = cleaned[1:-1]
    if cleaned in _LOOPBACK_HOSTS:
        return True
    try:
        addr = ipaddress.ip_address(cleaned)
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        return addr.ipv4_mapped.is_loopback
    return addr.is_loopback


def require_plugin_install_allowed(request: Request) -> None:
    """FastAPI dependency gating plugin and tab-module upload/install routes.

    Args:
        request: Incoming FastAPI request.

    Raises:
        HTTPException: HTTP 403 when installation is disabled or the client is
            not on loopback and ``RAGNAROK_ALLOW_PLUGIN_INSTALL`` is not enabled.
    """
    raw = (os.environ.get(ENV_ALLOW_PLUGIN_INSTALL) or "").strip().lower()
    if raw in _FALSY:
        logger.warning("Plugin/module install refused: %s=%s", ENV_ALLOW_PLUGIN_INSTALL, raw)
        raise HTTPException(
            status_code=403,
            detail=(
                "Plugin and module installation is disabled "
                f"({ENV_ALLOW_PLUGIN_INSTALL}={raw})."
            ),
        )
    if raw in _TRUTHY:
        return

    client_host = request.client.host if request.client is not None else None
    if is_loopback_host(client_host):
        return

    logger.warning("Refused remote plugin/module install from non-loopback client %r", client_host)
    raise HTTPException(
        status_code=403,
        detail=(
            "Remote plugin and module installation is disabled by default "
            "(only loopback clients are permitted). Set "
            f"{ENV_ALLOW_PLUGIN_INSTALL}=1 on the server if you intentionally "
            "want to allow remote plugin uploads."
        ),
    )
