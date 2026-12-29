"""The run option of the gas + H2 co-firing plants (``options.cofiringConfig``), in the reference of the run options."""

from __future__ import annotations

from typing import Any

from backend.app.hook_registry.table import use
from backend.run.queue.options.reference import RunOption

from . import cofiring

register_options = use("options.register_options")

_CF = "backend/component/generation/plants/cofiring.py"


def _o(path: str, type_: str, meaning: str, default: Any = None, *, allowed: list[Any] | None = None, unit: str | None = None) -> RunOption:
    return RunOption(path, type_, meaning, default, unit, allowed, _CF, "api", "plants")


register_options([
    _o("options.cofiringConfig", "object",
       "Gas + H2 co-firing blend-share limits for the fuel-network plants (Composites -> Add a composite -> 'Gas + H2 co-firing (fuel network)'). The H2 share of the fuel "
       "burned, h/(h+g) on an LHV basis, is held within [minShare, maxShare] in every snapshot (hourly) or over the run (period, snapshot-weighted). "
       "Shares are entered as vol% or energy% (vol is converted with the LHV per Nm3: 30 vol% = 11.4 % energy). A run that sets no "
       "cofiringConfig takes the limits stored with each plant (its blendMax / blendMin); an explicit value, even {enabled: false}, always wins. "
       "A limit that names no fuel-network plant is refused (400).", None),
    _o("options.cofiringConfig.enabled", "boolean", "Add the blend-share constraints to the solve.", True),
    _o("options.cofiringConfig.plants", "string[]", "Plant ids to constrain; empty = every fuel-network co-firing plant in the model.", []),
    _o("options.cofiringConfig.minShare", "number | null", "Minimum H2 share, a fraction (0.1 = 10 %) in `unit`. Applies to every listed plant unless perPlant overrides.", None),
    _o("options.cofiringConfig.maxShare", "number | null", "Maximum H2 share, a fraction in `unit`.", None),
    _o("options.cofiringConfig.unit", "string", "Basis of minShare / maxShare: energy (LHV) or vol (Nm3 of H2 per Nm3 of mixture). Required with a limit.", None, allowed=list(cofiring.UNITS)),
    _o("options.cofiringConfig.scope", "string", "hourly = every snapshot; period = snapshot-weighted total over the run (looser than hourly; with rolling horizon, each window). Required with a limit.",
       None, allowed=list(cofiring.SCOPES)),
    _o("options.cofiringConfig.perPlant", "object", "{plantId: {minShare, maxShare, unit, scope}} overriding the values above for one plant.", {}),
])
