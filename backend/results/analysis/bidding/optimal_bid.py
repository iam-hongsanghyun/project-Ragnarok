"""Optimal-bid finder (Tier 3a) — Ragnarok's best-response markup.

Tier 2 asks "what if I bid this markup?". This asks "what markup should I bid?"
— it sweeps the owner's markup, re-clears the market at each level, and reports
the profit-maximising bid against the competitive fringe. This is the
single-firm best response (the firm faces a fixed residual-demand curve); it is
NOT a full multi-firm equilibrium.

Each swept markup is one re-clear on a copy of the solved optimum, so cost grows
with the number of steps; Settings > Limits can cap the step count.
"""
from __future__ import annotations

import logging
from typing import Any

import pypsa

from backend.app.hook_registry.table import use
from backend.results.analysis.bidding.bid_strategy import _apply_offer, _owner_generators, _profit, _true_marginal_cost

emission_charges = use("emission_charges.package")
limits = use("project_settings.limits")

_log = logging.getLogger("pypsa.solver")


DEFAULT_STEPS = 8  # markups of the sweep where ``bidStrategyConfig.steps`` states none


def _system_avg_price(network: pypsa.Network) -> float | None:
    mp = network.buses_t.marginal_price
    if mp is None or mp.empty:
        return None
    w = network.snapshot_weightings["objective"]
    denom = float(w.sum()) or 1.0
    return round(float((mp.mean(axis=1) * w).sum() / denom), 2)


def build_optimal_bid(
    network: pypsa.Network,
    model: dict[str, list[dict[str, Any]]],
    *,
    owner: str,
    owner_column: str,
    markup_type: str,
    max_markup: float,
    steps: int,
    currency: str,
    solver_options: dict[str, Any] | None = None,
    io_api: str = "direct",
    max_steps: int | None = None,
    min_markup: float = 0.0,
) -> dict[str, Any] | None:
    """Sweep the owner's markup and return the profit-maximising bid + curve.

    Returns ``None`` when there is nothing to optimise (unsolved network, no
    prices, owner has no generators). ``max_steps`` is the user's limit on the sweep
    (``None`` = none); when it cuts the sweep, ``notes`` says so. The sweep goes from ``min_markup`` (below 0 = an offer
    below cost) to ``max_markup``; the offer at cost is always a point of it.
    """
    if not getattr(network, "is_solved", False):
        return None
    mp = network.buses_t.marginal_price
    if mp is None or mp.empty:
        return None
    column = (owner_column or "owner").strip() or "owner"
    gens = [g for g in _owner_generators(model, owner, column) if g in network.generators.index]
    if not gens:
        return None

    mc_true = _true_marginal_cost(network, gens)
    n_steps = max(1, int(steps))
    notes: list[str] = []
    if max_steps is not None and n_steps > max_steps:
        notes.append(f"Swept {max_steps} markups instead of the {n_steps} asked for: {limits.name_of('limitBidSteps')} is {max_steps}.")
        n_steps = max_steps
    levels = [min_markup + (max_markup - min_markup) * i / n_steps for i in range(0 if min_markup else 1, n_steps + 1)]

    # Markup 0 (bid at cost = price-taker) is the base network's own solution.
    base = _profit(network, gens, mc_true)
    curve: list[dict[str, Any]] = [{
        "markup": 0.0,
        "profit": base["profit"],
        "energyMWh": base["energyMWh"],
        "systemAvgPrice": _system_avg_price(network),
    }]

    try:
        if network.model is not None:
            network.model.solver_model = None
    except Exception:  # noqa: BLE001
        pass

    failed: list[str] = []
    for markup in (level for level in levels if level != 0):
        try:
            work = network.copy()
            emission_charges.write_marginal_cost_adder(work)  # scratch-copy form: the offers rewrite marginal_cost
            _apply_offer(work, gens, mc_true, markup_type, markup)
            result = work.optimize(
                solver_name="highs",
                solver_options=solver_options or {},
                io_api=io_api,
                include_objective_constant=False,
            )
        except Exception as exc:  # noqa: BLE001 — skip a failed point, keep the sweep
            _log.warning("optimal-bid step markup=%s failed: %s", markup, exc)
            failed.append(f"{markup:g} ({exc})")
            continue
        status = str(result[0]) if isinstance(result, tuple) else str(result)
        if status not in ("ok", "optimal"):
            failed.append(f"{markup:g} ({result[1] if isinstance(result, tuple) else status})")
            continue
        p = _profit(work, gens, mc_true)
        curve.append({
            "markup": round(markup, 4),
            "profit": p["profit"],
            "energyMWh": p["energyMWh"],
            "systemAvgPrice": _system_avg_price(work),
        })

    curve.sort(key=lambda c: c["markup"])
    if failed:
        notes.append(f"Not solved, so not in the curve: {', '.join(failed)}.")
    best = max(curve, key=lambda c: c["profit"])
    _log.info(
        "optimal-bid: owner=%r best markup=%s profit=%.1f (%d points)",
        owner, best["markup"], best["profit"], len(curve),
    )
    return {
        "owner": owner,
        "markupType": markup_type,
        "currency": currency,
        "generatorCount": len(gens),
        "baselineProfit": base["profit"],
        "optimalMarkup": best["markup"],
        "optimalProfit": best["profit"],
        "deltaProfit": round(best["profit"] - base["profit"], 2),
        "curve": curve,
        "notes": notes,
    }
