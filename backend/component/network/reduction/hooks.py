"""What the reduction of the network takes in (see :mod:`backend.app.hook_registry.statements`)."""
from __future__ import annotations

from fastapi import APIRouter

from backend.app.hook_registry.table import use

mh = use("hook_registry.module_hooks")
Inputs = use("hook_registry.Inputs")
module_configs = use("project_settings.module_configs")

MODULE = "reduction"

mh.register("inputs", "reduction", lambda: [
    Inputs("forge:cluster", numbers={"networkConfig": module_configs.Numbers("Network", {
        "kmeansSeed": module_configs.Field("k-means seed", 42, "", "Seed of the start centres when buses are clustered with k-means; the same seed gives the same clusters.", 0, 2**32 - 1, True),
    }, in_a_run=True)}),
], module=MODULE)


def _routes() -> list[APIRouter]:
    from . import routes

    return [routes.router, routes.slice_router]


mh.register("routes", "reduction", _routes, module=MODULE)
