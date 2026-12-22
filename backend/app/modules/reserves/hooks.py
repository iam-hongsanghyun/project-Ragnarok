"""Operating-reserves module hooks (see :mod:`backend.app.core.hook_registry.module_hooks`)."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import HTTPException

from backend.app.core.hook_registry import module_hooks as mh

from .products import STATE_PROVIDERS
from .reserves import (
    SolvedReserve,
    apply_reserve_constraints,
    extract_reserve_results,
    infeasible_hint,
    objective_terms,
    validate_reserve_config,
)

MODULE = "reserves"
STATE_SOLVED = "reserveSolved"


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


def _objective_terms(ctx: mh.RunContext) -> dict[str, Any]:
    """Shortfall penalty and holding cost for the cost breakdown: n.statistics sees neither."""
    solved = ctx.state.get(STATE_SOLVED)
    if solved is not None:
        ctx.objective_terms += objective_terms(ctx.network, ctx.options.get("reserveConfig") or {}, solved)
    return {}


def _hint(ctx: mh.RunContext) -> str | None:
    return infeasible_hint(ctx.options.get("reserveConfig"))


def _results(ctx: mh.RunContext) -> dict[str, Any]:
    # None-safe when reserves were not enabled or nothing was solved (the derive-from-outputs path never re-solves).
    return {"reserve": extract_reserve_results(ctx.network, ctx.options.get("reserveConfig") or {}, ctx.state.get(STATE_SOLVED), ctx.model)}


# Added after the custom constraints so it sees their final dispatch/capacity variables.
mh.register("constraints", "reserves", _prepare, module=MODULE, order=40)
mh.register("post_solve", "reserves", _objective_terms, module=MODULE, order=40)
mh.register("hint", "reserves", _hint, module=MODULE, order=40)
mh.register("study", "reserves", _results, module=MODULE, order=900, payload_keys=("reserve",))
