"""What the time axis and the units of time take in (see :mod:`backend.app.hook_registry.statements`)."""
from __future__ import annotations

from backend.app.hook_registry.table import use

mh = use("hook_registry.module_hooks")
Inputs = use("hook_registry.Inputs")
WEIGHTING_COLUMNS = use("network_engine.WEIGHTING_COLUMNS")
time_units = use("network_engine.time_units")

MODULE = "time"

mh.register("inputs", "time", lambda: [
    Inputs("forge:retarget", columns={"snapshots": WEIGHTING_COLUMNS}),
    Inputs("Build", sheets={time_units.SHEET: ("component", "name", "attribute")}, with_component=(time_units.SHEET,)),
], module=MODULE)
