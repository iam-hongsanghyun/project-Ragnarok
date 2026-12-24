"""Run-option tools: the reference of every run option, the solvers, and the LP file of a run.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.

Solve options themselves (``solverName``, ``transmissionLosses``,
``linearizedUnitCommitment``, ``committableBigM``, ``cycleBasisMethod``,
``computeInfeasibilities``, ``modelKwargs``, ``riskPreference``,
``iterativeExpansion``, ``twoStage``, ``nonLinearPowerFlowAfterOptimise``,
``powerFlowConfig.{xTol,useSeed,distributeSlack,slackWeights,skipPre}``,
``securityConstrainedConfig.branchOutages``, ``mgaConfig.{directions,dimensions,
maxParallel,minMax}``, ``contingencyConfig.{snapshot,branchOutages}``) are keys of
``submit_solve``'s ``options``; ``describe_optimise_options`` lists them, and
``describe_run_options`` documents every key.
"""
from __future__ import annotations

from typing import Any

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import _EXPORT_ANN, _RO, get_client, mcp


@mcp.tool(
    annotations=_RO,
    description="Installed solvers (capability flags) and every n.optimize / study option key accepted in submit_solve's options: crossover, fixedLimitsAsBounds, transmissionLosses, linearizedUnitCommitment, committableBigM, cycleBasisMethod, computeInfeasibilities, riskPreference (CVaR), iterativeExpansion, twoStage, nonLinearPowerFlowAfterOptimise, SCLOPF branchOutages, MGA directions, powerFlowConfig extras.",
)
async def describe_optimise_options() -> Any:
    return await get_client().optimise_options()


@mcp.tool(
    annotations=_EXPORT_ANN,
    description="Write the working model's LP (or .mps) file WITHOUT solving, for inspection or an external solver. options may carry the same model-building keys as submit_solve (transmissionLosses, linearizedUnitCommitment ...). Every scenario / options key that is not given comes from the project's own settings, as in submit_solve; scenario_id writes the problem of a saved scenario instead (scenario / options then replace single keys of it). A rolling or two-stage run is written as one problem over the whole window. Returns path, bytes, variable and constraint counts.",
)
async def export_lp(file_name: str = "model.lp", scenario: dict[str, Any] | None = None, options: dict[str, Any] | None = None, scenario_id: str | None = None) -> Any:
    client = get_client()
    if scenario_id:
        body = await client.resolve_scenario(scenario_id)
        scenario, options = {**body["scenario"], **(scenario or {})}, {**body["options"], **(options or {})}
    return await client.export_lp(file_name, scenario, options)


@mcp.tool(
    annotations=_RO,
    description="Reference for EVERY key submit_solve's scenario/options accept: type, default, unit, allowed values, meaning and the backend reader, for ~75 top-level keys (snapshot window, solver, load shedding, carbon price schedule, modelOverrides, pathway, rolling, sampling, stochastic, SCLOPF, power flow, market simulation, contingency, MGA, merchant, bid strategy, asset swap, ESS, PPA, demand response, finance, reserve/outage/ramp/ELCC/convergence/LMP analytics, fuelCosts, carbonPricing, annualBudgets, rfnboConfig, cofiringConfig, piecewiseOptions, constraints, constraintSpecs, customDsl). Without 'key' returns a compact index plus the backend capability flags, simulation defaults, notes (DSL precedence, pre-run guards); with key (e.g. 'options.essConfig', 'scenario.constraints', 'options.solverType') returns every field of that key. To run a SAVED scenario use list_scenarios + submit_scenario instead of hand-building options.",
)
async def describe_run_options(key: str | None = None) -> Any:
    client = get_client()
    reference = await client.get_run_options_reference(key)
    out: dict[str, Any] = {"reference": reference}
    if not key:
        cfg = await client.get_config()
        out["capabilities"] = cfg.get("capabilities")
        out["simulation_defaults"] = cfg.get("simulation_defaults")
    return out


# Tool areas (see catalogue.py).
declare_areas({
    "describe_optimise_options": "run",
    "export_lp": "run",
    "describe_run_options": "run",
})
