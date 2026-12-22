"""The coarse stages: LT chooses capacities, MT makes the plans (``RAGNAROK_ChainPaths``) a rolling run follows.

Each is one solve of the whole run window, an ordinary run submitted with ``options.chainStage = {"kind": "invest"}`` (LT) or
``{"kind": "dispatch"}`` (MT). The submit hook :func:`prepare` rewrites
the run's own copy of the model; the project's workbook is not touched:

* the snapshots become block means of ``stepHours``, with their weights (PyPSA's resample);
* unit commitment is left out (``off``) or solved as an LP (``relaxed``), so that every limit has a price;
* rolling is switched off, and studies that only read a result are skipped.

With ``state`` in ``chainStage`` the run covers the rest of a rolling run, from the state it has reached (:mod:`.mt_update`).

LT leaves every capacity free that the model leaves free (:mod:`.adequacy_loop` may ask for firm capacity, ``firm``), and ignores maintenance that has no dates yet; :mod:`.capacities` keeps what it
chose. After MT :func:`make_plan` stores the plan with the run, as ``result.chainPlan``. Writing it into the project is a separate
step of the user (:func:`backend.app.run.chain.plans.apply_rows`).
"""
from __future__ import annotations

import math
from typing import Any

import pandas as pd
from fastapi import HTTPException

from backend.app.core.settings import app_state
from backend.app.modules import control_panel
from backend.app.core.hook_registry import module_hooks as mh
from backend.app.modules.constraints import (
    carrier_output_cap,
    investment_periods,
    period_budgets,
)
from backend.app.core.session.timeseries import MODULE_SERIES_SHEETS
from backend.pypsa import network_ops
from backend.pypsa.chain import handoff, periods
from backend.pypsa.chain.paths import SHEET, STATE_PLAN_MAKERS
from backend.pypsa.network import time_units
from backend.pypsa.network.snapshots import parse_snapshot_labels
from backend.pypsa.pypsa_schema import component_sheets, input_static_attributes
from backend.pypsa.rolling import WINDOW_SNAPSHOTS, _energy_stores
from backend.pypsa.utils.shedding import shedding_names

from . import capacities, maintenance, pathway
from . import settings as chain_settings
from .capacities import is_on

OPTION_KEY = "chainStage"
PAYLOAD_KEY = "chainPlan"
KIND = "dispatch"
INVEST = "invest"
_EPS = 1e-9

#: Run modes that solve something else than the year once; a plan cannot be read from them.
_REFUSED = {
    "pathwayConfig": "multi-year pathway", "stochasticConfig": "stochastic", "samplingConfig": "sampled blocks",
    "securityConstrainedConfig": "security-constrained (N-1)", "powerFlowConfig": "power flow", "marketSimConfig": "market simulation",
    "contingencyConfig": "contingency", "mgaConfig": "MGA",
}
#: Studies on a finished result. A coarse MT result is not what they are for.
_SKIPPED = (
    "outageMcConfig", "correlatedSamplingConfig", "elccConfig", "convergenceConfig", "lmpDecompositionConfig", "merchantConfig",
    "bidStrategyConfig", "assetSwapConfig", "essConfig", "ppaConfig",
)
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
    """Length of the longest ST window with its look-ahead, as the run settings state it (h)."""
    raw = options.get("rollingConfig") or {}
    if str(raw.get("window") or "").lower() == "month":
        return 24.0 * (31 + float(raw.get("lookaheadDays") or 0.0))
    if raw.get("horizonHours") not in (None, ""):
        return float(raw["horizonHours"])
    return float(raw.get("horizonSnapshots") or WINDOW_SNAPSHOTS) * step


def loosen(model: dict[str, Any], k: float) -> dict[str, Any]:
    r"""Ramp limits and minimum times typed per snapshot, for snapshots ``k`` times as long.

    $$ \rho' = \min(1, k\rho), \quad \rho'_{su} = \min(1, \rho_{su} + (k-1)\rho), \quad T' = \lfloor T/k \rfloor $$
    ASCII: ramp = min(1, k*ramp); start/shut ramp = min(1, start + (k-1)*ramp); times = floor(T/k).

    :math:`\rho`: ramp per snapshot (share of p_nom; 1 when none is stated), :math:`\rho_{su}`: start-up or shut-down ramp,
    :math:`T`: up / down time (snapshots). Two block means cannot differ by more than this, so no plan that is possible on
    the short steps is lost. Values in ``RAGNAROK_TimeUnits`` are in hours and are converted at build time.
    """
    out = dict(model)
    partner = {"ramp_limit_start_up": "ramp_limit_up", "ramp_limit_shut_down": "ramp_limit_down"}

    def number(value: Any) -> float | None:
        try:
            v = float(value)
        except (TypeError, ValueError):
            return None
        return None if math.isnan(v) else v

    for sheet in time_units.COMPONENTS:
        rows = out.get(sheet)
        if not rows:
            continue
        new = []
        for row in rows:
            old, row = row, dict(row)
            for attr in time_units.RAMP_ATTRS:
                v = number(old.get(attr))
                if v is not None:
                    per_step = number(old.get(partner[attr])) if attr in partner else None
                    row[attr] = min(1.0, v + (k - 1) * (1.0 if per_step is None else per_step) if attr in partner else v * k)
            for attr in time_units.TIME_ATTRS:
                v = number(old.get(attr))
                if v:
                    # A unit that was on (or off) before the run stays so.
                    row[attr] = max(math.floor(v / k + _EPS), 1 if attr.endswith("_before") else 0)
            new.append(row)
        out[sheet] = new
        for attr in ("ramp_limit_up", "ramp_limit_down"):
            series = f"{sheet}-{attr}"
            if out.get(series):
                out[series] = [
                    {c: v if c == "snapshot" or number(v) is None else min(1.0, number(v) * k) for c, v in r.items()} for r in out[series]
                ]
    return out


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


def prepare(data: dict[str, Any]) -> dict[str, Any]:
    """Submit hook: turn the run into the LT or MT stage when ``options.chainStage`` asks for it."""
    options = dict(data.get("options") or {})
    raw = options.get(OPTION_KEY)
    if not raw:
        return data
    if not isinstance(raw, dict) or raw.get("kind") not in (KIND, INVEST):
        raise _bad(f"options.{OPTION_KEY}.kind must be {KIND!r} or {INVEST!r}.")
    lt = raw["kind"] == INVEST
    if raw.get("stepHours"):  # already prepared: a stored run submitted again
        return data
    model = {k: v for k, v in (data.get("model") or {}).items() if k != SHEET}
    labels = [str(r.get("snapshot")) for r in model.get("snapshots") or []]
    try:
        times = pd.DatetimeIndex(parse_snapshot_labels(labels))
    except (ValueError, TypeError):
        raise _bad("the snapshots must be dates and times.") from None
    rows = model.get(app_state.SHEET)
    project = chain_settings.stored(app_state.from_rows(rows)) if isinstance(rows, list) else {}
    s = chain_settings.to_settings(project | chain_settings.clean(options.get(chain_settings.OPTION_KEY) or {}))
    years = bool(periods.of(options))
    if lt:
        if years:
            model, options = periods.with_period_column(periods.for_lt(model, carry_storage=s.carry_storage == "on"), options)
            model = investment_periods.state_periods(model, [p.period for p in periods.of(options)])
            times = pd.DatetimeIndex(parse_snapshot_labels([str(r.get("snapshot")) for r in model["snapshots"]]))
        elif not capacities.free(model):
            raise _bad("no asset is extendable, so LT has nothing to choose.")
        model = _without_undated_maintenance(model)
    check(model, options, sizes=lt)
    step_hours, commitment = (s.lt_step_hours, s.lt_commitment) if lt else (s.step_hours, s.commitment)

    first = int(options.get("snapshotStart") or 0)
    last = int(options.get("snapshotEnd") or (first + int(options["snapshotCount"]) if options.get("snapshotCount") else len(times)))
    last = min(last, len(times))
    if years:  # a pathway run always covers all its snapshots
        first, last = 0, len(times)
    if last - first < 2:
        raise _bad("the run window needs at least two snapshots.")
    if first > 0 or last < len(times):
        model = _own_columns(network_ops.slice_model(model, start=first, end=last)["model"], model)
    run = times[first:last]
    step = pathway.step_hours(model, options) if years else float(pd.Series(run[1:] - run[:-1]).median() / pd.Timedelta(hours=1))
    end = run[-1] + (run[-1] - run[-2])
    window = _window_hours(options, step)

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
        model = loosen(model, step_hours / step)
        model = network_ops.temporal_cluster(model, method="resample", offset=f"{round(step_hours * 60)}min",
                                             options={"pathwayConfig": options["pathwayConfig"]} if years else None)["model"]
        model = _own_columns(_block_means(model, run, fine), fine)
        step = step_hours
    skipped = [key for key in _SKIPPED if is_on((options.get(key) or {}).get("enabled"))]
    for key in (*skipped, "rollingConfig", "dayAheadConfig", "twoStage"):
        options[key] = {**(options.get(key) or {}), "enabled": False}
    count = len(model["snapshots"])
    options.update({
        "snapshotStart": 0, "snapshotEnd": count, "snapshotCount": count, "runLabel": f"LT capacities ({step:g} h)" if lt else f"MT plan ({step:g} h)",
        OPTION_KEY: {
            "kind": raw["kind"], "stepHours": step, "commitment": commitment, "minStorageHours": s.min_storage_hours, "windowHours": window,
            "runStart": run[0].isoformat(), "runEnd": end.isoformat(), "skipped": skipped,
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
    """Post-solve hook of an MT run: every limit and long storage as plan rows, with their prices."""
    stage, n = of(ctx.options), ctx.network
    if stage is None or n is None:
        return {}
    start, end = pd.Timestamp(stage["runStart"]), pd.Timestamp(stage["runEnd"])
    rows: list[dict[str, Any]] = []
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
            )
    for maker in ctx.state.get(STATE_PLAN_MAKERS) or []:
        made, without = maker(stage)
        rows += made
        left_out += without
    for name in [*n.storage_units.index, *n.stores.index]:
        reason = _short_storage(n, name, float(stage["minStorageHours"]))
        if reason:
            left_out.append(f"{name}: {reason}")
        else:
            rows += handoff.storage_path_rows(n, name, start=start, end=end)
    plans = len({(r["kind"], r["name"]) for r in rows})
    ctx.notes.append(
        f"MT plan: {plans} plan(s) made from this run ({stage['stepHours']:g} h steps, unit commitment {stage['commitment']}). "
        "They are stored with the run; apply them on the Chain tab."
    )
    return {PAYLOAD_KEY: {**stage, "rows": rows, "leftOut": left_out}}


def _short_storage(n: Any, name: str, min_hours: float) -> str | None:
    """Why a storage gets no level plan, or ``None``. Energy over power: ``max_hours`` of a storage unit; for a store, its size
    over its highest output in this run."""
    unit = name in n.storage_units.index
    if unit and name in n.stores.index:
        return "a storage unit and a store have this name. Rename one"
    row = (n.storage_units if unit else n.stores).loc[name]
    if not bool(row.get("active", True)):
        return "not active"
    if not unit and name.startswith("drstore_"):  # its level is counted another way in a rolling run (modules/demand_response/flex_windows.py)
        return "moves a load in time and is not a storage. State a period (per) for how often it closes"
    if not unit and name not in _energy_stores(n).index:
        return "holds water, not energy, so a price per MWh does not fit. Its end volume is set on the hydro cascade"
    if unit:
        inflow = n.storage_units_t.inflow
        if (float(inflow[name].sum()) if name in inflow.columns else float(row["inflow"])) > 0:
            return None
        if float(row["p_nom"]) <= 0:
            return "no capacity"
        hours = float(row["max_hours"])
    else:
        if float(row["e_nom"]) <= 0:
            return "no capacity"
        peak = float(n.stores_t.p[name].max())
        hours = math.inf if peak <= _EPS else float(row["e_nom"]) / peak
    return None if hours >= min_hours else f"holds {hours:.3g} h, less than the {min_hours:g} h set for a level plan"


# After every other change to the run's model (scenario overrides, control panel, ...).
mh.register("submit", "chain-mt-stage", prepare, module="chain", order=95)
mh.register("post_solve", "chain-mt-plan", make_plan, module="chain", order=91, payload_keys=(PAYLOAD_KEY,))
