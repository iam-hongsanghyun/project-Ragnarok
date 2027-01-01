from __future__ import annotations

import functools
import logging
import math
import time
from collections import defaultdict
from collections.abc import Callable
from typing import Any

import numpy as np
import pandas as pd
from fastapi import HTTPException

from backend.app.hook_registry.table import use

from ..progress import Progress
from ..rolling import WindowFailure
from .commitment import build_commitment, build_maintenance
from .cost_breakdown import MIN_TERM, other_operating_costs
from .dispatch import (
    build_curtailment_series,
    build_dispatch_series,
    build_price_emissions_series,
    build_storage_series,
    build_storage_soc_series,
    carrier_supply_mwh,
    curtailment_mw_by_generator,
    electricity_bus_scope,
    electricity_dispatch_by_carrier,
    electricity_dispatch_by_unit,
    electricity_flags,
    is_electricity,
    metric_definitions,
    system_average_price,
    system_price_series,
    unit_dispatch_energy,
    weighted_mean,
)
from .energy_balance import build_energy_balance
from .expansion import expansion_results_and_cost
from .full_outputs import build_full_outputs
from .market import (
    build_applied_constraints,
    build_co2_shadow,
    build_generator_economics,
    build_merit_order,
    commitment_cost_by_component,
    installed_capacity_series,
)
from .mga import build_mga
from .mga import check as check_mga
from .pathway_periods import (
    capacity_by_period,
    is_pathway,
)
from .pathway_periods import (
    period_objective_weights as period_objective_weights,
)
from .pathway_periods import (
    periods as pathway_periods,
)
from .pathway_periods import (
    snapshot_active_mask as snapshot_active_mask,
)
from .stat_metrics import generator_operating_cost
from .statistics import build_statistics
from .summaries import _month_window_summaries, _pathway_period_summaries, _rolling_window_summaries, emissions_text

with_full_rating = use("engine.with_full_rating")
run_currency = use("utils.currency")
carrier_color = use("engine.carrier_color")
day_ahead = use("engine.day_ahead")
build_network = use("network_engine.build_network")
build_piecewise_results = use("network_engine.build_piecewise_results")
read_run_modes = use("engine.read_run_modes")
mga_slack = use("engine.mga_slack")
refuse_mode_combinations = use("engine.refuse_mode_combinations")
refuse_unreadable_options = use("engine.refuse_unreadable_options")
auto_terminal_penalty = use("engine.auto_terminal_penalty")
windows_of = use("engine.rolling_windows")
optimize_windows = use("engine.optimize_windows")
STATE_BEFORE_WINDOW = use("engine.STATE_BEFORE_WINDOW")
resolve_rolling = use("engine.resolve_rolling")
rolling_cyclic_problem = use("engine.rolling_cyclic_problem")
rolling_maintenance_problem = use("engine.rolling_maintenance_problem")
terminal_soc_hook = use("engine.terminal_soc_hook")
terminal_soc_targets = use("engine.terminal_soc_targets")
SILENT = use("engine.SILENT")
STAGE_BUILDING = use("engine.STAGE_BUILDING")
STAGE_RESULTS = use("engine.STAGE_RESULTS")
sample_block_indices = use("engine.sample_block_indices")
emission_charges = use("emission_charges.package")
growth = use("expansion_app.growth")
engine_hooks = use("hook_registry.engine_hooks")
module_hooks = use("hook_registry.module_hooks")
run_limits = use("project_settings.limits")
run_settings = use("project_settings.run_settings")
carrier_emission_factors = use("emission_charges.carrier_emission_factors")
emission_totals_by_carrier = use("emission_charges.emission_totals_by_carrier")
weighted_sum = use("utils.weighted_sum")
extract_ramp_results = use("network_engine.extract_ramp_results")
step_hours = use("network_engine.step_hours")
backstop_names = use("utils.backstop_names")
is_shedding = use("utils.is_shedding")
shedding_mask = use("utils.shedding_mask")
shedding_names = use("utils.shedding_names")
tz_highs = use("engine.tz_highs")
FixedLimits = use("engine.FixedLimits")
apply_risk_preference = use("engine.apply_risk_preference")
build_branch_outages = use("engine.build_branch_outages")
crossover_note = use("engine.crossover_note")
highs_run_crossover = use("engine.highs_run_crossover")
iis_text = use("engine.iis_text")
merge_solver_options = use("engine.merge_solver_options")
parse_optimise_options = use("engine.parse_optimise_options")

# Solve-phase timing and notes are logged here. With the run worker no longer
# redirecting file descriptors, these INFO lines stream to the launching
# terminal alongside HiGHS' own verbose output.
_log = logging.getLogger("pypsa.solver")


def _sanitize_nonfinite(value: Any) -> Any:
    """Replace NaN / ±inf floats with ``None`` (recursively) so the payload is valid JSON.

    Strict JSON has no NaN or Infinity, and the API serialises with
    ``allow_nan=False``; a single non-finite cell (an unpriced snapshot, a
    zero-capacity ratio) would otherwise turn a whole solved run into a 500.
    """
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {k: _sanitize_nonfinite(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_sanitize_nonfinite(v) for v in value]
    return value


def _coerce_solve_status(result: Any) -> tuple[str, str]:
    """Normalize PyPSA optimise() return into (status, condition).

    PyPSA's modern optimise path returns a 2-tuple ``(status, condition)`` where
    condition is 'optimal' on success. Older / SCLOPF paths sometimes return
    the network or None; treat those as 'ok'/'optimal' since they would have
    raised on failure.
    """
    if isinstance(result, tuple) and len(result) >= 2:
        status = str(result[0]) if result[0] is not None else "unknown"
        condition = str(result[1]) if result[1] is not None else "unknown"
        return status, condition
    return "ok", "optimal"


def _solve_rejected(status: str, condition: str, *, strict: bool) -> bool:
    """Whether a finished solve must be rejected, per the acceptance setting.

    ``condition='optimal'`` always passes. In **strict** mode nothing else
    does — the user wants vertex-optimal solutions with exact duals only.
    In **lenient** mode (the default) a solve also passes when linopy accepted
    and parsed the solution (status ok/warning) and the condition is not a
    definite failure: interior-point methods (IPM/HiPO/PDLP) often finish
    without crossover, so HiGHS emits no 'optimal' termination string and the
    condition reads 'unknown' even though the solution is valid.
    """
    if condition == "optimal":
        return False
    if strict:
        return True
    if condition in ("infeasible", "unbounded", "infeasible_or_unbounded"):
        return True
    return status.lower() not in ("ok", "warning")


# A snapshot is under-supplied when total supply covers less than this share of
# its load (plus a 1 MW absolute floor for tiny test systems). A valid LP point
# always has generation + discharge >= load in every snapshot — the balance is
# gen + discharge = load + link losses + charging — so a true solution never
# sits below 100% minus solver tolerance. 1% keeps a huge margin above HiGHS'
# feasibility tolerances while catching the failure this gate exists for: an
# interior-point run without crossover handing back a not-actually-solved point
# where dispatch is a fraction of load (0.1–1% of demand "served" was observed
# on a reduced 5-bus full-year model) yet linopy reports status='ok'.
# Both numbers are settings of the project (Settings > Thresholds).
threshold = use("project_settings.threshold_of_run")


def _bus_deficit(network: Any) -> pd.Series:
    r"""MW per snapshot that no bus can account for, from the recorded flows of every component.

    Algorithm:
        $$ d_t = \sum_b \max\left(0,\ \sum_l D_{l,t} - \sum_i s_i\,p_{i,t} + \sum_k f_{k,b,t}\right) $$
        ASCII: d[t] = sum over buses of max(0, load - sum(sign * p) + sum of what branches take out of the bus)

        :math:`D`: load at the bus (MW, times minus its ``sign``), :math:`p`: output of generators, storage units and stores there (MW),
        :math:`s`: their ``sign``, :math:`f`: what a line, transformer, link or process draws from the bus (MW, ``p0``, ``p1`` ...; below 0 where it delivers).

    A solved point has 0 at every bus, whatever the conversion on the way: a heat pump delivers more than it draws.
    """
    snaps, columns = network.snapshots, network.buses.index
    out = np.zeros((len(columns), len(snaps)))

    def book(buses: pd.Series, flows: pd.DataFrame, factor: pd.Series | float) -> None:
        names = pd.Index(buses.astype(str))
        if isinstance(columns, pd.MultiIndex):  # a stochastic network: one bus per scenario
            names = pd.MultiIndex.from_arrays([buses.index.get_level_values("scenario"), names])
        at = columns.get_indexer(names)
        values = (flows.reindex(index=snaps, columns=buses.index).fillna(0.0) * factor).to_numpy(dtype=float).T
        np.add.at(out, at[at >= 0], values[at >= 0])

    book(network.loads["bus"], network.get_switchable_as_dense("Load", "p_set"), -network.loads["sign"])
    for name in ("generators", "storage_units", "stores"):
        component = network.components[name]
        if len(component.static):
            book(component.static["bus"], component.dynamic["p"], -component.static["sign"])
    for name in ("lines", "transformers", "links", "processes"):
        if name not in network.components.keys():  # noqa: SIM118 - iterating the store gives components, not names
            continue
        component = network.components[name]
        for port in [c[3:] for c in component.static.columns if c.startswith("bus") and c[3:].isdigit()]:
            used = component.static.index[component.static[f"bus{port}"].astype(str) != ""]
            flows = component.dynamic.get(f"p{port}")
            if len(used) and flows is not None:
                book(component.static.loc[used, f"bus{port}"], flows, 1.0)
    return pd.Series(np.clip(out, 0.0, None).sum(axis=0), index=snaps)


def _supply_gap(network: Any, options: dict[str, Any] | None = None) -> tuple[int, int, Any, Any, float] | None:
    """Snapshots whose recorded supply falls materially short of load, or None.

    Under-supplied load violates the energy balance, so it can never be a real
    solution — it means the reported dispatch is not actually a solved point.
    This must be a RELATIVE check, not a zero-check: the failure mode it guards
    against (an unconverged interior-point run accepted by lenient mode) often
    returns small positive dispatch everywhere — e.g. the cheapest carrier at
    0.5% of demand — which a "supply == 0" test waves through.
    Returns ``(count, total_snapshots, first, last, worst_served_share)``.

    Supply counts generator dispatch plus storage/store discharge, so a system
    that leans on storage is not mistaken for a failed solve. Link losses and
    charging only ever ADD to the generation a valid point needs, so requiring
    supply >= load never rejects a genuine solution of a model without conversion.
    A conversion can deliver more than it draws (a heat pump), or load can sit
    behind links; so a snapshot that this sum finds short is judged by the
    balance of every bus (:func:`_bus_deficit`) before it counts as a gap.
    """
    try:
        load = network.get_switchable_as_dense("Load", "p_set").clip(lower=0.0).sum(axis=1)
    except Exception:
        return None
    if load.empty:
        return None
    supply = pd.Series(0.0, index=network.snapshots)
    if not network.generators_t.p.empty:
        supply = supply.add(network.generators_t.p.clip(lower=0.0).sum(axis=1), fill_value=0.0)
    if hasattr(network, "storage_units_t") and not network.storage_units_t.p.empty:
        supply = supply.add(network.storage_units_t.p.clip(lower=0.0).sum(axis=1), fill_value=0.0)
    if hasattr(network, "stores_t") and not network.stores_t.p.empty:
        supply = supply.add(network.stores_t.p.clip(lower=0.0).sum(axis=1), fill_value=0.0)
    supply = supply.reindex(load.index).fillna(0.0)
    share, least_mw = threshold(options, "thresholdSupplyGapShare"), threshold(options, "thresholdSupplyGapMw")
    required = (load * (1.0 - share) - least_mw).clip(lower=0.0)
    suspect = (supply < required) & (load > least_mw)
    if suspect.any() and any(len(network.components[c].static) for c in ("links", "processes") if c in network.components.keys()):  # noqa: SIM118
        supply = (load - _bus_deficit(network)).clip(lower=0.0).where(suspect, supply)
        suspect &= supply < required
    count = int(suspect.sum())
    if count == 0:
        return None
    idx = load.index[suspect]
    served = float((supply[suspect] / load[suspect]).min())
    return count, len(load), idx[0], idx[-1], served


def _rolling_unsupported(network: Any) -> str | None:
    """Why this model cannot run under rolling horizon, or ``None`` if it can.

    Rolling horizon solves each window as its own LP and keeps only the window's
    dispatch, so anything decided or bounded over the WHOLE horizon is wrong:

    * capacity expansion — each window re-optimises ``p_nom``, so the run reports
      the last window's capacity while earlier windows dispatched against
      another (300 MW dispatched, 100 MW reported);
    * whole-horizon budgets (``global_constraints``, ``e_sum_min`` / ``e_sum_max``)
      — each window applies the full budget again, so a 200 t cap becomes 800 t
      over four windows. Apportioning a budget across overlapping windows is not
      done, so these are rejected rather than silently loosened.
    """
    problems: list[str] = []
    for list_name, flag in (
        ("generators", "p_nom_extendable"),
        ("storage_units", "p_nom_extendable"),
        ("links", "p_nom_extendable"),
        ("lines", "s_nom_extendable"),
        ("transformers", "s_nom_extendable"),
        ("stores", "e_nom_extendable"),
    ):
        frame = getattr(network, list_name, None)
        if frame is None or not len(frame) or flag not in frame.columns:
            continue
        mask = frame[flag].astype(bool)
        if list_name == "generators":
            mask = mask & ~frame.index.isin(shedding_names(frame))
        if bool(mask.any()):
            problems.append(f"{int(mask.sum())} {list_name} with {flag}=true")
    if len(network.global_constraints):
        problems.append(f"{len(network.global_constraints)} global constraint(s)")
    gens = network.generators
    for col in ("e_sum_min", "e_sum_max"):
        if col in gens.columns and bool(np.isfinite(gens[col].astype(float)).any()):
            problems.append(f"generators with a finite {col}")
    if not problems:
        return None
    return (
        "Rolling horizon cannot be used with " + "; ".join(problems) + ". "
        "Each window is solved on its own, so capacity expansion would report only the "
        "last window's capacity and whole-horizon budgets (global constraints, "
        "e_sum_min/e_sum_max) would be applied in full to every window. Fix the "
        "capacities (turn off extendable) and drop the budgets, or run without rolling horizon."
    )


def _rolling_suspect_note(network: Any, options: dict[str, Any] | None = None) -> str | None:
    """Describe snapshots an ACCEPTED rolling window left without supply, or None.

    A window the solver rejects stops the run (``optimize_windows``). This covers
    the other case: an interior-point window accepted with an all-zero point.
    A supply gap (see ``_supply_gap``) marks those windows. Unlike the
    single-shot modes this only downgrades the run — the windows that DID solve
    are still usable — so it is reported rather than raised.
    """
    gap = _supply_gap(network, options)
    if gap is None:
        return None
    count, _total, first, last, served = gap
    return (
        f"Rolling horizon: {count} snapshot(s) between {first} and {last} "
        f"cover as little as {served:.1%} of their load with recorded supply — "
        "at least one rolling window likely returned an unusable point although the "
        "solver accepted it. Treat results in "
        "that range as unreliable; try a longer horizon/overlap or check that "
        "every window is individually feasible."
    )


def _window_failure_note(failure: WindowFailure, windows: list[dict[str, Any]], hint: str = "") -> str:
    """Say which rolling window has no solution, what of the run is usable, and which rule of a module may be the cause (``hint``)."""
    w = windows[failure.index]
    return (
        f"Rolling horizon stopped at window {failure.index + 1} of {len(windows)} "
        f"({w['solvedStart']} to {w['solvedEnd']}): no solution "
        f"(status {failure.status}, condition {failure.condition}). "
        + (
            f"Results are valid up to {windows[failure.index - 1]['acceptedEnd']}. Nothing from {w['acceptedStart']} on "
            "was solved, so totals of this run do not cover the whole period."
            if failure.index else "It is the first window, so the run has no results."
        )
        + " Check the limits and the available capacity in this window, or turn on load shedding to see where supply is short."
        + (f" {hint}" if hint else "")
    )


# HiGHS LP methods the user may pin. Anything else (incl. "auto"/"choose"/
# "highs"/"") leaves the method unset so HiGHS chooses — identical to a bare
# ``n.optimize(solver_name="highs")`` and the fast default.
_HIGHS_METHODS = ("simplex", "ipm", "pdlp")


@functools.lru_cache(maxsize=1)
def _highs_has_hipo() -> bool:
    """Whether the installed HiGHS was compiled with the HiPO solver.

    HiPO (a factorisation-based interior-point solver, HiGHS ≥ 1.12, built with
    ``-DHIPO=ON``) is excellent on large energy-system LPs but ships only in
    special builds — the stock pip/conda ``highspy`` rejects ``solver="hipo"``
    with ``kError``. We probe once so HiPO stays an *opt-in capability*: a
    machine that has it can pick it; every machine that doesn't falls back and
    is unaffected.
    """
    try:
        import highspy

        h = highspy.Highs()
        h.setOptionValue("output_flag", False)
        return h.setOptionValue("solver", "hipo") == highspy.HighsStatus.kOk
    except Exception:
        return False

# How linopy hands the built problem to HiGHS. linopy's default ("lp") writes
# the whole problem to an LP *text file* and HiGHS parses it back — the
# "Writing time" stage plus a load step whose cost explodes super-linearly with
# problem size (a full-year network never reaches presolve: HiGHS prints its
# banner, then spends minutes parsing the multi-million-row LP file / thrashing
# memory before "LP ... has N rows" ever appears). "direct" passes the model
# in-memory via highspy (a hard HiGHS/PyPSA dependency, always present here),
# skipping both the file write and the parse. Same solution, dramatically less
# overhead on large models — this is the I/O cost, not the optimisation.
_SOLVER_IO_API = "direct"


def _build_solver_options(options: dict[str, Any]) -> dict[str, Any]:
    """Translate run options into HiGHS ``solver_options``.

    ``solverThreads`` > 0 pins the thread count (0 = all cores → unset).
    ``solverType`` pins a HiGHS LP method only when it's an explicit method;
    the default ``"auto"`` omits ``solver`` so HiGHS picks the fastest path.
    ``crossover`` (on / off / auto) becomes ``run_crossover``; absent = HiGHS' default, on.
    """
    out: dict[str, Any] = {}
    threads = options.get("solverThreads", 0)
    if isinstance(threads, (int, float)) and int(threads) > 0:
        out["threads"] = int(threads)
    solver_type = str(options.get("solverType", "auto")).lower()
    if solver_type == "hipo":
        # Use HiPO where the build has it; otherwise fall back to IPM (the next
        # interior-point method) so a machine without HiPO never errors.
        out["solver"] = "hipo" if _highs_has_hipo() else "ipm"
    elif solver_type in _HIGHS_METHODS:
        out["solver"] = solver_type
    crossover = highs_run_crossover(options)
    if crossover:
        out["run_crossover"] = crossover
    # Objective auto-scaling. Energy-system LPs often carry a wide cost range
    # (e.g. marginal costs spanning 1e2–1e6), which HiGHS itself flags
    # ("excessively large costs … consider setting user_objective_scale to -1")
    # and which slows BOTH dual simplex and PDLP. ``user_objective_scale = -1``
    # lets HiGHS pick a power-of-10 objective scale: it is results-neutral (the
    # reported objective is unscaled) and a no-op when the objective is already
    # well-scaled. Driven by the "Auto-scale objective" solver toggle. Absent
    # key ⇒ off, so a bare ``options={}`` solve stays identical to a plain
    # ``n.optimize(solver_name="highs")``; the UI sends it on by default.
    if bool(options.get("objectiveAutoScale", False)):
        out["user_objective_scale"] = -1
    return out


def run_pypsa(
    model: dict[str, list[dict[str, Any]]],
    scenario: dict[str, Any],
    options: dict[str, Any] | None = None,
    before_solve: Callable[[Any, list[str], bool], None] | None = None,
    progress: Progress = SILENT,
) -> dict[str, Any]:
    """Build the network from the JSON workbook model, optimise, return results.

    ``before_solve(network, notes, is_problem)`` is called when everything is built and the run would start to compute;
    it may raise to end the run there (:mod:`backend.run.engine.prepare`). ``is_problem``: ``network.model`` is the
    optimisation problem (false for a power flow, a contingency study and a market simulation).
    ``progress`` is told the phase and every problem that goes to the solver (:mod:`backend.run.engine.progress`).
    """
    progress.stage(STAGE_BUILDING)
    scenario, options = run_settings.reader().fill_unset(scenario, options)  # an emptied field takes its default
    refuse_unreadable_options(options, model, scenario)
    modes = read_run_modes(options)
    pathway, rolling, stochastic, sampling = modes.pathway, modes.rolling, modes.stochastic, modes.sampling
    sclopf_enabled, pf_enabled, contingency_enabled = modes.sclopf_enabled, modes.pf_enabled, modes.contingency_enabled
    mga_enabled = modes.mga_enabled
    # P19-P26: solver choice + the remaining n.optimize kwargs (backend/run/engine/optimise_options.py).
    oo = parse_optimise_options(options)
    if oo.use_tz_highs and before_solve is None:
        tz_highs.activate()  # before anything in this process imports highspy
    # The owner/company column (F1 + B1) is a shared, top-level concern. Fall
    # back to the legacy merchantConfig.ownerColumn for scenarios saved before
    # it was promoted out of the merchant config.
    owner_column = str(
        options.get("ownerColumn") or (options.get("merchantConfig") or {}).get("ownerColumn") or "owner"
    )
    refuse_mode_combinations(modes)
    # Module guards: the study modules (merchant, bid strategy, asset swap, ESS) layer on the plain optimise
    # path and refuse the modes that skip or reshape it - see backend/app/hook_registry/module_hooks.py (kind "guard").
    ctx = module_hooks.RunContext(
        model=model, scenario=scenario, options=options, notes=[],
        owner_column=owner_column, oo=oo, io_api=_SOLVER_IO_API, pathway=pathway, rolling=rolling,
        stochastic=stochastic, sampling=sampling, sclopf_enabled=sclopf_enabled, pf_enabled=pf_enabled,
        contingency_enabled=contingency_enabled, mga_enabled=mga_enabled,
        before_solve=before_solve, solve_other=functools.partial(run_pypsa, progress=progress),
    )
    module_hooks.run_guards(ctx)

    # The Ragnarok backend is plugin-agnostic: it only ever receives a model,
    # scenario and options and solves them. Plugins live entirely on the
    # frontend side (they contribute rows/constraints to the model before it is
    # sent here), so there is no plugin hook in this pipeline.
    _t_build = time.perf_counter()
    network, notes = build_network(model, scenario, options)
    if emission_charges.is_charged(network):
        # The charge on emissions is added to the objective AFTER PyPSA built it. CVaR's tail constraints are built from
        # PyPSA's own operating-cost terms and cannot see it, so the two cannot be combined; MGA / strategic bidding
        # re-solve a scratch copy that carries the price in marginal_cost, which a piecewise curve would ignore.
        if oo.risk_alpha is not None:
            raise HTTPException(status_code=400, detail="A carbon price (or another charge on emissions) cannot be combined with CVaR risk preference: the CVaR tail constraints cannot see the carbon-pricing objective term.")
        if mga_enabled and network.components["generators"].has_piecewise("marginal_cost"):
            raise HTTPException(status_code=400, detail="A carbon price (or another charge on emissions) with a piecewise marginal_cost curve cannot be combined with MGA or strategic bidding: those studies re-solve a copy with the price in marginal_cost, which a curve ignores.")
    _risk_note = apply_risk_preference(network, oo)  # P21: CVaR (stochastic only)
    if _risk_note:
        notes.append(_risk_note)
    _log.info(
        "network built in %.2fs — %d snapshots, %d buses, %d generators",
        time.perf_counter() - _t_build,
        len(network.snapshots),
        len(network.buses),
        len(network.generators),
    )

    snapshot_count = len(network.snapshots)
    snapshot_weight = float(network.snapshot_weightings["objective"].iloc[0]) if snapshot_count else 1.0

    if rolling.enabled:
        rolling = resolve_rolling(rolling, step_hours(network)[0], start=network.snapshots[0] if snapshot_count else None)  # hours -> snapshot counts (noted in build_network)
        rolling_problem = _rolling_unsupported(network) or rolling_cyclic_problem(network) or rolling_maintenance_problem(network)
        if rolling_problem:
            raise HTTPException(status_code=400, detail=rolling_problem)
    ctx.network, ctx.notes, ctx.rolling = network, notes, rolling
    ctx.snapshot_count, ctx.snapshot_weight = snapshot_count, snapshot_weight
    ctx.emissions_factors = carrier_emission_factors(network)  # one carrier factor map, shared with the modules
    if mga_enabled:
        check_mga(network, options.get("mgaConfig") or {})

    # A part may take over the run instead of an LP solve: a power flow, the rule-based market simulation, an N-1 study. None of the
    # cost, price and economics extraction below applies to it. See backend/app/hook_registry/module_hooks.py (kind "replace_solve").
    replaced = module_hooks.run_replace_solve(ctx)
    if replaced is not None:
        return replaced
    if pf_enabled or contingency_enabled:  # never an optimisation in the place of the study that was asked for
        raise HTTPException(status_code=500, detail="This run needs the network-security module, which did not take it over.")

    emissions_factors = ctx.emissions_factors
    # Everything PyPSA lacks that adds to the LP is a module's declared constraint contribution (carbon price,
    # annual budgets, custom constraints / DSL, operating reserves, RFNBO matching, co-firing ...): each module
    # resolves its plan here (a bad plan is a 400 before the solve) and the composed ``extra_functionality`` is
    # the one hook PyPSA calls, once per optimised window. See backend/app/hook_registry/module_hooks.py (kind "constraints").
    extra_functionality = module_hooks.compose_constraints(ctx)
    if oo.transmission_losses:
        extra_functionality = with_full_rating(extra_functionality)
    if pathway.enabled:  # the growth limit of a carrier counts what is new, not what stands
        extra_functionality = growth.then(extra_functionality)
        notes.extend(growth.notes(network))

    # Currency symbol for formatted output strings
    currency = run_currency.of_run(options)

    # Read solver performance options from run payload. HiGHS is always the
    # solver (solver_name="highs"); solverType picks the method within HiGHS and
    # the default "auto" leaves it to HiGHS (the fast path, == a bare optimize).
    solver_options = merge_solver_options(_build_solver_options(options), oo, options)
    # Progress of a queued run: the main solve logs into the job folder and each problem is announced as it goes to the solver.
    # Both are the plain values when nobody listens.
    solve_options = progress.with_solver_log(solver_options, oo.solver_name)
    extra_functionality = progress.track_solves(extra_functionality)
    after_solve: dict[str, Any] = {}

    rolling_windows: list[dict[str, Any]] = []
    rolling_suspect: str | None = None
    first_window_failed = False
    solve_status: str = "unknown"
    solve_condition: str = "unknown"
    # PyPSA 1.4's create_model() rewrites a Store's blank carrier to its bus's carrier
    # ("AC", "heat" ...). A network rebuilt from stored outputs keeps "", so restore the
    # modelled value after the solve: solved and re-derived runs then label alike.
    _stores_carrier = network.stores["carrier"].copy() if len(network.stores) else None
    _t_solve = time.perf_counter()
    try:
        if rolling.enabled:
            _windows = windows_of(rolling, network.snapshots)
            rolling_windows = (
                _month_window_summaries(network.snapshots, _windows)
                if rolling.window_mode == "month" or rolling.first_step
                else _rolling_window_summaries(
                    network.snapshots,
                    rolling.horizon_snapshots,
                    rolling.overlap_snapshots,
                )
            )
            progress.set_solve_count(len(rolling_windows))
            # RE7: without a terminal condition the last window drains storage to zero.
            # Soft target = horizon-start energy (penalised shortfall, never infeasible).
            rolling_extra = extra_functionality
            if not rolling.terminal_soc:
                notes.append("Rolling horizon: terminal SOC target off (rollingConfig.terminalSoc); the last window may end with empty storage.")
            if rolling.terminal_soc and not pathway.enabled and len(network.snapshots):
                _terminal_targets = terminal_soc_targets(network)
                if _terminal_targets["StorageUnit"] or _terminal_targets["Store"]:
                    _terminal_hook = terminal_soc_hook(
                        _terminal_targets,
                        rolling.terminal_soc_penalty
                        if rolling.terminal_soc_penalty is not None
                        else auto_terminal_penalty(network, options),
                        network.snapshots[-1],
                        notes,
                        every=modes.day_ahead.enabled,
                    )

                    def rolling_extra(n, snapshots, _base=extra_functionality, _hook=_terminal_hook):
                        _base(n, snapshots)
                        _hook(n, snapshots)

            _rolling_kwargs = dict(
                multi_investment_periods=pathway.enabled,
                solver_name=oo.solver_name,
                solver_options=solve_options if solve_options else {},
                extra_functionality=ctx.last_step(rolling_extra),
                io_api=oo.io_api(_SOLVER_IO_API),
                include_objective_constant=False,  # see note on the single-period call
                assign_all_duals=True,  # populate storage / link duals (mu_energy_balance …)
                **oo.optimize_kwargs(),
            )
            # Stops at the first window without a solution: a later window would start from a storage level that was
            # never solved. With earlier windows solved the run is kept with condition "warning" (Strict acceptance
            # rejects it, Lenient keeps it with the note); a failed first window leaves nothing to keep.
            if modes.day_ahead.enabled:
                _solve_windows = functools.partial(ctx.state[day_ahead.STATE_RUNNER].run, _windows)
            else:
                _solve_windows = functools.partial(optimize_windows, network, _windows)
            _failure = _solve_windows(before_window=ctx.state.get(STATE_BEFORE_WINDOW), **_rolling_kwargs)
            for _i, _w in enumerate(rolling_windows):  # kept in runMeta.rolling.windows
                _w["status"] = "solved" if _failure is None or _i < _failure.index else "failed" if _i == _failure.index else "notSolved"
            if _failure is not None:
                first_window_failed = _failure.index == 0
                rolling_suspect = _window_failure_note(_failure, rolling_windows, module_hooks.run_hints(ctx))
                if modes.day_ahead.enabled:
                    rolling_suspect += f" It stopped in {ctx.state[day_ahead.STATE_KEY].failed}."
            else:
                # Every window was accepted; an interior-point window may still hold an all-zero point.
                rolling_suspect = _rolling_suspect_note(network, options)
            if _failure is not None and first_window_failed:
                solve_status, solve_condition = _failure.status, _failure.condition
            elif rolling_suspect:
                notes.append(rolling_suspect)
                solve_status, solve_condition = "ok", "warning"
            else:
                solve_status, solve_condition = "ok", "optimal"
        elif sclopf_enabled:
            # SCLOPF: every dispatch decision must remain feasible under the
            # outage of any single passive branch. PyPSA enforces this by
            # adding N-1 line-loading constraints for each branch in
            # `branch_outages` (default: all passive branches in the
            # network).
            # PyPSA's optimize_security_constrained splits create_model kwargs
            # (passed via `model_kwargs`) from solve_model kwargs (**kwargs);
            # putting `include_objective_constant` at top level leaks it into
            # HiGHS solver options and emits a FutureWarning.
            _sclopf_opt = oo.optimize_kwargs()
            _sclopf_model_kwargs: dict[str, Any] = dict(_sclopf_opt.pop("model_kwargs", None) or {})
            for _mk in (
                "transmission_losses",
                "linearized_unit_commitment",
                "committable_big_m",
                "cycle_basis_method",
                "meshed_thresholds",
                "piecewise_options",
                "reformulate_sos",
            ):
                if _mk in _sclopf_opt:
                    _sclopf_model_kwargs[_mk] = _sclopf_opt.pop(_mk)
            # Explicit like every other solve: PyPSA 1.4 warns when unset and
            # flips the default to False in v2.0.
            _sclopf_model_kwargs["include_objective_constant"] = False
            result = network.optimize.optimize_security_constrained(
                branch_outages=build_branch_outages(network, oo),  # P23: None = every passive branch
                multi_investment_periods=pathway.enabled,
                model_kwargs=_sclopf_model_kwargs,
                solver_name=oo.solver_name,
                solver_options=solve_options if solve_options else {},
                extra_functionality=ctx.last_step(extra_functionality),
                io_api=oo.io_api(_SOLVER_IO_API),
                assign_all_duals=True,
                **_sclopf_opt,
            )
            solve_status, solve_condition = _coerce_solve_status(result)
        else:
            _plain_kwargs: dict[str, Any] = dict(
                multi_investment_periods=pathway.enabled,
                solver_name=oo.solver_name,
                solver_options=solve_options if solve_options else {},
                extra_functionality=ctx.last_step(extra_functionality),
                io_api=oo.io_api(_SOLVER_IO_API),
                # Storage duals (mu_energy_balance …) stay empty otherwise. PyPSA cannot
                # assign them for scenario-indexed (stochastic) models.
                assign_all_duals=not stochastic.enabled,
                # Keep the objective constant out of the LP. It is a fixed
                # offset that does not affect the optimal dispatch/capacities,
                # and this app never reads n.objective (costs are recomputed
                # from solved values), so it changes no reported number — it
                # only improves LP conditioning. Pinned to False to match the
                # PyPSA v2.0 default ahead of time. Not user-configurable: it
                # is a numerical detail, not a modelling choice.
                include_objective_constant=False,
                **oo.optimize_kwargs(),
            )
            in_rounds = engine_hooks.run_solve_loop(ctx, _plain_kwargs)  # P22: the lines get a new impedance after every round
            if in_rounds is not None:
                solve_status, solve_condition, _it_note = in_rounds
                notes.append(_it_note)
            elif oo.iterative_expansion:
                raise HTTPException(status_code=500, detail="Line expansion in rounds was asked for, and no module did it.")
            elif oo.two_stage:  # P26
                run_two_stage = use("engine.run_two_stage")

                solve_status, solve_condition, _ts_note = run_two_stage(
                    network, oo, stage_kwargs=_plain_kwargs
                )
                notes.append(_ts_note)
            else:
                _bounds_ok = oo.solver_name == "highs" and not stochastic.enabled and not pathway.enabled
                if oo.fixed_limits_as_bounds and not _bounds_ok:
                    notes.append("fixedLimitsAsBounds is on and not used: it works with HiGHS, in a run without scenarios and investment periods.")
                limits = FixedLimits() if oo.fixed_limits_as_bounds and _bounds_ok else None
                if limits is not None:
                    _plain_kwargs["extra_functionality"] = ctx.last_step(limits.wrap(extra_functionality))
                result = network.optimize(**_plain_kwargs)
                solve_status, solve_condition = _coerce_solve_status(result)
                if limits is not None and limits.moved:
                    if solve_status == "ok":
                        limits.restore_duals(network)
                    notes.append(f"Limits of fixed capacity handed to the solver as variable bounds ({limits.rows:,} rows fewer).")
        progress.stage(STAGE_RESULTS)
        if _stores_carrier is not None:
            network.stores["carrier"] = _stores_carrier.reindex(network.stores.index).fillna("")
        _log.info(
            "solve finished in %.2fs — status=%s condition=%s",
            time.perf_counter() - _t_solve,
            solve_status,
            solve_condition,
        )
        # ENERGY BALANCE GATE — a reported run must actually supply its load.
        #
        # HiGHS' interior-point path (IPM/HiPO/PDLP, no crossover) can hand back
        # a point linopy accepts — status='ok', condition='unknown' — in which
        # every dispatch variable is zero while load is positive. Lenient
        # acceptance then passes it through and the run looks successful while
        # every KPI is zero: no dispatch, no emissions, zero price, and
        # extendable capacity "optimised" to 0. That is not a solution, and a
        # silently wrong answer is worse than no answer, so fail outright.
        #
        # Rolling horizon is exempt: it screens the same way via
        # `_rolling_suspect_note`, but its windows solve independently, so the
        # ones that did solve remain usable and it degrades instead of raising.
        if not rolling.enabled:
            gap = _supply_gap(network, options)
            if gap is not None:
                count, total, first, last, served = gap
                # WHY the load is unserved comes before HOW the solver reported it.
                #
                # This gate was written for one cause — an interior-point run that
                # skipped crossover and handed back an all-zeros point — and it
                # presented that cause as the explanation. But a model that is
                # simply short of capacity trips the same gate, and then the
                # message sent that user to Run → Queue → Solver → simplex, which
                # cannot help: the shortfall is in their model, not the solver.
                # `diagnose_infeasibility` already knows how to name the deficit,
                # the starved budget and the component responsible, so lead with it.
                diagnosis = ""
                try:
                    diag = module_hooks.run_diagnose(ctx)  # the model-check module's diagnose hook
                    if diag:
                        diagnosis = f" {diag['headline']}.\n{diag['text']}\n"
                except Exception:  # diagnostics must never mask the real error
                    _log.exception("Infeasibility diagnosis failed for the supply-gap gate")
                # The crossover hypothesis is only worth raising when the solver
                # CLAIMED success. If it said infeasible, it meant it, and
                # suggesting a different method would be misdirection.
                claimed_success = (
                    solve_status.lower() in ("ok", "warning")
                    and solve_condition not in ("infeasible", "unbounded", "infeasible_or_unbounded")
                )
                solver_note = (
                    f"The solver reported status='{solve_status}', "
                    f"condition='{solve_condition}', which is typical of an "
                    "interior-point run that skipped crossover — if the model looks "
                    "sound, re-run with Run → Queue → Solver → Method = 'simplex' (or "
                    "Solution acceptance = 'Strict') to confirm."
                    if claimed_success
                    else f"The solver reported status='{solve_status}', "
                         f"condition='{solve_condition}'."
                )
                # P19: the solver's IIS belongs here too — an infeasible solve with
                # no load shedding lands in this gate before the acceptance gate below.
                if not claimed_success:
                    try:
                        _iis = iis_text(network, oo)
                    except Exception:  # IIS is advisory
                        _iis = ""
                    if _iis:
                        solver_note += f"\nSolver IIS:\n{_iis}"
                    if hint := module_hooks.run_hints(ctx):
                        solver_note += f"\n{hint}"
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"Solver returned an infeasible result: {count} of {total} snapshot(s) "
                        f"cover as little as {served:.1%} of their load with supply "
                        f"(between {first} and {last}). "
                        "Load must be met in every snapshot, so this is not a valid "
                        f"solution.{diagnosis} {solver_note}"
                    ),
                )
        # Gate the result per the user's "Solution acceptance" solver setting
        # (see _solve_rejected): Strict demands condition='optimal'; Lenient
        # (default) also accepts linopy-validated solves whose condition is
        # merely 'unknown' (typical for interior-point runs without crossover).
        strict = str(options.get("solveAcceptance", "lenient")).lower() == "strict"
        if first_window_failed or _solve_rejected(solve_status, solve_condition, strict=strict):
            strict_hint = (
                " Solution acceptance is set to Strict; this solve was accepted "
                "by the solver toolchain and Lenient mode would keep it — "
                "see Run → Queue → Solver."
                if strict and solve_status.lower() in ("ok", "warning")
                and solve_condition not in ("infeasible", "unbounded", "infeasible_or_unbounded")
                else ""
            )
            base_msg = (
                f"Solver did not return a usable solution "
                f"(status='{solve_status}', condition='{solve_condition}')."
            )
            # Q2 — explain WHY (capacity shortfall, extreme coefficients, binding
            # constraints) with concrete fixes, instead of a raw solver string.
            if rolling_suspect:
                base_msg = f"{base_msg} {rolling_suspect}"
            if rolling_suspect and solve_condition == "warning":
                detail = base_msg + strict_hint
            elif solve_condition in ("infeasible", "unbounded", "infeasible_or_unbounded"):
                try:
                    diag = module_hooks.run_diagnose(ctx)  # the model-check module's diagnose hook
                    detail = f"{base_msg} {diag['headline']}.\n{diag['text']}{strict_hint}" if diag else base_msg + strict_hint
                    _iis = iis_text(network, oo)  # P19: solver IIS (Gurobi/Xpress) when requested
                    if _iis:
                        detail += f"\nSolver IIS:\n{_iis}"
                except Exception:  # diagnostics must never mask the real error
                    detail = base_msg + strict_hint
            else:
                detail = (
                    base_msg + " The model is likely infeasible or ill-conditioned: "
                    "check for placeholder 1e12 / inf values in p_nom_max, e_sum_min, "
                    "e_sum_max, or for conflicting constraints." + strict_hint
                )
            # A solve the solver accepted (Strict mode) or found unbounded lacks no solution; a window note has the hint already.
            if solve_status.lower() != "ok" and solve_condition != "unbounded" and (hint := module_hooks.run_hints(ctx)) and hint not in detail:
                detail += f"\n{hint}"
            raise HTTPException(status_code=500, detail=detail)
        # The interior-point explanation below does not apply to the rolling
        # "warning" condition — that one already carries its own specific note.
        if solve_condition != "optimal" and not rolling_suspect:
            notes.append(
                f"Solver finished with condition='{solve_condition}' but linopy "
                f"accepted the solution (status='{solve_status}'). This is normal "
                "for interior-point methods (IPM/HiPO) that skip crossover; the "
                "result is usable. Switch Solver to 'simplex' or set Solution "
                "acceptance to 'Strict' if you need vertex-optimal solutions "
                "with exact shadow prices."
            )
        if oo.compute_infeasibilities and "compute_infeasibilities" not in oo.optimize_kwargs():
            notes.append(f"computeInfeasibilities is on and not used: {oo.solver_name} cannot name the rows that contradict each other.")
        if oo.fixed_limits_as_bounds and (rolling.enabled or sclopf_enabled or oo.iterative_expansion or oo.two_stage):
            notes.append("fixedLimitsAsBounds is on and not used: it works in a run that is one single solve.")
        # HiPO requested on a build that lacks it → we ran IPM; say so.
        if str(options.get("solverType", "auto")).lower() == "hipo" and not _highs_has_hipo():
            notes.append(
                "HiPO was selected but this HiGHS build doesn't include it — "
                "solved with IPM instead. To enable HiPO, install a HiGHS built "
                "with -DHIPO=ON (and METIS + BLAS)."
            )
        solver_note = "HiGHS" if oo.solver_name == "highs" else oo.solver_name
        if oo.use_tz_highs:
            solver_note = f"TZ-HiGHS {tz_highs.version() or ''}".rstrip()
        if oo.solver_name == "highs" and solver_options.get("solver"):
            solver_note += f", {solver_options['solver'].upper()}"
        elif oo.solver_name == "highs":
            solver_note += " (auto method)"
        if solver_options.get("threads"):
            solver_note += f" ({solver_options['threads']} threads)"
        no_vertex = crossover_note(
            oo.solver_name, solver_options,
            has_integers=bool(len(network.model.binaries) or len(network.model.integers)),
        )
        if no_vertex:
            notes.append(no_vertex)
        _oo_kw = {k: v for k, v in oo.optimize_kwargs().items() if k not in ("model_kwargs", "log_to_console")}
        if _oo_kw:
            notes.append("n.optimize options: " + ", ".join(f"{k}={v}" for k, v in _oo_kw.items()) + ".")
        after_solve = engine_hooks.run_after_solve(  # P25: AC feasibility of the dispatch, on a copy
            ctx,
            dict(
                solver_name=oo.solver_name,
                solver_options=solver_options if solver_options else {},
                extra_functionality=extra_functionality,
                io_api=oo.io_api(_SOLVER_IO_API),
                include_objective_constant=False,
                multi_investment_periods=pathway.enabled,
                **oo.optimize_kwargs(),
            ),
        )
        if rolling.enabled:
            notes.append(
                "PyPSA rolling horizon solved with "
                f"{solver_note}: "
                + (
                    f"calendar-month windows, look-ahead {rolling.lookahead_snapshots} snapshots, "
                    if rolling.window_mode == "month"
                    else f"horizon {rolling.horizon_snapshots}, overlap {rolling.overlap_snapshots}, "
                )
                + (
                    f"{len(rolling_windows)} window(s)."
                    if all(w["status"] == "solved" for w in rolling_windows)
                    else f"{sum(w['status'] == 'solved' for w in rolling_windows)} of {len(rolling_windows)} windows solved."
                )
            )
        elif sclopf_enabled:
            n_passive = (
                len(oo.branch_outages) if oo.branch_outages
                else len(network.lines) + len(network.transformers)
                if "transformers" in network.components.keys()
                else len(network.lines)
            )
            notes.append(
                f"PyPSA SCLOPF solved with {solver_note}: "
                f"N-1 security against {n_passive} passive branch(es)."
            )
        else:
            notes.append(f"PyPSA optimize() solved with {solver_note}.")
    except HTTPException:
        raise  # already-diagnosed (e.g. Q2 infeasibility) — don't re-wrap
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"PyPSA optimization failed: {exc}") from exc


    payload = _build_solved_payload(
        network, model, scenario, options, notes,
        currency=currency,
        owner_column=owner_column,
        emissions_factors=emissions_factors,
        snapshot_count=snapshot_count,
        snapshot_weight=snapshot_weight,
        pathway=pathway,
        rolling=rolling,
        stochastic=stochastic,
        sampling=sampling,
        rolling_windows=rolling_windows,
        sclopf_enabled=sclopf_enabled,
        # Follow-on studies (merchant, bid, asset-swap, ESS ...) re-solve on HiGHS, so
        # they must receive HiGHS options even when the main solve used another solver.
        solver_options=solver_options if oo.solver_name == "highs" else _build_solver_options(options),
        oo=oo,
        hook_state=ctx.state,
    )
    payload.update(_sanitize_nonfinite(after_solve))
    payload["optimiseOptions"] = {  # what actually ran (P19/P20), echoed for reports and MCP
        "solver": tz_highs.NAME if oo.use_tz_highs else oo.solver_name,
        **{k: v for k, v in oo.optimize_kwargs().items() if k != "log_to_console"},
        "riskPreference": (
            {"alpha": oo.risk_alpha, "omega": oo.risk_omega} if oo.risk_alpha is not None else None
        ),
        "iterativeExpansion": bool(oo.iterative_expansion),
        "twoStage": oo.two_stage,
    }
    return payload


def _build_solved_payload(
    network: Any,  # pypsa.Network — module not imported here; annotation kept loose
    model: dict[str, list[dict[str, Any]]],
    scenario: dict[str, Any],
    options: dict[str, Any],
    notes: list[str],
    *,
    currency: str,
    owner_column: str,
    emissions_factors: dict[str, float],
    snapshot_count: int,
    snapshot_weight: float,
    pathway: Any,
    rolling: Any,
    stochastic: Any,
    sampling: Any,
    rolling_windows: list[dict[str, Any]],
    sclopf_enabled: bool,
    solver_options: dict[str, Any],
    oo: Any = None,
    hook_state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Assemble the full results payload from a SOLVED network.

    Extracted verbatim from ``run_pypsa``'s post-solve tail so it is shared by
    two callers: ``run_pypsa`` after a fresh solve, and
    ``derive_results_from_outputs`` (X1) after reconstructing a solved network
    from an imported bundle's stored outputs — imported bundles therefore get
    analytics identical to a fresh solve (pinned by the ``test_derive_outputs``
    parity suite).
    """
    # Mode configs re-read from options (pure reads; run_pypsa keeps its own
    # copies for the pre-solve mutual-exclusion guards).
    mga_cfg = options.get("mgaConfig") or {}
    mga_enabled = bool(mga_cfg.get("enabled", False))
    ramp_cfg = options.get("rampConfig") or {}
    # Force-LP implies linearized unit commitment. Reading a stored run needs no solver, so one solved with a
    # solver this machine lacks still opens.
    oo = parse_optimise_options(options, require_installed=False)

    # Modules read the solved network through one context (backend/app/hook_registry/module_hooks.py). ``post_solve`` hooks run
    # first - the stochastic module collapses the scenario-indexed solution to a representative scenario so the
    # single-scenario extraction below keeps working unchanged - then the core reads the network, then the
    # ``study`` hooks (market studies, company views, adequacy Monte Carlo, reserves ...) add their result blocks.
    ctx = module_hooks.RunContext(
        model=model, scenario=scenario, options=options, notes=notes, network=network,
        owner_column=owner_column, emissions_factors=emissions_factors, snapshot_count=snapshot_count,
        snapshot_weight=snapshot_weight, solver_options=solver_options, oo=oo, io_api=_SOLVER_IO_API,
        pathway=pathway, rolling=rolling, stochastic=stochastic, sampling=sampling,
        sclopf_enabled=sclopf_enabled, mga_enabled=mga_enabled,
        state=hook_state if hook_state is not None else {},  # what a module's constraints hook left for its later hooks
    )
    module_payload = module_hooks.run_post_solve(ctx)

    # One copy (decouples from the network); both frames below are read-only,
    # so dispatch_frame can alias it when there are no storage units.
    generator_dispatch_frame = network.generators_t.p.copy()
    if hasattr(network, "storage_units_t") and not network.storage_units_t.p.empty:
        dispatch_frame = pd.concat([generator_dispatch_frame, network.storage_units_t.p], axis=1)
    else:
        dispatch_frame = generator_dispatch_frame

    by_carrier = electricity_dispatch_by_carrier(network, generator_dispatch_frame)
    unit_dispatch, unit_carriers = electricity_dispatch_by_unit(network, generator_dispatch_frame)
    # Sector-coupled models: the dispatch stack above is electricity-only, so
    # the system aggregates it is read against (demand overlay, peak demand,
    # average/peak price, generator capacity) must be scoped to the SAME
    # electricity buses — otherwise gas/heat/H₂ loads inflate demand, fuel-bus
    # marginal prices skew the price series, and fuel-supply pseudo-generators
    # inflate capacity. None for single-carrier models, which stay identical.
    elec_scope = electricity_bus_scope(network)
    # Dense p_set covers loads defined only statically (no loads-p_set column) —
    # loads_t.p_set alone would silently drop them from demand metrics.
    load_p_set = network.get_switchable_as_dense("Load", "p_set")
    if elec_scope is not None and "bus" in network.loads.columns:
        _elec_loads = network.loads.index[network.loads["bus"].astype(str).isin(elec_scope)]
        load_dispatch = load_p_set.reindex(columns=_elec_loads, fill_value=0.0).sum(axis=1)
    else:
        load_dispatch = load_p_set.sum(axis=1)
    # System price = nodal prices weighted by nodal load (an unweighted bus mean
    # lets a load-free bus drag it); averages below are snapshot-weighted.
    price_series = system_price_series(network, elec_scope, load_p_set)
    load_shed = dispatch_frame.reindex(columns=backstop_names(network.generators), fill_value=0.0).sum(axis=1)
    generator_weights = network.snapshot_weightings["generators"].reindex(network.snapshots).fillna(1.0)
    store_weights = network.snapshot_weightings["stores"].reindex(network.snapshots).fillna(1.0)

    # Capacity & energy metrics. Installed capacity uses the SOLVED capacity
    # (p_nom_opt — equal to p_nom for non-extendable units, the built capacity
    # for expanded ones), NOT the raw input p_nom. The injected load_shedding_
    # backstop is excluded: it is a modelling artifact, not real generation, and
    # its optimised p_nom_opt can be large. The combined total drives the
    # reserve position.
    _gen_installed = installed_capacity_series(network.generators)
    _real_gen = ~shedding_mask(network.generators).to_numpy()
    if elec_scope is not None and "bus" in network.generators.columns:
        # Sector-coupled: fuel-supply pseudo-generators on gas/heat/H₂ buses are
        # not electric capacity — count electricity-bus generators only.
        _real_gen = _real_gen & network.generators["bus"].astype(str).isin(elec_scope).to_numpy()
    _gen_real_capacity = _gen_installed[_real_gen]
    _storage_installed = installed_capacity_series(network.storage_units)
    pathway_run = is_pathway(network)
    generator_capacity_by_period: dict[int, float] = {}
    storage_capacity_by_period: dict[int, float] = {}
    if pathway_run:
        # Only assets active in a period (build_year <= period < build_year +
        # lifetime) exist in it; summing every row counted not-yet-built and
        # retired units. The KPI reports the largest per-period fleet, and each
        # period's own figure is carried in ``pathway.summaries``.
        generator_capacity_by_period = capacity_by_period(network, "generators", _gen_real_capacity)
        storage_capacity_by_period = capacity_by_period(network, "storage_units", _storage_installed)
        generator_capacity = max(generator_capacity_by_period.values(), default=0.0)
        storage_capacity = max(storage_capacity_by_period.values(), default=0.0)
    else:
        generator_capacity = float(_gen_real_capacity.sum())
        storage_capacity = float(_storage_installed.sum())
    # Stores are energy (MWh) not power; report their capacity next to the MW.
    store_energy_mwh = 0.0
    if len(network.stores):
        _e_in = network.stores["e_nom"].fillna(0.0) if "e_nom" in network.stores.columns else 0.0
        if "e_nom_opt" in network.stores.columns:
            _e_opt = network.stores["e_nom_opt"].fillna(0.0)
            _e_in = _e_opt.where(_e_opt > 0, _e_in)
        store_energy_mwh = float(_e_in.sum()) if hasattr(_e_in, "sum") else 0.0
    total_load = float(load_dispatch.max())
    reserve_requirement = total_load  # installed capacity vs peak demand

    # Carriers used only by the injected load-shedding backstop are not real
    # generation: exclude them from energy mix and emission totals so shed
    # (unserved) load is never counted as supply or as emissions. run/engine/emission_charges/breakdown.py
    # makes the same exclusion by the ``load_shedding_`` name prefix.
    shed_carriers = set(
        network.generators.loc[
            shedding_mask(network.generators).to_numpy(), "carrier"
        ].unique()
    )

    emission_totals: dict[str, float] = defaultdict(float)
    # Carrier mix: n.statistics.supply into the electricity buses, by carrier (the per-snapshot
    # ``by_carrier`` series below only draw the dispatch stack).
    carrier_energy: dict[str, float] = defaultdict(
        float, {c: v for c, v in carrier_supply_mwh(network).items() if c not in shed_carriers}
    )
    # Emissions on PyPSA's primary_energy basis (RB10): generators p/η × co2_emissions
    # (signed, period-weighted) plus non-cyclic storage depletion — equals the
    # primary_energy GlobalConstraint LHS. Links/Processes are not counted.
    emission_totals.update(emission_totals_by_carrier(network, emissions_factors))

    carrier_mix = [
        {"label": c, "value": v, "color": carrier_color(network, c)}
        for c, v in sorted(carrier_energy.items(), key=lambda x: x[1], reverse=True)
        if v > 0.0
    ]

    # Per-generator dispatched energy (MWh, snapshot-weighted). This is the small
    # aggregate the "Dispatch by unit" donut renders, so the heavy per-snapshot
    # generator series never has to reach the browser — it stays server-side and
    # is fetched windowed only when a time-series chart is opened.
    generator_carriers = network.generators["carrier"].to_dict()
    # Curtailment (P28): PyPSA's n.statistics.curtailment, restricted to generators
    # with a time-varying p_max_pu (see dispatch.curtailment_mw_by_generator).
    curtailment_mw = curtailment_mw_by_generator(network)
    curtailment_mwh_map = {
        str(g): float(v)
        for g, v in curtailment_mw.mul(generator_weights, axis=0).sum(axis=0).items()
    }
    generator_energy = []
    for gen in generator_dispatch_frame.columns:
        if is_shedding(gen, generator_carriers.get(gen)):
            continue
        energy = weighted_sum(generator_dispatch_frame[gen].clip(lower=0.0), generator_weights)
        if energy > 0.0:
            carrier = str(generator_carriers.get(gen, ""))
            curtailment_mwh: float | None = curtailment_mwh_map.get(str(gen))
            generator_energy.append(
                {
                    "name": str(gen),
                    "value": float(energy),
                    "carrier": carrier,
                    "color": carrier_color(network, carrier),
                    "curtailmentMwh": curtailment_mwh,
                }
            )
    # Pathway: also emit one entry per (generator, period) carrying ``period`` so
    # the period selector can filter. Whole-horizon entries (no ``period`` key)
    # are unchanged; consumers must use one family or the other, never both.
    if pathway_run:
        _level = network.snapshots.get_level_values("period")
        _per_period: list[dict[str, Any]] = []
        for row in generator_energy:
            gen = row["name"]
            for p in pathway_periods(network):
                sel = _level == p
                disp_p = generator_dispatch_frame[gen].clip(lower=0.0)[sel]
                w_p = generator_weights[sel]
                energy_p = weighted_sum(disp_p, w_p)
                curt_p: float | None = None
                if row["curtailmentMwh"] is not None and gen in curtailment_mw.columns:
                    curt_p = float(weighted_sum(curtailment_mw[gen][sel], w_p))
                if energy_p > 0.0 or (curt_p or 0.0) > 0.0:
                    _per_period.append({**row, "value": float(energy_p), "curtailmentMwh": curt_p, "period": int(p)})
        generator_energy.sort(key=lambda row: row["value"], reverse=True)
        generator_energy.extend(_per_period)
    else:
        generator_energy.sort(key=lambda row: row["value"], reverse=True)

    # Cost breakdown. Fuel (and every other marginal) cost is PyPSA's own `n.statistics.opex`; the
    # carbon cost is the carbon-pricing module's declared objective term evaluated at the solution
    # (`emission_charges.carbon_cost_by_generator`). Nothing is backed out of a marginal cost: the
    # carbon price was never written into it. Investment-period objective weights apply to both
    # (the basis the optimiser minimised).
    carbon_cfg = emission_charges.plan_of(network) or emission_charges.config_from_run(scenario, options)
    carbon_price_series = emission_charges.price_series(carbon_cfg, network.snapshots)
    marginal_cost_by_gen = generator_operating_cost(network, weighted=True)
    _shed_set = set(shedding_names(network.generators))
    shed_names = [g for g in marginal_cost_by_gen.index if g in _shed_set]
    shed_cost = float(marginal_cost_by_gen.reindex(shed_names).sum())
    fuel_cost = float(marginal_cost_by_gen.sum()) - shed_cost
    backstop = set(backstop_names(network.generators))
    reduction_cost = float(marginal_cost_by_gen.reindex([g for g in shed_names if g not in backstop]).sum())
    carbon_by_gen = emission_charges.carbon_cost_by_generator(network, carbon_cfg)
    carbon_cost = float(carbon_by_gen.sum())

    # Expansion CAPEX, read from PyPSA (n.statistics.capex per extendable asset): the objective's
    # capital term over the modelled horizon, the same basis as the fuel/carbon/shedding components
    # above. `capex_annual` is that figure / n.nyears, kept for the per-year display only.
    expansion_results, expansion_cost = expansion_results_and_cost(network)
    if pathway_run:
        # Each extendable asset's periodised cost in every period it is active, weighted by that
        # period's objective weighting - the statistic as PyPSA weights it.
        total_capex_window = float(sum(r.get("capex_weighted", 0.0) for r in expansion_results))
    else:
        total_capex_window = float(sum(r.get("capex_horizon", 0.0) for r in expansion_results))

    # PyPSA-native `fom_cost` (per MW, added to the objective unscaled) — an
    # objective term nothing above sees; surface it on its own line.
    total_fom = float(sum(r.get("fom_total", 0.0) for r in expansion_results))

    # Market analysis — merit order + CO₂ shadow price (pure post-processing)
    merit_order = build_merit_order(network)
    co2_shadow = build_co2_shadow(network, float(carbon_price_series.mean()), currency)
    applied_constraints = build_applied_constraints(network)
    generator_economics = build_generator_economics(network, currency)
    statistics = build_statistics(network)
    energy_balance = build_energy_balance(network)  # per-carrier; None if single-carrier

    # Commitment costs (start-up / shut-down). These are real objective terms —
    # deciding whether to stop a plant for two cheap hours is the whole point of
    # unit commitment — but they are not proportional to energy, so nothing in
    # the fuel/carbon/shedding maths above picks them up. Omitting them made two
    # runs that differ only in start-up cost report an identical breakdown.
    commitment_by_component = commitment_cost_by_component(network)
    commitment_cost = float(sum(commitment_by_component.values()))

    cost_breakdown = [
        {"label": "Fuel cost", "value": round(fuel_cost)},
        {"label": "Carbon cost", "value": round(carbon_cost)},
        {"label": "Load shedding", "value": round(shed_cost - reduction_cost)},
    ]
    if round(reduction_cost):
        cost_breakdown.append({"label": "Demand reduction", "value": round(reduction_cost)})
    if commitment_cost > 0:
        cost_breakdown.append(
            {"label": "Start-up / shut-down cost", "value": round(commitment_cost)}
        )
    # Objective terms the per-generator maths cannot see: StorageUnit / Store /
    # Link marginal cost, quadratic and stand-by cost (from n.statistics.opex).
    further_terms = other_operating_costs(
        network,
        # n.statistics.opex has no carbon term (it is the module's objective term), so it is not 'explained' here
        generator_explained=fuel_cost + shed_cost,
        itemised=commitment_by_component,
    )
    # Objective terms a module added itself (e.g. the plants module's warm / cold start surcharge), evaluated
    # at the solution by that module's post_solve hook; n.statistics cannot see them.
    further_terms += ctx.objective_terms
    cost_breakdown.extend({"label": t["label"], "value": round(t["value"])} for t in further_terms if abs(t["value"]) >= MIN_TERM)
    # The same terms before any rounding, those too small for a line included: the difference of two runs is taken from this.
    total_cost = float(
        fuel_cost + carbon_cost + shed_cost + commitment_cost  # shed_cost includes reduction_cost
        + sum(t["value"] for t in further_terms) + expansion_cost.capex + expansion_cost.fom
    )
    if any(r.get("capex_annual", 0) > 0 for r in expansion_results):
        # PyPSA's periodised capital cost over the modelled horizon (n.statistics.capex), directly
        # comparable with the window-total fuel/carbon/shedding components. A pathway run reports
        # it with the investment-period weighting.
        cost_breakdown.append({
            "label": (
                "Capital cost (periodised, investment-period weighted)"
                if pathway_run
                else "Capital cost (periodised, modelled horizon)"
            ),
            "value": round(total_capex_window),
        })

    if total_fom > 0:
        cost_breakdown.append({"label": "Fixed O&M (fom_cost)", "value": round(total_fom)})

    # Per-bus LMP (nodal marginal prices) — one value series per snapshot.
    # Vectorised: the naive per-(snapshot, bus) `mp.at[...]` scalar lookup is
    # O(snapshots × buses) — ~1.7M label lookups for a 1-year, multi-bus run.
    # Round once and `tolist()` the whole array (C-level) instead.
    nodal_price_series: list[dict] = []
    if not network.buses_t.marginal_price.empty:
        mp = network.buses_t.marginal_price.round(2)
        bus_cols = [str(b) for b in mp.columns]
        for ts, vals in zip(mp.index, mp.to_numpy().tolist()):
            # Pathway snapshots are (period, timestep) tuples — label by the
            # timestep (ISO) and carry the period separately instead of
            # stringifying the tuple.
            if isinstance(ts, tuple) and len(ts) == 2:
                stamp = pd.Timestamp(ts[1]).isoformat()
                nodal_price_series.append({
                    "label": stamp,
                    "timestamp": stamp,
                    "period": int(ts[0]),
                    "values": dict(zip(bus_cols, vals)),
                })
            else:
                iso_text = use("utils.iso_text")

                stamp = iso_text(ts)
                nodal_price_series.append({
                    "label": stamp,
                    "timestamp": stamp,
                    "values": dict(zip(bus_cols, vals)),
                })

    # Series
    dispatch_s, gen_dispatch_s = build_dispatch_series(network, by_carrier, load_dispatch, unit_dispatch)
    curtailment_s = build_curtailment_series(network, generator_dispatch_frame)
    price_s, emissions_s = build_price_emissions_series(network, price_series, emissions_factors)
    storage_s = build_storage_series(network)
    storage_soc_s = build_storage_soc_series(network)
    pathway_summaries = _pathway_period_summaries(
        network,
        generator_dispatch_frame,
        load_dispatch,
        price_series,
        emissions_factors,
        generator_capacity_by_period=generator_capacity_by_period,
        storage_capacity_by_period=storage_capacity_by_period,
        expansion_results=expansion_results,
    )

    # Nodal balance (mean MW per bus). Generation is every injection into the
    # bus — generators plus StorageUnit / Store discharge — and load is the demand
    # plus storage charging, so a bus fed only by a battery no longer reads as
    # zero generation. Links are left out: transmission flow is neither.
    nodal_in: dict[str, float] = defaultdict(float)
    nodal_out: dict[str, float] = defaultdict(float)

    def _accumulate(static: pd.DataFrame, p_frame: pd.DataFrame, bus_col: str, sign: float) -> None:
        if p_frame is None or p_frame.empty or bus_col not in static.columns:
            return
        for unit in p_frame.columns:
            if unit not in static.index:
                continue
            flow = p_frame[unit] * sign  # +: injected into the bus
            bus = str(static.at[unit, bus_col])
            if bus in ("", "nan", "None"):
                continue
            nodal_in[bus] += float(flow.clip(lower=0.0).mean())
            nodal_out[bus] += float((-flow).clip(lower=0.0).mean())

    _accumulate(network.generators, dispatch_frame[[c for c in dispatch_frame.columns if c in network.generators.index]], "bus", 1.0)
    _accumulate(network.storage_units, network.storage_units_t.p, "bus", 1.0)
    _accumulate(network.stores, network.stores_t.p, "bus", 1.0)

    nodal_balance = []
    for bus in network.buses.index:
        bus_loads = network.loads.index[network.loads.bus == bus]
        # load_p_set (dense) includes static-only loads; strict .loc on
        # loads_t.p_set raised KeyError for them and killed the whole run.
        load_val = float(load_p_set.loc[:, bus_loads].sum(axis=1).mean()) if len(bus_loads) else 0.0
        nodal_balance.append({
            "label": bus,
            "load": load_val + nodal_out.get(str(bus), 0.0),
            "generation": nodal_in.get(str(bus), 0.0),
        })
    nodal_balance = sorted(nodal_balance, key=lambda x: x["load"], reverse=True)

    # Line loading. Loading is judged against the SOLVED capacity
    # (s_nom_opt/p_nom_opt where > 0 — equal to the nameplate for
    # non-extendable branches), not the input nameplate: an expanded corridor
    # would otherwise report >100% loading it does not have. Same convention as
    # installed_capacity_series / the LMP decomposition.
    def _branch_capacity(static: pd.DataFrame, name: str, nom_attr: str) -> float:
        opt_attr = f"{nom_attr}_opt"
        if opt_attr in static.columns:
            opt = static.at[name, opt_attr]
            if pd.notna(opt) and float(opt) > 0.0:
                return float(opt)
        nom = static.at[name, nom_attr]
        return float(nom) if pd.notna(nom) and float(nom) > 0.0 else math.inf  # no capacity carries nothing: loading 0

    line_loading = []
    for line in network.lines.index if not network.lines_t.p0.empty else []:
        peak = float((network.lines_t.p0[line].abs() / _branch_capacity(network.lines, line, "s_nom") * 100.0).max())
        line_loading.append({"label": line, "value": peak})
    for link in network.links.index if not network.links_t.p0.empty else []:
        peak = float((network.links_t.p0[link].abs() / _branch_capacity(network.links, link, "p_nom") * 100.0).max())
        line_loading.append({"label": link, "value": peak})
    for transformer in network.transformers.index:
        if not network.transformers_t.p0.empty:
            peak = float((network.transformers_t.p0[transformer].abs() / _branch_capacity(network.transformers, transformer, "s_nom") * 100.0).max())
            line_loading.append({"label": transformer, "value": peak})

    # Transmission stress is a statement about the grid: a conversion link
    # (gas -> power, electrolyser, heat pump) is a plant, not a corridor, so it
    # is left out of the average and the >80 % count. A link is transmission
    # when both ends sit on buses of the same carrier.
    _bus_carrier = (
        network.buses["carrier"].map(lambda c, _flags=electricity_flags(network): "electricity" if is_electricity(c, _flags) else str(c))
        if "carrier" in network.buses.columns
        else None
    )
    _conversion_links: set[str] = set()
    if _bus_carrier is not None and len(network.links) and {"bus0", "bus1"} <= set(network.links.columns):
        for _lk in network.links.index:
            _c0 = _bus_carrier.get(str(network.links.at[_lk, "bus0"]))
            _c1 = _bus_carrier.get(str(network.links.at[_lk, "bus1"]))
            if _c0 is not None and _c1 is not None and _c0 != _c1:
                _conversion_links.add(str(_lk))
    stress_rows = [x for x in line_loading if x["label"] not in _conversion_links]

    total_emissions = sum(emission_totals.values())
    # P28: PyPSA's load-weighted average price (n.statistics.prices); falls back to
    # the snapshot-weighted mean of the per-snapshot system price if unavailable.
    _avg_stat = system_average_price(network, elec_scope)
    average_price = _avg_stat if _avg_stat is not None else weighted_mean(price_series, generator_weights)
    peak_net_load = round(float(load_dispatch.max()))

    # Electricity-only phrasing when the aggregates are scoped to the
    # electricity buses of a sector-coupled model (see elec_scope above).
    _gen_cap_detail = (
        f"{int(_real_gen.sum())} generators on electricity buses (installed, solved p_nom_opt)"
        if elec_scope is not None
        else f"{int(_real_gen.sum())} generators (installed, solved p_nom_opt)"
    )
    _peak_demand_detail = (
        "electricity buses only, from workbook load profile"
        if elec_scope is not None
        else "from workbook load profile"
    )
    _storage_detail = f"{len(network.storage_units)} storage units (installed, solved p_nom_opt)"
    if len(network.stores):
        _storage_detail += f" + {len(network.stores)} stores ({round(store_energy_mwh):,} MWh energy capacity)"
    if pathway_run:
        _gen_cap_detail += "; largest per-period fleet (assets active in each investment period)"
        _storage_detail += "; largest per-period fleet"
    congested = threshold(options, "thresholdCongestedPct")
    summary = [
        {"label": "Generator capacity", "value": f"{round(generator_capacity):,} MW", "detail": _gen_cap_detail},
        {"label": "Storage capacity", "value": f"{round(storage_capacity):,} MW", "detail": _storage_detail},
        {"label": "Peak demand", "value": f"{round(total_load):,} MW", "detail": _peak_demand_detail},
        {"label": "Generator reserve", "value": f"{round(generator_capacity - reserve_requirement):,} MW", "detail": "generator capacity vs peak demand"},
        {"label": "Storage reserve", "value": f"{round(storage_capacity - reserve_requirement):,} MW", "detail": "storage capacity vs peak demand"},
        {"label": "Peak price", "value": f"{round(float(price_series.max())):,} {currency}/MWh", "detail": f"{peak_net_load:,} MW peak load"},
        {"label": "System emissions", "value": emissions_text(total_emissions), "detail": (
            f"Carbon price {float(carbon_price_series.min()):.0f}–{float(carbon_price_series.max()):.0f} {currency}/t (schedule)"
            if carbon_price_series.nunique(dropna=False) > 1
            else f"Carbon price {float(carbon_price_series.iloc[0]):.0f} {currency}/t"
        )},
        {"label": "Transmission stress", "value": f"{round(np.mean([x['value'] for x in stress_rows]) if stress_rows else 0):,}%", "detail": f"{sum(1 for x in stress_rows if x['value'] > congested)} corridors above {congested:g}%"},
    ]

    # Unit-commitment status note
    committable_gens = [g for g in network.generators.index if network.generators.at[g, "committable"]] \
        if "committable" in network.generators.columns else []
    if committable_gens:
        notes.append(
            ("LP-relaxed (linearized)" if oo.linearized_unit_commitment else "MIP")
            + f" unit commitment for {len(committable_gens)} generator(s): {', '.join(committable_gens[:5])}"
            + (" …" if len(committable_gens) > 5 else "") + "."
        )
        if not oo.linearized_unit_commitment and not day_ahead.has_prices(hook_state):
            # A MILP has no duals. PyPSA still populates buses_t.marginal_price,
            # but the values come from whatever the solver left behind and are
            # routinely a flat zero — which reads as "power was free" rather
            # than "this run cannot price". Say so, once, next to the numbers.
            notes.append(
                "Prices from a unit-commitment run are NOT shadow prices — a mixed-integer "
                "problem has no duals, so the marginal prices, capture prices and revenues "
                "below are unreliable (often flat zero). For prices, re-run with Force LP, "
                "or fix the commitment schedule and solve it as an LP."
            )
        if sampling.enabled and sampling.mode != "average":
            # An averaged profile is one contiguous block — no seams to warn about.
            notes.append(
                "Unit commitment with sampled blocks: start-up and min up/down behaviour "
                "at block boundaries is approximate (blocks are stitched as if consecutive)."
            )

    notes.extend([
        f"Backend PyPSA run solved {len(network.snapshots)} hourly snapshots with {len(network.generators)} generators and {len(network.loads)} loads.",
        f"Average price settled at {average_price:.1f} {currency}/MWh and peaked at {float(price_series.max()):.1f} {currency}/MWh.",
        f"Load shedding totalled {float(weighted_sum(load_shed, generator_weights)):.2f} MWh in the run.",
    ])

    # Sampled-blocks test run meta: snapshot_weight = W/M carries the
    # full-window scaling, so W (represented window rows) is recoverable.
    sampling_meta = None
    if sampling.enabled:
        represented_rows = round(snapshot_count * snapshot_weight)
        store_w = float(store_weights.iloc[0]) if len(store_weights) else 1.0
        if sampling.mode == "average":
            # blockCount = periods folded into the average profile.
            block_count = max(1, math.ceil(represented_rows / max(1, sampling.block_size)))
        else:
            block_count = sample_block_indices(0, represented_rows, sampling)[1]
        sampling_meta = {
            "enabled": True,
            "mode": sampling.mode,
            "blockSize": sampling.block_size,
            "blockCount": block_count,
            "gapSnapshots": sampling.gap_snapshots,
            "sampledSnapshots": snapshot_count,
            "representedSnapshots": represented_rows,
            "scale": snapshot_weight / store_w if store_w > 0 else snapshot_weight,
        }

    # MGA near-optimal exploration runs last: it copies the solved network and
    # detaches the solver model, so it must follow every read of the optimum's
    # solution dataframes above. It never mutates the base network's solution.
    near_optimal = (
        build_mga(
            network,
            slack=mga_slack(mga_cfg),
            notes=notes,
            carriers=mga_cfg.get("carriers") or None,
            currency=currency,
            solver_options=(
                merge_solver_options(_build_solver_options(options), oo, options)
                if oo is not None else (solver_options or {})
            ),
            io_api=oo.io_api(_SOLVER_IO_API) if oo is not None else _SOLVER_IO_API,
            multi_investment_periods=pathway.enabled,
            solver_name=oo.solver_name if oo is not None else "highs",
            config=mga_cfg,
            max_carriers=run_limits.of_run(options, "limitMgaCarriers"),
        )
        if mga_enabled
        else None
    )

    # Unit-commitment view (Tier 1) — starts, start-up costs, on/off patterns.
    # Force-LP / linearized unit commitment: the status variables are fractions, which are not a schedule.
    commitment = None if oo.linearized_unit_commitment else build_commitment(network, currency=currency)
    maintenance = build_maintenance(network)
    # PyPSA >= 1.3 piecewise curves: the curve plus its solved *_piecewise_opt (P30).
    piecewise: dict[str, Any] | None = None
    try:
        piecewise = build_piecewise_results(network)
    except Exception as exc:  # noqa: BLE001 - a reporting extra must not sink the run
        notes.append(f"Piecewise-curve results could not be computed: {exc}")
        _log.warning("piecewise results failed: %s", exc)
    # Timestep-weighted ramp-rate limit results — reads solved dispatch deltas
    # against the same per-generator rate/Δt used to build the constraint;
    # None-safe (returns enabled: False) when ramp wasn't configured.
    ramp = extract_ramp_results(network, ramp_cfg)

    # Study modules (market studies, company views, adequacy Monte Carlo, operating reserves, emissions
    # breakdown, demand-response outcome): each reads the solved network and returns its payload keys; every
    # declared key is present (None when the study did not run). See backend/app/hook_registry/module_hooks.py (kind "study").
    module_payload.update(module_hooks.run_studies(ctx))

    # ``outputs`` is built last and is already finite-only (see full_outputs).
    payload = {
        # the annual-budgets module's horizon values (None without a RAGNAROK_AnnualBudgets sheet)
        "annualBudgets": network.meta.get("ragnarok_annual_budgets") if isinstance(network.meta, dict) else None,
        "summary": summary,
        "dispatchSeries": dispatch_s,
        "curtailmentSeries": curtailment_s,
        "generatorDispatchSeries": gen_dispatch_s,
        "systemPriceSeries": price_s,
        "systemEmissionsSeries": emissions_s,
        "storageSeries": storage_s,
        "storageSocSeries": storage_soc_s,
        "nodalPriceSeries": nodal_price_series,
        "carrierMix": carrier_mix,
        "generatorEnergy": generator_energy,
        "dispatchByUnit": unit_dispatch_energy(network, unit_dispatch, unit_carriers),
        "costBreakdown": cost_breakdown,
        "nodalBalance": nodal_balance,
        "lineLoading": line_loading,
        "expansionResults": expansion_results,
        "meritOrder": merit_order,
        "co2Shadow": co2_shadow,
        "appliedConstraints": applied_constraints,
        "generatorEconomics": generator_economics,
        "statistics": statistics,
        "nearOptimal": near_optimal,
        "piecewise": piecewise,
        "commitment": commitment,
        "maintenance": maintenance,
        "ramp": ramp,
        "energyBalance": energy_balance,
        "narrative": list(dict.fromkeys(notes)),  # a rolling run writes the note of a constraint once per solve
        "metricDefinitions": metric_definitions(currency),
        "runMeta": {
            "averageSystemPrice": float(average_price),
            # Sum of the costBreakdown terms before each was rounded to a whole unit.
            "totalCost": total_cost,
            "snapshotCount": snapshot_count,
            "snapshotWeight": snapshot_weight,
            # Sum of PyPSA's snapshot weightings (h): exact for a sampled run, where count x one weight is not.
            "modeledHours": float(generator_weights.sum()),
            # PyPSA's per-snapshot hours (the browser multiplies a window sum by each snapshot's own weight).
            "snapshotWeights": [float(w) for w in generator_weights.to_numpy()],
            "storeWeight": float(store_weights.iloc[0]) if len(store_weights) else snapshot_weight,
            "planningMode": pathway.planning_mode,
            "investmentPeriods": [row.period for row in pathway.periods],
            "rolling": {
                "enabled": rolling.enabled,
                "horizonSnapshots": rolling.horizon_snapshots,
                "horizonHours": rolling.horizon_hours,
                "overlapHours": rolling.overlap_hours,
                "terminalSoc": rolling.terminal_soc,
                "overlapSnapshots": rolling.overlap_snapshots,
                "stepSnapshots": rolling.step_snapshots,
                "windowCount": len(rolling_windows),
                "window": rolling.window_mode,
                "lookaheadHours": rolling.lookahead_hours,
                "windows": rolling_windows,
            } if rolling.enabled else None,
            "sampling": sampling_meta,
            # Echo of the carbon-price schedule the solve received, so stored
            # bundles let client-side History views split carbon per snapshot.
            "carbonPriceSchedule": options.get("carbonPriceSchedule"),
            # What was actually in the network. This used to be emitted only by the
            # imported-result fallback in `from_outputs`, so a real solve stored
            # empty counts and "how big was that run?" had no answer in the run
            # history. Same key set as that path, so the two agree.
            "componentCounts": {
                "buses": len(network.buses),
                "generators": int((~shedding_mask(network.generators)).sum()),
                "loads": len(network.loads),
                "lines": len(network.lines),
                "links": len(network.links),
                "storage_units": len(network.storage_units),
                "transformers": len(network.transformers),
                "stores": len(network.stores),
            },
        },
        "pathway": {
            "enabled": pathway.enabled,
            "periods": [row.period for row in pathway.periods],
            "selectedPeriod": pathway.selected_period or (pathway.periods[0].period if pathway.periods else None),
            "snapshotMappingMode": pathway.snapshot_mapping_mode,
            "summaries": pathway_summaries,
        } if pathway.enabled else None,
        "rolling": {
            "enabled": rolling.enabled,
            "horizonSnapshots": rolling.horizon_snapshots,
            "horizonHours": rolling.horizon_hours,
            "overlapHours": rolling.overlap_hours,
            "terminalSoc": rolling.terminal_soc,
            "overlapSnapshots": rolling.overlap_snapshots,
            "stepSnapshots": rolling.step_snapshots,
            "windowCount": len(rolling_windows),
            "windows": rolling_windows,
        } if rolling.enabled else None,
        "securityConstrained": (
            {
                "enabled": True,
                "branchCount": (
                    len(oo.branch_outages)
                    if oo is not None and oo.branch_outages
                    else len((options.get("securityConstrainedConfig") or {}).get("branchOutages"))
                    if oo is None and (options.get("securityConstrainedConfig") or {}).get("branchOutages")
                    else len(network.lines)
                    + (len(network.transformers) if "transformers" in network.components.keys() else 0)
                ),
            }
            if sclopf_enabled
            else None
        ),
        # Full PyPSA-native output dataset (every output attribute, every
        # component, every snapshot). The frontend turns this into per-asset
        # detail records (`assetDetails`) locally and uses the same cache for
        # Export-Project, so the backend stays a stateless solver.
    }
    payload.update(module_payload)  # the modules' result blocks (see the study / post_solve hooks)
    payload = _sanitize_nonfinite(payload)
    payload["outputs"] = build_full_outputs(network, model)
    return payload
