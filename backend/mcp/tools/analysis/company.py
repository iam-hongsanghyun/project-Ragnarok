"""Company tools.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.

* ``compare_companies``  - read-only: per-company capacity / energy / revenue / emissions / NPV / IRR / margin.
"""
from __future__ import annotations

from typing import Any

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import _RO, get_client, mcp


@mcp.tool(
    annotations=_RO,
    description=(
        "Company comparison for a stored run: the per-owner breakdown (capacity, energy, revenue, emissions), "
        "project finance (NPV, IRR, payback) and P&L (net margin) joined by company and ranked by 'sort_by' "
        "(npv, netMargin, irr, revenue, capacityMW, emissionsTonnes; default the first available). Needs "
        "owner-tagged assets (see the run's ownerColumn option). 'period' picks one investment period of a "
        "pathway run; omitted = the whole horizon."
    ),
)
async def compare_companies(run_name: str, sort_by: str | None = None, period: int | None = None) -> Any:
    return await get_client().compare_companies(run_name, sort_by, period)


# Tool areas (see catalogue.py).
declare_areas({
    "compare_companies": "results",
})
