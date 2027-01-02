"""The operations of Forge on the log (see :mod:`backend.app.log`): loaded with the hooks of the parts, as a run that reads the log in a worker has no routes."""
from __future__ import annotations

from fastapi import APIRouter

from backend.app.hook_registry.table import use

from . import on_log  # noqa: F401 - registers its operations

mh = use("hook_registry.module_hooks")


def _routes() -> list[APIRouter]:
    from . import routes, routes_capacity, routes_query

    return [routes_capacity.router, routes_query.router, routes.router]


mh.register("routes", "forge", _routes, module="forge")
