"""Network-security module hooks (see :mod:`backend.app.hook_registry.module_hooks`)."""
from __future__ import annotations

from typing import Any

from fastapi import HTTPException

from backend.app.hook_registry import module_hooks as mh
from backend.app.hook_registry.table import use
from backend.component.network.security.ac_feasibility import run_ac_feasibility
from backend.component.network.security.contingency import (
    refuse_no_branch,
    refuse_unrated,
    refuse_unusable,
    run_contingency,
)
from backend.component.network.security.phase_shift import build_phase_shifters
from backend.component.network.security.power_flow import run_power_flow, unrated_note

from .run_setting import SETTINGS

Study = use("hook_registry.Study")
Inputs = use("hook_registry.Inputs")
module_configs = use("project_settings.module_configs")

MODULE = "network-security"


def _power_flow(ctx: mh.RunContext) -> dict[str, Any] | None:
    if not ctx.pf_enabled:
        return None
    settings = ctx.options.get("powerFlowConfig") or {}
    ctx.about_to_solve(is_problem=False)
    return run_power_flow(
        ctx.network,
        linear=bool(settings.get("linear", False)),
        currency=ctx.currency,
        snapshot_count=ctx.snapshot_count,
        snapshot_weight=ctx.snapshot_weight,
        notes=ctx.notes,
        model=ctx.model,
        pf_options=settings,  # P34: xTol / useSeed / distributeSlack / slackWeights / skipPre
        numbers=module_configs.of_run(ctx.options, "networkConfig"),
    )


def _contingency_guard(ctx: mh.RunContext) -> None:
    if not ctx.contingency_enabled or not ctx.model:  # a setting is written without the model at hand: the run checks it
        return
    try:
        refuse_unusable(ctx.options.get("contingencyConfig") or {}, ctx.model, ctx.options)
        refuse_unrated(ctx.model)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _secure_dispatch_guard(ctx: mh.RunContext) -> None:
    if ctx.sclopf_enabled and ctx.model:
        refuse_no_branch("Security-constrained dispatch (securityConstrainedConfig)", ctx.oo and ctx.oo.branch_outages and
                         [{"component": c, "name": n} for c, n in ctx.oo.branch_outages], ctx.model)


def _contingency(ctx: mh.RunContext) -> dict[str, Any] | None:
    if not ctx.contingency_enabled:
        return None
    ctx.about_to_solve(is_problem=False)
    return run_contingency(
        ctx.network,
        currency=ctx.currency,
        snapshot_count=ctx.snapshot_count,
        snapshot_weight=ctx.snapshot_weight,
        notes=ctx.notes,
        model=ctx.model,
        config=ctx.options.get("contingencyConfig") or {},  # P38: snapshot / branchOutages
    )


def _ac_feasibility(ctx: mh.RunContext, solve_kwargs: dict[str, Any]) -> dict[str, Any]:
    if not ctx.oo.nonlinear_pf:
        return {}
    found = run_ac_feasibility(ctx.network, ctx.oo.nonlinear_pf, solve_kwargs, module_configs.of_run(ctx.options, "networkConfig"))
    ctx.notes.append(
        "AC feasibility check of the LOPF dispatch: "
        + (
            f"converged, |V| {found.get('voltageMin')}–{found.get('voltageMax')} pu, "
            f"slack shift {found.get('slackShiftMwh')} MWh."
            if found.get("converged")
            else f"did not converge ({found.get('error') or 'see maxMismatch'})."
        )
    )
    if found.get("unratedBranches"):
        ctx.notes.append(unrated_note(found["unratedBranches"]))
    return {"acFeasibility": found}


# A power flow takes the run before anything else, an N-1 study after everything else that may take it (the market simulation, 10).
mh.register("guard", "contingency-guard", _contingency_guard, module=MODULE, order=60)
mh.register("guard", "secure-dispatch-guard", _secure_dispatch_guard, module=MODULE, order=61)
mh.register("replace_solve", "power-flow", _power_flow, module=MODULE, order=0)
mh.register("replace_solve", "contingency", _contingency, module=MODULE, order=1000)
mh.register("after_solve", "ac-feasibility", _ac_feasibility, module=MODULE, order=10, payload_keys=("acFeasibility",))
mh.register("study", "phase-shifters", lambda ctx: {"phaseShifters": build_phase_shifters(ctx.network)}, module=MODULE, order=0,
            payload_keys=("phaseShifters",))
mh.register("run_choice", "network-security", lambda: [
    mh.RunChoice("power-flow", "what", "Grid check: power flow", "The flows and voltages of the dispatch that the workbook states. Nothing is optimised.",
                 place="Component > Network > Security > Power flow", item="powerflow", option="powerFlowConfig",
                 without={"exportLp": "It solves no optimisation problem, so there is no LP file.", "forceLp": "It solves no optimisation problem."}),
    mh.RunChoice("contingency", "what", "Grid check: N-1 contingency", "The flows after the loss of each line or transformer. Nothing is optimised.",
                 place="Component > Network > Security > N-1 contingency", item="contingency", option="contingencyConfig",
                 without={"exportLp": "It solves no optimisation problem, so there is no LP file.", "forceLp": "It solves no optimisation problem."}),
    mh.RunChoice("sclopf", "how", "N-1 constraints (SCLOPF)", "The dispatch must hold after the loss of any one branch.",
                 place="Component > Network > Security > Security-constrained (SCLOPF)", item="sclopf", option="securityConstrainedConfig"),
], module=MODULE, order=50)
mh.register("run_setting", "security", lambda: SETTINGS, module=MODULE)
mh.register("inputs", "security", lambda: [
    Inputs("powerflow", numbers={"networkConfig": module_configs.Numbers("Network", {
        "xTol": module_configs.Field("Power flow tolerance", 1e-6, "p.u.", "Newton-Raphson stops when the largest mismatch is below this (power flow, and the AC check after an optimisation).", 0),
        "slackWeights": module_configs.Field("Slack shared by", "p_set", "", "What shares the slack among the generators where a run distributes it.", choices=("p_set", "p_nom", "p_nom_opt")),
    }, in_a_run=True)}),
], module=MODULE)
mh.register("study_index", "power-flow", lambda: [
    Study("power-flow", "Power flow and AC feasibility", ("powerFlow", "acFeasibility",), option="powerFlowConfig", hook=None,
          enable="options.powerFlowConfig={enabled: true, linear} (replaces the LP), or options.nonLinearPowerFlowAfterOptimise={enabled: true} after it."),
    Study("contingency", "N-1 contingency analysis", ("contingency",), option="contingencyConfig", hook=None,
          enable="options.contingencyConfig={enabled: true, ...} (replaces the LP). At least one line or transformer needs a rating (s_nom); without any the run is refused."),
    Study("security-constrained", "Security-constrained optimisation (SCLOPF)", ("securityConstrained",), option="securityConstrainedConfig", hook=None,
          enable="options.securityConstrainedConfig={enabled: true, branchOutages}."),
    Study("phase-shifters", "Phase-shifting transformers", ("phaseShifters",),
          enable="Transformers with an optimised phase shift in the model."),
], module=MODULE)
