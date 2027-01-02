"""Emissions module hooks (see :mod:`backend.app.hook_registry.module_hooks`)."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, HTTPException

from backend.app.hook_registry import module_hooks as mh
from backend.app.hook_registry.table import use

from . import limits, report, routes

Study = use("hook_registry.Study")
Inputs = use("hook_registry.Inputs")
stated_labels = use("hook_registry.labels")
build_emissions_breakdown = use("emission_charges.build_emissions_breakdown")
pollutants = use("emission_charges.pollutants")
period_budgets = None
with mh.part_may_be_absent():
    period_budgets = use("limits.period_budgets")

MODULE = "emissions"
STATE_PRICES = "pollutantLimitPrices"


def _on(ctx: mh.RunContext) -> bool:
    return pollutants.has_rows(ctx.model)


def _guard(ctx: mh.RunContext) -> None:
    if not _on(ctx):
        return
    try:
        rules = pollutants.read_rules(ctx.model)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    limited = [p.name for p in rules.pollutants if p.limits] if rules else []
    # A stochastic run keeps the limit in every scenario; the other studies solve without the rows of a run.
    modes = [label for key, label in stated_labels("solves_again").items() if key != "stochasticConfig" and (ctx.options.get(key) or {}).get("enabled")]
    if limited and modes:
        raise HTTPException(
            status_code=400,
            detail=f"{pollutants.SHEET}: the limit of {', '.join(limited)} cannot be kept in {', '.join(modes)}. Leave the limit blank, or switch the study off.",
        )


def _build(ctx: mh.RunContext) -> None:
    """The rules on the built network: lower efficiencies first, because CO2, the carbon price and the fuel costs read them."""
    if ctx.network is None or not _on(ctx):
        return
    try:
        plan = pollutants.apply_to_network(ctx.network, ctx.model)
        found = limits.budgets(ctx.network)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    ctx.notes.extend(report.notes_of(plan, ctx.currency))
    if found:
        meta = ctx.network.meta
        meta[period_budgets.META_KEY] = [*(meta.get(period_budgets.META_KEY) or []), *(period_budgets.to_meta(b) for b in found)]
        ctx.notes.append(f"{pollutants.SHEET}: " + "; ".join(b.label for b in found[:6]) + (" ..." if len(found) > 6 else "") + ".")
    if (ctx.options.get("powerFlowConfig") or {}).get("enabled") or (ctx.options.get("contingencyConfig") or {}).get("enabled"):
        ctx.notes.append("Pollutant prices and limits steer an optimised dispatch. This mode takes the dispatch as given, so they change nothing here.")


def _prices(ctx: mh.RunContext) -> Callable[[Any, Any], None] | None:
    if pollutants.plan_of(ctx.network) is None:
        return None
    prices = ctx.state[STATE_PRICES] = limits.LimitPrices((ctx.state.get(period_budgets.STATE_BUDGETS) if period_budgets is not None else None) or {})
    return lambda n, snapshots: prices.watch(n.model, snapshots)


def _objective_terms(ctx: mh.RunContext) -> dict[str, Any]:
    if ctx.network is not None and pollutants.plan_of(ctx.network) is not None:
        ctx.objective_terms += report.objective_terms(ctx.network)
    return {}


def _breakdown(ctx: mh.RunContext) -> dict[str, Any]:
    return {"emissionsBreakdown": build_emissions_breakdown(ctx.network, ctx.emissions_factors)}


def _pollutants(ctx: mh.RunContext) -> dict[str, Any]:
    return {"pollutants": report.build(ctx.network, ctx.emissions_factors, ctx.state, ctx.state.get(STATE_PRICES))}


mh.register("guard", "pollutants-guard", _guard, module=MODULE, order=33)
# Before demand response (10) and the fuel costs (20): they read the efficiency the equipment leaves.
mh.register("build_step", "pollutants", _build, module=MODULE, order=5)
mh.register("constraints", "pollutant-limit-prices", _prices, module=MODULE, order=37)  # after period-budgets (36) named its rows
mh.register("post_solve", "pollutant-costs", _objective_terms, module=MODULE, order=41)
mh.register("study", "emissions-breakdown", _breakdown, module=MODULE, order=30, payload_keys=("emissionsBreakdown",))
mh.register("study", "pollutants", _pollutants, module=MODULE, order=31, payload_keys=("pollutants",))


def _stored_pollutants(ctx: mh.RunContext) -> dict[str, Any]:
    """Without the solve there is no price of a limit, only what was emitted and charged."""
    return {"pollutants": report.build(ctx.network, ctx.emissions_factors, {}, None)}


mh.register("stored_results", "pollutants", _stored_pollutants, module=MODULE, order=20)
mh.register("inputs", "emissions", lambda: [
    Inputs("pollutants", sheets=dict(routes.LISTS.values())),
], module=MODULE)


def _routes() -> list[APIRouter]:
    from . import routes

    return [routes.router]


mh.register("routes", "emissions", _routes, module=MODULE)
mh.register("study_index", "emissions-breakdown", lambda: [
    Study("emissions-breakdown", "Emissions by carrier, storage and PyPSA-basis total", ("emissionsBreakdown",),
          enable="Computed on every solve."),
    Study("pollutants", "SOx, NOx, dust and CO2: tonnes, cost, limits with shadow price, abatement, generators not counted", ("pollutants",),
          enable="Pollutant rows on the model (set_pollutants)."),
], module=MODULE)
