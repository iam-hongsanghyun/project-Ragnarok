"""Line-expansion module hooks (see :mod:`backend.app.hook_registry.module_hooks`)."""
from __future__ import annotations

from typing import Any

from backend.app.hook_registry import module_hooks as mh
from backend.network.expansion.iterative_expansion import run_iterative_expansion

MODULE = "line-expansion"


def _rounds(ctx: mh.RunContext, solve_kwargs: dict[str, Any]) -> tuple[str, str, str] | None:
    if not ctx.oo.iterative_expansion:
        return None
    return run_iterative_expansion(ctx.network, ctx.oo, **{k: v for k, v in solve_kwargs.items() if k != "multi_investment_periods"})


mh.register("solve_loop", "iterative-expansion", _rounds, module=MODULE, order=10)
