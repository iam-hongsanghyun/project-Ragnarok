"""Operating-reserves module hooks (see :mod:`backend.app.hook_registry.module_hooks`)."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import HTTPException

from backend.app.hook_registry import module_hooks as mh
from backend.app.hook_registry.table import use

from . import products, regions, reserves
from .products import STATE_PROVIDERS
from .reserves import (
    SolvedReserve,
    apply_reserve_constraints,
    extract_reserve_results,
    infeasible_hint,
    objective_terms,
    unknown_carriers,
    validate_reserve_config,
)
from .run_setting import SETTINGS

Study = use("hook_registry.Study")
Inputs = use("hook_registry.Inputs")

MODULE = "reserves"
STATE_SOLVED = "reserveSolved"
PAYLOAD_KEY = "reserve"


def refuse_reserve(reserve_cfg: dict[str, Any], stochastic: Any) -> None:
    """Raise ``HTTPException(400)`` for a reserve block a run cannot honour: a bad rule, or stochastic scenarios.

    Used by the run (:func:`_prepare`) and by the run settings when the block is written into a project."""
    if not bool(reserve_cfg.get("enabled")):
        return
    if stochastic is not None and stochastic.enabled:
        # Stochastic (set_scenarios) adds a `scenario` dimension to Generator-p, which the reserve builder
        # can't key its variable/constraints against. Refuse explicitly rather than silently dropping reserve.
        raise HTTPException(
            status_code=400,
            detail="Operating-reserve co-optimization cannot be combined with stochastic scenarios.",
        )

    try:  # a reserve rule that cannot be honoured as written stops the run (a bad plan is a 400)
        validate_reserve_config(reserve_cfg)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


def _guard_model(ctx: mh.RunContext) -> None:
    """Names that the model does not have (a carrier with a forecast error, a region), and electric buses with loads or units but without a region, before
    anything is built; and what :func:`refuse_reserve` says."""
    cfg = ctx.options.get("reserveConfig") or {}
    refuse_reserve(cfg, ctx.stochastic)
    if not cfg.get("enabled") or not (ctx.model or {}).get("buses"):
        return
    for product in products.of(cfg):
        if unknown := unknown_carriers(product.cfg, ctx.model or {}):
            raise HTTPException(status_code=400, detail=f"Reserve product {product.name}: no generator has the carrier {', '.join(unknown)} of reserveConfig.carrierErrors. "
                                                        "Correct the name, or remove the row (Market > Reserves > Operating reserve).")
        if regions.stated(product.cfg):
            try:
                regions.check_model(product.cfg, ctx.model or {})
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=f"Reserve product {product.name}: {exc}") from None


def _prepare(ctx: mh.RunContext) -> Callable[[Any, Any], None] | None:
    reserve_cfg: dict[str, Any] = ctx.options.get("reserveConfig") or {}
    if not bool(reserve_cfg.get("enabled")):
        return None
    refuse_reserve(reserve_cfg, ctx.stochastic)

    solved = ctx.state[STATE_SOLVED] = SolvedReserve()

    def contribute(n: Any, snapshots: Any) -> None:
        try:
            apply_reserve_constraints(n, reserve_cfg, snapshots, ctx.notes, model=ctx.model, solved=solved,
                                      providers_of_others=ctx.state.get(STATE_PROVIDERS))
        except HTTPException:
            raise
        except Exception as exc:  # any cause: a run is never solved without the reserve it was asked to hold
            raise HTTPException(
                status_code=400,
                detail=f"The operating reserve could not be added, so the run was stopped rather than solved without it: {exc}",
            ) from exc

    return contribute


def _after_solve(ctx: mh.RunContext) -> dict[str, Any]:
    """Shortfall penalty and holding cost for the cost breakdown (n.statistics sees neither), and the result block for the company statement."""
    solved = ctx.state.get(STATE_SOLVED)
    if solved is not None:
        ctx.objective_terms += objective_terms(ctx.network, ctx.options.get("reserveConfig") or {}, solved)
        ctx.state[PAYLOAD_KEY] = extract_reserve_results(ctx.network, ctx.options.get("reserveConfig") or {}, solved, ctx.model, ctx.currency)
    return {}


def _hint(ctx: mh.RunContext) -> str | None:
    return infeasible_hint(ctx.options.get("reserveConfig"))


def _results(ctx: mh.RunContext) -> dict[str, Any]:
    # None-safe when reserves were not enabled or nothing was solved (the derive-from-outputs path never re-solves).
    return {PAYLOAD_KEY: ctx.state.get(PAYLOAD_KEY) or extract_reserve_results(ctx.network, ctx.options.get("reserveConfig") or {}, ctx.state.get(STATE_SOLVED), ctx.model, ctx.currency)}


mh.register("guard", "reserves-regions", _guard_model, module=MODULE, order=34)
# Added after the custom constraints so it sees their final dispatch/capacity variables.
mh.register("constraints", "reserves", _prepare, module=MODULE, order=40)
mh.register("post_solve", "reserves", _after_solve, module=MODULE, order=40)
mh.register("hint", "reserves", _hint, module=MODULE, order=40)
mh.register("study", "reserves", _results, module=MODULE, order=900, payload_keys=(PAYLOAD_KEY,))
mh.register("run_choice", "reserves", lambda: [
    mh.RunChoice("reserve", "add", "Operating reserve", "Capacity is held back for reserve, beside the energy.",
                 place="Market > Reserves > Operating reserve", item="reserve", option="reserveConfig"),
], module=MODULE, order=100)
mh.register("run_setting", "reserves", lambda: SETTINGS, module=MODULE)
mh.register("inputs", "reserves", lambda: [
    Inputs("reserve", columns={"generators": (reserves.MIN_LOAD_COLUMN, reserves.MAX_RESERVE_COLUMN), "storage_units": (reserves.MAX_RESERVE_COLUMN,)}),
], module=MODULE)
mh.register("study_index", "reserves", lambda: [
    Study("reserves", "Operating-reserve co-optimisation and reserve price", ("reserve",), option="reserveConfig",
          enable="options.reserveConfig={enabled: true, requirementType, fraction, providers, shortfallPrice, products}. With shortfallPrice the result states the reserve that was missing "
                 "(shortfallMwSeries, shortfallMwh, shortfallHours, shortfallCost). Reserve per unit and hour: get_run_series sheets generators-r and storage_units-r (MW; a unit without a "
                 "column held none). More products, up and down: reserveConfig.products; their results are in products, their hourly reserve in generators-r2, generators-r3, ... "
                 "(products[].series). includeFlexDemand lets flexible demand hold it, each resource only what it can still make up; series generators-r_flex (reductions) and links-r_flex "
                 "(shift, serve, sites), r2_flex, ... for the products. Reserve by region: regionColumn (a column of the buses sheet), regions (what differs by region) and regionSharing "
                 "(MW that others may hold for a region), in reserveConfig or in a product; the result has the sums, and in regions one block per region with requirement, held, "
                 "receivedMwSeries, lentMwSeries, shortfall and price, and in sharing the MW of each pair."),
], module=MODULE)
