"""Procurement tools: the power-purchase portfolio.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.
"""
from __future__ import annotations

import math
from typing import Any

from ...catalogue import declare_areas
from ...server import _RO, get_client, mcp


def _reference_week(mean: float, volatility_pct: float) -> list[float]:
    """168 hourly prices around ``mean``: lowest at 0 h, highest at 12 h, 15 % lower at the weekend; the screen's assumption without a run."""
    return [
        max(0.0, mean * (0.85 if h >= 120 else 1.0) * (1 + volatility_pct / 100 * math.sin((h % 24 - 6) / 24 * 2 * math.pi)))
        for h in range(168)
    ]


@mcp.tool(
    annotations=_RO,
    description="Optimise a power-procurement hedging mix: CVaR-constrained least-cost blend of PPA / forward / retail instruments over a price series, plus the cost-vs-risk efficient frontier. Stateless — supply prices (hourly currency/MWh) and load_mw (flat MW or hourly series), or run_name to use a stored run's own system price series, or, when there is no run yet, reference_price={mean: 60, volatility_pct: 30}: an assumed week with a daily peak (not market data; say so); then load_shape_from_run=true gives the load the hourly shape of the run's total dispatch with load_mw as its mean. growth_pct scales the load (5 = +5 %). Instruments: ppa={'enabled':true,'strike':60,'maxMw':100, 'profile': optional hourly 0-1 list, else baseload}, forward={'enabled':true,'price':62,'maxMw':100}, retail={'enabled':true,'price':68}. stress=[{'label':'Price x2','multiplier':2}] adds price-stress scenarios. alpha is the CVaR tail level in [0.5,1). Set cvar_budget to solve the actual CVaR-CONSTRAINED optimum (least expected cost subject to tail risk ≤ budget); omit it and you get the portfolio of least expected cost plus the frontier. bootstrap/block_hours control the block-bootstrap scenario generator (sample count, default 200, and block length, default 24).",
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
    reference_price: dict[str, float] | None = None,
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
    if not prices and reference_price is not None:
        if unknown := set(reference_price) - {"mean", "volatility_pct"}:
            return {"error": f"reference_price has no field {', '.join(sorted(unknown))}. Fields: mean, volatility_pct."}
        if reference_price.get("mean") is None:
            return {"error": "reference_price needs mean (currency per MWh)."}
        prices = _reference_week(reference_price["mean"], reference_price.get("volatility_pct", 0.0))
    if not prices:
        return {"error": "give prices, reference_price, or run_name of a run that has a system price series."}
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


@mcp.tool(
    annotations=_RO,
    description="What the flexible demand of a stored run (list_flex_demand) is worth. For the buyer: the bill with a reference schedule that uses no flexibility and with the schedule of least cost, both within the same limits, at one price for all places (single) and at the price of each bus (lmp). Forms of purchase: spot; ppa when ppa={'strike':50,'mw':20,'generator':'solar_1' (follows its available output; leave out for the same MW in every hour),'excessShare':0.8 (share of the price paid for output beyond the own use, default 1)}; matched when unmatched_price is given (currency per MWh of demand that own output does not cover in the same hour). Each case has the bill without and with flexibility, its parts, value and the share matched by hour. No flexibility = value 0. valueAtLmp: what the schedule made for the single price saves at the prices of the buses. loads: loads and serve resources to buy for (default: those with flexible demand; name others to add them). For the system: compare_run = the same model solved with the other choice of the run option flexDemandFixed; system.value is the difference of total cost. Prices are taken as they are, so take run_name from a run with flexDemandFixed=true to value flexibility at the prices before it. include_series adds the hourly schedules.",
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
    return await get_client().flexibility_value({
        "run": run_name, "compareRun": compare_run or "", "loads": loads or [], "contract": contract, "includeSeries": include_series,
    })


# Tool areas (see catalogue.py).
declare_areas({
    "value_flexible_demand": "studies",
    "optimize_procurement": "studies",
})
