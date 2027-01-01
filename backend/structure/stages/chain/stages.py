"""The coarse stages: LT chooses capacities, MT makes the plans (``RAGNAROK_ChainPaths``) a rolling run follows.

Each is one solve of the whole run window, an ordinary run submitted with ``options.chainStage = {"kind": "invest"}`` (LT) or
``{"kind": "dispatch"}`` (MT). The submit hook :func:`prepare` rewrites
the run's own copy of the model; the project's workbook is not touched:

* the snapshots become block means of ``stepHours``, with their weights (PyPSA's resample);
* unit commitment is left out (``off``) or solved as an LP (``relaxed``), so that every limit has a price;
* rolling is switched off, and studies that only read a result are skipped.

With the setting ``inflowScenarios``, an MT run also solves the inflow scenarios of the project, one after the other, and its plan is their mean
(:mod:`backend.structure.stages.chain.water_values`). ``chainStage.inflow`` lists them; the inflows are in the run's model (:mod:`.inflow_scenarios`).

With ``sddp``, the same solves give the problem of every scenario, and SDDP finds from them what water is worth when the next inflow is not known
(:mod:`backend.structure.stages.chain.sddp_model`). ``chainStage.sddp`` has where the stages end and the numbers of the method.

With ``state`` in ``chainStage`` the run covers the rest of a rolling run, from the state it has reached (:mod:`.mt_update`).

LT leaves every capacity free that the model leaves free (:mod:`.adequacy_loop` may ask for firm capacity, ``firm``), and ignores maintenance that has no dates yet; :mod:`.capacities` keeps what it
chose. After MT :func:`make_plan` stores the plan with the run, as ``result.chainPlan``. Writing it into the project is a separate
step of the user (:func:`backend.structure.stages.chain.plans.apply_rows`).
"""
from __future__ import annotations

import math
from typing import Any

import pandas as pd
from fastapi import HTTPException

from backend.app.hook_registry import module_hooks as mh
from backend.app.hook_registry.table import use
from backend.market.policy.limits import period_budgets
from backend.structure.stages.chain import handoff, periods, sddp, sddp_model, water_cuts, water_values
from backend.structure.stages.chain import settings as chain_settings
from backend.structure.stages.chain.paths import SHEET, STATE_PLAN_MAKERS, STORAGE, Settings, storage_unit

from . import capacities, figures, inflow_scenarios, pathway
from .capacities import is_on

app_state = use("project_settings.app_state")
control_panel = use("control_panel.package")
retirement = use("retirement_app.config")
carrier_output_cap = use("limits.carrier_output_cap")
investment_periods = use("limits.investment_periods")
MODULE_SERIES_SHEETS = use("session.MODULE_SERIES_SHEETS")
solve_progress = use("progress.solve_progress")
temporal_cluster = use("time.temporal_cluster")
slice_model = use("reduction.slice_model")
time_units = use("network_engine.time_units")
parse_snapshot_labels = use("network_engine.parse_snapshot_labels")
run_times = use("network_engine.run_times")
component_sheets = use("engine.component_sheets")
input_static_attributes = use("engine.input_static_attributes")
_energy_stores = use("engine._energy_stores")
fixed_windows = use("engine.fixed_windows")
make_noncyclic = use("engine.make_noncyclic")
month_windows = use("engine.month_windows")
parse_rolling_config = use("engine.parse_rolling_config")
resolve_rolling = use("engine.resolve_rolling")
required_inputs = use("required_inputs.package")
shedding_names = use("utils.shedding_names")
maintenance = use("outages_app.maintenance")

OPTION_KEY = "chainStage"
PAYLOAD_KEY = "chainPlan"
KIND = "dispatch"
#: ``RunContext.state`` key: what solves another run from inside this one.
_SOLVE = "chain_mt_solve_other"
INVEST = "invest"
_EPS = 1e-9

#: Run modes that solve something else than the year once; a plan cannot be read from them.
_REFUSED = {
    "pathwayConfig": "multi-year pathway", "stochasticConfig": "stochastic", "samplingConfig": "sampled blocks",
    "securityConstrainedConfig": "security-constrained (N-1)", "powerFlowConfig": "power flow", "marketSimConfig": "market simulation",
    "contingencyConfig": "contingency", "mgaConfig": "MGA", "procurementConfig": "procurement of a site", "procurementGridConfig": "the grid run of a price loop",
}
#: Studies on a finished result. A coarse MT result is not what they are for.
_SKIPPED = (
    "outageMcConfig", "correlatedSamplingConfig", "elccConfig", "convergenceConfig", "lmpDecompositionConfig", "merchantConfig",
    "bidStrategyConfig", "assetSwapConfig", "essConfig", "ppaConfig",
)
#: Ways to solve in parts. A coarse stage solves its window once.
_WHOLE = {"rollingConfig": "rolling windows", "dayAheadConfig": "day-ahead and real time", "twoStage": "two stages (commitment, then dispatch)"}
#: What a coarse stage leaves out.
NOT_COARSE = (*_SKIPPED, *_WHOLE)
_COMMITMENT = ("committable", "p_min_pu", "ramp_limit_start_up", "ramp_limit_shut_down", "min_up_time", "min_down_time", "up_time_before", "down_time_before")


def of(options: dict[str, Any] | None) -> dict[str, Any] | None:
    """The prepared MT stage of a run's options, or ``None`` for any other run."""
    stage = (options or {}).get(OPTION_KEY)
    return stage if isinstance(stage, dict) and stage.get("kind") == KIND else None


def invests(options: dict[str, Any] | None) -> bool:
    """Whether this run is an LT stage."""
    stage = (options or {}).get(OPTION_KEY)
    return isinstance(stage, dict) and stage.get("kind") == INVEST


def _bad(detail: str) -> HTTPException:
    return HTTPException(status_code=400, detail=f"Chain stage: {detail}")


def _names(model: dict[str, Any], sheet: str, flag: str) -> list[str]:
    return [str(r.get("name")) for r in model.get(sheet) or [] if isinstance(r, dict) and is_on(r.get(flag))]


def check(model: dict[str, Any], options: dict[str, Any], *, places_maintenance: bool = False, sizes: bool = False) -> None:
    """A 400 when no plan can be made from this model and these options. ``places_maintenance``: PASA gives the dates first.
    ``sizes``: LT chooses the capacities first; only LT can solve a multi-year pathway."""
    if options.get("backend") not in (None, "", "pypsa"):
        raise _bad("needs the PyPSA backend.")
    modes = [label for key, label in _REFUSED.items() if not (sizes and key == "pathwayConfig") and is_on((options.get(key) or {}).get("enabled"))]
    if modes:
        raise _bad(f"cannot be made in {', '.join(modes)} mode. Switch it off for this run.")
    free = [f"{sheet} {name}" for sheet, name in capacities.free(model)]
    if free and not sizes:
        raise _bad(f"capacities must be fixed, as in the rolling run that follows the plan. Extendable: {', '.join(free[:4])}"
                   + (f" (+{len(free) - 4} more)" if len(free) > 4 else "") + ". Use a chain with LT, which chooses them first.")
    if free and is_on((options.get("iterativeExpansion") or {}).get("enabled")):
        raise _bad("iterative transmission expansion changes line impedances, which do not pass to the next stage. Switch it off for this run.")
    out = [] if places_maintenance else maintenance.needs(model)
    if out:
        raise _bad(f"maintenance is still to be placed for {', '.join(out[:4])}. Use Place maintenance on the Chain tab, or a chain with PASA.")


def _window_hours(options: dict[str, Any], step: float) -> float:
    """Length of the longest ST window with its look-ahead, as the run settings state it (h); 0 when they state none: no window then keeps a limit by itself, and each one gets a plan."""
    raw = options.get("rollingConfig") or {}
    if str(raw.get("window") or "").lower() == "month":
        return 24.0 * (31 + float(raw.get("lookaheadDays") or 0.0))
    if raw.get("horizonHours") not in (None, ""):
        return float(raw["horizonHours"])
    return float(raw.get("horizonSnapshots") or 0) * step


def check_sddp(model: dict[str, Any]) -> None:
    """A 400 when the water of this model has no future cost SDDP can find."""
    _, cyclic = make_noncyclic(model)
    if cyclic:
        raise _bad("SDDP (inflowScenarios = sddp) needs storage that does not have to end where it starts, because each stage only knows the level it starts from. Cyclic: "
                   + ", ".join(f"{c['sheet']} {c['name']}" for c in cyclic) + ". Use Make non-cyclic for rolling (Forge -> Operations).")
    squared = [
        f"{sheet} {r.get('name')}" for sheet in component_sheets() for r in model.get(sheet) or []
        if isinstance(r, dict) and r.get("marginal_cost_quadratic") not in (None, "") and abs(float(r["marginal_cost_quadratic"])) > 0
    ]
    if squared:
        raise _bad(f"SDDP (inflowScenarios = sddp) needs linear costs, but marginal_cost_quadratic is set for {', '.join(squared[:4])}"
                   + (f" (+{len(squared) - 4} more)" if len(squared) > 4 else "") + ". Set it to 0, or use inflowScenarios = on.")


def _borders(
    s: Settings, options: dict[str, Any], run: pd.DatetimeIndex, step: float, blocks: pd.DatetimeIndex, end: pd.Timestamp, *, again: bool,
) -> list[tuple[pd.Timestamp, bool]]:
    """Where one stage ends and the next begins: ``(instant, whether it lies inside a stage)``, each the start of a block of MT.

    A stage ends every ``sddpStageHours`` from the start of the run and, with ``sddpWindowEnds``, where a window of ST ends. ``again``: MT is made again during ST; the rest
    of the run may then be shorter than a stage, and the end of the coming window is used in any case.
    """
    length = pd.Timedelta(hours=s.sddp_stage_hours)
    ends = [run[0] + k * length for k in range(1, math.ceil((end - run[0]) / length))]

    def snapped(times: list[pd.Timestamp]) -> set[pd.Timestamp]:
        at = blocks.searchsorted(pd.DatetimeIndex(times), side="left") if times else []
        return {blocks[i] for i in at if 0 < i < len(blocks)}

    whole, windows = snapped(ends), set()
    if s.sddp_window_ends == "on" or (again and not whole):
        try:
            required_inputs.check("rollingConfig", options.get("rollingConfig") or {})
        except ValueError as exc:
            raise _bad(f"a stage of SDDP ends where a window of ST ends (sddpWindowEnds). {exc}") from None
        rolling = resolve_rolling(parse_rolling_config(options.get("rollingConfig")), step)
        found = month_windows(run, rolling.lookahead_snapshots) if rolling.window_mode == "month" else fixed_windows(len(run), rolling.horizon_snapshots, rolling.overlap_snapshots)
        windows = snapped([run[e] for *_, e in found if e < len(run)])
    if not whole and not windows:
        raise _bad(f"the run is not longer than one stage of SDDP ({s.sddp_stage_hours:g} h), so there is no later stage to value water for. Shorten sddpStageHours or run a longer window.")
    return [(t, t not in whole) for t in sorted(whole | windows)]


def sddp_size(model: dict[str, Any], options: dict[str, Any], s: Settings) -> dict[str, int] | None:
    """How many stages and inflow outcomes SDDP would solve; ``None`` without it. In a pathway: those of the first period."""
    if s.inflow_scenarios != "sddp":
        return None
    found = periods.of(options)
    if found:
        model, options = periods.with_period_column(model, options)
        model, options = {**model, "snapshots": periods.snapshots_of(model, found[0].period)}, {**options, "snapshotStart": 0, "snapshotEnd": None, "snapshotCount": None}
    run = run_times(model, options)
    if len(run) < 2:
        return None
    step = float(pd.Series(run[1:] - run[:-1]).median() / pd.Timedelta(hours=1))
    blocks = run if s.step_hours <= step + _EPS else pd.DatetimeIndex(pd.Series(0, index=run).resample(f"{round(s.step_hours * 60)}min").first().index)
    borders = _borders(s, options, run, step, blocks, run[-1] + (run[-1] - run[-2]), again=False)
    return {"stages": len(borders) + 1, "outcomes": len(inflow_scenarios.read(model))}


def _sddp_option(s: Settings, borders: list[tuple[pd.Timestamp, bool]]) -> dict[str, Any]:
    return {
        "borders": [t.isoformat() for t, _ in borders], "inside": [inside for _, inside in borders], "stageHours": s.sddp_stage_hours, "windowEnds": s.sddp_window_ends == "on",
        "persistence": s.sddp_persistence,
        "options": {"samples": int(s.sddp_samples), "iterations": int(s.sddp_iterations), "stable": int(s.sddp_stable), "tolerance": s.sddp_tolerance_pct / 100,
                    "simulations": int(s.sddp_simulations), "confidence": s.sddp_confidence_pct / 100, "seed": int(s.sddp_seed), "penalty": s.sddp_penalty},
    }


def _instants(rows: list[dict[str, Any]]) -> pd.DatetimeIndex:
    return pd.DatetimeIndex(parse_snapshot_labels([str(r["snapshot"]) for r in rows])).unique().sort_values()


def _means(rows: list[dict[str, Any]], blocks: pd.DatetimeIndex, run: pd.DatetimeIndex) -> list[dict[str, Any]]:
    """Rows of a wide hourly sheet as means over ``blocks``, from the hours in ``run``. A block with a blank hour stays blank."""
    frame = pd.DataFrame(rows)
    frame.index = pd.DatetimeIndex(parse_snapshot_labels(frame.pop("snapshot").astype(str).tolist()))
    frame = frame.apply(pd.to_numeric).loc[lambda f: f.index.isin(run)]
    means = frame.groupby(blocks[blocks.searchsorted(frame.index, side="right") - 1]).mean(skipna=False)
    return [{"snapshot": str(t), **{c: None if math.isnan(v) else float(v) for c, v in row.items()}} for t, row in means.iterrows()]


def _own_columns(model: dict[str, Any], source: dict[str, Any]) -> dict[str, Any]:
    """``model`` with the columns of ``source`` that PyPSA does not know (``reserve_max_pu``, ``fuel`` ...); its slice and resample drop them."""
    out = dict(model)
    for sheet in component_sheets():
        known = input_static_attributes(sheet) | {"name"}
        own = {
            str(r.get("name")): extra for r in source.get(sheet) or []
            if isinstance(r, dict) and (extra := {k: v for k, v in r.items() if k not in known})
        }
        if own and model.get(sheet):
            out[sheet] = [{**own.get(str(r.get("name")), {}), **r} for r in model[sheet]]
    return out


def _block_means(model: dict[str, Any], run: pd.DatetimeIndex, fine: dict[str, Any]) -> dict[str, Any]:
    """The modules' own hourly sheets (fuel prices, output caps) on the snapshots of ``model``; PyPSA's resample knows only its own.
    A block with a blank hour stays blank: no cap in that hour means none for the block. An output limit that states its investment period is
    read on the snapshots of that period. ``fine``: the model before the resample."""
    out = dict(model)
    # Investment periods may use the same dates; a module's sheet without a period then holds for each of them.
    blocks = _instants(model["snapshots"])
    for sheet in MODULE_SERIES_SHEETS:
        rows = out.get(sheet)
        if not rows:
            continue
        stated = {int(float(r["period"])) for r in rows if r.get("period") not in (None, "")} if sheet in carrier_output_cap.SHEETS else set()
        if not stated:
            out[sheet] = _means(rows, blocks, run)
            continue
        out[sheet] = [
            {**r, "period": p} for p in sorted(stated) if (own := periods.snapshots_of(model, p))
            for r in _means(periods.rows_of(rows, p), _instants(own), _instants(periods.snapshots_of(fine, p)))
        ]
    return out


def run_window(options: dict[str, Any], snapshots: int) -> tuple[int, int]:
    """First and last (exclusive) of the ``snapshots`` rows that the run covers. A 400 when a coarse stage has fewer than two to work with."""
    if periods.of(options):  # a pathway run always covers all its snapshots
        first, last = 0, snapshots
    else:
        first = int(options.get("snapshotStart") or 0)
        last = int(options.get("snapshotEnd") or (first + int(options["snapshotCount"]) if options.get("snapshotCount") else snapshots))
        last = min(last, snapshots)
    if last - first < 2:
        raise _bad("the run window needs at least two snapshots.")
    return first, last


def prepare(data: dict[str, Any]) -> dict[str, Any]:
    """Submit hook: turn the run into the LT or MT stage when ``options.chainStage`` asks for it."""
    options = dict(data.get("options") or {})
    raw = options.get(OPTION_KEY)
    if not raw:
        return data
    if not isinstance(raw, dict) or raw.get("kind") not in (KIND, INVEST):
        raise _bad(f"options.{OPTION_KEY}.kind must be {KIND!r} or {INVEST!r}.")
    if strange := use("required_inputs.unknown_names_in")(OPTION_KEY, raw):  # this hook writes the option anew, so a wrong name would be gone
        raise _bad(" ".join(strange))
    lt = raw["kind"] == INVEST
    if raw.get("stepHours"):  # already prepared: a stored run submitted again
        return data
    whole = data.get("model") or {}
    model = {k: v for k, v in whole.items() if k not in (SHEET, water_cuts.SHEET, inflow_scenarios.SHEET, inflow_scenarios.SERIES)}
    labels = [str(r.get("snapshot")) for r in model.get("snapshots") or []]
    try:
        times = pd.DatetimeIndex(parse_snapshot_labels(labels))
    except (ValueError, TypeError):
        raise _bad("the snapshots must be dates and times.") from None
    rows = model.get(app_state.SHEET)
    project = chain_settings.stored(app_state.from_rows(rows)) if isinstance(rows, list) else {}
    s = chain_settings.to_settings(project | chain_settings.clean(options.get(chain_settings.OPTION_KEY) or {}))
    years = bool(periods.of(options))
    said: list[str] = []
    if lt:
        if years:
            model, options = periods.with_period_column(periods.for_lt(model, carry_storage=s.carry_storage == "on"), options)
            model = investment_periods.state_periods(model, [p.period for p in periods.of(options)])
            times = pd.DatetimeIndex(parse_snapshot_labels([str(r.get("snapshot")) for r in model["snapshots"]]))
        elif not capacities.free(model) and not retirement.is_on(options):
            raise _bad("no asset is extendable and no unit may retire, so LT has nothing to choose.")
        waiting = maintenance.needs(model)
        model = _without_undated_maintenance(model)
        if waiting:
            said.append(f"Maintenance without dates is not in this LT run: {', '.join(waiting)}. With PASA in the chain it gets its dates on the capacities chosen here.")
    check(model, options, sizes=lt)
    step_hours, commitment = (s.lt_step_hours, s.lt_commitment) if lt else (s.step_hours, s.commitment)

    first, last = run_window(options, len(times))
    if first > 0 or last < len(times):
        model = _own_columns(slice_model(model, start=first, end=last)["model"], model)
    run = times[first:last]
    step = pathway.step_hours(model, options) if years else float(pd.Series(run[1:] - run[:-1]).median() / pd.Timedelta(hours=1))
    end = run[-1] + (run[-1] - run[-2])
    window = _window_hours(options, step)
    fine_step, future = step, not lt and s.inflow_scenarios == "sddp"
    if future:
        check_sddp(model)

    if commitment == "off":
        rules = [
            control_panel.Rule(id=f"chain-{sheet}", component=sheet, attributes=_COMMITMENT, column="name", values=tuple(names), on=False)
            for sheet in time_units.COMPONENTS if (names := _names(model, sheet, "committable"))
        ]
        model, _ = control_panel.apply_rules(model, rules)
    else:
        options["forceLp"] = True
    if step_hours > step + _EPS:
        fine = model
        model = time_units.loosen(model, step_hours / step)
        model = temporal_cluster(model, method="resample", offset=f"{round(step_hours * 60)}min",
                                 options={"pathwayConfig": options["pathwayConfig"]} if years else None)["model"]
        model = _own_columns(_block_means(model, run, fine), fine)
        step = step_hours
    inflow = None
    if not lt and s.inflow_scenarios != "off":
        seen_to = (raw.get("state") or {}).get("seenTo")
        inflow, frames = inflow_scenarios.resolve(whole, run, _instants(model["snapshots"]), None if seen_to is None else pd.Timestamp(seen_to))
        model = {**model, inflow_scenarios.SERIES: inflow_scenarios.to_rows(frames, [str(r["snapshot"]) for r in model["snapshots"]])}
    borders = _borders(s, options, run, fine_step, _instants(model["snapshots"]), end, again=bool(raw.get("state"))) if future else []
    skipped = [key for key in _SKIPPED if is_on((options.get(key) or {}).get("enabled"))]
    modes = [label for key, label in _WHOLE.items() if is_on((options.get(key) or {}).get("enabled"))]
    if modes or skipped:
        said.append("This run solves the whole window at once, so what the run settings ask for is not done in it: " + ", ".join([*modes, *skipped]) + ".")
    for key in (*skipped, *_WHOLE):
        options[key] = {**(options.get(key) or {}), "enabled": False}
    count = len(model["snapshots"])
    options.update({
        "snapshotStart": 0, "snapshotEnd": count, "snapshotCount": count, "runLabel": f"LT capacities ({step:g} h)" if lt else f"MT plan ({step:g} h)",
        OPTION_KEY: {
            "kind": raw["kind"], "stepHours": step, "commitment": commitment, "minStorageHours": s.min_storage_hours, "windowHours": window,
            "runStart": run[0].isoformat(), "runEnd": end.isoformat(), "skipped": skipped, "said": said,
            "unusedLimit": s.unused_limit, "negativeWaterValues": s.negative_water_values, "splitLimits": s.split_limits,
            "cascades": s.cascade_plans == "on" or future, **({"inflow": inflow} if inflow else {}), **({"sddp": _sddp_option(s, borders)} if future else {}),
            **({"firm": raw["firm"]} if lt and raw.get("firm") else {}), **({"state": raw["state"]} if raw.get("state") else {}),
        },
    })
    return {**data, "model": model, "options": options}


def _without_undated_maintenance(model: dict[str, Any]) -> dict[str, Any]:
    """Nothing is out in LT but what has dates: PASA places the rest on the capacities LT chooses."""
    waiting = set(maintenance.needs(model))
    return {
        **model, **{
            s: [{**r, "maintainable": False} if isinstance(r, dict) and f"{s} {r.get('name')}" in waiting else r for r in model[s]]
            for s in time_units.COMPONENTS if model.get(s)
        },
    } if waiting else model


def make_plan(ctx: mh.RunContext) -> dict[str, Any]:
    """Post-solve hook of an MT run: every limit and long storage as plan rows, with their prices; with inflow scenarios, the mean over them."""
    stage, n = of(ctx.options), ctx.network
    if stage is None or n is None:
        return {}
    rows, left_out, spare = _plan_rows(ctx, stage)
    if stage.get("scenario"):  # one of the scenarios, solved from inside the MT run
        return {PAYLOAD_KEY: {"rows": rows, "spare": spare, "leftOut": left_out, **({"lp": _lp(ctx.network)} if stage.get("sddp") else {})}}
    more: dict[str, Any] = {}
    if stage.get("inflow"):
        own = _lp(n) if stage.get("sddp") else None  # before the scenarios are solved: a problem that is not linear stops here
        rows, left_out, more["water"], lps = _over_scenarios(ctx, stage, water_values.Solved(0.0, rows, spare), left_out)
        if own is not None:
            rows, more["cuts"], more["sddp"] = _future_cost(ctx, stage, rows, more["water"], {inflow_scenarios.MODEL: own, **lps})
    ctx.notes.extend(stage.get("said") or [])
    plans = len({(r["kind"], r["name"]) for r in rows})
    ctx.notes.append(
        f"MT plan: {plans} plan(s) made from this run ({stage['stepHours']:g} h steps, unit commitment {stage['commitment']}). "
        "They are stored with the run; apply them on the Chain tab."
    )
    return {PAYLOAD_KEY: {**stage, "rows": rows, "leftOut": left_out, **more}}


def _over_scenarios(
    ctx: mh.RunContext, stage: dict[str, Any], own: water_values.Solved, left_out: list[str],
) -> tuple[list[dict[str, Any]], list[str], dict[str, Any], dict[str, sddp_model.Read]]:
    """Solve MT for each inflow scenario: ``(mean plans, what gets none, the water values, the LP of each scenario for SDDP)``. ``own``: this run, with the inflow of the model.

    A scenario with the inflow of the model or of another one is not solved again. One without a solution ends the run: a mean without the driest
    year would be too low.
    """
    listed, run = stage["inflow"], ctx.state.get(_SOLVE)
    if run is None:
        raise HTTPException(status_code=400, detail="Inflow scenarios: this run cannot solve another one.")
    solved, figures_of = {inflow_scenarios.MODEL: own}, {}
    lps: dict[str, sddp_model.Read] = {}
    todo = [s["name"] for s in listed if s["sameAs"] is None]
    without = {t.split(": ", 1)[0]: t for t in left_out}  # the reason of the first scenario that has one
    for i, name in enumerate(todo, start=1):
        options = {**ctx.options, OPTION_KEY: {**{k: v for k, v in stage.items() if k != "inflow"}, "scenario": name}}
        try:
            with solve_progress.aside(f"inflow scenario {i} of {len(todo)}"):
                result = run(inflow_scenarios.model_of(ctx.model or {}, name), ctx.scenario, options)
        except Exception as exc:
            raise HTTPException(status_code=getattr(exc, "status_code", 500), detail=f"MT, inflow scenario '{name}': {getattr(exc, 'detail', None) or exc}") from exc
        made = result[PAYLOAD_KEY]
        solved[name] = water_values.Solved(0.0, made["rows"], made["spare"])
        if "lp" in made:
            lps[name] = made["lp"]
        figures_of[name] = figures.of_result(result)
        without = {t.split(": ", 1)[0]: t for t in made["leftOut"]} | without
    for s in listed:
        solved[s["name"] if s["sameAs"] is None else s["sameAs"]].probability += s["probability"]
    used = [s for s in solved.values() if s.probability > 0]
    rows = water_values.expected(used)
    planned = {name for _, name in water_values.by_plan(rows)}
    without = {name: t for name, t in without.items() if name not in planned}
    names = [str(x) for x in (*ctx.network.storage_units.index, *ctx.network.stores.index)]
    place = {id(s): i for i, s in enumerate(used)}
    table = water_values.table(used, names)
    for storage in table:
        of_each = [place[id(solved[s["name"] if s["sameAs"] is None else s["sameAs"]])] for s in listed]
        storage.update({k: [storage[k][i] for i in of_each] for k in ("scenarios", "levels")})
        storage["reason"] = without[storage["name"]].split(": ", 1)[1] if storage["name"] in without else None
    scenarios = [{**s, **figures_of.get(s["name"] if s["sameAs"] is None else s["sameAs"], {})} for s in listed]
    ctx.notes.append(
        f"MT was solved for {len(todo)} inflow scenario(s) besides the inflow of the model. The {'plans of limits' if stage.get('sddp') else 'plans'} are the mean over: "
        + ", ".join(f"{s['name']} ({s['probability']:.4g})" for s in listed) + ". The other results of this run are those with the inflow of the model."
    )
    return rows, list(without.values()), {"scenarios": scenarios, "storages": table}, lps


def _lp(n: Any) -> sddp_model.Read:
    try:
        return sddp_model.read(n)
    except sddp.SddpError as exc:
        raise HTTPException(status_code=400, detail=f"MT, SDDP: {exc}") from exc


def _future_cost(
    ctx: mh.RunContext, stage: dict[str, Any], rows: list[dict[str, Any]], water: dict[str, Any], lps: dict[str, sddp_model.Read],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """SDDP over the scenarios MT has solved: ``(plans, rows of the cuts, report)``. Storages get their plan from it; the plans of limits stay."""
    given = stage["sddp"]
    chance: dict[str, float] = {}
    for s in stage["inflow"]:  # scenarios with the same inflow are one outcome
        name = s["name"] if s["sameAs"] is None else s["sameAs"]
        chance[name] = chance.get(name, 0.0) + s["probability"]
    called = {s["sameAs"] if s["sameAs"] is not None else s["name"]: s["name"] for s in reversed(stage["inflow"])}
    follow = list(dict.fromkeys(r["name"] for r in rows if r["kind"] == STORAGE))
    without = {s["name"]: s["reason"] for s in water["storages"] if s["name"] not in follow}
    solve_progress.detail("SDDP")
    try:
        found = sddp_model.solve(
            ctx.network, [(called[k], p, lps[k]) for k, p in chance.items()], follow, without, [pd.Timestamp(t) for t in given["borders"]], given["inside"],
            stay=given["persistence"], negative=stage.get("negativeWaterValues") or "zero", options=sddp.Options(**given["options"]), start=pd.Timestamp(stage["runStart"]), end=pd.Timestamp(stage["runEnd"]),
            progress=lambda i, bound: solve_progress.detail(f"SDDP iteration {i}, lower bound {bound:,.6g}"),
        )
    except sddp.SddpError as exc:
        raise HTTPException(status_code=400, detail=f"MT, SDDP: {exc}") from exc
    finally:
        solve_progress.detail("")
    report = {k: v for k, v in given.items() if k not in ("borders", "inside")} | found.report
    ctx.notes.append(
        f"SDDP: {report['stages']} stages, {len(chance)} inflow outcome(s), {report['iterations']} iteration(s) in {report['seconds']:g} s, "
        f"{'converged' if report['status'] == 'converged' else 'stopped at the most iterations before it converged'}. Expected cost at least {report['bound']:,.6g}; "
        f"simulated {report['mean']:,.6g}" + ("" if report["exact"] else f" ± {report['halfWidth']:,.6g} ({100 * report['confidence']:g} %)")
        + f". ST gets {report['cuts']} cuts for {', '.join(follow) or 'no storage'}."
    )
    if lows := [f"{s['name']} (down to {s['lowest']:,.6g})" for s in report["storages"] if s.get("lowest", 0.0) < -1e-6]:
        ctx.notes.append("SDDP: stored water is worth less than nothing on some paths for " + ", ".join(lows)
                         + ("." if stage.get("negativeWaterValues") == "keep" else ". The plan has 0 there; the setting negativeWaterValues = keep keeps them."))
    if report["missed"] > figures.NOISE * max(1.0, abs(report["mean"])):
        ctx.notes.append("SDDP: some simulated paths could not start a stage from the level they had and paid the penalty for it. Raise sddpPenalty or the iterations, "
                         "or switch load shedding on.")
    return [r for r in rows if r["kind"] != STORAGE] + found.rows, found.cuts, report


def _plan_rows(ctx: mh.RunContext, stage: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str], list[dict[str, Any]]]:
    """``(rows of the plans, what gets none and why, rows of the storages that get none but have a value of water)`` of one solved MT."""
    n = ctx.network
    start, end = pd.Timestamp(stage["runStart"]), pd.Timestamp(stage["runEnd"])
    rows: list[dict[str, Any]] = []
    spare: list[dict[str, Any]] = []
    left_out: list[str] = []
    shed = set(shedding_names(n.generators))
    budgets: dict[str, period_budgets.Budget] = ctx.state.get(period_budgets.STATE_BUDGETS) or {}
    names = [b.name for b in budgets.values()]
    for constraint, b in budgets.items():
        lo, hi = max(b.start or start, start), min(b.end or end, end)
        if (hi - lo) / pd.Timedelta(hours=1) <= stage["windowHours"] and (b.start is not None or b.end is not None):
            left_out.append(f"{b.name}: its period fits into one rolling window, which keeps the limit by itself")
        elif b.component == "Generator" and b.generators and set(b.generators) <= shed:
            left_out.append(f"{b.name}: a limit on load shedding is not planned")
        elif names.count(b.name) > 1:
            left_out.append(f"{b.name}: {names.count(b.name)} limits have this name. Give each its own")
        elif constraint not in n.model.constraints:
            left_out.append(f"{b.name}: it limits nothing in this model")
        else:
            rows += handoff.limit_path_rows(
                n, b.name, period_budgets.budget_factors(n, b), b.value, float(n.model.constraints[constraint].dual),
                sense=b.sense, component=b.component, unit=b.unit, start=lo, end=hi,
                unused=stage.get("unusedLimit") or "hours",
            )
    for maker in ctx.state.get(STATE_PLAN_MAKERS) or []:
        made, without = maker(stage)
        rows += made
        left_out += without
    negative = stage.get("negativeWaterValues") or "zero"
    lows: list[str] = []
    for name in [*n.storage_units.index, *n.stores.index]:
        reason, has_value = _short_storage(n, name, float(stage["minStorageHours"]), cascades=bool(stage.get("cascades")))
        if reason:
            left_out.append(f"{name}: {reason}")
        if reason is None or (has_value and (stage.get("inflow") or stage.get("scenario"))):
            (spare if reason else rows).extend(handoff.storage_path_rows(n, name, start=start, end=end, unit=storage_unit(n, name), negative=negative))
            if (low := handoff.below_zero(n, name)) and not (stage.get("sddp") and not reason):
                lows.append(f"{name} (down to {low:,.6g})")
    if lows:
        ctx.notes.append("MT plan: stored energy is worth less than nothing at some times for " + ", ".join(lows)
                         + (". The plan keeps these values (negativeWaterValues)." if negative == "keep" else ". The plan has 0 there; the setting negativeWaterValues = keep keeps them."))
    return rows, left_out, spare


def _keep_solver(ctx: mh.RunContext) -> None:
    """Constraints hook: the inflow scenarios are solved after this run, where the context no longer has what solves another one."""
    if (of(ctx.options) or {}).get("inflow"):
        ctx.state[_SOLVE] = ctx.solve_other


def _short_storage(n: Any, name: str, min_hours: float, *, cascades: bool) -> tuple[str | None, bool]:
    """``(why a storage gets no level plan or None, whether its value can be read)``. Energy over power: ``max_hours`` of a storage unit; for a store,
    its size over its highest output in this run. ``cascades``: reservoirs of a cascade get one too."""
    unit = name in n.storage_units.index
    if unit and name in n.stores.index:
        return "a storage unit and a store have this name. Rename one", False
    row = (n.storage_units if unit else n.stores).loc[name]
    if not bool(row.get("active", True)):
        return "not active", False
    if not unit and name.startswith("drstore_") and f"drlink_{name.removeprefix('drstore_')}" in n.links.index:  # the pair of a load that moves; its level is counted another way in a rolling run (component/demand/flexible/flex_windows.py)
        return "moves a load in time and is not a storage. State a period (per) for how often it closes", False
    if not unit and name not in _energy_stores(n).index:
        if float(row["e_nom"]) <= 0:
            return "no capacity", False
        reason = ("holds water, not energy, so a price per MWh does not fit. Its end volume is set on the hydro cascade; "
                  "the setting cascadePlans gives it a plan with a price per 1000 m3")
        return None if cascades else reason, True
    if unit:
        inflow = n.storage_units_t.inflow
        if (float(inflow[name].sum()) if name in inflow.columns else float(row["inflow"])) > 0:
            return None, True
        if float(row["p_nom"]) <= 0:
            return "no capacity", False
        hours = float(row["max_hours"])
    else:
        if float(row["e_nom"]) <= 0:
            return "no capacity", False
        peak = float(n.stores_t.p[name].max())
        hours = math.inf if peak <= _EPS else float(row["e_nom"]) / peak
    return None if hours >= min_hours else f"holds {hours:.3g} h, less than the {min_hours:g} h set for a level plan", True


# After every other change to the run's model (scenario overrides, control panel, ...).
mh.register("submit", "chain-mt-stage", prepare, module="chain", order=95)
mh.register("constraints", "chain-mt-scenarios", _keep_solver, module="chain", order=6)
mh.register("post_solve", "chain-mt-plan", make_plan, module="chain", order=91, payload_keys=(PAYLOAD_KEY,))
