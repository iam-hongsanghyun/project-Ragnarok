"""Market simulation runs: check the inputs, set, start, follow, stop and continue a run, and read what it decided and gave.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.
"""
from __future__ import annotations

from typing import Any

from ...catalogue import declare_areas
from ...server import _EDIT, _RO, _SUBMIT, _needs_confirm, _preview, get_client, mcp


@mcp.tool(
    annotations=_RO,
    description="Check the inputs of a market run (시장 시뮬레이션 입력 검사), in which each company decides year by year (LT), month by month (MT) and day by day (ST). Lists every problem that would stop it with sheet, row and column, remarks that do not stop it, the parts and sources of decisions that are connected, and the size of the plan. include_plan=true adds every step with its number, first and last snapshot and the days it stands for (the numbers the sheet RAGNAROK_Sim_decisions uses). settings={...} tries settings without saving them. Sheets: RAGNAROK_SimActors, SimRules, SimSites, SimDemands, SimShapes, SimMoves, SimProjects, SimFinance, SimContracts, SimPolicies, SimMarket, and RAGNAROK_Sim_<state table> for opening states (columns: docs/market-exchange.md; edit with edit_sheet). Rules of adequacy (PASA) are rows of RAGNAROK_SimMarket: pasa_margin, pasa_region_column, pasa_regions, pasa_reserve, operator. A missing value is the user's to give: ask, do not fill it in.",
)
async def check_market_inputs(settings: dict[str, Any] | None = None, include_plan: bool = False) -> Any:
    found = await get_client().check_market_inputs(settings or {})
    if not include_plan and isinstance(found.get("steps"), dict):
        found["steps"].pop("plan", None)
    return found


@mcp.tool(
    annotations=_RO,
    description="Settings of market runs in this project, which of them are missing, and the connected parts (dispatch, finance, ledger, PASA) and sources of decisions (actors.<name>).",
)
async def get_market_settings() -> Any:
    return await get_client().get_market_settings()


@mcp.tool(
    annotations=_EDIT,
    description="Change the settings of market runs, saved in the project; null removes one. fromYear, toYear: simulated years. days: 'all' or 'periods'. periods: [{from: 'MM-DD', to: 'MM-DD', weight}], where each day from .. to stands for weight days. seriesYear: the year whose snapshots and series every simulated year uses; without it each year needs its own. policy: name in RAGNAROK_SimPolicies. seed: whole number. actors: where decisions come from, 'table' (sheet RAGNAROK_Sim_decisions) or a connected source. Nothing has a default: ask the user.",
)
async def set_market_settings(settings: dict[str, Any]) -> Any:
    return await get_client().set_market_settings(settings)


@mcp.tool(
    annotations=_SUBMIT,
    description="Start a market run (시장 시뮬레이션 실행) on a copy of the model and settings as they are now. It works in its own process; follow it with get_market_run. settings={...} replaces stored settings for this run only. GUARDED: without confirm=true it returns the check of the inputs and the number of steps.",
)
async def start_market_run(title: str = "", settings: dict[str, Any] | None = None, confirm: bool = False) -> Any:
    client = get_client()
    if _needs_confirm(cheap=False) and not confirm:
        found = await client.check_market_inputs(settings or {})
        if isinstance(found.get("steps"), dict):
            found["steps"].pop("plan", None)
        return _preview("start a market run", {"title": title, "settings": found.get("settings")}) | {"check": found}
    return await client.start_market_run(title, settings or {})


@mcp.tool(annotations=_RO, description="Stored market runs, newest first: title, status, steps done of all, settings.")
async def list_market_runs() -> Any:
    return await get_client().list_market_runs()


@mcp.tool(
    annotations=_RO,
    description="One market run: status (starting, running, stopping, stopped, interrupted, failed, done), the error with the step it is in, steps done of all, and with include_steps every finished step with its remarks (what was not connected, what PASA found short), mean prices (currency/MWh) and use (MWh). The remarks of all steps are always there under notes.",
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
    description="A page of a result table of a market run: decisions (who decided what, with quantity, price and reason, 결정과 이유), seen (what each actor was shown), demand (MW of each demand at each site), dispatch (MW per plant with and without the grid), prices (currency/MWh), pasa (can load be served: MW short by region and month after the LT and MT decisions, 적정성; value 0 = enough, asked 2 = after the operator was asked again, limits = lines with nothing left). where={column: value} keeps rows with that value, '' = blank, such as {'actor': 'A', 'kind': 'build'}. since and until: first and last time, as much of it as you like ('2030-03'). total is the number of rows that match. For payments use get_market_ledger.",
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
