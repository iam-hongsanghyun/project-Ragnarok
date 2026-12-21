"""Procurement tools: the power-purchase portfolio.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.
"""
from __future__ import annotations

from typing import Any

from ...catalogue import declare_areas
from ...server import _RO, get_client, mcp


@mcp.tool(
    annotations=_RO,
    description="Optimise a power-procurement hedging mix: CVaR-constrained least-cost blend of PPA / forward / retail instruments over a price series, plus the cost-vs-risk efficient frontier. Stateless — supply prices (hourly currency/MWh; e.g. from get_run_series on a system-price sheet) and loadMw (flat MW or hourly series). Each instrument is a dict, e.g. ppa={'enabled':true,'strike':60,'maxMw':100}. alpha is the CVaR tail level in [0.5,1). Set cvar_budget to solve the actual CVaR-CONSTRAINED optimum (least expected cost subject to tail risk ≤ budget); omit it and you get the min-CVaR portfolio plus the frontier. bootstrap/block_hours control the block-bootstrap scenario generator (sample count and block length).",
)
async def optimize_procurement(
    prices: list[float],
    load_mw: float | list[float],
    ppa: dict[str, Any] | None = None,
    forward: dict[str, Any] | None = None,
    retail: dict[str, Any] | None = None,
    alpha: float = 0.95,
    cvar_budget: float | None = None,
    bootstrap: int | None = None,
    block_hours: int | None = None,
    stress: list[dict[str, Any]] | None = None,
    frontier_points: int = 8,
    currency: str = "€",
) -> Any:
    req: dict[str, Any] = {
        "prices": prices,
        "loadMw": load_mw,
        "alpha": alpha,
        "frontierPoints": frontier_points,
        "currency": currency,
    }
    for key, val in (
        ("cvarBudget", cvar_budget),
        ("bootstrap", bootstrap),
        ("blockHours", block_hours),
    ):
        if val is not None:
            req[key] = val
    for key, val in (("ppa", ppa), ("forward", forward), ("retail", retail), ("stress", stress)):
        if val is not None:
            req[key] = val
    return await get_client().optimize_procurement(req)


# Tool areas (see catalogue.py).
declare_areas({
    "optimize_procurement": "studies",
})
