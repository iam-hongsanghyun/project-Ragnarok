"""What the ratings by season change (see :mod:`backend.app.hook_registry.statements`)."""
from __future__ import annotations

from backend.app.hook_registry.table import use

mh = use("hook_registry.module_hooks")
Inputs = use("hook_registry.Inputs")

MODULE = "line-rating"

mh.register("inputs", "line-rating", lambda: [
    Inputs("forge:seasonalRating", shared_series=("lines-s_max_pu",)),
], module=MODULE)
