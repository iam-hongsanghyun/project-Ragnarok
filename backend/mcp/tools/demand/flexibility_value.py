"""The value of flexible demand of a stored run.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.
"""
from __future__ import annotations

from typing import Any

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import _RO, get_client, mcp


@mcp.tool(
    annotations=_RO,
    description="What the flexible demand of a stored run (list_flex_demand) is worth. For the buyer: the bill with a reference schedule that uses no flexibility and with the schedule of least cost, both within the same limits, at one price for all places (single) and at the price of each bus (lmp). Forms of purchase: spot; ppa when ppa={'strike':50,'mw':20,'generator':'solar_1' (follows its available output; leave out for the same MW in every hour),'excessShare':0.8 (share of the price paid for output beyond the own use, 0 to 1)}; strike, mw and excessShare are required; matched when unmatched_price is given (currency per MWh of demand that own output does not cover in the same hour). Each case has the bill without and with flexibility, its parts, value and the share matched by hour. No flexibility = value 0. valueAtLmp: what the schedule made for the single price saves at the prices of the buses. loads: loads and serve resources to buy for (default: those with flexible demand; name others to add them). For the system: compare_run = the same model solved with the other choice of the run option flexDemandFixed; system.value is the difference of total cost. Prices are taken as they are, so take run_name from a run with flexDemandFixed=true to value flexibility at the prices before it. include_series adds the hourly schedules.",
)
async def value_flexible_demand(
    run_name: str,
    compare_run: str | None = None,
    loads: list[str] | None = None,
    ppa: dict[str, Any] | None = None,
    unmatched_price: float | None = None,
    include_series: bool = False,
) -> Any:
    contract = {**(ppa or {}), "unmatchedPrice": unmatched_price}
    if unknown := set(contract) - {"strike", "mw", "generator", "excessShare", "unmatchedPrice"}:
        return {"error": f"ppa has no field {', '.join(sorted(unknown))}. Fields: strike, mw, generator, excessShare."}
    if ppa is not None and ppa.get("mw") is None:
        return {"error": "ppa needs mw, the size of the contract in MW."}
    return await get_client().flexibility_value({
        "run": run_name, "compareRun": compare_run or "", "loads": loads or [], "contract": contract, "includeSeries": include_series,
    })


# Tool areas (see catalogue.py).
declare_areas({
    "value_flexible_demand": "studies",
})
