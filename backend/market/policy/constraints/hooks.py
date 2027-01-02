"""Hooks of the user's own constraints and the constraint language (see :mod:`backend.app.hook_registry.module_hooks`).

One call (:func:`.limits_link.hand_over`) lets the limits over a period take the constraints that are plain energy totals, in a run that follows its limits from
window to window. The hooks of those limits are in ``market/policy/limits/hooks.py``.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from backend.app.hook_registry import module_hooks as mh
from backend.app.hook_registry.table import use
from backend.market.policy.constraints import (
    constraint_checks,
    limits_link,
    scenario_view,
)
from backend.market.policy.constraints.constraint_dsl import (
    apply_constraint_specs,
    apply_dsl_constraints,
    text_beside_specs,
)
from backend.market.policy.constraints.custom_constraints import (
    apply_custom_constraints,
)
from backend.market.policy.constraints.native_routing import (
    dsl_candidates,
    route_native,
    routed_keys,
    spec_candidates,
    structured_candidates,
)

Inputs = use("hook_registry.Inputs")

MODULE = "constraints"


def _prepare(ctx: mh.RunContext) -> Callable[[Any, Any], None]:
    handed = limits_link.hand_over(ctx)
    scenario = handed.scenario
    custom_constraints: list[dict] = scenario.get("constraints") or []
    # Advanced constraints arrive as a structured JSON spec from the frontend (constraintSpecs), or as text. A run
    # that carries both gets both; a line that a spec states already is applied once.
    constraint_specs: list[dict] = scenario.get("constraintSpecs") or []
    custom_dsl_text: str = text_beside_specs(constraint_specs, str(scenario.get("customDsl") or ""))
    emissions_factors = ctx.emissions_factors
    notes = ctx.notes
    _route_native(ctx, scenario, follows_windows=handed.taken is not None)
    tracked = handed.taken or frozenset()
    views = scenario_view.views_of(ctx.network)

    def contribute(net: Any, snapshots: Any) -> None:
        for n in scenario_view.each(net, views):
            _write(n, snapshots)

    def _write(n: Any, snapshots: Any) -> None:
        # `snapshots` is the window being optimised (a rolling-horizon window, or the whole run): budgets and
        # weights are scoped to it. Constraints the build step wrote as native GlobalConstraint rows are skipped.
        apply_custom_constraints(
            n, custom_constraints, emissions_factors, notes, snapshots, skip=frozenset(routed_keys(n, "cc")) | tracked
        )
        if constraint_specs:
            apply_constraint_specs(
                n, constraint_specs, emissions_factors, notes, snapshots, skip=routed_keys(n, "spec"), workbook=ctx.model
            )
        if custom_dsl_text.strip():
            apply_dsl_constraints(
                n, custom_dsl_text, emissions_factors, notes, snapshots, skip=routed_keys(n, "dsl"), workbook=ctx.model
            )

    return contribute


def _route_native(ctx: mh.RunContext, scenario: dict[str, Any], *, follows_windows: bool) -> None:
    """Write the constraints PyPSA's GlobalConstraint expresses exactly as native rows (run from ``_prepare``,
    on the built network and before the solve, so the rows are part of the model PyPSA builds).

    As in :func:`_prepare`, ``constraintSpecs`` and the lines of the DSL text beside them. Rolling, stochastic and pathway
    runs keep the linopy path (see :mod:`backend.market.policy.constraints.native_routing`).
    """
    candidates = structured_candidates(scenario.get("constraints") or [])
    if scenario.get("constraintSpecs"):
        candidates += spec_candidates(scenario["constraintSpecs"])
    if scenario.get("customDsl"):
        candidates += dsl_candidates(text_beside_specs(scenario.get("constraintSpecs") or [], str(scenario["customDsl"])))
    if not candidates or ctx.network is None:
        return
    route_native(
        ctx.network,
        candidates,
        ctx.notes,
        rolling_enabled=follows_windows,
        stochastic_enabled=bool(getattr(ctx.stochastic, "enabled", False)),
    )


def _dsl_fallback(data: dict[str, Any]) -> dict[str, Any]:
    """DSL precedence: scenario.constraintSpecs > scenario.customDsl > the model's RAGNAROK_CustomDSL sheet.

    Resolved at submit time so the queued snapshot carries the text it will solve with.
    """
    run_guards = use("options.guards")

    data["scenario"] = run_guards.apply_model_dsl_fallback(data.get("model"), data.get("scenario"))
    return data


mh.register("constraints", "constraints", _prepare, module=MODULE, order=30)
mh.register("submit", "constraints-dsl-fallback", _dsl_fallback, module=MODULE, order=20)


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


mh.register("model_check", "global-constraints", _check_limits, module=MODULE, order=10)
mh.register("model_check", "consistency-check", _check_consistency, module=MODULE, order=20)  # after every check that needs no build


def _holds(model: dict[str, Any], scenario: dict[str, Any], _options: dict[str, Any]) -> str:
    """The constraints of a run in words."""
    rows = sum(1 for c in scenario.get("constraints") or [] if isinstance(c, dict) and c.get("enabled"))
    own = bool(scenario.get("constraintSpecs") or str(scenario.get("customDsl") or "").strip() or model.get("RAGNAROK_CustomDSL"))
    return ", ".join(t for t in (f"{rows} constraint(s)" if rows else "", "constraints of your own" if own else "") if t)


mh.register("run_choice", "constraints", lambda: [
    mh.RunChoice("constraints", "model", "Constraints", place="Market > Policy > Constraints > Standard Constraints", item="constraints", holds=_holds),
], module=MODULE, order=340)
mh.register("inputs", "constraints", lambda: [
    Inputs("constraints", settings=("constraints",)),
    Inputs("constraintsAdvanced", sheets={"RAGNAROK_CustomDSL": ()}),
], module=MODULE)
