"""Procurement tool: the power-purchase portfolio.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.
"""
from __future__ import annotations

import math
from typing import Any

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import _RO, get_client, mcp


def _hours(meta: dict[str, Any], count: int) -> list[int] | None:
    """Hours that each snapshot of a run stands for (``runMeta.snapshotWeights``); ``None`` where they are not whole hours."""
    weights = meta.get("snapshotWeights") or [meta.get("snapshotWeight", 1.0)] * count
    whole = [round(w) for w in weights]
    return whole if all(abs(w - h) < 1e-6 for w, h in zip(weights, whole)) else None


def _gaps(series: list[dict[str, Any]], key: str) -> str:
    """The snapshots without a finite value, named by their time or, without one, their position; empty when there are none."""
    return ", ".join(str(p.get("timestamp") or p.get("label") or f"snapshot {i + 1}") for i, p in enumerate(series)
                     if p.get(key) is None or not math.isfinite(p[key]))


@mcp.tool(
    annotations=_RO,
    description="Optimise a power-procurement hedging mix: CVaR-constrained least-cost blend of PPA / forward / retail instruments over a price series, plus the cost-vs-risk efficient frontier. Prices and results are in the project's currency. Stateless — supply prices (hourly currency/MWh) and load_mw (flat MW or hourly series), or run_name to use a stored run's own system price series (a snapshot of 2 h counts as two hours, so an hourly load_mw needs one value per hour of the run); then load_shape_from_run=true gives the load the hourly shape of the run's total dispatch with load_mw as its mean. growth_pct scales the load (5 = +5 %). Instruments: an enabled instrument needs its strike or price, its maxMw and, for a cap or floor, its premium: ppa={'enabled':true,'strike':60,'maxMw':100, 'profile': optional hourly 0-1 list, else baseload}, forward={'enabled':true,'price':62,'maxMw':100}, retail={'enabled':true,'price':68}. others=[{name, kind: 'swap' | 'cap' | 'floor', strike, premium, minMw, maxMw, profile: hourly or 24 factors by hour of the day}] adds any other contract: a swap with a peak profile is a peak forward, a cap pays max(price - strike, 0) for a premium per MWh, a floor pays max(strike - price, 0); minMw below 0 lets the mix sell it (also in ppa and forward). load_mw may be below 0 (a net seller). hours = what each price stands for (default 1). stress=[{'label':'Price x2','multiplier':2,'adder':0}] adds price-stress scenarios. alpha is the CVaR tail level in [0,1). The result's notes say what was filled in. Set cvar_budget to solve the actual CVaR-CONSTRAINED optimum (least expected cost subject to tail risk ≤ budget); omit it and you get the portfolio of least expected cost plus the frontier. bootstrap/block_hours control the block-bootstrap scenario generator (sample count, default 200, and block length in hours, default 24), seed its random draw (default 7). Price, load and every profile are resampled together, and an hour of the day is only exchanged for the same hour of another day: a series of one day or less gives no variation, and the notes say so.",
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
    run_name: str | None = None,
    load_shape_from_run: bool = False,
    growth_pct: float = 0.0,
    others: list[dict[str, Any]] | None = None,
    seed: int | None = None,
    hours: list[float] | None = None,
) -> Any:
    if load_mw is None:
        return {"error": "give load_mw: the contract volume, a flat MW or an hourly series."}
    if run_name:
        result = (await get_client().get_analytics(run_name)).get("result") or {}
        meta = result.get("runMeta") or {}
        not_whole = f"the snapshots of run {run_name!r} do not stand for whole hours: give prices, load_mw and hours as series."
        if prices is None:
            series = result.get("systemPriceSeries") or []
            whole = _hours(meta, len(series))
            if whole is None:
                return {"error": not_whole}
            if gaps := _gaps(series, "value"):
                return {"error": f"run {run_name!r} has no price at {gaps}: leaving those hours out would shift the hours of the day. Give prices and load_mw as series."}
            prices = [p["value"] for p, h in zip(series, whole) for _ in range(h)]
        if load_shape_from_run:
            if isinstance(load_mw, list):
                return {"error": "load_shape_from_run needs load_mw as one number (the mean MW)."}
            dispatch = result.get("dispatchSeries") or []
            whole = _hours(meta, len(dispatch))
            if whole is None:
                return {"error": not_whole}
            if gaps := _gaps(dispatch, "total"):
                return {"error": f"run {run_name!r} has no total dispatch at {gaps}: the load shape needs every hour. Give load_mw as a series."}
            total = [p["total"] for p, h in zip(dispatch, whole) for _ in range(h)]
            mean = sum(total) / len(total) if total else 0.0
            if mean <= 0:
                return {"error": f"run {run_name!r} has no dispatch to take the load shape from: its mean is not above 0."}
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
    }
    for key, val in (
        ("cvarBudget", cvar_budget),
        ("bootstrap", bootstrap),
        ("blockHours", block_hours),
        ("seed", seed),
        ("hours", hours),
    ):
        if val is not None:
            req[key] = val
    for key, val in (("ppa", ppa), ("forward", forward), ("retail", retail), ("others", others), ("stress", stress)):
        if val is not None:
            req[key] = val
    return await get_client().optimize_procurement(req)


# Tool areas (see catalogue.py).
declare_areas({
    "optimize_procurement": "studies",
})
