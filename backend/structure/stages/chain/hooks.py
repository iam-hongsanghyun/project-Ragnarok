"""Chain module hooks (see :mod:`backend.app.hook_registry.module_hooks`): storage plans in a rolling run, and what became of every plan.

Plans of limits are applied by the constraints module, which holds the limits (``market/policy/limits/period_budgets.py``).
"""
from __future__ import annotations

import functools
import math
from collections.abc import Callable
from typing import Any

import pandas as pd
from fastapi import APIRouter, HTTPException

from backend.app.hook_registry import module_hooks as mh
from backend.app.hook_registry.table import use
from backend.structure.stages.chain import definition as chain_definition
from backend.structure.stages.chain import paths, water_cuts
from backend.structure.stages.chain import settings as chain_settings

from . import (  # noqa: F401 - register the hooks of the LT and MT runs and of the chain in one run, and the operations on the log
    adequacy_loop,
    mt_update,
    on_log,
    pathway,
    reserve_share,
    runner,
    stages,
)

Study = use("hook_registry.Study")
Inputs = use("hook_registry.Inputs")
outage_parts = use("outages_app.parts")
operating_cost_range = use("engine.operating_cost_range")

MODULE = "chain"


def _guard(ctx: mh.RunContext) -> None:
    plans = paths.read_paths(ctx.model, settings=chain_settings.of_run(ctx.options))  # a malformed row is a 400 before anything is built
    if any(p.method == paths.CUTS for p in plans):
        water_cuts.check(water_cuts.read(ctx.model), [p for p in plans if p.kind == paths.STORAGE])
    if (plans or paths.periods_in(ctx.model)) and getattr(ctx.rolling, "enabled", False) and getattr(ctx.pathway, "enabled", False):
        raise HTTPException(
            status_code=400,
            detail=f"{paths.SHEET} holds plans, which cannot be followed in a multi-investment-period run. Clear the sheet, "
            "run a single period, or use Run chain, where each period follows the plans that state it.",
        )


def _price_cap(ctx: mh.RunContext) -> None:
    """Before any limit is held: the stated highest price, for every module that follows a plan."""
    if ctx.network is not None:
        paths.state_price_cap(ctx.network, chain_settings.of_run(ctx.options))


def _storage_deviation(net: Any, rows: int, *, plan: paths.Path, component: str, unit: str, ends: pd.DatetimeIndex) -> dict[str, Any]:
    level = net.storage_units_t.state_of_charge if component == "StorageUnit" else net.stores_t.e
    return paths.deviation(plan, pd.Series(level[plan.name].to_numpy()[:rows], index=ends[:rows]), unit)


def _how(plan: paths.Path) -> str:
    return f"{plan.name} ({plan.method}{f', band {plan.band:g}' if plan.method == 'target' else ''})"


def _prepare(ctx: mh.RunContext) -> Callable[[Any, Any], None] | None:
    settings = chain_settings.of_run(ctx.options)
    plans = paths.read_paths(ctx.model, settings=settings)
    n = ctx.network
    if others := [p for p in paths.periods_in(ctx.model) if p is not None]:
        ctx.notes.append(f"{paths.SHEET}: the plans of investment period(s) {', '.join(map(str, others))} are not used. They are for Run chain with the pathway on.")
    if not plans or n is None:
        return None
    if not getattr(ctx.rolling, "enabled", False):
        ctx.notes.append(f"{paths.SHEET}: {len(plans)} plan(s) not used. They guide a rolling run; this run sees the whole period at once.")
        return None
    ends = paths.end_instants(n.snapshots)
    _, voll = operating_cost_range(n)
    most = math.inf if voll is None else settings.price_cap_share * voll
    if settings.price_cap is not None:
        most = settings.price_cap
    storages: list[tuple[paths.Path, str, float]] = []
    for plan in (p for p in plans if p.kind == paths.STORAGE):
        component, eta = paths.storage_component(n, plan)
        paths.check_covers(plan, ends[-1])
        storages.append((plan, component, most * eta))
        ctx.state.setdefault("chain_path_deviations", []).append(functools.partial(_storage_deviation, plan=plan, component=component, unit=paths.storage_unit(n, plan.name), ends=ends))
    ctx.notes.append(f"{paths.SHEET}: each window follows the plan of " + ", ".join(_how(p) for p in plans) + ".")
    for plan, _, _ in storages:
        ctx.state.setdefault(paths.STATE_PLANS, {})[plan.kind, plan.name] = plan
    follow = {plan.name: (component, cap) for plan, component, cap in storages if plan.method == paths.CUTS}
    cuts = water_cuts.read(ctx.model) if follow else None
    if cuts is not None:
        ctx.state[paths.STATE_CUTS] = cuts
        ctx.notes.append(f"{water_cuts.SHEET}: each window counts the future cost of the water it leaves in {', '.join(follow)}, from {len(cuts.borders)} point(s) in time.")
    mt_update.watch(ctx, settings)
    if not storages:
        return None
    n.meta[paths.META_STORAGE] = [p.name for p, _, _ in storages]

    def contribute(net: Any, snapshots: Any) -> None:
        if cuts is not None:
            water_cuts.apply(net, cuts, {plan.name: plan for plan, _, _ in storages}, snapshots, follow)
        for plan, component, cap in storages:
            if plan.method != paths.CUTS:
                paths.apply_storage_path(net, plan, snapshots, component, cap)

    return contribute


def _report(ctx: mh.RunContext) -> dict[str, Any]:
    """Per plan, where the run ended and how far it left the plan: as a run note and as data. Only rows that were solved count."""
    makers = ctx.state.get("chain_path_deviations")
    rows = int((ctx.network.meta or {}).get("ragnarok_rolling_committed") or 0) if makers else 0
    if not rows:
        return {}
    found = [make(ctx.network, rows) for make in makers]
    ctx.notes.extend(paths.deviation_note(d) for d in found)
    done = ctx.state.get(mt_update.STATE_KEY)
    if done is None:
        return {paths.FOLLOW_KEY: found}
    ctx.notes.append(mt_update.note(done))
    return {paths.FOLLOW_KEY: found, mt_update.UPDATES_KEY: done}


# The one outage calculation (backend/app/outages) imports no part: it reads the reserve of PASA and the settings of the chain through these.
outage_parts.register_reader("reserve", reserve_share.of)
outage_parts.register_reader("settings", lambda state: chain_settings.table(chain_settings.stored(state)))

# The project's chain settings are written into the run's options, so a stored run shows the numbers it was solved with.
mh.register("submit", "chain-settings", chain_settings.freeze, module=MODULE, order=55)
mh.register("guard", "chain-paths-guard", _guard, module=MODULE, order=32)
mh.register("constraints", "chain-price-cap", _price_cap, module=MODULE, order=5)
mh.register("constraints", "chain-paths", _prepare, module=MODULE, order=37)
mh.register("post_solve", "chain-paths-report", _report, module=MODULE, order=90, payload_keys=(paths.FOLLOW_KEY, mt_update.UPDATES_KEY))
mh.register("post_solve", "chain-hand-over", pathway.use_and_levels, module=MODULE, order=92, payload_keys=(pathway.HAND_OVER,))
mh.register("submit_check", "chain", runner.run_check, module=MODULE, order=96)
mh.register("run_choice", "chain", lambda: [
    mh.RunChoice("stages", "what", "Stages in order (LT-PASA-MT-ST)", "Long term to short term: each stage is solved on the result of the one before it.",
                 place="Structure > Stages > Chain", item="Chain", option=runner.OPTION_KEY, way="chain",
                 notes=("The chain solves ST in rolling windows by itself, so Rolling horizon need not be chosen.",
                        "A stage that finds no solution is known only when the one before it is solved."),
                 without={"exportLp": "It solves several problems in turn, so there is no single LP file.", "scenario": "A scenario holds the settings of one run, not the stages."}),
], module=MODULE, order=10)
mh.register("inputs", "chain", lambda: [
    Inputs("Chain",
           sheets={"RAGNAROK_ChainPaths": ("kind", "name", "period", "time"), "RAGNAROK_InflowScenarios": ("name",),
                   "RAGNAROK_WaterCuts": ("time", "group", "cut", "name", "period"), "RAGNAROK_OutageSamples": ("sample", "component", "name", "start")},
           series=("RAGNAROK_InflowSeries",), records=("RAGNAROK_WaterCuts", "RAGNAROK_OutageSamples"), settings=("chainRun", "chainStage", "chainSettings"),
           kept_at={"chainRun": chain_definition.STATE_KEY, "chainSettings": chain_settings.STATE_KEY}),
], module=MODULE)


def _routes() -> list[APIRouter]:
    from . import routes

    return [routes.router]


mh.register("routes", "chain", _routes, module=MODULE)
mh.register("study_index", "chain-mt-plan", lambda: [
    Study("chain-mt-plan", "Plans of yearly limits and long storage made by an MT run", ("chainPlan",), option="chainStage",
          enable="build_chain_paths; read with get_built_chain_paths."),
    Study("chain-lt-capacities", "Capacities chosen by an LT run, with their investment cost", ("chainCapacities",), option="chainStage",
          enable="submit_chain on a model with extendable assets; read with get_chain_run, write into the project with apply_chain_capacities."),
    Study("chain-follow", "How far a rolling run left its plans of yearly limits and long storage", ("chainFollow",), hook="chain-paths-report",
          enable="A rolling run with chain paths, or submit_chain; get_chain_run compares it with its MT run."),
    Study("chain-updates", "When MT was solved again during a rolling run, why, and which plans it replaced", ("chainUpdates",), hook="chain-paths-report",
          enable="A rolling run with chain paths, or submit_chain, with the chain setting mtUpdate on (set_chain_settings); get_chain_run shows it as updates."),
    Study("chain-hand-over", "What one investment period of a chain leaves for the next: use of each limit, storage levels at the end", ("chainHandOver",),
          enable="submit_chain with a pathway and the chain setting carryLimits or carryStorage on (set_chain_settings)."),
], module=MODULE)
