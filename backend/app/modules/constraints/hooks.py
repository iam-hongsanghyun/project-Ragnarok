"""Constraints module hooks (see :mod:`backend.app.hook_registry.module_hooks`)."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from backend.app.hook_registry import module_hooks as mh
from backend.structure.stages.chain import periods
from backend.app.utils.shedding import shedding_names

from backend.policy.limits import carrier_output_cap
from backend.policy.constraints import constraint_checks
from backend.policy.limits import investment_periods, period_budgets
from backend.policy.constraints.constraint_dsl import apply_constraint_specs, apply_dsl_constraints
from backend.policy.constraints.custom_constraints import apply_custom_constraints
from backend.policy.constraints.native_routing import (
    dsl_candidates,
    route_native,
    routed_keys,
    spec_candidates,
    structured_candidates,
)

MODULE = "constraints"


def _prepare(ctx: mh.RunContext) -> Callable[[Any, Any], None]:
    scenario = investment_periods.scenario_of(ctx.scenario or {}, ctx.options)
    ctx.notes.extend(investment_periods.notes_of(ctx.options))
    custom_constraints: list[dict] = scenario.get("constraints") or []
    # Advanced constraints arrive as a structured JSON spec from the frontend (constraintSpecs). Older payloads
    # may still send the raw DSL text; accept both, preferring the JSON spec.
    constraint_specs: list[dict] = scenario.get("constraintSpecs") or []
    custom_dsl_text: str = str(scenario.get("customDsl") or "")
    emissions_factors = ctx.emissions_factors
    notes = ctx.notes
    _route_native(ctx, scenario)
    tracked = _track_energy_totals(ctx, custom_constraints)

    def contribute(n: Any, snapshots: Any) -> None:
        # `snapshots` is the window being optimised (a rolling-horizon window, or the whole run): budgets and
        # weights are scoped to it. Constraints the build step wrote as native GlobalConstraint rows are skipped.
        apply_custom_constraints(
            n, custom_constraints, emissions_factors, notes, snapshots, skip=frozenset(routed_keys(n, "cc")) | tracked
        )
        if constraint_specs:
            apply_constraint_specs(
                n, constraint_specs, emissions_factors, notes, snapshots, skip=routed_keys(n, "spec")
            )
        elif custom_dsl_text:
            apply_dsl_constraints(
                n, custom_dsl_text, emissions_factors, notes, snapshots, skip=routed_keys(n, "dsl")
            )

    return contribute


def _tracks_limits(ctx: mh.RunContext) -> bool:
    """Whole-run limits become period budgets: in a rolling run, and in the MT run that plans for one, so that both know a
    limit by the same name. An LT run over investment periods keeps PyPSA's own limits, which know the periods."""
    options = ctx.options or {}
    return bool(getattr(ctx.rolling, "enabled", False)) or (bool(options.get("chainStage")) and not periods.of(options))


def _track_energy_totals(ctx: mh.RunContext, constraints: list[dict]) -> frozenset[int]:
    """Rolling horizon: the custom constraints that are plain energy totals (``carrier_max_gen``, ``carrier_min_gen``,
    ``max_load_shed``) become period budgets, so what a window leaves unused carries over, as it does for the same limit
    typed as a budget. Returns their list positions, which :func:`apply_custom_constraints` then skips."""
    n = ctx.network
    if n is None or not _tracks_limits(ctx) or period_budgets.refused_modes(ctx):
        return frozenset()
    tracked: dict[int, period_budgets.Budget] = {}
    for i, c in enumerate(constraints):
        metric = c.get("metric")
        if not c.get("enabled", False) or metric not in ("carrier_max_gen", "carrier_min_gen", "max_load_shed"):
            continue
        gens = n.generators
        names = shedding_names(gens) if metric == "max_load_shed" else gens.index[gens["carrier"] == c.get("carrier", "")].tolist()
        try:
            value = float(c.get("value", 0))
        except (TypeError, ValueError):
            continue  # apply_custom_constraints reports it
        if not names:
            continue  # likewise
        label, sense = str(c.get("label") or metric), ">=" if metric == "carrier_min_gen" else "<="
        tracked[i] = period_budgets.Budget(
            name=label, measure="energy", generators=names, sense=sense, value=value, source="constraints",
            label=f"{label} ({sense} {value:g} MWh over the whole run)",
        )
    if tracked:
        key = period_budgets.META_KEY
        n.meta[key] = [*(n.meta.get(key) or []), *(period_budgets.to_meta(b) for b in tracked.values())]
        if getattr(ctx.rolling, "enabled", False):
            ctx.notes.append("Rolling horizon: constraint " + "; ".join(b.label for b in tracked.values())
                             + " tracked over the windows; what a window leaves unused carries over.")
    return frozenset(tracked)


def _route_native(ctx: mh.RunContext, scenario: dict[str, Any]) -> None:
    """Write the constraints PyPSA's GlobalConstraint expresses exactly as native rows (run from ``_prepare``,
    on the built network and before the solve, so the rows are part of the model PyPSA builds).

    Same precedence as :func:`_prepare`: ``constraintSpecs`` over the DSL text. Rolling, stochastic and pathway
    runs keep the linopy path (see :mod:`backend.policy.constraints.native_routing`).
    """
    candidates = structured_candidates(scenario.get("constraints") or [])
    if scenario.get("constraintSpecs"):
        candidates += spec_candidates(scenario["constraintSpecs"])
    elif scenario.get("customDsl"):
        candidates += dsl_candidates(str(scenario["customDsl"]))
    if not candidates or ctx.network is None:
        return
    route_native(
        ctx.network,
        candidates,
        ctx.notes,
        rolling_enabled=_tracks_limits(ctx),
        stochastic_enabled=bool(getattr(ctx.stochastic, "enabled", False)),
    )


def _dsl_fallback(data: dict[str, Any]) -> dict[str, Any]:
    """DSL precedence: scenario.constraintSpecs > scenario.customDsl > the model's RAGNAROK_CustomDSL sheet.

    Resolved at submit time so the queued snapshot carries the text it will solve with.
    """
    from backend.run.queue.options import guards as run_guards

    data["scenario"] = run_guards.apply_model_dsl_fallback(data.get("model"), data.get("scenario"))
    return data


mh.register("constraints", "constraints", _prepare, module=MODULE, order=30)
mh.register("submit", "constraints-dsl-fallback", _dsl_fallback, module=MODULE, order=20)
# The per-snapshot carrier output cap (sheet RAGNAROK_CarrierOutputCap): refused in modes it cannot honour, then a
# linopy constraint per carrier. Ordered after the custom constraints.
mh.register("guard", "carrier-output-cap-guard", carrier_output_cap.guard, module=MODULE, order=30)
mh.register("constraints", "carrier-output-cap", carrier_output_cap.prepare, module=MODULE, order=35)
mh.register("guard", "period-budgets-guard", period_budgets.guard, module=MODULE, order=31)


def _carry_whole_run_limits(ctx: mh.RunContext) -> None:
    """Rolling horizon: the model's whole-run limits (CO2 cap, carrier energy limit, e_sum) become budgets tracked window
    by window instead of being applied in full to every window. A build step, so the rolling check that follows sees
    them gone and the period-budgets constraint hook finds them in ``network.meta``."""
    if ctx.network is not None and _tracks_limits(ctx):
        period_budgets.carry_whole_run_limits(ctx.network, ctx.notes, rolling=bool(getattr(ctx.rolling, "enabled", False)))


mh.register("build_step", "period-budgets-rolling", _carry_whole_run_limits, module=MODULE, order=90)
mh.register("constraints", "period-budgets", period_budgets.prepare, module=MODULE, order=36)


def _check_limits(ctx: mh.RunContext, errors: list[str], warnings: list[str]) -> None:
    """P27: PyPSA 1.4's rules for global constraints and growth limits, before the build."""
    pathway = ctx.pathway
    found, doubts = constraint_checks.check_global_constraints(
        ctx.model or {}, pathway_enabled=pathway.enabled, periods=[row.period for row in pathway.periods],
    )
    errors.extend(found)
    warnings.extend(doubts)
    warnings.extend(constraint_checks.check_growth_limits(ctx.model or {}, pathway_enabled=pathway.enabled))


def _check_consistency(ctx: mh.RunContext, errors: list[str], warnings: list[str]) -> None:
    """P37: PyPSA's ``n.consistency_check`` when asked for (``options.consistencyCheck`` = true, or ``{"strict": ["all"], "checkDtypes": true}``).

    Off by default: validate runs before every solve, and the check builds the network. Skipped when an error is known already."""
    asked = ctx.options.get("consistencyCheck")
    if not asked or errors:
        return
    settings = asked if isinstance(asked, dict) else {}
    report = constraint_checks.consistency_report(
        ctx.model or {}, ctx.scenario, ctx.options, strict=settings.get("strict"), check_dtypes=bool(settings.get("checkDtypes", False)),
    )
    errors.extend(f"consistency_check: {m}" for m in report["errors"])
    warnings.extend(f"consistency_check: {m}" for m in report["warnings"])


def _realign_limits(sheets: dict[str, Any], labels: list[str], index: Any, mode: str) -> None:
    for sheet in carrier_output_cap.SHEETS:
        if sheets.get(sheet):
            sheets[sheet] = carrier_output_cap.realign(sheets[sheet], labels, index, mode=mode, sheet=sheet)


mh.register("model_check", "global-constraints", _check_limits, module=MODULE, order=10)
mh.register("model_check", "consistency-check", _check_consistency, module=MODULE, order=20)  # after every check that needs no build
mh.register("time_axis", "carrier-output-cap", _realign_limits, module=MODULE, order=10)
