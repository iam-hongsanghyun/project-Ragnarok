"""What the demand forecast changes (see :mod:`backend.app.hook_registry.statements`)."""
from __future__ import annotations

from fastapi import APIRouter

from backend.app.hook_registry.table import use

mh = use("hook_registry.module_hooks")
Inputs = use("hook_registry.Inputs")

MODULE = "forecast"

mh.register("inputs", "forecast", lambda: [
    Inputs("forge:forecast", columns={"loads": ("p_set",)}, shared_series=("loads-p_set",)),
    Inputs("forge:driverForecast", columns={"loads": ("p_set",)}, shared_series=("loads-p_set",)),
], module=MODULE)


def _routes() -> list[APIRouter]:
    from . import routes

    return [routes.router]


mh.register("routes", "forecast", _routes, module=MODULE)
