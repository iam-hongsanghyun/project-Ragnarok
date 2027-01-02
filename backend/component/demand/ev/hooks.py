"""EV fleet module hooks (see :mod:`backend.app.hook_registry.module_hooks`)."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from backend.app.hook_registry import module_hooks as mh
from backend.app.hook_registry.table import use

from . import fleet
from .results import build_ev_fleets, network_fleets

Study = use("hook_registry.Study")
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
    Inputs("evFleets", rows={fleet.SHEET: f"storage units whose name begins with {fleet.PREFIX}"}, shared_series=fleet.SERIES_SHEETS,
           own_rows=lambda model: {fleet.SHEET: {fleet.PREFIX + name for name in fleet.fleet_names(model)}}),
    Inputs("forge:evDemand", shared_series=("loads-p_set",)),
], module=MODULE)


def _routes() -> list[APIRouter]:
    from . import routes, routes_demand

    return [routes_demand.router, routes.router]


mh.register("routes", "ev", _routes, module=MODULE)
mh.register("study_index", "ev-fleet", lambda: [
    Study("ev-fleet", "EV fleets: charging, vehicle-to-grid and driving energy, cost and V2G revenue", ("evFleets",),
          enable="ev_* rows in the workbook (apply_ev_fleets writes them)."),
], module=MODULE)
