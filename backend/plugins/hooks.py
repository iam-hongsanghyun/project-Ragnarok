"""Plugins: their block of ``GET /api/health``."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from backend.app.hook_registry.table import use

mh = use("hook_registry.module_hooks")

plugins = use("plugins.plugins")


def _health() -> tuple[str, dict[str, Any], bool]:
    """The loaded plugins. They are installed at runtime by the user, so none is healthy, and an error here is shown but no problem."""
    try:
        return "plugins", {"ids": sorted(plugins.registry())}, False
    except Exception as exc:  # noqa: BLE001 - shown in the block
        return "plugins", {"error": str(exc)}, False


mh.register("health", "plugins", _health, module="plugins", order=30)


def _routes() -> list[APIRouter]:
    routes_frontend_plugins = use("plugins.routes_frontend_plugins")
    routes_plugins = use("plugins.routes_plugins")
    routes_tab_modules = use("plugins.routes_tab_modules")

    return [routes_frontend_plugins.router, routes_plugins.router, routes_tab_modules.router]


mh.register("routes", "plugins", _routes, module="plugins")
