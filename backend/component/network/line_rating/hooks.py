"""What the ratings by season change (see :mod:`backend.app.hook_registry.statements`)."""
from __future__ import annotations

from fastapi import APIRouter

from backend.app.hook_registry.table import use

mh = use("hook_registry.module_hooks")
Inputs = use("hook_registry.Inputs")

MODULE = "line-rating"

mh.register("inputs", "line-rating", lambda: [
    Inputs("forge:seasonalRating", shared_series=("lines-s_max_pu",)),
], module=MODULE)


def _routes() -> list[APIRouter]:
    from . import routes

    return [routes.router]


mh.register("routes", "line-rating", _routes, module=MODULE)
