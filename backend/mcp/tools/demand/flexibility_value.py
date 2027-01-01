"""The value of flexible demand of a stored run.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.
"""
from __future__ import annotations

from typing import Any

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import _RO, get_client, mcp


@mcp.tool(
    annotations=_RO,
    description="What the flexible demand of a stored run (list_flex_demand) is worth. For the buyer: the bill at the market price with a reference schedule that uses no flexibility and with the schedule of least cost, both within the same limits, at one price for all places (single) and at the price of each bus (lmp). Each case has the bill without and with flexibility, its parts and the value. No flexibility = value 0. valueAtLmp: what the schedule made for the single price saves at the prices of the buses. For a buyer with contracts, a tariff or a renewable target use the procurement area (make_procurement_site). loads: loads and serve resources to buy for (default: those with flexible demand; name others to add them). For the system: compare_run = the same model solved with the other choice of the run option flexDemandFixed; system.value is the difference of total cost. Prices are taken as they are, so take run_name from a run with flexDemandFixed=true to value flexibility at the prices before it. include_series adds the hourly schedules.",
)
async def value_flexible_demand(
    run_name: str,
    compare_run: str | None = None,
    loads: list[str] | None = None,
    include_series: bool = False,
) -> Any:
    return await get_client().flexibility_value({
        "run": run_name, "compareRun": compare_run or "", "loads": loads or [], "includeSeries": include_series,
    })


# Tool areas (see catalogue.py).
declare_areas({
    "value_flexible_demand": "studies",
})
