"""EV fleet module hooks (see :mod:`backend.app.hook_registry.module_hooks`)."""
from __future__ import annotations

from typing import Any

from backend.app.hook_registry import module_hooks as mh
from backend.app.hook_registry.table import use

from . import fleet
from .results import build_ev_fleets, network_fleets

Inputs = use("hook_registry.Inputs")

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
mh.register("inputs", "ev", lambda: [
    Inputs("evFleets", rows={fleet.SHEET: f"storage units whose name begins with {fleet.PREFIX}"}, shared_series=fleet.SERIES_SHEETS),
    Inputs("forge:evDemand", shared_series=("loads-p_set",)),
], module=MODULE)
