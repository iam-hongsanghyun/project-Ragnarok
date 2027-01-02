"""What the policies of the actor market take in (see :mod:`backend.app.hook_registry.statements`)."""
from __future__ import annotations

from fastapi import APIRouter

from backend.app.hook_registry.table import use

mh = use("hook_registry.module_hooks")
Inputs = use("hook_registry.Inputs")
keys_of = use("exchange.keys_of")

MODULE = "support"

mh.register("inputs", "support", lambda: [
    Inputs("actorPolicies", sheets=keys_of(
        "RAGNAROK_SimPolicies",
        "RAGNAROK_SimPolicyRules",
        "RAGNAROK_SimPolicyPairs",
        "RAGNAROK_SimPolicyLimits",
    )),
], module=MODULE)


def _routes() -> list[APIRouter]:
    from .market_policies import routes as market_policies

    return [market_policies.router]


mh.register("routes", "support", _routes, module=MODULE)
