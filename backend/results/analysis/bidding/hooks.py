"""Hooks of the bidding studies: merchant, bid strategy, optimal bid (see :mod:`backend.app.hook_registry.module_hooks`).

Each study reads the solved network; the base solution is never mutated.
"""
from __future__ import annotations

from typing import Any

from fastapi import HTTPException

from backend.app.hook_registry import module_hooks as mh
from backend.app.hook_registry.table import use

from .merchant import refuse_unknown_owner
from .options import OPTIONS
from .run_setting import SETTINGS

Study = use("hook_registry.Study")
Inputs = use("hook_registry.Inputs")
required_inputs = use("required_inputs.package")
is_given = use("required_inputs.is_given")
refuse_with_core_modes = use("hook_registry.refuse_with_core_modes")
limits = use("project_settings.limits")
number = use("utils.number")

MODULE = "market-studies"


def _guard_inputs(ctx: mh.RunContext) -> None:
    """A study that is switched on and lacks a value only the user can give is refused before the solve."""
    try:
        for block in ("merchantConfig", "bidStrategyConfig"):
            if (cfg := ctx.options.get(block) or {}).get("enabled"):
                required_inputs.check(block, cfg)
                sheets = ("generators", "storage_units", "stores") if block == "merchantConfig" else ("generators",)
                refuse_unknown_owner(ctx.model or {}, cfg.get("owner"), ctx.owner_column, sheets, required_inputs.input_of(block, "owner").where)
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


def _refuse_price_series(options: dict[str, Any], count: int) -> None:
    """A price of the user's own has one value for each of the ``count`` snapshots of the run (``ValueError``)."""
    cfg = options.get("merchantConfig") or {}
    given = cfg.get("priceSeries") if cfg.get("enabled") and cfg.get("priceSource") == "series" else None
    if given and len(given) != count:
        where = required_inputs.input_of("merchantConfig", "priceSeries").where
        raise ValueError(f"The price series of the merchant study has {len(given)} values and the run {count} snapshots. Correct it in {where}.")


def _price_series_of_the_window(ctx: mh.RunContext) -> None:
    """Before the run is built, where the rows and the window of the run say how many snapshots it has."""
    of_years_or_draws = any(part is not None and part.enabled for part in (ctx.pathway, ctx.sampling))  # None: a run built for the market simulation
    if of_years_or_draws or not (ctx.model or {}).get("snapshots"):
        return
    rows, start = len(ctx.model["snapshots"]), int(number(ctx.options.get("snapshotStart")))
    stated = [ctx.options.get(k) for k in ("snapshotCount", "snapshotEnd")]
    end = start + int(number(stated[0])) if is_given(stated[0]) else int(number(stated[1])) if is_given(stated[1]) else rows
    _refuse_price_series(ctx.options, min(rows, end) - start)


def _price_series_as_built(ctx: mh.RunContext) -> None:
    try:
        _refuse_price_series(ctx.options, len(ctx.network.snapshots))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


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
        price_source=str(cfg.get("priceSource") or ""),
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


mh.register("option_choices", "bidding", lambda: OPTIONS, module=MODULE)  # the worker, which has no queue, knows the fields too
mh.register("guard", "merchant", _guard_merchant, module=MODULE, order=10)
mh.register("guard", "bid-strategy", _guard_bid, module=MODULE, order=20)
mh.register("guard", "bidding-inputs", _guard_inputs, module=MODULE, order=21)
mh.register("build_step", "bid-carbon-curve", _bid_with_carbon_curve, module=MODULE, order=100)
mh.register("guard", "merchant-price-series", _price_series_of_the_window, module=MODULE, order=22)
mh.register("build_step", "merchant-price-series", _price_series_as_built, module=MODULE, order=101)
mh.register("study", "merchant", _merchant, module=MODULE, order=100, payload_keys=("merchant",))
mh.register("study", "bid-strategy", _bid_strategy, module=MODULE, order=110, payload_keys=("bidStrategy",))
mh.register("study", "optimal-bid", _optimal_bid, module=MODULE, order=111, payload_keys=("optimalBid",))
mh.register("run_choice", "bidding", lambda: [
    mh.RunChoice("merchant", "add", "Merchant (price-taker)", "What one owner earns at the prices of the run.",
                 place="Results > Bidding > Merchant (price-taker)", item="merchant", option="merchantConfig"),
    mh.RunChoice("bid-strategy", "add", "Bid strategy (market power)", "What an owner gains by offering above cost.",
                 place="Results > Bidding > Bid strategy (market power)", item="bidding", option="bidStrategyConfig"),
], module=MODULE, order=140)
mh.register("run_setting", "bidding", lambda: SETTINGS, module=MODULE)
mh.register("inputs", "bidding", lambda: [
    Inputs("bidding", limits={
        "limitBidSteps": ("Bid sweep steps", "steps", "Most markups the optimal-bid sweep solves; a longer sweep is cut to this and the result says so."),
    }),
], module=MODULE)
mh.register("study_index", "merchant", lambda: [
    Study("merchant", "Merchant revenue of one owner's fleet", ("merchant",), option="merchantConfig",
          enable="options.merchantConfig={enabled: true, owner, priceSource: lmp | series, priceSeries, flatPrice (with series: the price where the series has none)}. owner and priceSource"
                 " are required: no price is assumed."),
    Study("bid-strategy", "Bid strategy: a fixed mark-up over marginal cost", ("bidStrategy",), option="bidStrategyConfig",
          enable="options.bidStrategyConfig={enabled: true, mode: 'fixed', owner, markupType, markup}; markup is required."),
    Study("optimal-bid", "Optimal bid: best mark-up of one owner against the market", ("optimalBid",), option="bidStrategyConfig",
          enable="options.bidStrategyConfig={enabled: true, mode: 'optimal', owner, maxMarkup, steps}; maxMarkup is required."),
], module=MODULE)
