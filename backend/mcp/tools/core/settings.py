"""Settings tools: run settings, saved app state, config reload and the API keys of the importers.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.
"""
from __future__ import annotations

from typing import Any

from mcp.types import ToolAnnotations

from ...catalogue import declare_areas
from ...client import RagnarokAPIError
from ...server import _MUT, _RO, _needs_confirm, _preview, get_client, mcp


@mcp.tool(
    annotations=_RO,
    description="Read the working project's run settings as one table: setting, value (null = app default), unit, default, choices, meaning. Settings: backend (pypsa or mago), windowStart/windowEnd (snapshot labels), carbonPrice, discountRate, loadShedding, loadSheddingCost, forceLp, dryRun, rolling, rollingWindowHours, rollingOverlapHours, rollingTerminalSoc, rollingWindowMode, rollingLookaheadDays, solverName (highs, tz-highs, ...), solverType, crossover (on, off, auto), solverThreads, solveAcceptance, objectiveAutoScale, fixedLimitsAsBounds, transmissionLosses, linearizedUnitCommitment, committableBigM, cycleBasisMethod, computeInfeasibilities, twoStage, riskPreference, iterativeExpansion, cofiringConfig, piecewiseOptions, adequacyReadout, queuePollSeconds, the run modes pathwayConfig, stochasticConfig, reserveConfig, essConfig (storage business case), securityConstrainedConfig (N-1), currencyCode, currencySymbol, enabledModules, dateFormat, and the user's limits (limit..., blank = no limit): limitSitingCandidates, limitEssSteps, limitBidSteps, limitFinanceYears, limitCompareRuns, limitDemandYears, limitDatasetSites, limitMatrixSites, limitStructureSites, limitLagHours, limitMatrixBranches, limitMgaCarriers, limitResultRows, limitStatisticsTimes, limitChartSeries, limitUploadMb, limitRunFileMb, limitJournalEntries, limitJournalMb, limitUndoSteps. These are what submit_solve, submit_scenario and submit_scenarios use where a run states nothing else.",
)
async def get_run_settings() -> Any:
    return await get_client().get_run_settings()


async def _defaults(names: list[str]) -> tuple[dict[str, Any], str | None]:
    """The values that put these settings back to their default, or the reason one cannot be."""
    client = get_client()
    table = {r["setting"]: r for r in (await client.get_run_settings()).get("settings") or []}
    unknown = [n for n in names if n not in table]
    if unknown:
        return {}, f"no such setting: {', '.join(unknown)}."
    meta = await client.get_meta() or {} if {"windowStart", "windowEnd"} & set(names) else {}
    out: dict[str, Any] = {}
    for name in names:
        if name in ("windowStart", "windowEnd"):
            value = meta.get("snapshotStart" if name == "windowStart" else "snapshotEnd")
        elif name.startswith("limit"):
            value = 0  # clears a limit
        else:
            value = table[name].get("default")
        if value is None:
            return {}, f"{name} has no stated default, so it cannot be put back here; set the value you want."
        out[name] = value
    return out, None


@mcp.tool(
    annotations=_MUT,
    description="Set run settings of the working project: values = {setting: value} (names and units from get_run_settings; null leaves one as it is). reset = [setting names] puts these back to their default (get_run_settings lists it; windowStart and windowEnd go to the first and last snapshot); a setting whose default is null cannot be put back with this tool and is refused. currencyCode does not change currencySymbol: set both. enabledModules is a comma list of Data, Forge, PhysicalRisk, Siting, Screening, Composites, ControlPanel, Chain, PostAnalysis, Reporting, Training. Validated (a bad value is refused naming the valid input), saved in the project and applied in open GUIs. Object settings (riskPreference, iterativeExpansion, cofiringConfig, piecewiseOptions) take an object or list; an empty one switches it off. A run mode (pathwayConfig, stochasticConfig, reserveConfig, essConfig, securityConstrainedConfig) takes the fields to change, the others keep their value; a list is replaced whole; describe_run_options(key='reserveConfig') lists every field. It is checked as a run checks it, also against the modes that are already on: switch the other one off in the same call. A limit... setting takes a whole number; 0 clears it. Example: {solverName: 'tz-highs', solverType: 'hipo', rolling: true, rollingWindowHours: 744, rollingOverlapHours: 24, carbonPrice: 30}. Re-call with confirm=true to apply.",
)
async def set_run_settings(values: dict[str, Any] | None = None, confirm: bool = False, reset: list[str] | None = None) -> Any:
    values = dict(values or {})
    if reset:
        defaults, problem = await _defaults(reset)
        if problem:
            return {"error": problem}
        values = {**defaults, **values}
    if not values:
        return {"error": "give values or reset."}
    if _needs_confirm(cheap=True) and not confirm:
        return _preview(f"Set {len(values)} run setting(s) of the working project.", {"values": values})
    return await get_client().set_run_settings(values)


@mcp.tool(
    annotations=_RO,
    description="Read every app setting the working project holds (its app state): {key: value} with values as the browser stores them (JSON strings). Keys include 'project_ragnarok_settings' (Settings, incl. enabledModules), 'ragnarok:session:controls' (run controls: window, carbon price, constraints, the live scenario), 'ragnarok:fe-plugins:configs' and 'ui:be-plugin-cfg:<plugin>' (plugin settings), 'ragnarok:dashboard:...' and 'ui:card:...' (the results dashboard and its charts), 'ui:comparison:...', 'ui:screening:...' and 'ui:physical-risk...' (what those views show) and each module's own keys. prefix or keys narrows the answer; names_only=true lists the keys with the length of each value. To change how a run is set up use set_run_settings, which checks the values. null when no project is loaded.",
)
async def get_app_state(keys: list[str] | None = None, prefix: str | None = None, names_only: bool = False) -> Any:
    out = await get_client().get_app_state()
    state = out.get("state") if isinstance(out, dict) else None
    if not isinstance(state, dict):
        return out
    state = {k: v for k, v in state.items() if (keys is None or k in keys) and (prefix is None or k.startswith(prefix))}
    return {**out, "state": {k: len(str(v)) for k, v in state.items()} if names_only else state}


@mcp.tool(
    annotations=_MUT,
    description="Change the working project's app settings (see get_app_state for the keys). state = {key: value-string}; replace=false (default) merges these keys in and a null value removes a key; replace=true stores exactly this set. Open GUIs re-apply the settings at once. Values are the browser's strings: JSON-encode objects. Re-call with confirm=true to apply.",
)
async def set_app_state(state: dict[str, str | None], replace: bool = False, confirm: bool = False) -> Any:
    if _needs_confirm(cheap=True) and not confirm:
        return _preview(
            f"{'Replace' if replace else 'Update'} {len(state)} app setting(s) of the working project.",
            {"keys": sorted(state), "replace": replace},
        )
    return await get_client().set_app_state(state, replace=replace)


@mcp.tool(
    annotations=_MUT,
    description="Rebuild the cached PyPSA schema/config bundle (after the PyPSA package changed) without restarting the backend. Re-call with confirm=true to apply.",
)
async def reload_config(confirm: bool = False) -> Any:
    if _needs_confirm(cheap=True) and not confirm:
        return _preview("Rebuild the PyPSA schema/config bundle.", {})
    return await get_client().reload_config()


@mcp.tool(annotations=_RO, description="Names of the API keys the backend holds for importers (stored on the server or set in its environment). Values are never returned.")
async def list_import_secrets() -> Any:
    return await get_client().list_import_secrets()


@mcp.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True, openWorldHint=False),
    description="Store an importer API key on the backend (name = entsoe_key, eia_key, ember_key, or another name a dataset lists under requires_secrets in list_importers); an empty value deletes it. Only pass a key the user gave you for this purpose — never echo it back. Re-call with confirm=true to apply.",
)
async def set_import_secret(name: str, value: str, confirm: bool = False) -> Any:
    if _needs_confirm(cheap=False) and not confirm:
        return _preview(f"Store the API key {name!r} on the backend.", {"name": name, "value": "***"})
    return await get_client().put_import_secret(name, value)


@mcp.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True, openWorldHint=False),
    description="Remove a stored importer API key. Re-call with confirm=true to apply.",
)
async def delete_import_secret(name: str, confirm: bool = False) -> Any:
    if _needs_confirm(cheap=False) and not confirm:
        return _preview(f"Delete the stored API key {name!r}.", {"name": name})
    return await get_client().delete_import_secret(name)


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
    "get_app_state": "session",
    "set_app_state": "session",
    "get_run_settings": "run",
    "set_run_settings": "run",
    "reload_config": "session",
    "list_import_secrets": "data",
    "set_import_secret": "data",
    "delete_import_secret": "data",
})
