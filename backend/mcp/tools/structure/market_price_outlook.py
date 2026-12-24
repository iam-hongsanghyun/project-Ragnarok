"""Market simulation tool: the price a yearly decision can expect from costs and the market structure.

A thin wrapper over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.
"""
from __future__ import annotations

from typing import Any

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import _RO, get_client, mcp


@mcp.tool(
    annotations=_RO,
    description="Price that yearly investment decisions can expect where no simulated day and no price stated in RAGNAROK_SimOutlookValues serves them (LT alone, order once, the first year of a loop; a market run works out the same by itself when RAGNAROK_SimOutlookDays has rows) (price forecast from costs, SMP of the start-up year): every plant in service in the year ahead offers its variable cost with fuel and the policy's carbon price, and the daily dispatch prices the chosen days by the project's own market rules (RAGNAROK_SimMarket). The fleet has the plants decided and finished by then, without those that retire. Per year: mean, lowest and highest price by place, mean by time of day, which plant sets the price and in what share of the hours, sold and curtailed share by technology, load not served; then needed and expected price of each project, and notes on what such a price leaves out (tell the user). year = year of the decision. years = other years to look at; empty = the start-up years of the projects that need a price. The days come from the sheet RAGNAROK_SimOutlookDays (from, to as MM-DD, weight = days that each day stands for; one row with blank from and to and weight 1 = every day of the snapshots): edit_sheet saves it, tables={sheet: rows} tries values without saving. When it is missing, ask the user which days; do not choose them. policy: left out = the policy of the market settings, blank = none. hourly=true adds the price of every snapshot. One dispatch is solved per day and year, so every day of a year takes long.",
)
async def get_price_outlook(
    year: int,
    years: list[int] | None = None,
    policy: str | None = None,
    hourly: bool = False,
    tables: dict[str, list[dict[str, Any]]] | None = None,
) -> Any:
    return await get_client().price_outlook({"year": year, "years": years or [], "policy": policy, "hourly": hourly, "tables": tables or {}})


# Tool areas (see catalogue.py).
declare_areas({"get_price_outlook": "studies"})
