"""The settings of the whole project (see :mod:`backend.app.hook_registry.statements`)."""
from __future__ import annotations

from backend.app.hook_registry.table import use

mh = use("hook_registry.module_hooks")
Inputs = use("hook_registry.Inputs")
limits = use("project_settings.limits")
THRESHOLDS = use("project_settings.THRESHOLDS")

MODULE = "settings"

mh.register("inputs", "settings", lambda: [
    Inputs("projectDefaults", settings=("currencyCode", "currencySymbol", "dateFormat", "discountRate", "loadShedding", "loadSheddingCost")),
    Inputs("limits", settings=tuple(limits.CORE)),
    Inputs("thresholds", settings=tuple(THRESHOLDS)),
], module=MODULE)
