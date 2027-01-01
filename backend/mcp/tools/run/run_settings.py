"""Run-settings tools: read and set the run settings of the working project.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.
"""
from __future__ import annotations

from typing import Any

from backend.mcp.catalogue import declare_areas
from backend.mcp.client import RagnarokAPIError
from backend.mcp.server import _MUT, _RO, _needs_confirm, _preview, get_client, mcp


@mcp.tool(
    annotations=_RO,
    description="Read the working project's run settings as one table: setting, value (null = app default), unit, default, choices, meaning. Settings: backend (the engine: pypsa), windowStart/windowEnd (snapshot labels), carbonPrice, discountRate, loadShedding, loadSheddingCost, forceLp, dryRun, rolling, rollingWindowHours, rollingOverlapHours, rollingTerminalSoc, rollingTerminalSocPenalty, rollingWindowMode, rollingLookaheadDays, rollingMonthStartDay (day a month window starts on), rollingWindowAnchor (date at which a fixed-hours window starts), solverName (highs, tz-highs, ...), solverType, crossover (on, off, auto), solverThreads, solveAcceptance, objectiveAutoScale, fixedLimitsAsBounds, transmissionLosses, linearizedUnitCommitment, committableBigM, cycleBasisMethod, computeInfeasibilities, twoStage, riskPreference, iterativeExpansion, cofiringConfig, piecewiseOptions, adequacyReadout, flexDemandFixed (true = flexible demand uses no flexibility, the system to compare with), queuePollSeconds, the run modes pathwayConfig, stochasticConfig, reserveConfig, dayAheadConfig (day-ahead plan on a forecast, then real time; needs rolling, not with market simulation), retirementConfig (economic retirement: enabled, units = selected | all, rules = [{component, column, values}], wholeUnits; how much of an existing unit is kept, at its yearly fixed cost in the column retirement_fixed_cost, currency per MW and year; the column can_retire true or false decides for one unit; single run or chain with LT), procurementConfig (enabled: the run solves the sites of the buyer instead of the whole model; the tables come from get_procurement and set_procurement_rows); capacityMarketConfig (enabled, mode = clearing: requirement = peak with marginPct | mw with requirementMw | target = the chain's reliability target, and shortfallPrice; mode = fixed: payment per credited MW and year; credits = [{carrier, credit 0 to 1}] or the column capacity_credit of a unit), marketSimConfig (market clearing: merit-order stack or auction), essConfig (storage business case), securityConstrainedConfig (N-1), samplingConfig (test run on sampled blocks), rampConfig, demandResponseConfig, contingencyConfig, powerFlowConfig, mgaConfig (near-optimal mixes), the studies outageMcConfig, correlatedSamplingConfig, elccConfig, convergenceConfig, lmpDecompositionConfig, merchantConfig, bidStrategyConfig, assetSwapConfig, ppaConfig and financeConfig (debt), constraints (the standard constraints: CO2 cap, shares, capacity), carbonPriceSchedule (price by year), ownerColumn, currencyCode, currencySymbol, dateFormat, and the user's limits (limit..., blank = no limit): limitSitingCandidates, limitEssSteps, limitBidSteps, limitFinanceYears, limitCompareRuns, limitDemandYears, limitDatasetSites, limitMatrixSites, limitStructureSites, limitLagHours, limitMatrixBranches, limitMgaCarriers, limitResultRows, limitStatisticsTimes, limitChartSeries, limitUploadMb, limitUnzippedMb (blank = the server's guard), limitRunFileMb, limitJournalEntries, limitJournalMb, limitUndoSteps; and the numbers modules calculate with: networkConfig (kmeansSeed, xTol, slackWeights) and sitingScreeningConfig (lowThreshold, worstN, maxLagHours, frontierPoints, maxInterpSteps); and the thresholds of Settings > Thresholds: thresholdSupplyGapShare, thresholdSupplyGapMw, thresholdSocPenaltyFactor, thresholdSocPenaltyShedShare, thresholdSocPenaltyNoCost, thresholdCongestedPct, thresholdValueMax, thresholdValueMin. These are what submit_solve, submit_scenario and submit_scenarios use where a run states nothing else.",
)
async def get_run_settings() -> Any:
    return await get_client().get_run_settings()


@mcp.tool(
    annotations=_MUT,
    description="Set run settings of the working project: values = {setting: value} (names and units from get_run_settings; null leaves one as it is). reset = [setting names] puts these back to their default (get_run_settings lists it), and to blank where the default is null; windowStart and windowEnd go to the first and last snapshot. A value given for the same setting wins. currencyCode does not change currencySymbol: set both. Validated (a bad value is refused naming the valid input), saved in the project and applied in open GUIs. Object settings (riskPreference, iterativeExpansion, cofiringConfig, piecewiseOptions) take an object or list; an empty one switches it off. A run mode or study (every ...Config setting but cofiringConfig) takes the fields to change, the others keep their value; a list is replaced whole; a number field given as null is not set (its default applies, never 0); describe_run_options(key='reserveConfig') lists every field. constraints ([{metric: 'co2_cap', value: 0.2}, {metric: 'carrier_max_share', carrier: 'gas', value: 40}]) and carbonPriceSchedule ([{year, price}]) are lists that are replaced whole, [] = none. A mode is checked as a run checks it, also against the modes that are already on: switch the other one off in the same call. A limit... setting takes a whole number; 0 clears it. Example: {solverName: 'tz-highs', solverType: 'hipo', rolling: true, rollingWindowHours: 744, rollingOverlapHours: 24, carbonPrice: 30}. Re-call with confirm=true to apply.",
)
async def set_run_settings(values: dict[str, Any] | None = None, confirm: bool = False, reset: list[str] | None = None) -> Any:
    values = dict(values or {})
    if not values and not reset:
        return {"error": "give values or reset."}
    if _needs_confirm(cheap=True) and not confirm:
        effect = " and ".join([*([f"Set {len(values)} run setting(s)"] if values else []), *([f"put {len(reset)} back to blank or default"] if reset else [])])
        return _preview(f"{effect[0].upper()}{effect[1:]} in the working project.", {"values": values, "reset": reset or []})
    return await get_client().set_run_settings(values, reset)


@mcp.tool(
    annotations=_RO,
    description="What a run of the working project can solve, and why not: the list of the run box of the screen. A run solves exactly one thing. what = what to solve (grid, stages, companies, clearing, procurement, power-flow, contingency, flow, as far as their modules are there); how and add = conditions of that one solve (ways to solve it; studies and market parts), of which it takes those with accepted = true; several in order are a Flow. several = the things to solve that the project has on at once: solve is then null and nothing starts until one is named. model = what of the model is in the run (fuel prices, carbon price, policies, constraints). Each row has available, reasons (the words the run itself is refused with), place (the page where the missing input is entered), option (the run option it switches), notes, without (dryRun, exportLp, queueNext, scenario: why this way of running has none). solve and with_items ask about a choice without saving it: the rows then say what goes with it; left out = what the project has on; with_items=[] = none. ok and reasons say whether that choice can start. pairs=true adds to each row notWith = [{id, reason}], every row it does not go with. An experimental row is listed only while Experimental functions are on in Settings. Start the choice with submit_solve(run_choice={solve, with}).",
)
async def list_run_choices(solve: str | None = None, with_items: list[str] | None = None, pairs: bool = False) -> Any:
    return await get_client().list_run_choices(solve, with_items, pairs)


async def project_setting(name: str) -> Any:
    """The project's value of one run setting; its default when it is not set, None when no project is loaded."""
    try:
        table = (await get_client().get_run_settings()).get("settings") or []
    except RagnarokAPIError:
        return None
    row = next((r for r in table if r["setting"] == name), {})
    return row.get("default") if row.get("value") is None else row["value"]


# Tool areas (see catalogue.py).
declare_areas({
    "get_run_settings": "run",
    "list_run_choices": "run",
    "set_run_settings": "run",
})
