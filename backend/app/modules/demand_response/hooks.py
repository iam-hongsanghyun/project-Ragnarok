"""Demand-response module hooks (see :mod:`backend.app.core.hook_registry.module_hooks`)."""
from __future__ import annotations

from typing import Any

from fastapi import HTTPException

from backend.app.core.hook_registry import module_hooks as mh

from . import flex, flex_network
from .rows import elastic_kwargs, network_has_elastic, network_has_shift, shift_kwargs
from .shift import (
    apply_demand_response,
    apply_price_elastic,
    build_demand_response,
    build_price_elastic,
)

MODULE = "demand-response"

_APPLY_HINT = "Write them into the workbook with the demand-response apply step (POST /api/demand-response/apply)."


def _rewire(ctx: mh.RunContext) -> None:
    """Build what the workbook holds; create the ``dr_*`` components only for a workbook without them.

    The module's components are workbook rows written by the explicit apply step (:mod:`.rows`), and the core
    build already added them. The in-build rewiring below is the BACK-COMPAT path for stored runs and old
    workbooks whose ``options.demandResponseConfig`` asks for demand response but which carry no ``dr_*`` rows:
    it creates the same components, as builds did before the apply step existed, and says so in the notes.
    """
    dr_cfg = ctx.options.get("demandResponseConfig") or {}
    shift, elastic = shift_kwargs(dr_cfg), elastic_kwargs(dr_cfg)

    n_shift = network_has_shift(ctx.network)
    if n_shift:
        ctx.notes.append(f"Demand response: {n_shift} shiftable load(s) from the workbook rows (dr_* bus, drlink_* link, drstore_* store).")
    elif shift["enabled"]:
        ctx.notes.append(f"Demand response (legacy): the workbook has no dr_* rows, so the shiftable loads are created at build time. {_APPLY_HINT}")
        apply_demand_response(ctx.network, ctx.notes, **shift)

    n_elastic = network_has_elastic(ctx.network)
    if n_elastic:
        ctx.notes.append(f"Price-elastic demand: {n_elastic} block(s) from the workbook rows (load_shedding_elastic_* generators).")
    elif elastic["enabled"]:
        ctx.notes.append(f"Price-elastic demand (legacy): the workbook has no elastic rows, so the blocks are created at build time. {_APPLY_HINT}")
        apply_price_elastic(ctx.network, ctx.notes, **elastic)


def _bad(exc: ValueError) -> HTTPException:
    return HTTPException(status_code=400, detail=str(exc))


def _flex_guard(ctx: mh.RunContext) -> None:
    """Refuse, before the network is built, a resource that cannot be read and a run type that cannot honour it."""
    if not flex.has_resources(ctx.model):
        return
    try:
        resources = flex.read(ctx.model)
    except ValueError as exc:
        raise _bad(exc) from exc
    if not resources:
        return
    on = {
        "stochastic": bool(getattr(ctx.stochastic, "enabled", False)),
        "power-flow": ctx.pf_enabled,
        "contingency": ctx.contingency_enabled,
        "rule-based market simulation": bool((ctx.options.get("marketSimConfig") or {}).get("enabled")),
    }
    if modes := [m for m, active in on.items() if active]:
        raise _bad(ValueError(
            f"{flex.SHEET} holds flexible demand, which a {' and '.join(modes)} run cannot honour "
            "(a scenario changes the load the limits belong to; the others solve no optimisation). Remove the resources or change the run type."
        ))
    windows = [m for m, active in {
        "rolling-horizon": bool(getattr(ctx.rolling, "enabled", False)),
        "chain": bool(ctx.options.get("chainRun") or ctx.options.get("chainStage")),
    }.items() if active]
    totals = windows + [m for m, active in {
        "multi-investment-period": bool(getattr(ctx.pathway, "enabled", False)),
        "sampled": bool(getattr(ctx.sampling, "enabled", False)),
    }.items() if active]
    for r in resources:
        refused = windows if r.kind == flex.SHIFT else totals
        if r.energy_mwh is not None and refused:
            raise _bad(ValueError(
                f"Flexible demand {r.name!r}: energy_mwh is one amount for the whole run, which a {' and '.join(refused)} run cannot keep: "
                "it would count again in every part. Solve one period in one go, or remove the resource."
            ))


def _flex_build(ctx: mh.RunContext) -> None:
    if not flex.has_resources(ctx.model):
        return
    try:
        flex_network.apply(ctx.network, flex.read(ctx.model), ctx.notes)
    except ValueError as exc:
        raise _bad(exc) from exc


def _outcome(ctx: mh.RunContext) -> dict[str, Any]:
    return {
        "demandResponse": build_demand_response(ctx.network),  # shiftable-load outcome; None if no DR
        "priceElastic": build_price_elastic(ctx.network),  # elastic-demand outcome; None if none
    }


mh.register("build_step", "demand-response", _rewire, module=MODULE, order=10)
mh.register("guard", "flex-demand-guard", _flex_guard, module=MODULE, order=32)
mh.register("build_step", "flex-demand", _flex_build, module=MODULE, order=11)  # after the old settings: it sees which loads they moved
mh.register("study", "demand-response", _outcome, module=MODULE, order=10,
            payload_keys=("demandResponse", "priceElastic"))
mh.register("study", "flex-demand", lambda ctx: {"flexDemand": flex_network.outcome(ctx.network)}, module=MODULE, order=11,
            payload_keys=("flexDemand",))
