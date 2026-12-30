"""Convergence-controlled Monte Carlo sampling + PASA-style maintenance placement.

The forced-outage Monte Carlo in ``outage_mc.py`` draws a *fixed* member count
(``nMembers``) and reports a distribution. That leaves a defensibility gap: is
200 members enough? Is 2000 overkill? This module answers that question
directly by drawing the same Markov outage sampler in **incremental batches**
until the running estimate of the target reliability metric (EUE or LOLE) has
stabilised, tracked via its standard error (SE). It composes a second,
independent capability — **maintenance placement** — a simple PASA
("Probabilistic Assessment of System Adequacy")-style heuristic that schedules
each eligible thermal unit's planned-maintenance requirement into the
lowest-net-load window of the horizon, staggering units so the fleet is not
all down at once, and folds the resulting planned-outage mask into the same
availability ensemble the convergence sampler draws.

**A) Convergence-controlled sampling.** Rather than fix M up front, draw
``batchSize`` new members at a time (each batch takes the next sample numbers of
the one ``seed``, so the batch size does not change the members),
accumulate the per-member metric (EUE or LOLE, from the same
``_per_member_metrics`` kernel ``outage_mc.py`` uses), and recompute the
running sample mean and its standard error after every batch:

Algorithm:
    After n accumulated members with per-member metric values
    $\\{x_1, \\dots, x_n\\}$ (EUE in MWh/yr or LOLE in h/yr, each already
    annualised by ``outage_mc``'s per-member kernel):
        $$ \\hat{\\mu}_n = \\frac{1}{n}\\sum_{i=1}^n x_i, \\qquad
           s_n = \\sqrt{\\frac{1}{n-1}\\sum_{i=1}^n (x_i - \\hat{\\mu}_n)^2}, \\qquad
           \\mathrm{SE}_n = \\frac{s_n}{\\sqrt{n}} $$
        ASCII: mean_n = (1/n) sum(x_i); s_n = sample_std(x_i); se_n = s_n / sqrt(n)

    Stop (declare convergence) once the *relative* standard error drops below
    the tolerance, or the estimate itself is ~0 but not zero (a relative criterion
    means little there). With no shortfall in ANY member there is no estimate to
    converge on: sampling goes on to ``maxMembers`` and the result says that
    nothing was seen, not that it converged:
        $$ \\text{stop when } \\quad \\frac{\\mathrm{SE}_n}{|\\hat{\\mu}_n|} < \\text{tolerance}
           \\quad \\text{or} \\quad 0 < |\\hat{\\mu}_n| < \\varepsilon
           \\quad \\text{or} \\quad n \\ge \\text{maxMembers} $$
        ASCII: stop if se_n/|mean_n| < tolerance OR 0 < |mean_n| < eps OR n >= maxMembers

    Neither the relative-SE nor the zero-estimate branch may fire before a
    minimum accumulated member count (``min(maxMembers, max(2*batchSize, minMembers))``)
    is reached: a single lucky batch can read almost no shortfall — tripping
    the zero floor on a genuinely inadequate system — and ``SE`` is undefined
    (0) for n < 2, which would make the relative test trivially true for
    ``batchSize`` 1. The floor never exceeds ``maxMembers`` so a small budget
    still converges once it is exhausted.

    A two-sided confidence interval of level c on the converged (or exhausted)
    estimate uses the normal approximation (valid for n in the
    hundreds-to-thousands the batching produces):
        $$ \\mathrm{CI}_{c} = \\hat{\\mu}_n \\pm \\Phi^{-1}\\!\\left(\\tfrac{1+c}{2}\\right)\\,\\mathrm{SE}_n $$
        ASCII: ci = mean_n -/+ z*se_n, z = inverse normal cdf at (1+c)/2 (1.96 at c = 0.95)

    Symbols: n = accumulated member count; x_i = per-member EUE (MWh/yr) or
    LOLE (h/yr); $\\hat{\\mu}_n$ = running estimate; $s_n$ = running sample
    standard deviation (Bessel-corrected); $\\mathrm{SE}_n$ = standard error of
    the mean; tolerance = target relative SE (dimensionless); $\\varepsilon$ =
    a small absolute floor (``zeroEstimate``) below which the metric is treated as zero.

**B) Maintenance placement.** :func:`backend.app.outages.placement_study.place_maintenance`: one contiguous outage of ``maintenanceWeeks`` for each
eligible unit, in the window with the lowest peak of net load plus what is already out. Its mask is multiplied with the forced-outage mask, so a unit can be
down for either reason. A unit whose maintenance is already decided (dates in the schedule, or placed by the solve) gets no second outage.
"""
from __future__ import annotations

import logging
from collections.abc import Sequence
from statistics import NormalDist
from typing import Any

import numpy as np
import pypsa

from backend.app.hook_registry.table import use
from backend.app.outages.outage_rates import PartialOutages
from backend.results.analysis.reliability.adequacy import (
    StorageFleet,
    extract_storage_fleet,
    maintenance_available_pmax,
    reservoir_inflow,
    storage_dispatch,
)
from backend.results.analysis.reliability.outage_mc import (
    _per_member_metrics,
    _snapshot_label,
)
from backend.results.analysis.reliability.scope import drawn_units, positive, scope_of, study_outages

required_inputs = use("required_inputs.package")
maintenance_schedule = use("outages_app.maintenance_schedule")
decided = use("outages_app.decided")
place_maintenance = use("outages_app.place_maintenance")
sample_outage_masks = use("outages_app.sample_outage_masks")
is_shedding = use("utils.is_shedding")
number = use("utils.number")

_log = logging.getLogger("pypsa.solver")

_DEFAULT_ZERO_ESTIMATE = 1e-6
_DEFAULT_CONFIDENCE = 0.95
# Minimum accumulated members before ANY convergence stop branch may fire.
# Guards against two premature-convergence traps: (a) a single lucky batch that
# happens to draw zero shortfall trips the zero-estimate floor and reports a
# genuinely inadequate system as perfectly reliable; (b) batch_size 1 yields
# se=0 from the n<2 guard, making the relative-SE test trivially true after one
# draw. Effective floor is min(max_members, max(2*batch_size, this)) so a small
# member budget still converges on its full budget rather than being blocked.
_MIN_STOP_MEMBERS = 100

_DEFAULT_TARGET_METRIC = "eue"
_DEFAULT_TOLERANCE = 0.05
_DEFAULT_BATCH_SIZE = 50
_DEFAULT_MAX_MEMBERS = 2000
_DEFAULT_SEED = 42

# Default carriers eligible for planned maintenance when maintenanceCarriers
# is not supplied: anything NOT a variable renewable (mirrors outage_mc's /
# reserves.py's "thermal" convention) is a candidate for scheduled outage.


def maintenance_weeks_of(cfg: dict[str, Any]) -> float:
    """Weeks of planned maintenance of each unit, which the user states when the maintenance is switched on."""
    return required_inputs.value("convergenceConfig", cfg, "maintenanceWeeks")


def _running_se(values: np.ndarray) -> tuple[float, float]:
    """Sample mean and standard error of the mean.

    Args:
        values: 1-D array of per-member metric draws accumulated so far.

    Returns:
        ``(mean, se)``. ``se`` is 0.0 for n < 2 (no dispersion estimate yet).
    """
    n = values.size
    if n == 0:
        return 0.0, 0.0
    mean = float(values.mean())
    if n < 2:
        return mean, 0.0
    std = float(values.std(ddof=1))
    return mean, std / np.sqrt(n)


def run_convergence_sampling(
    names: Sequence[str],
    for_rates: np.ndarray,
    mttr_hours: np.ndarray,
    weights: np.ndarray,
    load: np.ndarray,
    thermal_cap: np.ndarray,
    thermal_pmax: np.ndarray,
    renewable_floor: np.ndarray,
    *,
    target_metric: str,
    tolerance: float,
    batch_size: int,
    max_members: int,
    seed: int,
    modeled_hours: float,
    planned_mask: np.ndarray | None = None,
    partial: PartialOutages | None = None,
    storage_fleet: StorageFleet | None = None,
    hours: np.ndarray | None = None,
    counts: np.ndarray | None = None,
    min_members: int = _MIN_STOP_MEMBERS,
    zero_estimate: float = _DEFAULT_ZERO_ESTIMATE,
    confidence: float = _DEFAULT_CONFIDENCE,
    hours_per_year: float = 8760.0,
) -> dict[str, Any]:
    """Draw the Markov forced-outage sampler in batches until SE stabilises.

    Args:
        names: (G,) names of the thermal generators; each has a random stream of its own.
        for_rates: (G,) forced-outage rate per thermal generator, in [0, 1).
        mttr_hours: (G,) mean time to repair per thermal generator, hours.
        weights: (T,) snapshot weight (h).
        load: (T,) system demand (MW).
        thermal_cap: (G,) rated capacity (MW) per thermal generator.
        thermal_pmax: (T, G) solved availability signal (dimensionless, 0-1)
            per thermal generator.
        renewable_floor: (T,) deterministic renewable + must-run contribution
            (MW), added on top of the sampled thermal availability.
        target_metric: ``"eue"`` (MWh/yr) or ``"lole"`` (h/yr).
        tolerance: Target relative standard error (dimensionless, e.g. 0.05).
        batch_size: Members drawn per batch.
        max_members: Hard cap on accumulated members.
        seed: The seed of the whole run. The batches go on through its sample
            numbers, so the first M members are those of the outage Monte Carlo
            and of the chain with this seed, whatever the batch size.
        modeled_hours: Total modelled window length (h), for annualising.
        planned_mask: Optional (G, T) boolean planned-maintenance mask (True
            = unit forced to zero availability that snapshot). Combined via
            logical AND with each batch's sampled forced-outage mask before
            computing available generation — i.e. a unit is available only
            if it is neither on forced outage nor on planned maintenance.
        partial: The partial state of the units; ``None`` = up and out only.
        storage_fleet: Optional storage resources; each batch's shortfall is
            served by the shared SOC-limited ``adequacy.storage_dispatch``.
        hours: Optional (T,) length of each step by the clock (h); ``None`` =
            ``weights``.
        counts: Optional (G,) units in each row that fail one by one.
        min_members: Members drawn before a stop is allowed, whatever the error (never below two batches, never above ``max_members``).
        hours_per_year: Hours of the year that the window is scaled to.
        zero_estimate: Estimate (in the unit of the metric) below which the relative error is not asked for.
        confidence: Two-sided level of the confidence interval, in (0, 1).

    Returns:
        Dict with ``achievedMembers``, ``converged``, ``noShortfall`` (no member
        had any: nothing to converge on), ``notSampled`` (why nothing was drawn, else ``None``; then the estimate is that of the supply without
        outages and nothing has converged), ``estimate``, ``ciLow``, ``ciHigh``, ``unit``, and ``trace`` (list of
        ``{"members", "estimate", "se"}`` after each batch).

    Algorithm:
        See module docstring, section A. Per-member EUE/LOLE from
        ``outage_mc._per_member_metrics`` are pure per-draw scalars, so
        batches can be concatenated into one running array without
        re-deriving anything from ``compute_adequacy`` (which only reports
        ensemble aggregates, not the per-member array) beyond the annualising
        scale, computed once up front from ``modeled_hours``.
    """
    if target_metric not in ("eue", "lole"):
        target_metric = _DEFAULT_TARGET_METRIC
    unit = "MWh/yr" if target_metric == "eue" else "h/yr"

    annual_scale = hours_per_year / modeled_hours if modeled_hours > 0 else 1.0

    G = thermal_cap.shape[0]
    T = weights.shape[0]

    trace: list[dict[str, Any]] = []
    accumulated = np.empty(0, dtype=float)
    achieved_members = 0
    converged = False

    if G == 0 or T == 0 or batch_size <= 0 or max_members <= 0:
        fixed = 0.0
        if T:
            available = (renewable_floor + thermal_pmax @ thermal_cap if G else renewable_floor)[None, :]
            if storage_fleet is not None and len(storage_fleet):
                available = available + storage_dispatch(available, load, weights, storage_fleet)
            lole, eue = _per_member_metrics(available, load, weights, annual_scale=annual_scale)
            fixed = round(float((eue if target_metric == "eue" else lole)[0]), 4)
        return {
            "achievedMembers": 0,
            "converged": False,
            "noShortfall": not fixed,
            "notSampled": "no unit has an outage to draw" if G == 0 else "the run has no snapshot" if T == 0 else "the batch size and the highest number of members must be above 0",
            "estimate": fixed,
            "ciLow": fixed,
            "ciHigh": fixed,
            "unit": unit,
            "trace": [],
        }

    # No stop branch may fire before this many members have accumulated (but
    # never more than the member budget, so a small run still converges on its
    # full budget). See _MIN_STOP_MEMBERS.
    min_stop = min(max_members, max(2 * batch_size, min_members))

    while achieved_members < max_members:
        remaining = max_members - achieved_members
        this_batch = min(batch_size, remaining)
        mask = sample_outage_masks(
            names, for_rates, mttr_hours, weights if hours is None else hours, n_members=this_batch, seed=seed, partial=partial, counts=counts,
            first=achieved_members + 1,
        )  # (m, G, T)
        if planned_mask is not None and planned_mask.size:
            mask = mask * planned_mask[None, :, :]

        available = np.einsum("g,tg,mgt->mt", thermal_cap, thermal_pmax, mask)
        available = available + renewable_floor[None, :]
        if storage_fleet is not None and len(storage_fleet):
            available = available + storage_dispatch(available, load, weights, storage_fleet)

        lole_batch, eue_batch = _per_member_metrics(
            available, load, weights, annual_scale=annual_scale
        )
        batch_values = eue_batch if target_metric == "eue" else lole_batch

        accumulated = np.concatenate([accumulated, batch_values])
        achieved_members = accumulated.size

        mean, se = _running_se(accumulated)
        trace.append(
            {
                "members": int(achieved_members),
                "estimate": round(float(mean), 4),
                "se": round(float(se), 4),
            }
        )

        if achieved_members < min_stop:
            # Too few members to trust either stop test yet: a lucky zero batch
            # would trip the zero floor, and se is unreliable (0.0 for n<2).
            continue

        if not accumulated.any():
            continue  # nothing seen: no estimate whose error could be small
        if abs(mean) < zero_estimate:
            converged = True
            break
        if se / abs(mean) < tolerance:
            converged = True
            break

    mean, se = _running_se(accumulated)
    z = NormalDist().inv_cdf(0.5 + confidence / 2.0)
    ci_low = mean - z * se
    ci_high = mean + z * se

    return {
        "achievedMembers": int(achieved_members),
        "converged": bool(converged),
        "noShortfall": not accumulated.any(),
        "notSampled": None,
        "estimate": round(float(mean), 4),
        "ciLow": round(float(ci_low), 4),
        "ciHigh": round(float(ci_high), 4),
        "unit": unit,
        "trace": trace,
    }


def build_convergence(
    network: pypsa.Network,
    options: dict[str, Any] | None,
    model: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Convergence-controlled outage MC + optional maintenance placement.

    Reads ``options["convergenceConfig"]``; returns ``None`` when the feature
    is disabled/absent, the network has no successful solve, there are no
    snapshots/loads, or there are no thermal (non-variable-renewable)
    generators to sample outages over.

    Args:
        network: solved ``pypsa.Network``.
        options: run options; reads the ``convergenceConfig`` block.
        model: the run's workbook rows, for the per-unit outage columns (:mod:`backend.app.outages.outage_rates`).

    Returns:
        The ``"convergenceSampling"`` payload dict (see module docstring for
        the contract), or ``None``.
    """
    cfg = (options or {}).get("convergenceConfig") or {}
    if not bool(cfg.get("enabled")):
        return None
    if not getattr(network, "is_solved", False):
        return None

    snapshots = network.snapshots
    T = len(snapshots)
    if T == 0 or len(network.loads) == 0:
        return None

    target_metric = str(cfg.get("targetMetric", _DEFAULT_TARGET_METRIC) or _DEFAULT_TARGET_METRIC).lower()
    if target_metric not in ("eue", "lole"):
        raise ValueError(f"targetMetric {target_metric!r} is not eue or lole")
    tolerance = number(cfg.get("tolerance"), _DEFAULT_TOLERANCE)  # 0 or below: all of maxMembers are drawn
    batch_size = positive(cfg.get("batchSize"), _DEFAULT_BATCH_SIZE, "batchSize")
    max_members = positive(cfg.get("maxMembers"), _DEFAULT_MAX_MEMBERS, "maxMembers")
    min_members = int(number(cfg.get("minMembers"), _MIN_STOP_MEMBERS))
    seed = int(cfg.get("seed", _DEFAULT_SEED) if cfg.get("seed") is not None else _DEFAULT_SEED)
    study_rate, study_repair = study_outages(cfg)
    zero_estimate = number(cfg.get("zeroEstimate"), _DEFAULT_ZERO_ESTIMATE)
    confidence = number(cfg.get("confidenceLevel"), _DEFAULT_CONFIDENCE)
    if not 0 < confidence < 1:
        raise ValueError(f"confidenceLevel {confidence:g} must be above 0 and below 1")

    maintenance_enabled = bool(cfg.get("maintenanceEnabled"))
    maintenance_weeks = maintenance_weeks_of(cfg) if maintenance_enabled else 0.0
    requested_maintenance_carriers = cfg.get("maintenanceCarriers")

    scope = scope_of(network, options, model)
    gens = network.generators
    if len(gens) == 0:
        return None

    pmax = maintenance_available_pmax(network)
    cap_col = "p_nom_opt" if "p_nom_opt" in gens.columns else "p_nom"

    thermal_names: list[str] = []
    thermal_cap_list: list[float] = []
    thermal_carrier_list: list[str] = []

    renewable_floor = np.zeros(T)

    _, not_power = reservoir_inflow(network)
    for g in gens.index:
        name = str(g)
        if is_shedding(name) or name in not_power or scope.leaves_out(name):  # water of a reservoir is counted by the storage kernel
            continue
        carrier = str(gens.at[g, "carrier"]) if "carrier" in gens.columns else ""
        cap = float(gens.at[g, cap_col]) if cap_col in gens.columns else 0.0
        if cap <= 0:
            continue
        if scope.follows_weather(name, carrier):
            renewable_floor += cap * pmax[g].to_numpy()
            continue
        thermal_names.append(name)
        thermal_cap_list.append(cap)
        thermal_carrier_list.append(carrier)

    drawn = drawn_units(scope, thermal_names, thermal_cap_list, thermal_carrier_list, maintenance_available_pmax(network, draws=thermal_names),
                        study_rate=study_rate, study_repair_hours=study_repair, block="convergenceConfig")
    if not drawn.names:
        return None
    n_generators = len(thermal_names)  # the maintenance is placed for these; the converters come after them
    thermal_names, thermal_carrier_list, thermal_cap, thermal_pmax = drawn.names, drawn.carriers, drawn.capacity, drawn.pmax
    for_rates, mttr_hours, partial = drawn.rates, drawn.repair_hours, drawn.partial

    weights = network.snapshot_weightings["generators"].reindex(snapshots).fillna(1.0).to_numpy()
    load = scope.load()
    modeled_hours = float(weights.sum())

    # ── Optional maintenance placement ──────────────────────────────────────
    maintenance_payload: dict[str, Any] | None = None
    planned_mask: np.ndarray | None = None
    if maintenance_enabled:
        if requested_maintenance_carriers:
            eligible_idx = [
                i for i, c in enumerate(thermal_carrier_list[:n_generators]) if c in requested_maintenance_carriers
            ]
        else:
            eligible_idx = list(range(n_generators))

        if eligible_idx:
            net_load = load - renewable_floor
            eligible_names = [thermal_names[i] for i in eligible_idx]
            eligible_caps = thermal_cap[eligible_idx]
            is_decided, out = decided(network, model, thermal_names[:n_generators])
            already_out_mw = thermal_cap[:n_generators] @ out
            eligible_mask, schedule = place_maintenance(
                eligible_names, eligible_caps, net_load, weights,
                maintenance_weeks=maintenance_weeks, is_decided=is_decided[eligible_idx], already_out_mw=already_out_mw,
            )
            kept = [thermal_names[i] for i in eligible_idx if is_decided[i]]
            planned_mask = np.ones((len(thermal_names), T), dtype=bool)
            for row, i in enumerate(eligible_idx):
                planned_mask[i, :] = eligible_mask[row, :]

            labels = [_snapshot_label(s) for s in snapshots]
            # ``schedule`` comes back in PLACEMENT order (largest capacity
            # first), NOT eligible-list order, so the carrier must be looked
            # up by unit name — indexing thermal_carrier_list by the row's
            # position would attribute another unit's carrier whenever the
            # fleet isn't already sorted by descending capacity.
            carrier_by_unit = {thermal_names[i]: thermal_carrier_list[i] for i in eligible_idx}
            schedule_rows = [
                {
                    "unit": name,
                    "carrier": carrier_by_unit[name],
                    "startLabel": labels[start],
                    "weeks": round(maintenance_weeks, 3),
                }
                for name, start, _length in schedule
            ]

            # Before/after planning-reserve-margin summary: peak(net_load) vs
            # peak(net_load - committed planned-outage MW) — the worst-case
            # margin impact of the schedule, evaluated at solved (no forced
            # outage) availability so it isolates the maintenance effect.
            planned_outage_mw = already_out_mw.copy()
            for row, _i in enumerate(eligible_idx):
                planned_outage_mw += eligible_caps[row] * (~eligible_mask[row, :])
            peak_net_load_before = float(net_load.max()) if T else 0.0
            peak_net_load_after = float((net_load + planned_outage_mw).max()) if T else 0.0
            total_thermal_cap = float(thermal_cap.sum())
            margin_before = total_thermal_cap - peak_net_load_before
            margin_after = total_thermal_cap - peak_net_load_after

            maintenance_payload = {
                "enabled": True,
                "schedule": schedule_rows,
                "summary": [
                    {
                        "label": "Units scheduled",
                        "value": str(len(schedule_rows)),
                        "detail": f"{maintenance_weeks:g} weeks/yr each, staggered",
                    },
                    *([{
                        "label": "Units with maintenance of their own",
                        "value": str(len(kept)),
                        "detail": f"no second outage: {', '.join(kept)}",
                    }] if kept else []),
                    {
                        "label": "Peak net load (before)",
                        "value": f"{peak_net_load_before:,.1f} MW",
                        "detail": "load minus deterministic renewable/must-run output",
                    },
                    {
                        "label": "Peak net load (after)",
                        "value": f"{peak_net_load_after:,.1f} MW",
                        "detail": "with scheduled planned outages removed from availability",
                    },
                    {
                        "label": "Planning reserve margin (before -> after)",
                        "value": f"{margin_before:,.1f} -> {margin_after:,.1f} MW",
                        "detail": f"thermal nameplate {total_thermal_cap:,.1f} MW minus peak net load",
                    },
                ],
            }
        else:
            maintenance_payload = {
                "enabled": True,
                "schedule": [],
                "summary": [
                    {
                        "label": "Units scheduled",
                        "value": "0",
                        "detail": "no eligible thermal unit matched maintenanceCarriers",
                    }
                ],
            }
    else:
        maintenance_payload = None

    # Storage serves shortfall through the shared SOC-limited kernel
    # (adequacy.storage_dispatch), per sampled member. It is deliberately not
    # folded into `renewable_floor`, which also drives the maintenance
    # placement's net-load heuristic.
    storage_fleet = scope.fleet(extract_storage_fleet(network))

    result = run_convergence_sampling(
        thermal_names, for_rates, mttr_hours, weights, load, thermal_cap, thermal_pmax, renewable_floor,
        target_metric=target_metric, tolerance=tolerance, batch_size=batch_size,
        max_members=max_members, seed=seed, modeled_hours=modeled_hours,
        planned_mask=planned_mask, storage_fleet=storage_fleet, partial=partial,
        hours=maintenance_schedule.step_hours(snapshots, weights), counts=drawn.counts, min_members=min_members, hours_per_year=scope.hours_per_year,
        zero_estimate=zero_estimate, confidence=confidence,
    )

    nothing_seen = result["noShortfall"]
    summary = [
        {
            "label": f"{target_metric.upper()} estimate",
            "value": f"{result['estimate']:,.2f} {result['unit']}",
            "detail": (
                "the supply without outages: nothing was drawn" if result["notSampled"]
                else "no shortfall in any member: no estimate, and no confidence interval" if nothing_seen
                else f"{100 * confidence:.4g}% CI [{result['ciLow']:,.2f}, {result['ciHigh']:,.2f}] {result['unit']}"
            ),
        },
        {
            "label": "Members drawn",
            "value": str(result["achievedMembers"]),
            "detail": (
                f"converged at tolerance {tolerance:.2%}" if result["converged"]
                else result["notSampled"] if result["notSampled"]
                else f"stopped at maxMembers={max_members}; no shortfall seen, so nothing to converge on" if nothing_seen
                else f"stopped at maxMembers={max_members} before converging"
            ),
        },
        {
            "label": "Thermal units sampled",
            "value": str(len(thermal_names)),
            "detail": f"seed {seed}, batch size {batch_size}, no stop before {min(max_members, max(2 * batch_size, min_members))} members",
        },
    ]

    notes = [*scope.notes, *([f"{drawn.from_study} generator(s) have the forced outage rate of the study, {study_rate:g}."] if drawn.from_study else [])]
    if result["notSampled"]:
        notes.append(f"Nothing was drawn, so nothing has converged: {result['notSampled']}.")
    elif nothing_seen:
        notes.append(
            f"No shortfall in any of the {result['achievedMembers']} members, so there is no {target_metric.upper()} estimate to converge on: "
            "this shows that a shortfall is rare, not that it never happens."
        )
    elif not result["converged"]:
        notes.append(
            f"Did not reach the target relative standard error ({tolerance:.2%}) "
            f"within maxMembers={max_members}; the estimate's CI may still be wide."
        )
    note = " ".join(notes) or None

    _log.info(
        "convergence: metric=%s members=%d converged=%s estimate=%.3f %s (CI [%.3f, %.3f])",
        target_metric, result["achievedMembers"], result["converged"],
        result["estimate"], result["unit"], result["ciLow"], result["ciHigh"],
    )

    return {
        "enabled": True,
        "targetMetric": target_metric,
        "tolerance": tolerance,
        "achievedMembers": result["achievedMembers"],
        "converged": result["converged"],
        "noShortfall": result["noShortfall"],
        "notSampled": result["notSampled"],
        "estimate": result["estimate"],
        "ciLow": result["ciLow"],
        "ciHigh": result["ciHigh"],
        "unit": result["unit"],
        "trace": result["trace"],
        "maintenance": maintenance_payload,
        "summary": summary,
        "note": note,
    }
