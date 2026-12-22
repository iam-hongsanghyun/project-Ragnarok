"""EV fleet module hooks (see :mod:`backend.app.core.hook_registry.module_hooks`)."""
from __future__ import annotations

from typing import Any

from backend.app.core.hook_registry import module_hooks as mh

from .results import build_ev_fleets, network_fleets

MODULE = "ev-fleet"


def _note(ctx: mh.RunContext) -> None:
    """The fleets are workbook rows the core build already added; say how many the run carries."""
    n = len(network_fleets(ctx.network))
    if n:
        ctx.notes.append(f"EV fleets: {n} fleet(s) from the workbook rows (storage units ev_* with carrier EV).")


def _outcome(ctx: mh.RunContext) -> dict[str, Any]:
    return {"evFleets": build_ev_fleets(ctx.network)}  # None without fleets


mh.register("build_step", "ev-fleet", _note, module=MODULE, order=20)
mh.register("study", "ev-fleet", _outcome, module=MODULE, order=20, payload_keys=("evFleets",))
