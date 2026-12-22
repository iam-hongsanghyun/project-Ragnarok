"""Procurement tools: the power-purchase portfolio.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.
"""
from __future__ import annotations

from typing import Any

from ...catalogue import declare_areas
from ...server import _RO, get_client, mcp


@mcp.tool(
    annotations=_RO,
    description="Optimise a power-procurement hedging mix: CVaR-constrained least-cost blend of PPA / forward / retail instruments over a price series, plus the cost-vs-risk efficient frontier. Stateless — supply prices (hourly currency/MWh) and load_mw (flat MW or hourly series), or run_name to use a stored run's own system price series; then load_shape_from_run=true gives the load the hourly shape of the run's total dispatch with load_mw as its mean. growth_pct scales the load (5 = +5 %). Instruments: ppa={'enabled':true,'strike':60,'maxMw':100, 'profile': optional hourly 0-1 list, else baseload}, forward={'enabled':true,'price':62,'maxMw':100}, retail={'enabled':true,'price':68}. stress=[{'label':'Price x2','multiplier':2}] adds price-stress scenarios. alpha is the CVaR tail level in [0.5,1). Set cvar_budget to solve the actual CVaR-CONSTRAINED optimum (least expected cost subject to tail risk ≤ budget); omit it and you get the min-CVaR portfolio plus the frontier. bootstrap/block_hours control the block-bootstrap scenario generator (sample count, default 200, and block length, default 24).",
)
async def optimize_procurement(
    prices: list[float] | None = None,
    load_mw: float | list[float] | None = None,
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
    run_name: str | None = None,
    load_shape_from_run: bool = False,
    growth_pct: float = 0.0,
) -> Any:
    if load_mw is None:
        return {"error": "give load_mw: the contract volume, a flat MW or an hourly series."}
    if run_name:
        result = (await get_client().get_analytics(run_name)).get("result") or {}
        if prices is None:
            prices = [p["value"] for p in result.get("systemPriceSeries") or [] if p.get("value") is not None]
        if load_shape_from_run:
            if isinstance(load_mw, list):
                return {"error": "load_shape_from_run needs load_mw as one number (the mean MW)."}
            total = [p.get("total") or 0.0 for p in result.get("dispatchSeries") or []]
            total = [v for v in total if v > 0]
            if not total:
                return {"error": f"run {run_name!r} has no dispatch series to take the load shape from."}
            mean = sum(total) / len(total)
            load_mw = [load_mw * v / mean for v in total]
    elif load_shape_from_run:
        return {"error": "load_shape_from_run needs run_name."}
    if not prices:
        return {"error": "give prices, or run_name of a run that has a system price series."}
    growth = 1 + growth_pct / 100
    load_mw = [v * growth for v in load_mw] if isinstance(load_mw, list) else load_mw * growth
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
