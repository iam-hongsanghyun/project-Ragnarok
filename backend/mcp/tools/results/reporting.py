"""Report tools: a stored run's report under a perspective.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.
"""
from __future__ import annotations

from typing import Any

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import _RO, get_client, mcp


@mcp.tool(
    annotations=_RO,
    description="List the report perspectives (policy maker, investor, PPA buyer, lender, procurement) with their audience and section outline. A perspective defines which sections a report contains and the key question each answers.",
)
async def list_report_perspectives() -> Any:
    return await get_client().list_report_perspectives()


@mcp.tool(
    annotations=_RO,
    description="Assemble the deterministic report document for a stored run under a perspective (run_name may be 'latest'). Sections carry KPI, chart, table and templated-narrative blocks read verbatim from the stored solve payload. When authoring prose around a report, keep every figure exactly as this document states it — write narrative, never numbers. perspective procurement: a run that solved the site of a buyer has its inputs, purchase plan, bill, risk and limits there; compare = names of other such runs shown beside it as cases.",
)
async def get_report(run_name: str, perspective: str, compare: list[str] | None = None) -> Any:
    return await get_client().get_report(run_name, perspective, compare)


# Tool areas (see catalogue.py).
declare_areas({
    "list_report_perspectives": "results",
    "get_report": "results",
})
