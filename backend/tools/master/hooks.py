"""The addresses of the master model."""
from __future__ import annotations

from fastapi import APIRouter

from backend.app.hook_registry.table import use

mh = use("hook_registry.module_hooks")

MODULE = "master"


def _routes() -> list[APIRouter]:
    from . import routes

    return [routes.router]


mh.register("routes", "master", _routes, module=MODULE)
