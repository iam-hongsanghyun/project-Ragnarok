"""Hooks of the market simulation: its guards and the solve it replaces (see :mod:`backend.app.hook_registry.module_hooks`).

The registry loads the file ``hooks.py`` of a folder, so this one also loads the hooks of the other studies of the folder.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from backend.app.hook_registry import module_hooks as mh
from backend.app.hook_registry.table import use

from . import auction_inputs
from .run_setting import SETTINGS

Study = use("hook_registry.Study")
Inputs = use("hook_registry.Inputs")
keys_of = use("exchange.keys_of")
refuse_with_core_modes = use("hook_registry.refuse_with_core_modes")
day_ahead_config = use("engine.day_ahead_config")

hooks_bidding = use("bidding.hooks")  # (they register themselves; goes when each has a folder of its own)
hooks_contracts = use("contracts_analysis.hooks")  # (they register themselves; goes when each has a folder of its own)
hooks_prices = use("prices.hooks")  # (they register themselves; goes when each has a folder of its own)

MODULE = "market-studies"


def _guard_day_ahead(ctx: mh.RunContext) -> None:
    """Market simulation takes the place of the solve, so there would be no day-ahead and no real time whose results it could read."""
    if (ctx.options.get("marketSimConfig") or {}).get("enabled") and day_ahead_config.parse(ctx.options.get(day_ahead_config.OPTION_KEY)).enabled:
        raise HTTPException(status_code=400, detail=(
            "Market simulation (merit order or auction) clears the hours from the model in place of the solve, so day-ahead and real-time runs would "
            "have no effect on it. Switch off day-ahead and rolling horizon to simulate the market, or switch off market simulation to run both stages."))


def _guard_demand_steps(ctx: mh.RunContext) -> None:
    """A word that no setting knows stops the run. A two-sided market needs a step of the demand curve, and each step its share of the load and its price; an empty one is not read as 0."""
    from . import settings

    cfg = ctx.options.get("marketSimConfig") or {}
    if cfg.get("enabled") and (wrong := settings.problems(cfg)):
        raise HTTPException(status_code=400, detail=f"Market simulation: {'; '.join(wrong)}.")
    if not cfg.get("enabled") or cfg.get("clearingModel") != "twoSided":
        return
    try:
        settings.demand_steps(cfg)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"Market simulation: {exc}.") from None
    for i, step in enumerate(cfg.get("demandBids") or [], start=1):
        missing = [text for key, text in (("fraction", "share of the load"), ("wtp", "willingness to pay")) if step.get(key) in (None, "")]
        if missing:
            raise HTTPException(status_code=400, detail=f"Market simulation: extra demand step {i} has no {' and no '.join(missing)}. Fill it in or remove the step.")


def _guard_strategic(ctx: mh.RunContext) -> None:
    """The search for strategic bids: its company must own a generator and its bounds must be numbers."""
    from . import settings

    cfg = ctx.options.get("marketSimConfig") or {}
    bids = cfg.get("strategic") or {}
    if not cfg.get("enabled") or not bids.get("enabled"):
        return
    try:
        settings.strategic(bids, ctx.model or {}, ctx.owner_column)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


def _guard_auction(ctx: mh.RunContext) -> None:
    """The auction engine: wrong settings or rows, and what it does not combine with, stop the run before anything is built."""
    products = use("reserves.products")
    regions = use("reserves.regions")
    validate_reserve_config = use("reserves.validate_reserve_config")

    from . import auction_inputs
    from .auction import AuctionSettings

    cfg = ctx.options.get("marketSimConfig") or {}
    if not cfg.get("enabled") or cfg.get("engine") != "auction":
        return
    if (cfg.get("strategic") or {}).get("enabled"):
        raise HTTPException(status_code=400, detail="Strategic bidding searches on the merit-order stack and cannot use the auction. Switch one of them off")
    if ctx.pathway is not None and bool(getattr(ctx.pathway, "enabled", False)):
        raise HTTPException(status_code=400, detail="The auction clears the hours of one year and cannot be combined with investment periods")
    refuse_with_core_modes(ctx, True, "The auction")
    reserve_cfg = ctx.options.get("reserveConfig") or {}
    if by_region := [p.name for p in products.of(reserve_cfg) if regions.stated(p.cfg)]:
        raise HTTPException(status_code=400, detail=(
            f"The auction clears each reserve product for the whole system and cannot clear one by region: {', '.join(by_region)}. Clear "
            "reserveConfig.regionColumn of these products, or run the cost optimisation, which holds and prices reserve by region."))
    try:
        validate_reserve_config(reserve_cfg)
        AuctionSettings.parse(cfg.get("auction"))
        auction_inputs.read(ctx.model or {})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _market_sim(ctx: mh.RunContext) -> dict[str, Any] | None:
    market_sim_cfg = ctx.options.get("marketSimConfig") or {}
    if not bool(market_sim_cfg.get("enabled", False)):
        return None
    from .auction_engine import AuctionError
    from .simulation import check_values, run_market_sim_study

    try:
        if ctx.before_solve is not None:  # built only: say now what the simulation would ask for on its way
            check_values(ctx.network, market_sim_cfg, ctx.model, ctx.options.get("reserveConfig"))
        ctx.about_to_solve(is_problem=False)
        return run_market_sim_study(
            ctx.network,
            market_sim_cfg,
            currency=ctx.currency,
            snapshot_count=ctx.snapshot_count,
            snapshot_weight=ctx.snapshot_weight,
            notes=ctx.notes,
            model=ctx.model,
            owner_column=ctx.owner_column,
            reserve_cfg=ctx.options.get("reserveConfig"),
        )
    except AuctionError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


mh.register("guard", "market-sim-day-ahead", _guard_day_ahead, module=MODULE, order=25)
mh.register("guard", "market-demand-steps", _guard_demand_steps, module=MODULE, order=29)
mh.register("guard", "strategic-bids", _guard_strategic, module=MODULE, order=29)
mh.register("guard", "auction", _guard_auction, module=MODULE, order=30)
mh.register("replace_solve", "market-sim", _market_sim, module=MODULE, order=10)
mh.register("run_choice", "market-sim", lambda: [
    mh.RunChoice("clearing", "what", "Market clearing", "The market is cleared from offers, by merit order or by an auction, in place of the optimisation.",
                 place="Market > Rules > Market simulation", item="marketsim", option="marketSimConfig",
                 notes=("The clearing takes the place of the optimisation, so a study that reads the result of an optimisation is not in the result.",),
                 without={"exportLp": "It solves no optimisation problem, so there is no LP file."}),
], module=MODULE, order=30)
mh.register("run_setting", "rules", lambda: SETTINGS, module=MODULE)
mh.register("inputs", "rules", lambda: [
    Inputs("marketsim", sheets=auction_inputs.KEYS),
    Inputs("actorRules", sheets=keys_of("RAGNAROK_SimMarket")),
], module=MODULE)


def _routes() -> list[APIRouter]:
    from . import market_routes, routes

    return [routes.router, market_routes.router]


mh.register("routes", "rules", _routes, module=MODULE)
mh.register("study_index", "market-simulation", lambda: [
    Study("market-simulation", "Market simulation: merit-order stack or auction (zone prices, blocks, reserve, settlement), and strategic bidding", ("marketSimulation", "strategicBidding",), option="marketSimConfig", hook=None,
          enable="options.marketSimConfig={enabled: true, engine: 'stack' | 'auction', ...} (replaces the LP). Auction rows: set_auction_inputs."),
], module=MODULE)
