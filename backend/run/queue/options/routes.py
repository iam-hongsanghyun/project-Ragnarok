"""Run options of the PyPSA 1.4 optimise surface and the LP export (P19-P27, P34, P38, P45).

* ``GET  /api/optimise/options``          solver capability + option-key catalogue (P20/P45)
* ``POST /api/optimise/export-lp``        write the LP file without solving (P26)

The logic is in :mod:`backend.run.engine.optimise_options` and :mod:`backend.run.engine.optimise_extras`.
"""
from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel

from backend.app.hook_registry.table import use

from .experimental_use import experimental_problem
from .reference import RunOption, register_options

optimise_option_catalogue = use("engine.optimise_option_catalogue")
model_store = use("session.model_store")
data_root = use("project_settings.data_root")

router = APIRouter(tags=["optimise"])


def _model(session_id: str) -> dict[str, list[dict[str, Any]]]:
    model = model_store.load_full_model(session_id)
    if not model:
        raise HTTPException(status_code=400, detail="No working model in this session.")
    return model


class _SessionBody(BaseModel):
    sessionId: str = "default"
    scenario: dict[str, Any] | None = None
    options: dict[str, Any] | None = None


_OO = "backend/run/engine/optimise_options.py (parse_optimise_options)"
_RES = "backend/run/engine/results/__init__.py (run_pypsa)"
_IT = "backend/component/network/expansion/iterative_expansion.py (run_iterative_expansion)"


def _o(path: str, type_: str, meaning: str, default: Any = None, *, allowed: list[Any] | None = None,
       unit: str | None = None, reader: str = _OO, source: str = "api") -> RunOption:
    return RunOption(path, type_, meaning, default, unit, allowed, reader, source)


# Run options added for the PyPSA 1.4 optimise surface (P19-P27, P34, P38). "ui" = Run -> Queue -> Solver
# -> Advanced sends it; everything is also usable through MCP submit_solve options.
register_options([
    RunOption(
        "options.rollingConfig.terminalSocPenalty", "number | null",
        "Price of one MWh of terminal-SOC shortfall. null = auto: thresholdSocPenaltyFactor x the highest generator cost (marginal_cost + carbon price, "
        "load shedding left out), so the last window refills when it can, and at most thresholdSocPenaltyShedShare x discharge efficiency x the load-shedding cost, so it never sheds load to fill storage. The penalty is a solver-side term only; reported costs are "
        "recomputed from solved values and exclude it.",
        None, unit="currency/MWh", reader="backend/run/engine/rolling.py (auto_terminal_penalty)", source="api", group="rolling",
    ),
    _o("options.solverName", "string", "linopy solver (installed only; GET /api/optimise/options lists them). tz-highs is HiGHS loaded from the TZ-HiGHS build (faster HiPO; more memory); solverType and the other HiGHS settings apply to it. Follow-on studies (merchant, bid, asset swap, ESS) always re-solve on HiGHS.", "highs", source="ui"),
    _o("options.solverOptions", "object", "Raw solver options passed verbatim, merged over the HiGHS solverThreads/solverType/crossover translation (a run_crossover here wins over options.crossover).", {}),
    _o("options.crossover", "string", "HiGHS run_crossover after an interior-point solve (solverType ipm or hipo, solverName highs or tz-highs; no effect on simplex, PDLP or integer models). on: always, the solution is a vertex. off: skipped, faster on large models; dispatch and prices can be a mix between equally cheap optima, and a run note says so. auto (HiGHS 'choose'): only when interior point ends without proving optimality.", "on", allowed=["on", "off", "auto"], source="ui"),
    _o("options.transmissionLosses", "boolean | object", "Line/link losses: true = secants, or {mode: secants, atol, rtol, max_segments} / {mode: tangents, segments}. atol (MW) is how far a secant may lie above the true loss, 1 in PyPSA where blank: state less where lines lose less than that. An int is read as tangents segments.", False, source="ui"),
    _o("options.transmissionLosses.mode", "string", "secants or tangents.", "secants", source="ui"),
    _o("options.transmissionLosses.atol", "number", "Mode secants: how far a secant may lie above the true loss.", None, unit="MW", source="ui"),
    _o("options.transmissionLosses.rtol", "number", "Mode secants: the same as a share of the loss.", None, unit="share", source="ui"),
    _o("options.transmissionLosses.max_segments", "integer", "Mode secants: most segments of a line.", None, unit="segments", source="ui"),
    _o("options.transmissionLosses.maxSegments", "integer", "Another spelling of max_segments.", None, unit="segments", source="alias"),
    _o("options.transmissionLosses.segments", "integer", "Mode tangents: segments of a line, 1 or more; needed in this mode.", None, unit="segments", source="ui"),
    _o("options.linearizedUnitCommitment", "boolean", "Relax committable binaries (LP).", False, source="ui"),
    _o("options.committableBigM", "number", "Big-M for committable + extendable units.", None, unit="MW", source="ui"),
    _o("options.cycleBasisMethod", "string", "Cycle basis for Kirchhoff voltage law.", "bfs-refined", allowed=["bfs-refined", "paton"], source="ui"),
    _o("options.meshedThresholds", "number[]", "PyPSA meshed_thresholds.", None),
    _o("options.computeInfeasibilities", "boolean", "On an infeasible solve append the solver IIS to the error (Gurobi/Xpress/HiGHS); other solvers fall back to Ragnarok's diagnosis.", False, source="ui"),
    _o("options.fixedLimitsAsBounds", "boolean", "Hand the dispatch limits of fixed capacity to HiGHS as variable bounds instead of constraint rows: about half the peak memory on a full-year model, same speed. mu_lower / mu_upper come from the reduced costs. Used by a single LP solve only; ignored with rolling, pathway, stochastic, SCLOPF, two-stage, iterative expansion and integer variables.", False, reader="backend/run/engine/fixed_limits.py", source="ui"),
    _o("options.modelKwargs", "object", "linopy.Model kwargs (solver_dir, chunk).", {}),
    _o("options.logToConsole", "boolean", "Forward the solver log to the console.", None),
    _o("options.riskPreference", "object", "CVaR in stochastic mode: {alpha: 0<a<1, omega: 0..1} (n.set_risk_preference). 400 without stochasticConfig.", None, reader=_OO + ", " + _RES),
    _o("options.networkConfig", "object", "Numbers of the network calculations (Settings > Calculation): {xTol, slackWeights} for the power flow and the AC check where the run states none of its own, kmeansSeed for clustering.", None, source="ui", reader="backend/app/project_settings/module_configs.py"),
    *(_o(f"options.networkConfig.{name}", "string" if field.choices else "integer" if field.whole else "number", f"{field.label}. {field.meaning}", field.default,
         allowed=list(field.choices) or None, unit=field.unit or None, reader="backend/app/project_settings/module_configs.py", source="ui")
      for name, field in use("project_settings.module_configs").MODULE_CONFIGS["networkConfig"][1].items()),
    _o("options.iterativeExpansion", "object", "Iterative transmission expansion: {enabled, msqThreshold=0.05, minIterations=1, maxIterations=10, lineUnitSize, lineThreshold, fractionalLastUnitSize, linkUnitSize{}, linkThreshold{}}.", None, reader="backend/component/network/expansion/iterative_expansion.py (run_iterative_expansion)"),
    _o("options.riskPreference.alpha", "number", "CVaR confidence level: the objective weighs the worst (1 - alpha) share of scenario probability. 0 < alpha < 1. Required with riskPreference.", None, unit="probability 0-1", reader=_OO + " (apply_risk_preference)"),
    _o("options.riskPreference.omega", "number", "Weight of the CVaR term against the expected cost: 0 = risk-neutral expected cost, 1 = pure CVaR. 0 <= omega <= 1. Required with riskPreference.", None, unit="weight 0-1", reader=_OO + " (apply_risk_preference)"),
    _o("options.iterativeExpansion.enabled", "boolean", "Re-solve until the extendable lines' s_nom_opt settles (line reactances are rescaled after each LP).", False, reader=_IT),
    _o("options.iterativeExpansion.msqThreshold", "number", "Stop when the mean-square change of s_nom_opt between iterations is below this.", 0.05, unit="MVA^2", reader=_IT),
    _o("options.iterativeExpansion.minIterations", "integer", "Iterations always run before the threshold is tested.", 1, unit="iterations", reader=_IT),
    _o("options.iterativeExpansion.maxIterations", "integer", "Hard cap on iterations.", 10, unit="iterations", reader=_IT),
    _o("options.iterativeExpansion.lineUnitSize", "number", "Discrete line module size: expansion is rounded to whole units of this size. Empty = continuous expansion.", None, unit="MVA", reader=_IT),
    _o("options.iterativeExpansion.lineThreshold", "number", "Share of one unit (0-1) above which a fractional line unit is rounded up (needs lineUnitSize).", None, unit="fraction of a unit 0-1", reader=_IT),
    _o("options.iterativeExpansion.fractionalLastUnitSize", "boolean", "Allow the last unit to be a fraction of lineUnitSize in the final iteration.", False, reader=_IT),
    _o("options.iterativeExpansion.linkUnitSize", "object", "Discrete link module size per link name: {linkName: MW}.", {}, unit="MW", reader=_IT),
    _o("options.iterativeExpansion.linkThreshold", "object", "Rounding threshold per link name: {linkName: fraction of a unit 0-1}.", {}, unit="fraction of a unit 0-1", reader=_IT),
    _o("options.twoStage.enabled", "boolean", "Two-stage solve: size capacities on the LP relaxation, fix them, re-solve the dispatch.", False, reader="backend/run/engine/optimise_extras.py (run_two_stage)"),
    _o("options.twoStage", "object", "{enabled}: size capacities on the LP relaxation, fix_optimal_capacities, re-solve dispatch (restores extendable flags).", None, reader="backend/run/engine/optimise_extras.py (run_two_stage)"),
    _o("options.nonLinearPowerFlowAfterOptimise", "object", "{enabled, distributeSlack, slackWeights, xTol, useSeed, skipPre}: AC power flow on a copy of the solved dispatch; result in payload.acFeasibility.", None, reader="backend/component/network/security/ac_feasibility.py (run_ac_feasibility)"),
    *(_o(f"options.nonLinearPowerFlowAfterOptimise.{name}", typ, meaning, default, allowed=allowed, reader="backend/component/network/security/ac_feasibility.py (run_ac_feasibility)")
      for name, typ, meaning, default, allowed in (
          ("enabled", "boolean", "Run the AC power flow after the solve.", False, None),
          ("xTol", "number", "Newton-Raphson tolerance; absent = networkConfig.xTol.", None, None),
          ("useSeed", "boolean", "Start each snapshot from the previous solution.", False, None),
          ("distributeSlack", "boolean", "Distribute the slack over all generators.", False, None),
          ("slackWeights", "string", "Slack distribution weights; absent = networkConfig.slackWeights.", None, ["p_set", "p_nom", "p_nom_opt"]),
          ("skipPre", "boolean", "Skip topology determination.", False, None))),
    _o("options.securityConstrainedConfig.branchOutages", "string[]", "SCLOPF: secure only these passive branches ('L1', 'Transformer:T1'); empty = all. SCLOPF + pathway is allowed.", [], reader=_OO + " (parse_branch_outages)"),
    _o("options.mgaConfig.minMax", "boolean", "Run the per-carrier min/max pairs (default true).", True, reader="backend/run/engine/results/mga.py (build_mga)"),
    _o("options.mgaConfig.dimensions", "object", "MGA space: {name: {component, attribute?, carriers?}}; default one Generator p_nom dimension per extendable carrier.", None, reader="backend/run/engine/results/mga.py (_mga_dimensions)"),
    _o("options.mgaConfig.directions", "object[] | object", "MGA in a direction: [{weights: {dimension: w}}] or {random: n, seed}. Result in nearOptimal.directions.", None, reader="backend/run/engine/results/mga.py (build_mga_directions)"),
    _o("options.mgaConfig.maxParallel", "number", "Directions solved in parallel (native process pool when > 1).", 1, reader="backend/run/engine/results/mga.py (build_mga_directions)"),
    _o("options.powerFlowConfig.xTol", "number", "Newton-Raphson tolerance of n.pf().", 1e-6, reader="backend/component/network/security/power_flow.py (pf_kwargs_from_config)"),
    _o("options.powerFlowConfig.useSeed", "boolean", "Start each snapshot from the previous solution.", False, reader="backend/component/network/security/power_flow.py"),
    _o("options.powerFlowConfig.distributeSlack", "boolean", "Distribute the slack over all generators.", False, reader="backend/component/network/security/power_flow.py"),
    _o("options.powerFlowConfig.slackWeights", "string", "Slack distribution weights.", "p_set", allowed=["p_set", "p_nom", "p_nom_opt"], reader="backend/component/network/security/power_flow.py"),
    _o("options.powerFlowConfig.skipPre", "boolean", "Skip topology determination (pf and lpf).", False, reader="backend/component/network/security/power_flow.py"),
    _o("options.contingencyConfig.snapshot", "string | number", "N-1 snapshot: ISO label or position (default the peak-demand snapshot).", "peak", reader="backend/component/network/security/contingency.py"),
    _o("options.contingencyConfig.branchOutages", "string[]", "Test only these branch outages.", [], reader="backend/component/network/security/contingency.py"),
    _o("options.consistencyCheck", "boolean | object", "On /api/validate: also run n.consistency_check ({strict: [...], checkDtypes}). Separate tool: MCP consistency_check / POST /api/analysis/consistency.", False, reader="backend/run/engine/network/validators.py, constraint_checks.py"),
    _o("options.consistencyCheck.strict", "string[]", "Names of PyPSA's checks that are errors; all = every one.", None, reader="backend/run/engine/network/validators.py"),
    _o("options.consistencyCheck.checkDtypes", "boolean", "Check the types of the columns too.", False, reader="backend/run/engine/network/validators.py"),
])


@router.get("/api/optimise/options")
def optimise_options() -> dict[str, Any]:
    """Installed engines and solvers (with capability flags) and every ``n.optimize`` option key."""
    available_backends = use("engines.available_backends")

    return {**optimise_option_catalogue(), "backends": available_backends()}


#: Run modes that solve several problems one after another, or none.
_NOT_ONE_PROBLEM = ("rollingConfig", "dayAheadConfig", "powerFlowConfig", "contingencyConfig", "marketSimConfig", "twoStage", "iterativeExpansion")


class ExportLpRequest(_SessionBody):
    fileName: str = "model.lp"


@router.post("/api/optimise/export-lp")
def export_lp(req: ExportLpRequest) -> dict[str, Any]:
    """Build the session model and write its LP/MPS file without solving.

    The file lands in ``<data>/exports/lp/`` (``.lp`` or ``.mps``); the problem is
    exactly what the run would hand the solver, with every constraint a module adds. A
    ``scenario`` or ``options`` key that is not stated comes from the project's settings.
    A run that solves several problems, or none (:data:`_NOT_ONE_PROBLEM`), is written as
    the one problem over the whole window.
    """
    write_lp_file = use("engine.write_lp_file")
    build_problem = use("engine.build_problem")
    RunPayload = use("session.RunPayload")
    from .. import submit

    use("scenarios.run_choices").refuse_export(req.options)
    stem = re.sub(r"[^A-Za-z0-9_.-]", "_", req.fileName or "model.lp") or "model.lp"
    if not stem.lower().endswith((".lp", ".mps")):
        stem += ".lp"
    path = data_root() / "exports" / "lp" / stem
    _model(req.sessionId)
    t0 = time.perf_counter()
    # The queue's own way to a run: what is not stated comes from the project's settings.
    run = submit._resolve_payload_model(RunPayload(sessionId=req.sessionId, scenario=req.scenario or {}, options=req.options or {}))
    if experimental := experimental_problem(run.model, run.options):
        raise HTTPException(status_code=400, detail=experimental)
    options = {k: v for k, v in (run.options or {}).items() if k not in _NOT_ONE_PROBLEM}
    info: dict[str, Any] = {}
    try:
        build_problem(run.model or {}, run.scenario or {}, options, use=lambda n: info.update(write_lp_file(n.model, path)))
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"LP export failed: {exc}") from exc
    info["seconds"] = round(time.perf_counter() - t0, 2)
    return info


@router.get("/api/optimise/export-lp/file")
def export_lp_file_download(fileName: str) -> FileResponse:
    """Stream a file previously written by ``POST /api/optimise/export-lp`` (the browser's Download)."""
    stem = re.sub(r"[^A-Za-z0-9_.-]", "_", Path(fileName).name)
    path = data_root() / "exports" / "lp" / stem
    if not stem or not path.is_file():
        raise HTTPException(status_code=404, detail=f"No exported LP file named {stem!r}; export it first.")
    return FileResponse(path, filename=stem, media_type="application/octet-stream")


#: ``GET /api/run-options`` - the run-options reference (WA5), served from :mod:`.reference`.
reference_router = APIRouter(prefix="/api/run-options", tags=["scenarios"])


@reference_router.get("")
def run_options_reference(key: str | None = Query(None)) -> dict[str, Any]:
    """Index of every run key (no ``key``) or every field of one key, e.g. ``options.essConfig``."""
    from . import reference as ref

    try:
        return ref.build_reference(key)
    except KeyError as exc:
        raise HTTPException(status_code=400, detail=str(exc.args[0])) from exc
