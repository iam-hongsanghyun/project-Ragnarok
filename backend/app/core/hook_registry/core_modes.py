"""The refusal of a study that layers on the plain optimise path together with a mode that skips or reshapes that solve."""
from __future__ import annotations

from fastapi import HTTPException

from . import module_hooks as mh


_MODES = "rolling horizon, stochastic, security-constrained, sampled-block, power-flow, or contingency modes."


def refuse_with_core_modes(ctx: mh.RunContext, enabled: bool, label: str) -> None:
    if enabled and ctx.incompatible_modes:
        raise HTTPException(status_code=400, detail=f"{label} cannot be combined with {_MODES}")
