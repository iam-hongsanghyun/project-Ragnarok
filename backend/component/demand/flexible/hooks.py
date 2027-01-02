"""Demand-response module hooks (see :mod:`backend.app.hook_registry.module_hooks`)."""
from __future__ import annotations

import functools
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, HTTPException

from backend.app.hook_registry import module_hooks as mh
from backend.app.hook_registry.table import use
from backend.run.engine import day_ahead

from . import flex, flex_alone, flex_forecast, flex_network, flex_reserve, flex_rest, flex_windows
from .rows import (
    elastic_kwargs,
    network_has_elastic,
    network_has_shift,
    shift_kwargs,
    workbook_rows,
)
from .run_setting import SETTINGS
from .shift import (
    apply_demand_response,
    apply_price_elastic,
    build_demand_response,
    build_price_elastic,
    refuse_incomplete,
)

Study = use("hook_registry.Study")
Inputs = use("hook_registry.Inputs")
STATE_PROVIDERS = use("engine.STATE_PROVIDERS")
STATE_HAND_OVER = use("engine.STATE_HAND_OVER")
handed_over = use("engine.handed_over")

MODULE = "demand-response"
STATE_MOVES = "flexDemandMoves"

_APPLY_HINT = "Write them into the workbook with the demand-response apply step (POST /api/demand-response/apply)."


def _rewire(ctx: mh.RunContext) -> None:
    """Build what the workbook holds; create the ``dr_*`` components only for a workbook without them.

    The module's components are workbook rows written by the explicit apply step (:mod:`.rows`), and the core
    build already added them. The in-build rewiring below is the BACK-COMPAT path for stored runs and old
    workbooks whose ``options.demandResponseConfig`` asks for demand response but which carry no ``dr_*`` rows:
    it creates the same components, as builds did before the apply step existed, and says so in the notes.
    """
    try:
        _build_response(ctx)
    except ValueError as exc:
        raise _bad(exc) from exc


def _build_response(ctx: mh.RunContext) -> None:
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


def _response_guard(ctx: mh.RunContext) -> None:
    """Refuse at the submission what :func:`_build_response` would refuse; rows of the apply step already hold their numbers."""
    config, rows = ctx.options.get("demandResponseConfig") or {}, workbook_rows(ctx.model)
    shift, elastic = shift_kwargs(config), elastic_kwargs(config)
    try:
        refuse_incomplete({**shift, "enabled": shift["enabled"] and "links" not in rows}, {**elastic, "enabled": elastic["enabled"] and "generators" not in rows})
    except ValueError as exc:
        raise _bad(exc) from exc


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
    years = [m for m, active in {
        "multi-investment-period": bool(getattr(ctx.pathway, "enabled", False)),
        "sampled": bool(getattr(ctx.sampling, "enabled", False)),
    }.items() if active]
    for r in resources:
        if years and r.max_calls is not None and not r.per:
            raise _bad(ValueError(
                f"Flexible demand {r.name!r}: max_calls is one number for the whole run, which a {' and '.join(years)} run cannot keep. "
                "State the period it belongs to in the column per (day, week, month, year)."
            ))
        if years and r.kind != flex.SHIFT and r.energy_mwh is not None and not r.per:
            raise _bad(ValueError(
                f"Flexible demand {r.name!r}: energy_mwh is one amount for the whole run, which a {' and '.join(years)} run cannot keep: "
                "it would count again in every part. State the period it belongs to in the column per (day, week, month, year)."
            ))


def _in_windows(ctx: mh.RunContext) -> bool:
    return bool(getattr(ctx.rolling, "enabled", False))


def _forecast_load(ctx: mh.RunContext) -> Any | None:
    """The load the day-ahead stage of this run expects (MW); ``None`` without that stage."""
    cfg = day_ahead.parse((ctx.options or {}).get(day_ahead.OPTION_KEY))
    return day_ahead.forecast_load(ctx.network, ctx.model, cfg) if cfg.enabled and _in_windows(ctx) else None


def _flex_apply(ctx: mh.RunContext, network: Any, notes: list[str]) -> tuple[flex_forecast.Both, list[day_ahead.Versions]]:
    resources = flex.read(ctx.model) if flex.has_resources(ctx.model) else []
    return flex_forecast.apply(network, resources, notes, _forecast_load(ctx), windows=_in_windows(ctx), coarse=bool((ctx.options or {}).get("chainStage")),
                              relaxed=any(ctx.options.get(k) for k in ("forceLp", "linearizedUnitCommitment")),
                              rest=flex_rest.read(handed_over(ctx.options, flex_rest.NAME)))


def _hold_still(ctx: mh.RunContext) -> None:
    """``options.flexDemandFixed``: the system without flexibility, the resources and the loads of the old settings alike."""
    options, n = ctx.options or {}, ctx.network
    try:
        resources = flex.read(ctx.model) if flex.has_resources(ctx.model) else []
        how = {"coarse": bool(options.get("chainStage")), "relaxed": any(options.get(k) for k in ("forceLp", "linearizedUnitCommitment"))}
        load, expected = _forecast_load(ctx), None
        if load is not None and resources:  # what day-ahead expects is the schedule of the forecast load, not the load
            other = n.copy()
            for name in load.columns:
                other.loads_t.p_set[name] = load[name].to_numpy(float)
            expected = flex_alone.hold(other, resources, [], **how)
        plan = flex_alone.hold(n, resources, ctx.notes, **how, given=handed_over(options, flex_alone.REST_NAME))
    except ValueError as exc:
        raise _bad(exc) from exc
    setattr(n, _MOVES, flex_forecast.Both([]))
    setattr(n, _INPUTS, [] if expected is None or plan.empty else [day_ahead.Versions("loads", "p_set", plan, expected[plan.columns])])
    setattr(ctx.network, _FIXED, plan)


def _flex_build(ctx: mh.RunContext) -> None:
    if (ctx.options or {}).get("flexDemandFixed"):
        return _hold_still(ctx)
    try:
        both, inputs = _flex_apply(ctx, ctx.network, ctx.notes)
    except ValueError as exc:
        raise _bad(exc) from exc
    setattr(ctx.network, _INPUTS, inputs)
    if not flex.has_resources(ctx.model):
        return
    setattr(ctx.network, _MOVES, both)
    if _in_windows(ctx) and both.actual:
        ctx.notes.append(
            "Flexible demand: energy, deadlines and limits hold over the whole run. Each window keeps what the windows before it did, and leaves "
            "enough room to finish later. It does not see later prices, so work without a period (per) or a plan of a chain may wait until it has to run."
        )


#: Attribute of the built network: what the build step worked out for its solve. The two phases do not share a ``RunContext``.
_MOVES = "_ragnarok_flex_moves"
#: The inputs of the network that are others with the forecast load.
_INPUTS = "_ragnarok_flex_inputs"
#: The reference schedule in a run whose flexible demand stands still.
_FIXED = "_ragnarok_flex_fixed"


def _flex_constraints(ctx: mh.RunContext) -> Callable[[Any, Any], None] | None:
    ctx.state.setdefault(day_ahead.STATE_INPUTS, []).extend(getattr(ctx.network, _INPUTS, []))
    both = getattr(ctx.network, _MOVES, None)
    if both is None:
        return None
    moves = both.actual
    ctx.state.setdefault(day_ahead.STATE_COSTS, []).append(lambda n, _planned: flex_windows.cost_of_moving(n, moves))
    known = [r.name for r in (flex.read(ctx.model) if flex.has_resources(ctx.model) else []) if r.kind != flex.SITE]
    ctx.state.setdefault(STATE_PROVIDERS, []).append(functools.partial(flex_reserve.provide, moves=both.now, known=known))
    if (plan := getattr(ctx.network, _FIXED, None)) is not None and not plan.empty:
        ctx.state.setdefault(STATE_HAND_OVER, {})[flex_alone.REST_NAME] = functools.partial(flex_alone.so_far, ctx.network, plan)
    if not moves:
        return None
    ctx.state[STATE_MOVES] = moves
    ctx.state.setdefault(STATE_HAND_OVER, {})[flex_rest.NAME] = functools.partial(flex_rest.so_far, ctx.network, moves)
    return flex_forecast.contribute(both)


def _flex_cost(ctx: mh.RunContext) -> dict[str, Any]:
    """The cost of moving demand for the cost breakdown: n.statistics does not see it."""
    moves = ctx.state.get(STATE_MOVES) or []
    if any(m.move_cost > 0 for m in moves):
        ctx.objective_terms.append({"label": "Moving demand in time", "value": flex_windows.cost_of_moving(ctx.network, moves)})
    if less := flex_forecast.drawn_less(ctx.network, moves):
        ctx.notes.append("Flexible demand: the load came in away from its forecast, and the draw fell below its lower limit: "
                         + ", ".join(f"{name} by {mwh:,.4g} MWh" for name, mwh in less.items()) + ".")
    return {}


def _flex_hint(ctx: mh.RunContext) -> str | None:
    if not ctx.state.get(STATE_MOVES):
        return None
    return ("The flexible demand resources may be the cause: work that has to be done by a deadline, a lower limit or a rate of change can ask for more "
            "than the system can supply. Preview them, or give the work a cost for energy that is not served.")


def _outcome(ctx: mh.RunContext) -> dict[str, Any]:
    return {
        "demandResponse": build_demand_response(ctx.network),  # shiftable-load outcome; None if no DR
        "priceElastic": build_price_elastic(ctx.network),  # elastic-demand outcome; None if none
    }


mh.register("build_step", "demand-response", _rewire, module=MODULE, order=10)
mh.register("guard", "demand-response-guard", _response_guard, module=MODULE, order=31)
mh.register("guard", "flex-demand-guard", _flex_guard, module=MODULE, order=32)
mh.register("build_step", "flex-demand", _flex_build, module=MODULE, order=11)  # after the old settings: it sees which loads they moved
mh.register("constraints", "flex-demand", _flex_constraints, module=MODULE, order=38)
mh.register("post_solve", "flex-demand", _flex_cost, module=MODULE, order=38)
mh.register("hint", "flex-demand", _flex_hint, module=MODULE, order=38)
mh.register("study", "demand-response", _outcome, module=MODULE, order=10,
            payload_keys=("demandResponse", "priceElastic"))
mh.register("study", "flex-demand", lambda ctx: {"flexDemand": flex_network.outcome(ctx.network)}, module=MODULE, order=11,
            payload_keys=("flexDemand",))
mh.register("run_choice", "demand-response", lambda: [
    mh.RunChoice("demand-response", "add", "Demand response", "Loads may shift or give up part of their energy.",
                 place="Component > Demand > Flexible demand > Demand response", item="demandResponse", option="demandResponseConfig"),
], module=MODULE, order=230)
mh.register("run_setting", "flexible", lambda: SETTINGS, module=MODULE)
mh.register("inputs", "flexible", lambda: [
    Inputs("demandResponse", sheets={flex.SHEET: ("name",)}, series=(flex.SHEET_MIN, flex.SHEET_MAX)),
], module=MODULE)


def _routes() -> list[APIRouter]:
    from . import routes, routes_flex, routes_value

    return [routes_value.router, routes.router, routes_flex.router]


mh.register("routes", "flexible", _routes, module=MODULE)
mh.register("study_index", "demand-response", lambda: [
    Study("demand-response", "Demand response and price-elastic demand outcome", ("demandResponse", "priceElastic",), option="demandResponseConfig",
          enable="options.demandResponseConfig plus dr_* rows (apply_demand_response writes them)."),
    Study("flex-demand", "Flexible demand resources: energy moved, reduced or served, what stayed unserved, and its cost", ("flexDemand",),
          enable="Flexible demand resources in the project (set_flex_demand); every run then builds them."),
], module=MODULE)
