"""Chain-module tools: the plans a rolling run follows (yearly limits, storage levels) and how closely it follows them.
Thin wrappers over ``/api/chain/*``; nothing here imports ``backend.app``.

* ``get_chain_paths``    - read-only: every plan, its follow method, band and prices; the settings; what a plan can name.
* ``set_chain_path``     - WRITE (cheap): one plan's points, follow method, band or prices.
* ``delete_chain_path``  - WRITE: remove one plan.
* ``set_chain_settings`` - WRITE (cheap): the module's method, band, price floor and price cap, and how an MT run makes plans.
* ``build_chain_paths``  - SOLVE: an MT run, the year solved once on coarse blocks, which makes plans for every limit and long storage.
* ``get_built_chain_paths`` - read-only: the plans an MT run made, before they are in the project.
* ``apply_chain_paths``  - WRITE: put those plans into the project.
* ``get_chain_definition`` / ``set_chain_definition`` - the stages of a chain, their settings, what passes between them, and the templates.
* ``preview_chain``      - read-only: can it run, and with which settings.
* ``submit_chain``       - SOLVE: MT and ST as one queue item; ST once per outage sample.
* ``list_chain_runs`` / ``get_chain_run`` - read-only: the runs of submit_chain, and MT against ST with warnings.
* ``rerun_chain_st``     - SOLVE: ST again on the plans of the same MT run.
* ``apply_chain_capacities`` - WRITE: the capacities LT chose, into the project.
* ``get_maintenance_plan`` - read-only: where the placement would put every outage, the schedule and the limits.
* ``place_maintenance``  - WRITE: put those dates into the project.
* ``get_partial_outages`` / ``set_partial_outages`` - units that can be partly out (READ / WRITE).
* ``get_pasa_regions``   - read-only: the regions PASA would use, the limits between them, and how much work they are.
* ``get_inflow_scenarios`` / ``set_inflow_scenarios`` - the inflows MT is solved for, with their probabilities (READ / WRITE).
* ``get_water_values``   - read-only: the value of stored water in each inflow scenario, the mean and the spread.
* ``set_maintenance_schedule`` - WRITE: the user's own dates, and the limits of the placement.
"""
from __future__ import annotations

from typing import Any

from ...catalogue import declare_areas
from ...server import _EDIT, _RO, _SUBMIT, _needs_confirm, _preview, get_client, mcp
from .queue import follow_job, submit_solve

_WHAT = (
    "A chain path is a plan for a rolling-horizon run, whose windows cannot see the rest of the year: how much of a yearly limit may "
    "be used by each date, or the level a storage should hold, with a price per unit. Follow method: target (leave the plan when "
    "that is worth more: past it costs price x (1+band), short of it earns price x (1-band)), hard (never past the plan), price "
    "(only the price guides)."
)


async def _post(path: str, body: dict[str, Any]) -> Any:
    client = get_client()
    return await client._post(path, {"sessionId": client.session_id, **body})


@mcp.tool(annotations=_RO, description=(
    "Chain paths of the project: every plan with its follow method (target | hard | price), band, prices and dates, the module "
    "settings with their measured effect, and the limits and storages a plan can name (canFollow). Give kind and name to also get "
    "that plan's points. period = the investment period a plan belongs to (null = a plan for a run of one year). " + _WHAT))
async def get_chain_paths(kind: str | None = None, name: str | None = None) -> Any:
    client = get_client()
    params = {"session_id": client.session_id, "kind": kind, "name": name, "rows": "true" if name else None}
    return await client._get("/api/chain/paths", {k: v for k, v in params.items() if v is not None})


@mcp.tool(annotations=_EDIT, description=(
    "Write one chain path: create it with rows, or change the follow method, band or prices of an existing one. Parts left out stay "
    "as they are. kind: yearly_limits | storage_level. name: the limit or storage (get_chain_paths canFollow). rows: [{time, value, "
    "price}], value = cumulative use since the start of the limit's period (MWh or tCO2) or the stored energy (MWh; a reservoir of a hydro cascade: 1000 m3, unit '1000 m3'), linear in "
    "between; they replace all points. method: target | hard | price, or 'default' for the module setting (cuts = the future cost of water of SDDP, for storages after apply_chain_paths). band: 0 to below 1, or "
    "'default'. price: one price for every point, currency per MWh or tCO2. period: the investment period "
    "(year) the plan belongs to; a name may have one plan per period, and submit_chain with the pathway on gives each period its own. Left out = the plan "
    "for a run of one year, which a pathway run does not use. " + _WHAT))
async def set_chain_path(
    kind: str, name: str, rows: list[dict[str, Any]] | None = None, method: str | None = None, band: float | str | None = None,
    price: float | None = None, unit: str | None = None, period: int | None = None, confirm: bool = False,
) -> Any:
    body = {"kind": kind, "name": name, "rows": rows, "method": method, "band": band, "price": price, "unit": unit, "period": period}
    if _needs_confirm(cheap=True) and not confirm:
        return _preview(f"Write the chain path '{name}' ({kind}).", await _post("/api/chain/paths/set", {**body, "apply": False}))
    return await _post("/api/chain/paths/set", body)


@mcp.tool(annotations=_EDIT, description=(
    "Delete one chain path (the plan of a yearly limit or a storage level that a rolling run follows), by kind (yearly_limits | "
    "storage_level) and name, and period when the plan states one."))
async def delete_chain_path(kind: str, name: str, period: int | None = None, confirm: bool = False) -> Any:
    if _needs_confirm(cheap=False) and not confirm:
        return _preview(f"Delete the chain path '{name}' ({kind}).", {"kind": kind, "name": name, "period": period})
    return await _post("/api/chain/paths/delete", {"kind": kind, "name": name, "period": period})


@mcp.tool(annotations=_EDIT, description=(
    "Chain-module settings, stored in the project and used by every chain path that does not state its own: method (target | hard | "
    "price), band (share of the price, 0 to below 1), priceFloor (currency per MWh or tCO2: price of leaving a plan whose price is "
    "0), priceCapShare (0 to below 1: highest price as a share of what avoids load shedding). mtUpdate (off | every = MT is solved again for the rest of the run after every mtUpdateWindows windows, from what is left of the limits, the storage levels and the units out then | deviation = when ST is more than mtUpdatePct % away from a plan, or the capacity out in the coming window differs from what the plan assumed by more than mtUpdateOutPct % of peak load | both), each time one more MT solve. gapWarnPct and planWarnPct (%: when get_chain_run warns). For transmission limits in PASA: pasaNetwork (off | column | auto; off = one bus), pasaRegionColumn (column of the sheet buses whose values are the regions), pasaRegions (number of regions for auto; each one more doubles the work); look at them with get_pasa_regions. For placing maintenance: placeMethod (rule | exact), placeSeconds (longest time for one exact solve), zeroRunHours (zeros in p_max_pu this long are an outage). pasaReserve (off | on = PASA keeps the operating reserve of the run settings (reserveConfig) free: LOLE, unserved energy, the ranking of outage samples and the placement of maintenance count only what is left; get_chain_run and get_maintenance_plan say in reserve {counted, peakMw, note} whether it was counted). For choosing capacities: ltStepHours (time step of the LT run, h), ltCommitment (off | relaxed). For forced outages in submit_chain: outages (off | average = every unit smaller by its outage rate | samples = units fail at drawn times, ST solved once per sample), outageSamples (number of ST runs), outagePick (which samples ST solves: first = the first drawn | middle, groups = PASA draws loleSamples, ranks them by unserved energy, on one bus or on the regions of pasaNetwork, and cuts the ranking into outageSamples equal groups; middle takes the middle of each, groups one at random from each), outageSeed, defaultOutageRate (share of time) and defaultRepairHours (h) for units without forced_outage_rate / mean_time_to_repair, largeUnitWarnPct (% of peak load). For building to a reliability target in submit_chain: adequacyLoop (off | on = PASA measures LOLE on the capacities LT chose, and LT is solved again with more firm capacity until the target is met; in a pathway in every investment period), loleTarget (h per year; the same for every period), loleSamples, loleSeed, maxRounds (most times LT is solved again; 0 = only measure), toleranceMw and tolerancePct (% of peak load): the loop also ends when less than the larger of the two is missing, creditSteps (halvings of the search for one capacity credit, 1 or more). It uses defaultOutageRate, defaultRepairHours and largeUnitWarnPct too; an extendable row that stands for several units needs outage_unit_mw. For submit_chain over investment periods, both off at the start: carryLimits (off | on = what ST of a period leaves unused of its part of a <= limit over all periods goes to the later periods by their years; overuse takes from them), carryStorage (off | on = a storage starts a period at the level it had at the end of the period before; only for periods that are consecutive years). With either on the periods run one after the other and stop at the first that fails. For build_chain_paths: stepHours (time step of the MT "
    "run, h), commitment (off | relaxed), minStorageHours (smallest storage that gets a level plan, h at full power). For the value of water: inflowScenarios (off | on = MT is "
    "solved for each scenario of set_inflow_scenarios, and ST gets the mean of their plans by probability; for the mean value alone to guide storage, give storage plans "
    "the method price | sddp = the scenarios are what can happen in each stage of the run and the next stage is not known: MT finds the future cost of water as a function of all levels "
    "and ST adds it at the end of each window, method cuts), and for sddp: sddpStageHours (length of a stage, h; 168 = a week), sddpWindowEnds (on | off = also a point where an ST window ends), "
    "sddpPersistence (0 to below 1: chance that a dry or wet stage goes on; 0 = each stage is drawn anew), sddpSamples (paths per iteration), sddpIterations (most of them), sddpTolerancePct, "
    "sddpStableIterations (without progress before it checks), sddpSimulations (paths for cost and levels), sddpConfidencePct, sddpSeed, sddpPenalty (price of leaving a level, x the highest cost); "
    "cascadePlans (off | on = the reservoirs of a hydro cascade get a level plan too, in 1000 m3 with a price per 1000 m3). null returns one to its starting "
    "value. On a 60-day test system a band of 0.25 cost 5 to 9 % more and shed load at the tightest CO2 limit; 0.5 stayed under "
    "0.1 %. For one run only: submit_solve options.chainSettings."))
async def set_chain_settings(values: dict[str, Any], confirm: bool = False) -> Any:
    if _needs_confirm(cheap=True) and not confirm:
        return _preview("Store chain settings in the project.", values)
    return await _post("/api/chain/settings", {"values": values})



@mcp.tool(annotations=_SUBMIT, description=(
    "Make chain paths by calculation: an MT (medium-term) run solves the whole run window once on coarse time blocks and turns the use "
    "of every yearly limit and the level of every long storage into a plan with prices. The result is a stored run; nothing is written "
    "into the project until apply_chain_paths. Time step, unit commitment and smallest storage come from set_chain_settings; chain_settings "
    "here overrides them for this run only. Capacities must be fixed. Other run settings are the project's. Next: get_built_chain_paths, "
    "apply_chain_paths, then a rolling run."))
async def build_chain_paths(
    chain_settings: dict[str, Any] | None = None, scenario: dict[str, Any] | None = None, options: dict[str, Any] | None = None,
    wait: bool = True, timeout_s: int = 600, confirm: bool = False,
) -> Any:
    opts = {**(options or {}), "chainStage": {"kind": "dispatch"}, **({"chainSettings": chain_settings} if chain_settings else {})}
    out = await submit_solve(scenario=scenario, options=opts, wait=wait, timeout_s=timeout_s, confirm=confirm)
    if not isinstance(out, dict) or not out.get("runName"):
        return out
    return {"status": out["status"], "jobId": out["jobId"], **await get_built_chain_paths(out["runName"])}


@mcp.tool(annotations=_RO, description=(
    "The chain paths (plans) an MT run made, not yet in the project: per limit and storage the price, dates and total, and what got no plan "
    "and why. run: a History run name from build_chain_paths; without it, the newest MT run. rows=true also returns every point."))
async def get_built_chain_paths(run: str | None = None, rows: bool = False) -> Any:
    client = get_client()
    params = {"session_id": client.session_id, "run": run, "rows": "true" if rows else None}
    return await client._get("/api/chain/plan", {k: v for k, v in params.items() if v is not None})


@mcp.tool(annotations=_EDIT, description=(
    "Write the chain paths an MT run made (build_chain_paths) into the project, all of them or only names. A plan of the same name gets the "
    "new points and keeps its own follow method and band; other plans stay. After SDDP the future cost of water (sheet RAGNAROK_WaterCuts, cuts = how many) is written too, and "
    "storage plans without a method of their own get the method cuts. The plans of one period of a pathway chain are written with that period. The next rolling run follows them."))
async def apply_chain_paths(run: str, names: list[str] | None = None, confirm: bool = False) -> Any:
    body = {"run": run, "names": names}
    if _needs_confirm(cheap=False) and not confirm:
        return _preview(f"Write the plans of run '{run}' into the project.", await _post("/api/chain/plan/apply", {**body, "apply": False}))
    return await _post("/api/chain/plan/apply", body)


@mcp.tool(annotations=_RO, description=(
    "The chain of this project: its stages in running order (LT chooses extendable capacities, PASA dates maintenance, MT solves the year on coarse steps, ST runs in "
    "windows), their own settings, and the links that say what passes and how. template = the template it equals (null = the user's own). problems = why it cannot "
    "run, each with its stage or link. kinds = the stage kinds and the settings each may state; links table = what can pass, with the methods. templates = ready chains "
    "for set_chain_definition(template=id). settings=true describes every setting of a stage (long). Run it with submit_chain."))
async def get_chain_definition(settings: bool = False) -> Any:
    client = get_client()
    return await client._get("/api/chain", {"session_id": client.session_id, **({"settings": "true"} if settings else {})})


@mcp.tool(annotations=_EDIT, description=(
    "Store the chain of this project, from a template (an id of get_chain_definition, e.g. 'mt-st/fast') or as a definition: {version: 1, stages: [{id: 'lt', kind: 'invest', "
    "settings: {ltStepHours}}, {id: 'pasa', kind: 'adequacy'}, {id: 'mt', kind: 'dispatch', settings: {stepHours}}, {id: 'st', kind: 'rolling', settings: {window: hours | month, "
    "windowHours, overlapHours, lookaheadDays, outages}}], links: [{from: 'mt', to: 'st', quantity: yearly_limits | storage_level, method: target | hard | price, band}]}. "
    "The order of stages is the running order; only LT, PASA, MT, ST can run, with LT and PASA optional. A stage may state its own value of the chain settings it uses "
    "(kinds in get_chain_definition); it goes over set_chain_settings, and a value left out comes from there or from the project's rolling settings. A yearly_limits or storage_level without a link does "
    "not pass; the links of LT and PASA are filled in. Neither definition nor template = the standard chain. A chain that cannot run is refused, with the stage or link. An open Chain tab shows the change."))
async def set_chain_definition(definition: dict[str, Any] | None = None, template: str | None = None, confirm: bool = False) -> Any:
    body = {"definition": definition, "template": template}
    if _needs_confirm(cheap=True) and not confirm:
        return _preview("Store the chain definition in the project.", await _post("/api/chain/definition", {**body, "apply": False}))
    return await _post("/api/chain/definition", body)


@mcp.tool(annotations=_RO, description=(
    "Check the chain against the loaded model without running it: canRun, the problem if it cannot (problems: those of the definition, each with its stage or link), the settings MT and ST would use, and the units that can fail with "
    "rate, repair time and number of units (outages), how many stages and inflow outcomes SDDP would solve (mt.sddp), the reliability target (adequacy), and the investment periods of a pathway (periods). "
    "definition: try one that is not stored."))
async def preview_chain(definition: dict[str, Any] | None = None, scenario: dict[str, Any] | None = None, options: dict[str, Any] | None = None) -> Any:
    return await _post("/api/chain/preview", {"definition": definition, "scenario": scenario or {}, "options": options or {}})


@mcp.tool(annotations=_SUBMIT, description=(
    "Run LT, PASA, MT and ST as one queue item: LT chooses the capacities that are extendable (coarse steps; they are then fixed), PASA gives dates to units that need maintenance and have none, MT solves the year on coarse steps and makes the plans, ST follows them in rolling windows. LT, MT and ST "
    "are stored runs; the project does not change. Returns the ST run. definition: use one that is not stored. staged=true queues it without starting it (rerun_queue_item starts it). Stop it with "
    "cancel_solve. With the chain setting outages = samples (set_chain_settings), ST is solved once per outage sample, so allow that many times the time. With adequacyLoop = on, LT and PASA repeat until the LOLE target is met, at most maxRounds more times. With a pathway (pathwayConfig in the run settings or options), LT solves all investment periods together, then PASA, MT and ST run for each period as a year of its own, with its share of every limit; without an LT stage the capacities must be fixed and limits over all periods are divided by years; adequacyLoop = on then holds the LOLE target in every period (it needs the LT stage). RAGNAROK_PeriodBudgets (optional column investment_period), output caps and floors and custom totals hold in LT and in each period; custom ratios (shares, intensity, capacity factors) are refused when there are several periods. The periods are independent unless carryLimits or carryStorage is on (set_chain_settings); the run notes then say what each one got from the period before. Returned is the ST run of the last period. Compare MT and ST with get_chain_run. To look at the plans before they are used, take build_chain_paths and apply_chain_paths instead."))
async def submit_chain(
    definition: dict[str, Any] | None = None, scenario: dict[str, Any] | None = None, options: dict[str, Any] | None = None,
    wait: bool = True, timeout_s: int = 600, confirm: bool = False, staged: bool = False,
) -> Any:
    if _needs_confirm(cheap=False) and not confirm:
        return _preview("Run the chain as one job (minutes of compute).", await preview_chain(definition, scenario, options))
    return await submit_solve(scenario=scenario, options={**(options or {}), "chainRun": definition or True}, wait=wait, timeout_s=timeout_s, confirm=True, staged=staged)


@mcp.tool(annotations=_RO, description=(
    "The ST runs that submit_chain or Run chain made, newest first: period (the investment period in a pathway, else null), how each was set (about), its MT run, and chain, the id that ST runs on the "
    "same MT plans share; the periods of one pathway share it too. mtRun null = the MT run was deleted."))
async def list_chain_runs() -> Any:
    return await get_client()._get("/api/chain/runs", {})


@mcp.tool(annotations=_RO, description=(
    "MT against ST of one chain: cost (load shedding and missing reserve included), shed load, emissions, average price, reserveShortMwh (operating reserve missing at reserveConfig.shortfallPrice, also for lt and per period; null = none could be missing), the cost gap in %, how far ST left each "
    "plan, and warnings (shed load MT did not have; gap or distance above gapWarnPct / planWarnPct of set_chain_settings). MT is coarser and "
    "usually cheaper, so the gap is not the distance of ST to the optimum. lt (when LT chose capacities): capacities before and after, investment, chainCost (investment + ST) and atMostPercent, how far the chain can be above the best possible cost. What LT retired and the capacity price are results of the ST run: get_study_result(study=retirement or capacity-market). adequacy (with adequacyLoop = on): met, status (met | tolerance | rounds = limit reached | fixed = nothing extendable), target and lole (h per year, measured on the final capacities), used (the pass the chain went on with), passes = per pass requiredMw (firm capacity asked of LT), firmMw, lole, standardError, shortfallMw (firm capacity still missing) and investment; credits = firm MW per MW of each asset; in a pathway the target holds in every period: each pass has periods = these figures per period (requiredMw null = no requirement there), credits state their period, lole is the highest, adequacy.periods = every period in the used pass with met and shortfallMw, and with status rounds the used pass is the one whose worst period has the lowest LOLE; large = rows that fail as one block (give outage_unit_mw, or LOLE cannot fall below their own outages). outages (when units fail): spread = mean, standardError, lowest and highest of cost, shed load, emissions and average price over the samples; samples = each one, with rank (1 = the hardest), unservedMwh per year and marginMw (smallest reserve margin) from PASA's one-bus test when pick is middle or groups; pick = the rule (outagePick), ranked = how many samples PASA ranked (0 = none); shown = the sample st is, with cost nearest the mean; its events are in the run's sheet RAGNAROK_OutageSamples (get_run_model_sheet). planUpdates of a sample = how often its plans were made again. updates (with mtUpdate on): each time the plans were made again in the run shown: window, time, reason, plans replaced, seconds, problem (MT had no solution; the old plans stayed). periods (in a pathway): rows = per investment period its weight, years, ST run, MT run, ST cost, shed load, gapPercent, investment and yearCost (investment + ST, for one year); total = sum of weight x yearCost, ltCost = the LT cost, atMostPercent = how far the total can be above the best possible cost (both null without an LT stage; limitsNote then says how the limits were divided); st, mt and plans are those of the period of run. lt.capacities then have periods, those in which the asset exists. run: an ST run from list_chain_runs; without it, the newest."))
async def get_chain_run(run: str | None = None) -> Any:
    client = get_client()
    params = {"session_id": client.session_id, "run": run}
    return await client._get("/api/chain/runs/compare", {k: v for k, v in params.items() if v is not None})


@mcp.tool(annotations=_SUBMIT, description=(
    "Solve only ST of a chain again, on the plans of the same MT run, with other windows, methods or bands. Model and run settings are the stored "
    "run's, not the project's of now. run: an ST run from list_chain_runs. definition: as in set_chain_definition; without it, the run's own. "
    "chain_settings: over the run's own (method, band, priceFloor, priceCapShare, mtUpdate, mtUpdateWindows, mtUpdatePct, mtUpdateOutPct, outageSamples, outagePick, outageSeed, and loleSamples when outagePick is middle or groups); LT, PASA, MT and reliability-target settings are refused, and so are outage rates. Returns the new run's comparison. "
    "For a changed model or MT step use submit_chain."))
async def rerun_chain_st(
    run: str, definition: dict[str, Any] | None = None, chain_settings: dict[str, Any] | None = None, wait: bool = True, timeout_s: int = 600,
    confirm: bool = False,
) -> Any:
    body = {"run": run, "definition": definition, "settings": chain_settings or {}}
    if _needs_confirm(cheap=False) and not confirm:
        return _preview(f"Solve ST of '{run}' again.", await _post("/api/chain/runs/st-again", {**body, "apply": False}))
    out = await follow_job(await _post("/api/chain/runs/st-again", body), wait=wait, timeout_s=timeout_s)
    if not out.get("runName"):
        return out
    return {"status": out["status"], "jobId": out["jobId"], **await get_chain_run(out["runName"])}


@mcp.tool(annotations=_EDIT, description=(
    "Write the capacities LT chose in a chain run into the project, as fixed values (p_nom / e_nom / s_nom, not extendable any more). run: an ST run from "
    "list_chain_runs. names: only these assets. The preview lists each asset with its value before and after."))
async def apply_chain_capacities(run: str, names: list[str] | None = None, confirm: bool = False) -> Any:
    body = {"run": run, "names": names}
    if _needs_confirm(cheap=False) and not confirm:
        return _preview(f"Fix the capacities of run '{run}' in the project.", await _post("/api/chain/capacities/apply", {**body, "apply": False}))
    return await _post("/api/chain/capacities/apply", body)


@mcp.tool(annotations=_RO, description=(
    "Where planned outages would go, without changing anything: per unit its class (schedule: own dates; series: the outage is in p_max_pu; place; "
    "none) with the reason and its outages, the daily peak net load before and after (MW), and the schedule and limits now in the project. A unit "
    "states its need with set_maintenance (maintenance_duration, maintenance_events, maintenance_pu). When something does not fit, the error names "
    "the units and the limits. settings: placeMethod, placeSeconds, zeroRunHours, pasaReserve for this call. With pasaReserve on, the peaks include the operating reserve; reserve says so."))
async def get_maintenance_plan(settings: dict[str, Any] | None = None) -> Any:
    client = get_client()
    sheets = await client._get("/api/chain/maintenance", {"session_id": client.session_id})
    return {**sheets, **await _post("/api/chain/maintenance/place", {"settings": settings or {}, "apply": False})}


@mcp.tool(annotations=_RO, description=(
    "The regions PASA would use for transmission limits, without running anything: per region its buses, peak load, generation and storage (MW); ties = what can "
    "pass between two regions each way (mean MW) and by which assets; cuts = 2^n - 1 for n regions, and note = how much work that is. settings for this call, over the "
    "project's: pasaNetwork (off | column | auto), pasaRegionColumn, pasaRegions. Store them with set_chain_settings. They act in the reliability target (adequacyLoop = on) and "
    "the ranking of outage samples (outagePick = middle | groups); get_chain_run then gives network in adequacy and in outages: unserved load per region (unservedMwh, lole per year), "
    "binding = the cuts that limit supply with their hours, and oneBusLole = LOLE of the same samples without the limits. The placement of maintenance does not use regions."))
async def get_pasa_regions(settings: dict[str, Any] | None = None) -> Any:
    return await _post("/api/chain/pasa-regions", {"settings": settings or {}})


@mcp.tool(annotations=_EDIT, description=(
    "Place planned outages on the days with most room and write them into the project (sheet RAGNAROK_MaintenanceSchedule). The user's own rows "
    "stay; earlier placements are made anew. Every later run obeys the dates, and rolling runs become possible. See get_maintenance_plan first. A "
    "chain does this for its own run by itself."))
async def place_maintenance(settings: dict[str, Any] | None = None, confirm: bool = False) -> Any:
    if _needs_confirm(cheap=True) and not confirm:
        return _preview("Write these outages into the project.", await get_maintenance_plan(settings))
    return await _post("/api/chain/maintenance/place", {"settings": settings or {}, "apply": True})


@mcp.tool(annotations=_EDIT, description=(
    "Replace the maintenance schedule, the placement limits, or both (a part left out stays; [] empties it). schedule: [{component: generators | "
    "links | processes, name, start, end (YYYY-MM-DD, last day included), share_out (0 to 1, blank = 1, all of it), source (user = kept, the default here; placed = made anew by place_maintenance)}]. rules: [{rule: group | crew (max_units and / or "
    "max_mw out at once) | gap (min_days between two outages of a unit) | allowed | excluded (start, end as MM-DD or YYYY-MM-DD), column and values "
    "(which units: a column such as name, carrier, owner, bus and its values, comma separated; blank = all), per (one limit for each value of this "
    "column)}]. Read both with get_maintenance_plan."))
async def set_maintenance_schedule(
    schedule: list[dict[str, Any]] | None = None, rules: list[dict[str, Any]] | None = None, confirm: bool = False,
) -> Any:
    body = {"schedule": schedule, "rules": rules}
    if _needs_confirm(cheap=True) and not confirm:
        return _preview("Replace these maintenance sheets of the project.", {k: v for k, v in body.items() if v is not None})
    return await _post("/api/chain/maintenance", body)


@mcp.tool(annotations=_RO, description=(
    "The units that can be partly out, and problem: what a run would refuse (null = nothing). Rows as in set_partial_outages. preview_chain "
    "lists every unit that can fail with its rates."))
async def get_partial_outages() -> Any:
    client = get_client()
    return await client._get("/api/chain/partial-outages", {"session_id": client.session_id})


@mcp.tool(annotations=_EDIT, description=(
    "Give units a third outage state, partly out, next to up and out. rows replaces the whole list ([] = no unit has one): [{component: generators | "
    "links, name, partial_outage_rate (share of time, 0 to below 1; below 1 together with forced_outage_rate; 0 = off), partial_outage_capacity_pu "
    "(share of the capacity that is left, above 0 and below 1), partial_outage_repair_hours (mean length in h; null = mean_time_to_repair)}]. Used wherever outages "
    "are sampled: chain settings outages and adequacyLoop, and the studies outageMcConfig, elccConfig and convergenceConfig (generators only). Wind and "
    "solar have no forced outages. Stored as columns of the sheets generators and links; a value that cannot be used stops the run."))
async def set_partial_outages(rows: list[dict[str, Any]], confirm: bool = False) -> Any:
    if _needs_confirm(cheap=True) and not confirm:
        return _preview("Replace the partial outages of the project.", await _post("/api/chain/partial-outages", {"rows": rows, "apply": False}))
    return await _post("/api/chain/partial-outages", {"rows": rows})


@mcp.tool(annotations=_RO, description=(
    "The inflow scenarios MT is solved for when the chain setting inflowScenarios is on or sddp. rows as in set_inflow_scenarios; used = the probabilities after division by "
    "their sum; inflow = water per storage in the run window, in the model and in each scenario (MWh, or 1000 m3 for a dam of a cascade); years = calendar years of the inflow "
    "in the model that can be a scenario; assets = what can have a series of its own, with its unit; columns = those that exist; leftover = scenarios with columns and no row; "
    "problem = what a run would refuse (null = nothing)."))
async def get_inflow_scenarios() -> Any:
    client = get_client()
    return await client._get("/api/chain/inflow-scenarios", {"session_id": client.session_id})


@mcp.tool(annotations=_EDIT, description=(
    "State the inflow scenarios of MT. rows replaces the whole list: [{name, probability (a weight; divided by their sum; blank in all = equal; 0 = left out), source: model = the "
    "inflow in the model | year = another calendar year of the same inflow sheet, matched by date (year needed) | series = own columns, factor (multiplies the inflow; blank = 1), "
    "year}]. As many as you like; each that differs from the model is one more MT solve. A series is in the sheet RAGNAROK_InflowSeries, one column '<scenario>:<asset>' per "
    "storage unit (MW) or dam inflow generator (1000 m3/h); start_series = a scenario that gets these columns filled with the inflow of the model, to change with the series "
    "tools; remove_series = scenarios whose columns are deleted. Switch it on with set_chain_settings inflowScenarios = on or sddp. Run-of-river plants without storage keep their profile."))
async def set_inflow_scenarios(
    rows: list[dict[str, Any]] | None = None, start_series: str | None = None, remove_series: list[str] | None = None, confirm: bool = False,
) -> Any:
    body = {"rows": rows, "startSeries": start_series, "removeSeries": remove_series or []}
    if _needs_confirm(cheap=not remove_series) and not confirm:
        return _preview("Change the inflow scenarios of the project.", await _post("/api/chain/inflow-scenarios", {**body, "apply": False}))
    return await _post("/api/chain/inflow-scenarios", body)


@mcp.tool(annotations=_RO, description=(
    "The value of stored water of an MT run with inflow scenarios: per storage the mean by probability, the lowest and highest scenario and the standard deviation (currency per "
    "MWh, or per 1000 m3 for a reservoir of a cascade), and reason = why it got no plan (null = ST gets the mean). scenarios: probability, cost and shed load; sameAs = not "
    "solved again because it equals that scenario ('' = the inflow of the model). run: an MT run or an ST run of a chain; without it, the newest MT run. points=false gives means over the run, weighted by time (the value 0 at the end of the run covers no time and does not count); "
    "points=true every point in time with the values and levels of each scenario; storage limits it to one. Each scenario knows its own future, so the value of keeping water back "
    "is usually too low. sddp (null unless inflowScenarios = sddp) = the values when the next stage is not known: status, bound (the expected cost is at least this) and mean ± halfWidth of the "
    "simulated paths, bounds and forward by iteration, stages, cuts, seconds, and per storage value and level (mean, lowest, highest, P10, P90 over the paths); with points=true also curves = the "
    "cost of what comes later by level at the end of each stage, with the value of one more unit from that level on."))
async def get_water_values(run: str | None = None, storage: str | None = None, points: bool = False) -> Any:
    params = {"run": run, "storage": storage, "points": "true" if points else "false"}
    return await get_client()._get("/api/chain/water-values", {k: v for k, v in params.items() if v is not None})


declare_areas({
    "get_chain_paths": "time_ops",
    "set_chain_path": "time_ops",
    "delete_chain_path": "time_ops",
    "set_chain_settings": "time_ops",
    "build_chain_paths": "time_ops",
    "get_built_chain_paths": "time_ops",
    "apply_chain_paths": "time_ops",
    "get_chain_definition": "time_ops",
    "set_chain_definition": "time_ops",
    "preview_chain": "time_ops",
    "submit_chain": "time_ops",
    "list_chain_runs": "time_ops",
    "get_chain_run": "time_ops",
    "rerun_chain_st": "time_ops",
    "apply_chain_capacities": "time_ops",
    "get_maintenance_plan": "time_ops",
    "get_pasa_regions": "time_ops",
    "place_maintenance": "time_ops",
    "set_maintenance_schedule": "time_ops",
    "get_partial_outages": "time_ops",
    "set_partial_outages": "time_ops",
    "get_inflow_scenarios": "time_ops",
    "set_inflow_scenarios": "time_ops",
    "get_water_values": "time_ops",
})
