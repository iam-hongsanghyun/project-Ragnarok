"""The addresses of the reports."""
from __future__ import annotations

from fastapi import APIRouter

from backend.app.hook_registry.table import use

mh = use("hook_registry.module_hooks")

MODULE = "reporting"


def _routes() -> list[APIRouter]:
    from . import routes

    return [routes.router]


mh.register("routes", "reporting", _routes, module=MODULE)
