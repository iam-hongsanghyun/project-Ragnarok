"""What the contracts of the actor market take in (see :mod:`backend.app.hook_registry.statements`)."""
from __future__ import annotations

from fastapi import APIRouter

from backend.app.hook_registry.table import use

mh = use("hook_registry.module_hooks")
Inputs = use("hook_registry.Inputs")
keys_of = use("exchange.keys_of")

MODULE = "contracts"

mh.register("inputs", "contracts", lambda: [
    Inputs("actorContracts", sheets=keys_of(
        "RAGNAROK_SimContracts",
        "RAGNAROK_SimTariffs",
        "RAGNAROK_SimPpaOffers",
        "RAGNAROK_SimObligations",
        "RAGNAROK_SimCertificates",
        "RAGNAROK_SimLines",
        "RAGNAROK_SimLinePlan",
        "RAGNAROK_SimGridFinance",
        "RAGNAROK_SimGridAssets",
        "RAGNAROK_SimDebtLimits",
        "RAGNAROK_SimTariffRules",
        "RAGNAROK_SimTariffGroups",
        "RAGNAROK_SimRefunds",
    )),
], module=MODULE)


def _routes() -> list[APIRouter]:
    from .market_contracts import routes as market_contracts
    from .market_tariffs import routes as market_tariffs

    return [market_contracts.router, market_tariffs.router]


mh.register("routes", "contracts", _routes, module=MODULE)
