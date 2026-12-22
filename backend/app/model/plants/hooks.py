"""Plants module hooks (see :mod:`backend.app.core.hook_registry.module_hooks`): co-firing blend-share limits, hot / warm / cold start costs, hydro cascades."""
from __future__ import annotations

import functools
from collections.abc import Callable
from typing import Any

from fastapi import HTTPException

from backend.app.core.hook_registry import module_hooks as mh
from backend.pypsa.chain import paths

MODULE = "plants"


def _prepare(ctx: mh.RunContext) -> Callable[[Any, Any], None] | None:
    """Co-firing blend-share limits for fuel-network plants: same pre-solve 400 rule as RFNBO."""
    from . import cofiring

    try:
        plan = cofiring.resolve_plan(ctx.model, ctx.options.get("cofiringConfig"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not plan:
        return None
    if ctx.stochastic is not None and ctx.stochastic.enabled:
        raise HTTPException(status_code=400, detail="Co-firing blend-share limits cannot be combined with stochastic scenarios.")

    def contribute(n: Any, snapshots: Any) -> None:
        # H2 energy share of each fuel-network plant within [min, max], hourly or over the period.
        cofiring.apply_cofiring_constraints(n, plan, snapshots, ctx.notes)

    return contribute


mh.register("constraints", "plants-cofiring", _prepare, module=MODULE, order=60)


def _prepare_start_costs(ctx: mh.RunContext) -> Callable[[Any, Any], None] | None:
    """Hot / warm / cold start-cost tiers (``RAGNAROK_StartCosts``): refuse what the rows cannot honour, else add them to the objective."""
    from . import startcosts

    try:
        plans = startcosts.read_plans(ctx.model or {})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not plans:
        return None
    modes = [m for m in ctx.incompatible_modes if m in ("rolling horizon", "stochastic", "sampled-block")]
    if ctx.pathway is not None and bool(getattr(ctx.pathway, "enabled", False)):
        modes.append("multi-period pathway")
    if modes:
        raise HTTPException(
            status_code=400,
            detail=("Hot / warm / cold start costs (RAGNAROK_StartCosts) look back over the snapshots before each start, so they need one contiguous "
                    f"single-period run; this run uses {', '.join(modes)}. Remove the RAGNAROK_StartCosts rows (the plant's single start_up_cost, the hot "
                    "cost, then applies) or turn that mode off."),
        )

    def contribute(n: Any, snapshots: Any) -> None:
        try:
            startcosts.apply_start_cost_tiers(n, plans, snapshots, ctx.notes)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    return contribute


mh.register("constraints", "plants-start-costs", _prepare_start_costs, module=MODULE, order=61)


def _report_start_costs(ctx: mh.RunContext) -> dict[str, Any]:
    """The warm / cold surcharge the tiers added to the objective, handed to the cost breakdown (n.statistics cannot see it)."""
    from . import startcosts

    try:
        plans = startcosts.read_plans(ctx.model or {})
    except ValueError:
        return {}
    value = startcosts.tier_increment(ctx.network, plans) if plans else None
    if value:
        ctx.objective_terms.append({"label": "Start-up surcharge (warm / cold tiers)", "value": value})
    return {}


mh.register("post_solve", "plants-start-costs", _report_start_costs, module=MODULE, order=61)


#: Name under which a rolling run hands over the water in the rivers.
_RIVERS = "hydro_rivers"


def _cascade_plan(ctx: mh.RunContext) -> dict[str, Any] | None:
    from . import hydro_solve

    try:
        plan = hydro_solve.resolve_plan(ctx.model or {})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    given = paths.handed_over(ctx.options, _RIVERS) or {}  # MT made again during a rolling run: what is in the rivers then
    for reach in (plan or {}).get("reaches") or []:
        reach["before"] = given.get(reach["link"], reach["before"])
    return plan


def _prepare_cascade(ctx: mh.RunContext) -> Callable[[Any, Any], None] | None:
    """Hydro cascades: water already in the river at the start of a run or window, and reservoir end levels (the travel time is PyPSA's Link delay)."""
    from . import hydro_solve

    plan = _cascade_plan(ctx)
    if plan is None:
        return None
    modes = ctx.incompatible_modes
    if plan["reaches"] and "sampled-block" in modes:
        raise HTTPException(status_code=400, detail="A hydro cascade with a travel time needs one contiguous run: sampled blocks cut the river between blocks. "
                                                    "Turn the test-run sampling off, or set the travel times to 0.")
    if "stochastic" in modes and (plan["ends"] or any(r["before"] for r in plan["reaches"])):
        raise HTTPException(status_code=400, detail="A hydro cascade with an end volume or a release before the start cannot be combined with stochastic scenarios.")

    if plan["reaches"]:
        ctx.state.setdefault(paths.STATE_HAND_OVER, {})[_RIVERS] = functools.partial(hydro_solve.last_releases, ctx.network, plan)

    def contribute(n: Any, snapshots: Any) -> None:
        try:
            hydro_solve.apply_constraints(n, plan, snapshots, ctx.notes)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    return contribute


mh.register("constraints", "plants-hydro-cascade", _prepare_cascade, module=MODULE, order=62)


def _finish_cascade(ctx: mh.RunContext) -> dict[str, Any]:
    """Put the arrivals the solve used into the stored river flows."""
    from . import hydro_solve

    plan = _cascade_plan(ctx)
    if plan is not None and plan["reaches"] and not getattr(ctx.network, "has_scenarios", False):
        hydro_solve.restore_arrivals(ctx.network, plan)
    return {}


mh.register("post_solve", "plants-hydro-cascade", _finish_cascade, module=MODULE, order=62)
