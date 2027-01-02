"""Module hooks of day-ahead and real-time runs (see :mod:`backend.app.hook_registry.module_hooks`)."""
from __future__ import annotations

from typing import Any

from fastapi import HTTPException

from backend.app.hook_registry import module_hooks as mh
from backend.app.hook_registry.table import use

from . import results
from .run_setting import SETTINGS

Study = use("hook_registry.Study")
Inputs = use("hook_registry.Inputs")
solve_progress = use("progress.solve_progress")
day_ahead = use("engine.day_ahead")
outages = use("outages_app.samples")
PRICE_CAP_SHARE = use("engine.PRICE_CAP_SHARE")
chain_settings = None
with mh.part_may_be_absent():
    chain_settings = use("chain.settings")
STATE_SOLVED = None
with mh.part_may_be_absent():
    STATE_SOLVED = use("reserves.STATE_SOLVED")

MODULE = "day_ahead"
KEY = "dayAhead"


def _guard(ctx: mh.RunContext) -> None:
    """A forecast error of a carrier that no generator has would be left out without a word: a 400."""
    try:
        cfg = day_ahead.parse(ctx.options.get(day_ahead.OPTION_KEY))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    rows = [r for r in (ctx.model or {}).get("generators") or [] if isinstance(r, dict)]
    there = {str(r.get("carrier") or "").strip() for r in rows}
    unknown = [c for c, error in cfg.carrier_error if error > 0 and c not in there]
    if cfg.enabled and rows and unknown:
        raise HTTPException(status_code=400, detail=f"{day_ahead.OPTION_KEY}.carrierErrorPct: no generator has the carrier {', '.join(unknown)}. "
                                                    "Correct the name, or remove the row (Market > Day-ahead > Day-ahead and real time).")


def _prepare(ctx: mh.RunContext) -> None:
    """The two stages of this run. A forecast that cannot be read is a 400."""
    cfg = day_ahead.parse(ctx.options.get(day_ahead.OPTION_KEY))
    if not cfg.enabled:
        return
    try:
        runner = day_ahead.Runner(
            ctx.network, ctx.model, cfg, outage_sample=ctx.options.get(outages.OPTION_KEY), reserve=ctx.state.get(STATE_SOLVED),
            price_cap_share=PRICE_CAP_SHARE if chain_settings is None else chain_settings.of_run(ctx.options).price_cap_share, on_solves=solve_progress.set_solve_count,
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


mh.register("guard", "day-ahead-carriers", _guard, module=MODULE, order=35)
# After the reserves: the runner needs what they keep of each solve.
mh.register("constraints", "day-ahead", _prepare, module=MODULE, order=95)
mh.register("post_solve", "day-ahead-results", _results, module=MODULE, order=95, payload_keys=(KEY,))
mh.register("run_choice", "day-ahead", lambda: [
    mh.RunChoice("day-ahead", "how", "Day-ahead and real time", "Each window of a rolling run is decided twice: the day before, and again in real time.",
                 place="Market > Day-ahead > Day-ahead and real time", item="dayAhead", option="dayAheadConfig"),
], module=MODULE, order=40)
mh.register("run_setting", "day-ahead", lambda: SETTINGS, module=MODULE)
mh.register("inputs", "day-ahead", lambda: [
    Inputs("dayAhead", series=(day_ahead.LOAD_SHEET, day_ahead.AVAILABILITY_SHEET),
           series_of={day_ahead.LOAD_SHEET: "loads", day_ahead.AVAILABILITY_SHEET: "generators"},
           columns={sheet: (day_ahead.SLOW_COLUMN,) for sheet in ("generators", "links", "processes")}),
], module=MODULE)
mh.register("study_index", "day-ahead", lambda: [
    Study("day-ahead", "Day-ahead plan against real time: cost, redispatch, two-stage settlement", ("dayAhead",), option="dayAheadConfig", hook="day-ahead-results",
          enable="options.dayAheadConfig={enabled: true, loadErrorPct, windErrorPct, solarErrorPct, intervalHours, lookaheadHours, slowMinUpHours, reserveHeldPct} together with "
                 "options.rollingConfig (one window = one day-ahead decision). Forecasts of your own: the sheets RAGNAROK_ForecastLoad (MW per load) and RAGNAROK_ForecastAvailability "
                 "(share of capacity per generator), one row per snapshot. All other results of the run are those of real time. missedLimits lists limits that a wrong forecast made "
                 "impossible to keep. Not together with marketSimConfig."),
], module=MODULE)
