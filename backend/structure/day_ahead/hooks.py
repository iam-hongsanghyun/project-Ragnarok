"""Module hooks of day-ahead and real-time runs (see :mod:`backend.app.hook_registry.module_hooks`)."""
from __future__ import annotations

from typing import Any

from fastapi import HTTPException

from backend.app.hook_registry import module_hooks as mh
from backend.market.reserves.hooks import STATE_SOLVED
from backend.structure.stages.chain import settings as chain_settings
from backend.run.queue.progress import solve_progress
from backend.run.engine import day_ahead
from backend.app.outages import samples as outages

from . import results

MODULE = "day_ahead"
KEY = "dayAhead"


def _prepare(ctx: mh.RunContext) -> None:
    """The two stages of this run. A forecast that cannot be read is a 400."""
    cfg = day_ahead.parse(ctx.options.get(day_ahead.OPTION_KEY))
    if not cfg.enabled:
        return
    try:
        runner = day_ahead.Runner(
            ctx.network, ctx.model, cfg, outage_sample=ctx.options.get(outages.OPTION_KEY), reserve=ctx.state.get(STATE_SOLVED),
            price_cap_share=chain_settings.of_run(ctx.options).price_cap_share, on_solves=solve_progress.set_solve_count,
            inputs=ctx.state.get(day_ahead.STATE_INPUTS), keep=ctx.state.get(day_ahead.STATE_KEEP),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    ctx.state[day_ahead.STATE_RUNNER], ctx.state[day_ahead.STATE_KEY] = runner, runner.out


def _results(ctx: mh.RunContext) -> dict[str, Any]:
    out = ctx.state.get(day_ahead.STATE_KEY)
    if out is None:
        return {}
    found = results.build(ctx.network, out, ctx.options.get("reserveConfig") or {}, ctx.state.get(STATE_SOLVED), ctx.state.get(day_ahead.STATE_COSTS) or [])
    if found is None:
        return {}
    ctx.notes.extend(results.notes(found, ctx.currency))
    return {KEY: found}


# After the reserves: the runner needs what they keep of each solve.
mh.register("constraints", "day-ahead", _prepare, module=MODULE, order=95)
mh.register("post_solve", "day-ahead-results", _results, module=MODULE, order=95, payload_keys=(KEY,))
