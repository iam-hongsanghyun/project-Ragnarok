"""What the companies of the actor market take in (see :mod:`backend.app.hook_registry.statements`)."""
from __future__ import annotations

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
