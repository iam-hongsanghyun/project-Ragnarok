"""Entrypoint for the Bifrost MCP server: ``python -m backend.mcp``.

Transport is chosen by ``RAGNAROK_MCP_TRANSPORT``:

* ``stdio`` (default) — the server is launched as a subprocess by the client
  (Claude Code, Claude Desktop, Codex CLI, Gemini CLI, Goose, …).
* ``streamable-http`` — the server listens on a URL for networked clients
  (LibreChat-in-Docker, remote agents). Host/port/path from
  ``RAGNAROK_MCP_HOST`` / ``RAGNAROK_MCP_PORT`` / ``RAGNAROK_MCP_PATH``.
  Defaults to ``127.0.0.1:8765/mcp`` — **not** 8000, which the Ragnarok backend
  already uses.

Exposure mode is chosen by ``RAGNAROK_MCP_MODE`` (or ``--mode`` / ``--unified`` / ``--both`` / ``--full``):

* ``unified`` (default) — single unrestricted read/write ``call`` tool with runtime exposure switching.
* ``both`` — all individual tools plus ``call``.
* ``full`` — all 378 individual tools without ``call``.

Backend connection + guard config (see :mod:`backend.mcp.client` /
:mod:`backend.mcp.server`): ``RAGNAROK_API_BASE``, ``RAGNAROK_SESSION_ID``,
``RAGNAROK_MCP_AUTONOMY``.

``RAGNAROK_MCP_AUTOSTART=1`` starts the backend itself when nothing answers at
``RAGNAROK_API_BASE`` and stops it on exit (see :mod:`backend.mcp.autostart`).
Off by default. The Claude Desktop connector turns it on.
"""

from __future__ import annotations

import argparse
import os
from typing import Any

from ..env_file import load_env_file

# backend/.env first: server.py reads some RAGNAROK_MCP_* settings at import time.
load_env_file()

from . import autostart
from .unified import parse_mcp_mode, resolve_server

_HTTP_ALIASES = {"http", "streamable-http", "streamable_http", "shttp"}


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m backend.mcp",
        description="Run the Ragnarok MCP server in full, unified (single call), or both modes.",
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--mode",
        choices=("full", "unified", "both", "single", "compact", "call", "hybrid"),
        default=None,
        help="Tool exposure mode (overrides RAGNAROK_MCP_MODE).",
    )
    group.add_argument(
        "--full",
        action="store_true",
        help="Shorthand for --mode full (expose all individual tools without 'call').",
    )
    group.add_argument(
        "--unified",
        action="store_true",
        help="Shorthand for --mode unified (expose only the unrestricted 'call' tool).",
    )
    group.add_argument(
        "--both",
        action="store_true",
        help="Shorthand for --mode both (expose all individual tools plus 'call').",
    )
    return parser.parse_args(argv)


def _selected_mode(args: argparse.Namespace) -> str:
    if args.full:
        return "full"
    if args.unified:
        return "unified"
    if args.both:
        return "both"
    if args.mode is not None:
        return parse_mcp_mode(args.mode)
    return parse_mcp_mode(os.environ.get("RAGNAROK_MCP_MODE"))


def main(argv: list[str] | None = None) -> None:
    args = _parse_args(argv)
    mode = _selected_mode(args)
    active_mcp = resolve_server(mode)
    try:
        autostart.start_from_env()
    except autostart.AutostartError:
        # The reason has already been written to stderr with the failure marker.
        raise SystemExit(autostart.EXIT_CODE_FAILED) from None
    try:
        _serve(active_mcp)
    finally:
        autostart.stop_owned()


def _serve(active_mcp: Any) -> None:
    transport = os.environ.get("RAGNAROK_MCP_TRANSPORT", "stdio").strip().lower()
    if transport in _HTTP_ALIASES:
        host = os.environ.get("RAGNAROK_MCP_HOST", "127.0.0.1")
        active_mcp.settings.host = host
        active_mcp.settings.port = int(os.environ.get("RAGNAROK_MCP_PORT", "8765"))
        active_mcp.settings.streamable_http_path = os.environ.get("RAGNAROK_MCP_PATH", "/mcp")

        # DNS-rebinding protection is auto-configured by FastMCP from the *default*
        # host (127.0.0.1) at construction time, so its Host allowlist is
        # localhost-only. When we bind beyond localhost (LAN / ``serve.ps1
        # server``) that rejects real clients with "Invalid Host header" -> 421.
        # This HTTP bridge is explicitly a trusted-network, no-auth deployment, so
        # relax the allowlist. Set RAGNAROK_MCP_ALLOWED_HOSTS (comma-separated,
        # e.g. "192.168.1.105:8765,rogsh.local:8765") to keep the check strict.
        from mcp.server.transport_security import TransportSecuritySettings

        allowed = os.environ.get("RAGNAROK_MCP_ALLOWED_HOSTS", "").strip()
        if allowed:
            hosts = [h.strip() for h in allowed.split(",") if h.strip()]
            active_mcp.settings.transport_security = TransportSecuritySettings(
                enable_dns_rebinding_protection=True,
                allowed_hosts=hosts,
                allowed_origins=[f"http://{h}" for h in hosts]
                + [f"https://{h}" for h in hosts],
            )
        elif host not in ("127.0.0.1", "localhost", "::1"):
            active_mcp.settings.transport_security = TransportSecuritySettings(
                enable_dns_rebinding_protection=False,
            )

        active_mcp.run(transport="streamable-http")
    else:
        active_mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
