"""What the import of data takes in (see :mod:`backend.app.hook_registry.statements`)."""
from __future__ import annotations

from backend.app.hook_registry.table import use

mh = use("hook_registry.module_hooks")
Inputs = use("hook_registry.Inputs")

MODULE = "data"

mh.register("inputs", "data", lambda: [
    Inputs("Data", limits={
        "limitDemandYears": ("Demand database years", "years", "Most years read from the demand database in one request; more are refused."),
    }),
], module=MODULE)
