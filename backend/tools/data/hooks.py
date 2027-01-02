"""What the import of data takes in (see :mod:`backend.app.hook_registry.statements`)."""
from __future__ import annotations

from fastapi import APIRouter

from backend.app.hook_registry.table import use

mh = use("hook_registry.module_hooks")
Inputs = use("hook_registry.Inputs")

MODULE = "data"

mh.register("inputs", "data", lambda: [
    Inputs("Data", limits={
        "limitDemandYears": ("Demand database years", "years", "Most years read from the demand database in one request; more are refused."),
    }),
], module=MODULE)


def _routes() -> list[APIRouter]:
    from . import routes, routes_demand_db, routes_profiles, routes_pypsa_earth

    return [routes.router, routes_demand_db.router, routes_profiles.router, routes_pypsa_earth.router]


mh.register("routes", "data", _routes, module=MODULE)
