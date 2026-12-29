"""The refusal of a study that layers on the plain optimise path together with a mode that skips or reshapes that solve."""
from __future__ import annotations

from collections.abc import Collection

from fastapi import HTTPException

from . import module_hooks as mh

#: Why a study cannot read or repeat the solve of each mode.
_WHY = {
    "rolling horizon": "the study solves the whole window again in one piece, so its two sides would not be solved alike",
    "stochastic": "the solve has one price and one dispatch per scenario, and the study reads one",
    "security-constrained": "the study solves again without the outage constraints, so its two sides would not be solved alike",
    "sampled-block": "the study reads the whole window",
    "power-flow": "a power flow has no prices",
    "contingency": "an N-1 contingency run has no prices",
}


def refuse_with_core_modes(ctx: mh.RunContext, enabled: bool, label: str, *, works_with: Collection[str] = ()) -> None:
    """Refuse the run when the study is on together with a mode it cannot work with, and say why.

    Args:
        works_with: modes this study can work with, named as in ``RunContext.incompatible_modes``.
    """
    against = [m for m in ctx.incompatible_modes if m not in works_with] if enabled else []
    if against:
        raise HTTPException(status_code=400, detail=f"{label} cannot be combined with {' or '.join(against)}: {'; '.join(_WHY[m] for m in against)}.")
