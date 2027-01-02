r"""The place of a siting plant is used once: hook of a run (see :mod:`backend.app.hook_registry.module_hooks`).

A plant that can be built in several years has a copy for each of them, and PyPSA holds ``p_nom_max`` for each copy alone. Without this hook two years would give
twice the potential.

Algorithm:
    $$ \sum_{y \in Y_k:\ on_{k,y}(t)} P_{k,y} \le \bar P_k \qquad \forall k, t $$
    ASCII: sum of P[k,y] over the copies y of plant k that stand in period t <= Pmax[k], for each plant k and period t

    :math:`P_{k,y}`: capacity of a copy (MW), a variable where the run can choose it and its ``p_nom`` where not; :math:`\bar P_k`: the largest ``p_nom_max`` of the copies (MW), so
    an edit in the sheet counts; :math:`on_{k,y}(t)`: the copy is built and its life has not ended in :math:`t`. A run without investment periods has one period, in
    which all copies stand.

The sum over the plants of a bus and carrier is then at most their potential in every period. PyPSA's own ``nom_max_<carrier>`` of a bus is not used: the
network of Ragnarok drops it, it counts what stands for other reasons too, and it would let the best place be built once in every year.
"""
from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Callable
from typing import Any

import numpy as np
from fastapi import APIRouter, HTTPException

from backend.app.hook_registry import module_hooks as mh
from backend.app.hook_registry.table import use

from . import entry
from .entry import GENERATORS, rows
from .sheets import text

Inputs = use("hook_registry.Inputs")
module_configs = use("project_settings.module_configs")
stated_labels = use("hook_registry.labels")
split_mw = use("utils.split_mw")

MODULE = "siting"


def copies(model: dict[str, list[dict[str, Any]]] | None) -> dict[str, list[str]]:
    """Plant -> its generators, for the plants of the model that have more than one."""
    there = {text(r.get("name")) for r in (model or {}).get(GENERATORS) or []}
    out: dict[str, list[str]] = defaultdict(list)
    for r in rows(model or {}):
        if text(r.get("sheet")) == GENERATORS and text(r.get("name")) in there:
            out[f"{text(r['application'])}|{text(r.get('piece'))}"].append(text(r["name"]))
    return {k: v for k, v in out.items() if len(v) > 1}


def _guard(ctx: mh.RunContext) -> None:
    studies = [name for key, name in stated_labels("solves_again").items() if (ctx.options.get(key) or {}).get("enabled")]
    if studies and copies(ctx.model):
        raise HTTPException(status_code=400, detail=f"Siting: plants with a copy for each building year share their potential, which cannot be kept in {', '.join(studies)}. "
                            "Switch the study off, or add the potential again without years.")


def _constraints(ctx: mh.RunContext) -> Callable[[Any, Any], None] | None:
    plants = copies(ctx.model)
    if not plants:
        return None

    def hold(n: Any, _snapshots: Any) -> None:
        gens = n.components["generators"]
        static = gens.static
        if "Generator-p_nom" not in n.model.variables:
            return
        size = n.model["Generator-p_nom"]
        free = set(static.index[static["p_nom_extendable"].astype(bool)])
        for period in list(n.investment_periods) or [None]:
            on = gens.get_active_assets() if period is None else gens.get_active_assets(investment_period=period)
            for names in plants.values():
                own = [x for x in names if x in static.index and bool(on.get(x, False))]
                open_, most = [x for x in own if x in free], max((float(static.at[x, "p_nom_max"]) for x in names if x in free), default=math.inf)
                if len(own) < 2 or not open_ or not np.isfinite(most):
                    continue
                stands, new = split_mw(static, own, size, sized=open_, blank_is_zero=False)
                n.model.add_constraints(new <= max(most - stands, 0.0), name=f"Siting-{names[0]}" + ("" if period is None else f"-{period}"))

    ctx.notes.append(f"Siting: {len(plants)} plant(s) can be built in more than one year; the capacity that stands of each at one time is held to its potential.")
    return hold


mh.register("guard", "siting-copies", _guard, module=MODULE, order=62)
mh.register("constraints", "siting-potential", _constraints, module=MODULE, order=45)
mh.register("inputs", "siting", lambda: [
    Inputs("Siting", sheets={entry.RECORD: ("application", "sheet", "name")}, records=(entry.RECORD,),
    numbers={"sitingScreeningConfig": module_configs.Numbers("Site screening", {
        "lowThreshold": module_configs.Field("Low output below", 0.05, "capacity factor", "An hour below this capacity factor counts as low output.", 0, 1),
        "worstN": module_configs.Field("Worst hours", 100, "h", "Number of hours with the least output that the worst-hours loss is taken over.", 1, None, True),
        "maxLagHours": module_configs.Field("Longest lag", 48, "h", "The lagged correlation is calculated from minus to plus this many hours.", 1, None, True),
        "frontierPoints": module_configs.Field("Points of the efficient frontier", 12, "points", "Portfolios calculated between the least variance and the highest mean; 0 = no frontier.", 0, None, True),
        "maxInterpSteps": module_configs.Field("Longest gap to interpolate", 48, "steps", "Where the gap policy of an upload is interpolate: longer gaps are filled only this far, and the rest is left out.", 0, None, True),
    })},
    limits={
        "limitSitingCandidates": ("Siting weather points", "points", "Most points Siting fetches weather for at once: a larger grid is cut to this many and says so; without a grid, more places are refused."),
        "limitDatasetSites": ("Screening dataset sites", "sites", "Most sites (or regions) in one uploaded screening dataset; more are refused."),
        "limitMatrixSites": ("Screening analysis sites", "sites", "Most sites in one correlation, cluster or portfolio analysis; more are refused."),
        "limitStructureSites": ("Screening region structure sites", "sites", "Most sites in one region-structure analysis; more are refused."),
        "limitLagHours": ("Screening longest lag", "h", "Longest lag of the lagged correlation; a longer one is refused."),
    }),
    Inputs("forge:renewable", shared_series=("generators-p_max_pu",)),
], module=MODULE)


def _routes() -> list[APIRouter]:
    from . import routes
    from .screening import routes as screening

    return [routes.router, screening.router]


mh.register("routes", "siting", _routes, module=MODULE)
