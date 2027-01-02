"""What the companies of the actor market take in (see :mod:`backend.app.hook_registry.statements`)."""
from __future__ import annotations

from fastapi import APIRouter

from backend.app.hook_registry.table import use

mh = use("hook_registry.module_hooks")
Inputs = use("hook_registry.Inputs")
keys_of = use("exchange.keys_of")

MODULE = "companies"

mh.register("inputs", "companies", lambda: [
    Inputs("actorCompanies", sheets=keys_of(
        "RAGNAROK_SimRules",
        "RAGNAROK_SimRuleValues",
        "RAGNAROK_SimRuleDocuments",
        "RAGNAROK_SimFinance",
        "RAGNAROK_SimBuildLimits",
    )),
], module=MODULE)


def _routes() -> list[APIRouter]:
    from . import rules_routes
    from .build_limits import routes as build_limits
    from .market_ledger import routes as market_ledger
    from .project_finance import routes as project_finance

    return [project_finance.router, build_limits.router, market_ledger.router, rules_routes.router]


mh.register("routes", "companies", _routes, module=MODULE)
