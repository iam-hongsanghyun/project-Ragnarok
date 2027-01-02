"""Plants module hooks (see :mod:`backend.app.hook_registry.module_hooks`): co-firing blend-share limits, hot / warm / cold start costs, hydro cascades,
operating configurations, and the plant types of generation."""
from __future__ import annotations

import functools
from collections.abc import Callable
from typing import Any

from fastapi import HTTPException

from backend.app.hook_registry import module_hooks as mh
from backend.app.hook_registry.table import use

from . import catalog, options, startcosts
from .run_setting import SETTINGS

Study = use("hook_registry.Study")
Inputs = use("hook_registry.Inputs")
stated_labels = use("hook_registry.labels")
types = use("composites.types")
day_ahead = use("engine.day_ahead")
STATE_HAND_OVER = use("engine.STATE_HAND_OVER")
STATE_PROVIDERS = use("engine.STATE_PROVIDERS")
handed_over = use("engine.handed_over")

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
    given = handed_over(ctx.options, _RIVERS) or {}  # MT made again during a rolling run: what is in the rivers then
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
        ctx.state.setdefault(STATE_HAND_OVER, {})[_RIVERS] = functools.partial(hydro_solve.last_releases, ctx.network, plan)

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


#: Name under which a rolling run hands over the configuration each plant is in.
_CONFIGURATIONS = "plant_configurations"


def _configuration_plans(ctx: mh.RunContext) -> list[Any]:
    from . import configurations_solve

    try:
        return configurations_solve.resolve_plans(ctx.model or {}, handed_over(ctx.options, _CONFIGURATIONS))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _guard_configurations(ctx: mh.RunContext) -> None:
    """Refuse the runs in which the rows of the configurations would be left out, or would not mean what they say."""
    plans = _configuration_plans(ctx)
    if not plans:
        return
    named = ", ".join(p.plant for p in plans)
    if studies := [label for key, label in stated_labels("solves_again").items() if (ctx.options.get(key) or {}).get("enabled")]:
        raise HTTPException(status_code=400, detail=(
            f"Operating configurations ({named}) cannot be combined with {', '.join(studies)}: it solves the network again without the rows of the configurations, "
            "so the plant would run as one unit with one efficiency. Switch it off, or clear the configurations of the plant."))
    why = {
        "sampled-block": "the snapshots of a sample are not adjacent in time, so a transition, a minimum time or a ramp would run over a gap. Turn the test-run sampling off",
        "security-constrained": "the outage of a line is checked with rows that PyPSA adds from the Link's rated efficiency. Turn the security-constrained solve off",
        "stochastic": "a plant would need its own configurations in every scenario. Turn the scenarios off",
        "power-flow": "a power flow takes the dispatch as given and decides no configuration. Run an optimisation",
        "contingency": "a contingency analysis takes the dispatch as given and decides no configuration. Run an optimisation",
    }
    reasons = [why[m] for m in ctx.incompatible_modes if m in why]
    if ctx.pathway is not None and bool(getattr(ctx.pathway, "enabled", False)):
        reasons.append("the years of a pathway are not adjacent in time, so a transition would run from one into the next. Run one year at a time")
    if reasons:
        raise HTTPException(status_code=400, detail=f"Operating configurations ({named}): {'; '.join(reasons)}, or clear the configurations of the plant.")


mh.register("guard", "plants-configurations", _guard_configurations, module=MODULE, order=60)


def _fuel_on_links(ctx: mh.RunContext, plans: list[Any]) -> dict[str, Any]:
    price_on_link = use("fuel.price_on_link")

    return {p.link: price for p in plans if (price := price_on_link(ctx.network, p.link)) is not None}


def _prepare_configurations(ctx: mh.RunContext) -> Callable[[Any, Any], None] | None:
    """The configurations of combined-cycle plants: state, output, fuel, ramps and cost, and the reserve they hold."""
    from . import configurations_solve as solve

    plans = _configuration_plans(ctx)
    if not plans:
        return None
    _guard_configurations(ctx)
    priced = _fuel_on_links(ctx, plans)
    built: dict[str, Any] = {}  # the plants of the solve at hand

    def contribute(n: Any, snapshots: Any) -> None:
        runner = ctx.state.get(day_ahead.STATE_RUNNER)
        planned = runner.out.plan if runner is not None and day_ahead.META_SHARE in n.meta else None
        try:
            built.clear()
            built.update(solve.apply_constraints(n, plans, snapshots, ctx.notes, planned, priced))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    if any(p.found["reserve"] for p in plans):
        provider = functools.partial(solve.provide_reserve, built=built)
        provider.is_plant = True  # type: ignore[attr-defined]
        ctx.state.setdefault(STATE_PROVIDERS, []).append(provider)
    ctx.state.setdefault(STATE_HAND_OVER, {})[_CONFIGURATIONS] = functools.partial(solve.state_at, ctx.network, plans)
    ctx.state.setdefault(day_ahead.STATE_KEEP, []).append(lambda start, end: solve.restore_output(ctx.network, plans, slice(start, end)))
    ctx.state.setdefault(day_ahead.STATE_COSTS, []).append(lambda n, planned: sum(solve.costs(n, plans, priced).values()))
    return contribute


mh.register("constraints", "plants-configurations", _prepare_configurations, module=MODULE, order=39)  # before the reserves (40), which ask who can hold


def _finish_configurations(ctx: mh.RunContext) -> dict[str, Any]:
    """The output into the stored flows, and what the configurations added to the objective into the cost breakdown."""
    from . import configurations_solve as solve

    plans = _configuration_plans(ctx)
    if plans:
        solve.restore_output(ctx.network, plans)
        paid = solve.costs(ctx.network, plans, _fuel_on_links(ctx, plans))
        for key, label in (("transitions", "Transitions between plant configurations"), ("vom", "Variable O&M by plant configuration (difference to the plant's own)")):
            if abs(paid[key]) > 1e-9:
                ctx.objective_terms.append({"label": label, "value": paid[key]})
    return {}


mh.register("post_solve", "plants-configurations", _finish_configurations, module=MODULE, order=60)

types.register(*catalog.TYPES)
mh.register("run_choice", "ramp", lambda: [
    mh.RunChoice("ramp", "add", "Ramp-rate limits", "The output of a unit changes only as fast as the unit states.",
                 place="Component > Generation > Plants > Ramp-rate limits", item="ramp", option="rampConfig"),
], module=MODULE, order=220)
mh.register("run_setting", "plants", lambda: SETTINGS, module=MODULE)
mh.register("inputs", "plants", lambda: [
    Inputs("generation/plants/composites", sheets={startcosts.SHEET: ("component", "name", "attribute")}, with_component=(startcosts.SHEET,)),
], module=MODULE)
mh.register("option_choices", "cofiring", lambda: options.ROWS, module=MODULE)
mh.register("study_index", "commitment", lambda: [
    Study("commitment", "Unit commitment: starts, start-up costs, on / off pattern", ("commitment",), hook=None,
          enable="Computed when units are committable (not with force-LP / linearised unit commitment)."),
    Study("ramp", "Ramp-rate limits and which bind", ("ramp",), option="rampConfig", hook=None,
          enable="options.rampConfig={enabled: true, ...} or per-unit ramp rows (set_time_units)."),
], module=MODULE)
