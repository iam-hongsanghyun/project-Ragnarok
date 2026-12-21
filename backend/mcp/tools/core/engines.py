"""Solve-engine tools: the bid-ask market sheets of the mago engine.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.
"""
from __future__ import annotations

from typing import Any

from ...catalogue import declare_areas
from ...server import _MUT, _needs_confirm, _preview, get_client, mcp


@mcp.tool(
    annotations=_MUT,
    description="The working project's power market for the mago engine (backend = mago): returns its sheets RAGNAROK_MarketRules (rule, values, source) and RAGNAROK_MarketParameters (name, value, unit, source: price_floor, price_cap, ...). A sheet the project lacks or has empty is first written with assumed values (offer at cost, clear in merit order), their source starting with 'assumed'; rows already there are never changed. Read without writing: get_sheet_page. Change a rule or value: edit_sheet.",
)
async def ensure_market(confirm: bool = False) -> Any:
    if _needs_confirm(cheap=True) and not confirm:
        return _preview("Write the market sheets the working project lacks, with assumed values, and return the market.", {})
    return await get_client().ensure_market()


# Tool areas (see catalogue.py).
declare_areas({
    "ensure_market": "run",
})
