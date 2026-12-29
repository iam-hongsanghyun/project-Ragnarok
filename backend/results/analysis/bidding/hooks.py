"""Hooks of the bidding studies: merchant, bid strategy, optimal bid (see :mod:`backend.app.hook_registry.module_hooks`).

Each study reads the solved network; the base solution is never mutated.
"""
from __future__ import annotations

from typing import Any

from fastapi import HTTPException

from backend.app.hook_registry import module_hooks as mh
from backend.app.hook_registry.table import use
from backend.results.analysis import is_given, required

refuse_with_core_modes = use("hook_registry.refuse_with_core_modes")
limits = use("project_settings.limits")
number = use("utils.number")

MODULE = "market-studies"


def _guard_inputs(ctx: mh.RunContext) -> None:
    """A study that is switched on and lacks a value only the user can give is refused before the solve."""
    from .merchant import check_price_input

    try:
        if (cfg := ctx.options.get("merchantConfig") or {}).get("enabled"):
            check_price_input(cfg)
        if (cfg := ctx.options.get("bidStrategyConfig") or {}).get("enabled"):
            if str(cfg.get("mode") or "fixed") == "optimal":
                required(cfg.get("maxMarkup"), "The highest markup to try", "Results > Bidding > Bid strategy (bidStrategyConfig.maxMarkup)")
            else:
                required(cfg.get("markup"), "The markup", "Results > Bidding > Bid strategy (bidStrategyConfig.markup)")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _guard_merchant(ctx: mh.RunContext) -> None:
    # Merchant mode is a price taker on the prices of the run (or on a stated series), so any run with one price per hour and bus will do.
    refuse_with_core_modes(ctx, bool((ctx.options.get("merchantConfig") or {}).get("enabled", False)),
                            "Merchant (price-taker) analysis", works_with=("rolling horizon", "security-constrained", "sampled-block"))


def _guard_bid(ctx: mh.RunContext) -> None:
    # Bid-strategy re-clears the full market with modified offers, so the first solve must be one it can repeat.
    refuse_with_core_modes(ctx, bool((ctx.options.get("bidStrategyConfig") or {}).get("enabled", False)),
                            "Bid-strategy simulation", works_with=("sampled-block",))


def _bid_with_carbon_curve(ctx: mh.RunContext) -> None:
    """Strategic bidding re-solves a scratch copy that carries the carbon price in ``marginal_cost``, which a
    piecewise curve would ignore (the MGA half of this rule stays with the MGA core path)."""
    emission_charges = use("emission_charges.package")

    if not emission_charges.is_charged(ctx.network):
        return
    if bool((ctx.options.get("bidStrategyConfig") or {}).get("enabled", False)) and \
            ctx.network.components["generators"].has_piecewise("marginal_cost"):
        raise HTTPException(
            status_code=400,
            detail="A carbon price (or another charge on emissions) with a piecewise marginal_cost curve cannot be combined with MGA or strategic "
                   "bidding: those studies re-solve a copy with the price in marginal_cost, which a curve ignores.",
        )


def _merchant(ctx: mh.RunContext) -> dict[str, Any]:
    cfg = ctx.options.get("merchantConfig") or {}
    if not bool(cfg.get("enabled", False)):
        return {"merchant": None}
    from .merchant import build_merchant

    return {"merchant": build_merchant(
        ctx.network,
        ctx.model,
        owner=str(cfg.get("owner", "") or ""),
        owner_column=ctx.owner_column,
        price_source=str(cfg.get("priceSource", "lmp") or "lmp"),
        flat_price=number(cfg["flatPrice"]) if is_given(cfg.get("flatPrice")) else None,
        price_series=cfg.get("priceSeries") or None,
        run_notes=ctx.notes,
        currency=ctx.currency,
        solver_options=ctx.solver_options or {},
        io_api=ctx.io_api,
    )}


def _bid_strategy(ctx: mh.RunContext) -> dict[str, Any]:
    """Raise one owner's offers by a markup, re-clear the market, compare profit with the price-taker baseline."""
    cfg = ctx.options.get("bidStrategyConfig") or {}
    mode = str(cfg.get("mode", "fixed") or "fixed")
    if not bool(cfg.get("enabled", False)) or mode == "optimal":
        return {"bidStrategy": None}
    from .bid_strategy import build_bid_strategy

    return {"bidStrategy": build_bid_strategy(
        ctx.network,
        ctx.model,
        owner=str(cfg.get("owner", "") or ""),
        owner_column=ctx.owner_column,
        markup_type=str(cfg.get("markupType", "percent") or "percent"),
        markup=number(cfg.get("markup")),
        currency=ctx.currency,
        run_notes=ctx.notes,
        solver_options=ctx.solver_options or {},
        io_api=ctx.io_api,
    )}


def _optimal_bid(ctx: mh.RunContext) -> dict[str, Any]:
    """Sweep the markup for the profit-maximising bid."""
    cfg = ctx.options.get("bidStrategyConfig") or {}
    mode = str(cfg.get("mode", "fixed") or "fixed")
    if not bool(cfg.get("enabled", False)) or mode != "optimal":
        return {"optimalBid": None}
    from .optimal_bid import DEFAULT_STEPS, build_optimal_bid

    return {"optimalBid": build_optimal_bid(
        ctx.network,
        ctx.model,
        owner=str(cfg.get("owner", "") or ""),
        owner_column=ctx.owner_column,
        markup_type=str(cfg.get("markupType", "percent") or "percent"),
        max_markup=number(cfg.get("maxMarkup")),
        steps=int(number(cfg.get("steps"), DEFAULT_STEPS)),
        max_steps=limits.of_run(ctx.options, "limitBidSteps"),
        min_markup=number(cfg.get("minMarkup")),
        currency=ctx.currency,
        solver_options=ctx.solver_options or {},
        io_api=ctx.io_api,
    )}


mh.register("guard", "merchant", _guard_merchant, module=MODULE, order=10)
mh.register("guard", "bid-strategy", _guard_bid, module=MODULE, order=20)
mh.register("guard", "bidding-inputs", _guard_inputs, module=MODULE, order=21)
mh.register("build_step", "bid-carbon-curve", _bid_with_carbon_curve, module=MODULE, order=100)
mh.register("study", "merchant", _merchant, module=MODULE, order=100, payload_keys=("merchant",))
mh.register("study", "bid-strategy", _bid_strategy, module=MODULE, order=110, payload_keys=("bidStrategy",))
mh.register("study", "optimal-bid", _optimal_bid, module=MODULE, order=111, payload_keys=("optimalBid",))
