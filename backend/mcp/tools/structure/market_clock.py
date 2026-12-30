"""Market simulation runs: check the inputs, set, start, follow, stop and continue a run, and read what it decided and gave.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.
"""
from __future__ import annotations

from collections.abc import Awaitable
from typing import Any

from backend.mcp.catalogue import declare_areas
from backend.mcp.client import RagnarokAPIError
from backend.mcp.server import _EDIT, _RO, _SUBMIT, _needs_confirm, _preview, get_client, mcp


async def _call_market(coro: Awaitable[Any]) -> Any:
    """Return a structured disabled dict when the backend replies HTTP 501."""
    try:
        return await coro
    except RagnarokAPIError as exc:
        if exc.status == 501:
            return {
                "disabled": True,
                "status": 501,
                "error": "mago_disabled",
                "reason": exc.detail,
            }
        raise


@mcp.tool(
    annotations=_RO,
    description="Check the inputs of a market run of the market simulation, in which each company decides year by year (LT), month by month (MT) and day by day (ST), and PASA checks whether load can be served. Any combination of the four may run (setting stages). Lists every problem that would stop it with sheet, row and column, remarks that do not stop it, among them a limit on new capacity whose queue is blank although its projects can fill it,  what stands in the place of a stage that is off and which periods PASA looks at, the parts and sources of decisions that are connected, and an estimate of the work under steps: the number of steps of each stage, the length of one round (period), and for each year its days, or runAs = the year whose days stand for it. include_plan=true adds every step with its number, first and last snapshot and the days it stands for (the numbers the sheet RAGNAROK_Sim_decisions uses). settings={...} tries settings without saving them. Sheets: RAGNAROK_SimActors, SimRules, SimSites, SimDemands, SimShapes, SimMoves, SimProjects, SimFinance, SimContracts, SimPolicies, SimMarket, and RAGNAROK_Sim_<state table> for opening states (columns: docs/market-exchange.md; edit with edit_sheet). Rules of adequacy (PASA) are rows of RAGNAROK_SimMarket: pasa_margin, pasa_region_column, pasa_regions, pasa_reserve, operator. A missing value is the user's to give: ask, do not fill it in.",
)
async def check_market_inputs(settings: dict[str, Any] | None = None, include_plan: bool = False) -> Any:
    found = await _call_market(get_client().check_market_inputs(settings or {}))
    if isinstance(found, dict) and found.get("disabled"):
        return found
    if not include_plan and isinstance(found.get("steps"), dict):
        found["steps"].pop("plan", None)
    return found


@mcp.tool(
    annotations=_RO,
    description="Settings of market runs in this project, how each stage (LT, PASA, MT, ST) is done, which settings are missing, and the connected parts (dispatch, finance, ledger, PASA) and sources of decisions (actors.<name>). chainSettings: by stage, the settings of the chain it reads when it is optimised, with their values; change them with set_chain_settings.",
)
async def get_market_settings() -> Any:
    return await get_client().get_market_settings()


@mcp.tool(
    annotations=_EDIT,
    description="Change the settings of market runs, saved in the project; null removes one. stages: {'LT': .., 'PASA': .., 'MT': .., 'ST': ..}, each 'off', 'simulate' (companies decide by rules) or 'optimise' (solved for the least cost of the whole system; no company decides, and seed, actors and company rules are not needed for it), in any combination; a stage not named keeps what it has, and one never stated is simulated. A stage that is off gives nothing: without LT nobody builds or retires, and what is due comes into service or retires on its date; without MT the outages are those of RAGNAROK_MaintenanceSchedule; without ST there are no prices, no dispatch and no income. An optimised LT decides what to build and retire by the sheet RAGNAROK_SimBaseline (check_market_inputs names what is missing); an optimised PASA places the maintenance of units with maintainable on; an optimised MT plans storage and limits over a longer time, and the days follow the plan; an optimised ST solves its days with the grid and without offers, and is settled at its prices, so payment_rule as_offered does not go with it. ltPlan: of an optimised LT, 'yearly' = solved at every LT with what is known then, 'whole' = all years together in the first; not stated = whole with order once, else yearly. order (sequence of the stages): 'loop' = LT, PASA, MT, ST, then the next LT, which sees their results; 'once' = LT of all years first, then the later stages with what it decided, so LT sees no result of ST. Not stated = loop. timing (interval of decisions by stage): {stage: {every, ahead, hours}}, given stage by stage and value by value, null removes one. every = how often it decides: LT in years (not stated = 1), MT in months (1), ST in days (1), PASA in months (12, only where neither LT nor MT runs, as it follows them otherwise); a stage above cannot decide more often than one below. ahead = how much further it looks, in the same units: ST solves the days after with it and keeps only its own, MT lets PASA look at the months after, LT passes the last day to finance, price outlook and actors, and no rule reads it yet. Optimised: ahead does nothing for LT (it looks to last_year of RAGNAROK_SimBaseline), every and ahead do nothing for PASA (a whole year at its begin), an MT plan reaches as far as ahead says and must cover what ST looks at, and the days of one ST step are solved together. hours = length of its time steps, a whole number of the project's snapshots and never finer; series become means, so energy stays and peaks get lower (check_market_inputs says by how much). years: only with LT less often than every year: [{year, standsFor}], the years between two LT decisions that are run, year 1 = the one LT decides in, each standing for itself and the ones after it, together the whole interval; not stated = all are run. A year that is not run gets the payments of the year that stands for it, and its own service dates, retirements, loans, building and fixed cost. fromYear, toYear: simulated years. days: 'all' or 'periods', only for ST. periods: [{from: 'MM-DD', to: 'MM-DD', weight}], where each day from .. to stands for weight days. seriesYear: the year whose snapshots and series every simulated year uses; without it each year needs its own. policy: name in RAGNAROK_SimPolicies. policies (to compare policies): two or more such names in its place, '' for no policy; a start then makes one run for each, one after the other. seed: whole number, for LT, MT and ST. actors: where decisions come from, 'table' (sheet RAGNAROK_Sim_decisions) or a connected source, for LT, MT and ST. No other setting has a default: ask the user.",
)
async def set_market_settings(settings: dict[str, Any]) -> Any:
    return await get_client().set_market_settings(settings)


@mcp.tool(
    annotations=_SUBMIT,
    description="Start a market run (the market simulation) on a copy of the model and settings as they are now. It works in its own process; follow it with get_market_run. settings={...} replaces stored settings for this run only, such as {'order': 'once'} or {'stages': {'LT': 'simulate', 'PASA': 'off', 'MT': 'off', 'ST': 'off'}} for the investments alone, or {'policies': ['', 'a']} to compare policy sets: one run for each, one after the other, the answer is the first and together names all; then compare_market_runs. GUARDED: without confirm=true it returns the check of the inputs and the number of steps.",
)
async def start_market_run(title: str = "", settings: dict[str, Any] | None = None, confirm: bool = False) -> Any:
    client = get_client()
    if _needs_confirm(cheap=False) and not confirm:
        found = await _call_market(client.check_market_inputs(settings or {}))
        if isinstance(found, dict) and found.get("disabled"):
            return found
        if isinstance(found.get("steps"), dict):
            found["steps"].pop("plan", None)
        return _preview("start a market run", {"title": title, "settings": found.get("settings")}) | {"check": found}
    return await _call_market(client.start_market_run(title, settings or {}))


@mcp.tool(annotations=_RO, description="Stored market runs, newest first: title, status, steps done of all, settings, the stages each ran.")
async def list_market_runs() -> Any:
    return await get_client().list_market_runs()


@mcp.tool(
    annotations=_RO,
    description="One market run: status (queued = waits for the run before it, starting, running, stopping, stopped, interrupted, failed, done), the stages it runs, the error with the step it is in, steps done of all, and with include_steps every finished step with its remarks (what was not connected, what PASA found short), mean prices (currency/MWh) and use (MWh). The remarks of all steps are always there under notes.",
)
async def get_market_run(run: str, include_steps: bool = False) -> Any:
    found = await get_client().get_market_run(run)
    steps = found.pop("log", [])
    found["notes"] = [{"step": s["step"], "stage": s["stage"], "start": s["start"], "note": n} for s in steps for n in s["notes"]]
    if include_steps:
        found["log"] = steps
    return found


@mcp.tool(annotations=_EDIT, description="Ask a running market run to stop after the step it is in. Every finished step is kept, and continue_market_run goes on from there.")
async def stop_market_run(run: str) -> Any:
    return await get_client().stop_market_run(run)


@mcp.tool(
    annotations=_SUBMIT,
    description="Go on with a market run that was stopped, interrupted or failed, from its last whole step, with the inputs and settings it began with. The result is the same as without the stop. A run that failed on its inputs fails again: correct the sheets and start a new one.",
)
async def continue_market_run(run: str) -> Any:
    return await get_client().continue_market_run(run)


@mcp.tool(annotations=_EDIT, description="Delete a stored market run for good. GUARDED: without confirm=true it returns what would be deleted.")
async def delete_market_run(run: str, confirm: bool = False) -> Any:
    client = get_client()
    if _needs_confirm(cheap=False) and not confirm:
        found = await client.get_market_run(run)
        return _preview(f"delete the market run {found['title']!r} with {found['done']} steps; it cannot be undone", {"run": run})
    return await client.delete_market_run(run)


@mcp.tool(
    annotations=_RO,
    description="A page of a result table of a market run; a stage that did not run left no rows. By stage: LT gives project_finance, fleet, loans; PASA gives pasa; MT and LT and ST give decisions; ST gives demand, dispatch, prices, shortage. Tables: decisions (who decided what, with quantity, price and reason), seen (what each actor was shown), demand (MW of each demand at each site), dispatch (MW per plant with and without the grid), prices (currency/MWh), pasa (can load be served: MW short by region and month after the LT and MT decisions, adequacy; value 0 = enough, asked 2 = after the operator was asked again, limits = lines with nothing left), project_finance (WACC, needed and expected price of each project in each year), fleet (every plant after the decisions of a year, by company), loans (balance on the first day of a year, and drawn, interest and repaid in it). where={column: value} keeps rows with that value, '' = blank, such as {'actor': 'A', 'kind': 'build'}. since and until: first and last time, as much of it as you like ('2030-03'). total is the number of rows that match. For payments use get_market_ledger.",
)
async def get_market_table(
    run: str, table: str, where: dict[str, Any] | None = None, since: str | None = None, until: str | None = None, offset: int = 0, limit: int | None = None
) -> Any:
    return await get_client().get_market_table(run, table, where or {}, since, until, offset, limit)


@mcp.tool(
    annotations=_RO,
    description="States of a market run: plants with status and years, accounts, loans, contract balances, what rules remember, last output. Now, or with year at its opening (at='open') or close (at='close').",
)
async def get_market_state(run: str, year: int | None = None, at: str = "close") -> Any:
    return await get_client().get_market_state(run, year, at)


# Tool areas (see catalogue.py).
declare_areas(
    dict.fromkeys(
        ("check_market_inputs", "get_market_settings", "set_market_settings", "start_market_run", "list_market_runs", "get_market_run", "stop_market_run",
         "continue_market_run", "delete_market_run", "get_market_table", "get_market_state"),
        "market",
    )
)
