"""Market simulation tools: what an optimiser would decide in the place of the actors, and the three ways side by side.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.
"""
from __future__ import annotations

from typing import Any

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import _RO, get_client, mcp


@mcp.tool(
    annotations=_RO,
    description="What a capacity optimisation would decide in the place of the actors of the market simulation (baseline optimisation, of the whole period or again every year): MW to build, plants to close, lines to widen, each with its reason, and what it expects of each year (generation, emissions, running, plant and line cost, load not served, peak of the year and peak in the solved hours). way = whole: all years from year to last_year at once, with full foresight; way = yearly: the decisions of one year, with only what is known then. Costs come from the project finance of the candidate projects, limits from RAGNAROK_SimBuildLimits, lines from RAGNAROK_SimLines (stated plan RAGNAROK_SimLinePlan is the least), future use from RAGNAROK_SimDemandPath. Settings in the sheet RAGNAROK_SimBaseline (time all or periods, demand, retirement, project_cost, discount_rate, last_year, storage_cycle all or as_stated, peak_days, peak_dates, peak_less_carriers, foresight_years, fuel_of_links, system_cost_parts, ...; names in docs/market-exchange.md); representative periods in RAGNAROK_SimBaselinePeriods. all_hours=true also runs the result through every hour and gives the difference to the stated periods. It solves in the server while you wait and may take long for a large model with all hours: use stated periods to try. policy = a name in RAGNAROK_SimPolicies, blank for none. tables={sheet: rows} replaces sheets for this call only. Nothing is saved. A missing value is an error that names sheet, row and column: ask the user for it, do not fill it in.",
)
async def decide_market_baseline(
    way: str,
    year: int,
    policy: str = "",
    all_hours: bool = False,
    tables: dict[str, list[dict[str, Any]]] | None = None,
) -> Any:
    return await get_client().decide_market_baseline({"way": way, "year": year, "policy": policy, "allHours": all_hours, "tables": tables or {}})


@mcp.tool(
    annotations=_RO,
    description="Compare two or three stored market runs of the same system that differ in who decides (comparison of the three ways): whole = one optimisation of all years with full foresight, yearly = an optimisation made again every year, actors = the simulation of the actors. By year and in total: system cost and its parts (transfers, taxes, supports and carbon payments left out), capacity and generation by carrier, emissions, prices, curtailment, load not served, payments of consumers, MW added to lines. differences.foresight (yearly less whole) is the cost of not knowing the future; differences.actors (actors less yearly) is what the cost of money, institutions and separate interests add. Tell the user the notes: the share of each effect depends on the order in which they are switched on, and they name anything else that differs between the runs (use, policy, sheets, days not simulated). expected holds what the investment solve expected of a year against what the days did. Arguments are names of stored market runs; at least two.",
)
async def compare_market_ways(whole: str = "", yearly: str = "", actors: str = "") -> Any:
    return await get_client().compare_market_ways({"whole": whole, "yearly": yearly, "actors": actors})


@mcp.tool(
    annotations=_RO,
    description="Stored market runs side by side, such as one for each policy set (compare policies, compare runs): over the years all of them finished, capacity in service by carrier, needed price, expected price and WACC of each project by year and company, and where ST ran also system cost and its parts, emissions, prices, curtailment, load not served and payments of consumers. projects has one value per run in the order of runs, null where a run has none. Tell the user the notes: they name what else differs between the runs. runs: two or more names from list_market_runs; the runs of one start with several policy sets are in together.",
)
async def compare_market_runs(runs: list[str]) -> Any:
    return await get_client().compare_market_runs(runs)


# Tool areas (see catalogue.py).
declare_areas({"decide_market_baseline": "studies", "compare_market_ways": "studies", "compare_market_runs": "studies"})
