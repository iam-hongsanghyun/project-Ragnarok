"""ELCC / capacity credit — post-process reliability accreditation.

Resource adequacy (``adequacy.py``) and the thermal forced-outage Monte Carlo
(``outage_mc.py``) both ask "how reliable is the system, given variability and
outages?" This module answers the complementary *accreditation* question every
IRP and capacity market eventually has to answer: **how much is a given
resource class actually worth, expressed in the currency regulators and
markets understand — perfectly-firm MW?**

**Effective Load-Carrying Capability (ELCC).** The ELCC of a resource class
(a carrier — wind, solar, storage, …) is the amount of hypothetical, always-
available ("perfectly firm") capacity that would deliver the *same* system
reliability (loss-of-load expectation, LOLE) as the resource actually
provides. It is the standard "1-in-10" capacity-accreditation metric: a
1,000 MW wind fleet with an ELCC% of 15% is accredited only 150 MW of firm
capacity in a resource-adequacy / capacity-market study, because that is the
firm-MW-equivalent contribution its variable, correlated-with-load output
actually makes to keeping the lights on.

This module is a **strict post-process** (no re-solve): it reuses the exact
outage-inclusive availability ensemble machinery from ``outage_mc.py`` (the
two-state Markov thermal-outage sampler over thermal units, deterministic or
ensemble renewable availability) and the ``compute_adequacy`` LOLE kernel from
``adequacy.py``, then runs a bisection search per carrier.

Algorithm:
    Let ``avail_full`` (M, T) be the full-system available-generation ensemble
    (thermal units subject to Markov forced outage, renewables at their solved
    availability or ensemble draws — identical construction to
    ``build_outage_mc``). Baseline reliability:
        $$ \\mathrm{LOLE}_{\\text{base}} = \\mathrm{LOLE}(\\text{avail\\_full}) $$
        ASCII: LOLE_base = LOLE(avail_full)

    Storage is not additive firm MW. ``avail_full`` includes the discharge of the
    SOC-limited kernel ``adequacy.storage_dispatch`` (power, energy, efficiency,
    recharge only from surplus and natural inflow); removing a storage carrier drops its units from
    the fleet, and for any carrier the remaining storage is re-dispatched on
    ``avail_without + F`` for every probed $F$. A 0.25 h and an 8 h battery of
    equal power therefore get different ELCC.

    For a target carrier c with nameplate capacity $N_c$ (MW), remove every
    generator/storage unit of that carrier from the ensemble (their MW
    contribution, additive across units, is simply subtracted):
        $$ \\text{avail\\_without}_{m,t} = \\text{avail\\_full}_{m,t} - \\sum_{g \\in c} \\text{contrib}_{g,m,t} $$
        ASCII: avail_without[m,t] = avail_full[m,t] - sum_{g in c} contrib[g,m,t]

    Because removing capacity cannot improve reliability,
    $\\mathrm{LOLE}(\\text{avail\\_without}) \\ge \\mathrm{LOLE}_{\\text{base}}$. Adding a
    constant firm block $F$ (MW, present at every member/snapshot, i.e. never
    on outage) to ``avail_without`` is a monotonically non-increasing function
    of $F$ in LOLE space, so the ELCC is the unique $F^\\*$ solving:
        $$ \\mathrm{LOLE}\\big(\\text{avail\\_without} + F^\\*\\big) = \\mathrm{LOLE}_{\\text{base}}, \\qquad F^\\* \\in [0, N_c] $$
        ASCII: find F* in [0, N_c] such that LOLE(avail_without + F*) == LOLE_base

    found by bisection on $F$ (LOLE is a non-increasing step function of F —
    not strictly monotonic/continuous because the underlying shortfall
    indicator is discrete across members/snapshots — so bisection targets the
    smallest $F$ achieving LOLE $\\le$ LOLE_base within tolerance, which is well
    defined because the function is monotone non-increasing even where flat).
    Capacity credit as a fraction of nameplate:
        $$ \\mathrm{ELCC\\%}_c = 100 \\cdot F^\\*_c / N_c $$
        ASCII: ELCC_pct = 100 * F_star / N_c

    Interpretation of edge cases: if removing carrier c does not change LOLE
    at all (the resource never has output at the system's scarcity
    snapshots — e.g. an evening-peaking system with only solar), $F^\\*=0$
    (bisection converges immediately since ``avail_without`` already meets
    the baseline). If the carrier is perfectly firm (no forced outage, flat
    ``p_max_pu``$\\equiv1$), removing then replacing its full nameplate as an
    always-on firm block reproduces ``avail_full`` exactly, so $F^\\* \\to N_c$
    (ELCC% -> 100%).

Symbols: M = ensemble members; T = snapshots; $N_c$ = nameplate MW of carrier
c (sum of ``p_nom``/``p_nom_opt`` over its generators + storage units);
LOLE = loss-of-load expectation (h/yr, annualised by ``compute_adequacy``);
$F$ = candidate/solved firm-MW block (MW), constant across members and
snapshots by construction (that is precisely what "perfectly firm" means).
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

import numpy as np
import pypsa

from backend.app.hook_registry.table import use
from backend.results.analysis.reliability.adequacy import (
    compute_adequacy,
    extract_storage_fleet,
    maintenance_available_pmax,
    reservoir_inflow,
    storage_dispatch,
)
from backend.results.analysis.reliability.scope import drawn_units, positive, scope_of

maintenance_schedule = use("outages_app.maintenance_schedule")
sample_outage_masks = use("outages_app.sample_outage_masks")
is_shedding = use("utils.is_shedding")
number = use("utils.number")
carrier_color = use("engine.carrier_color")

_log = logging.getLogger("pypsa.solver")

_EPS = 1e-9

_DEFAULT_N_MEMBERS = 200
_DEFAULT_SEED = 42
_DEFAULT_FOR = 0.05
_DEFAULT_MTTR_HOURS = 48.0
_DEFAULT_TOLERANCE_HOURS = 0.05
_MAX_BISECTION_ITERS = 20


def _lole_of(
    available: np.ndarray,
    load: np.ndarray,
    weights: np.ndarray,
    modeled_hours: float,
    hours_per_year: float = 8760.0,
) -> float:
    """Thin wrapper: LOLE (h/yr) of an availability ensemble via ``compute_adequacy``.

    Args:
        available: (M, T) available generation (MW) per member/snapshot.
        load: (T,) demand (MW).
        weights: (T,) snapshot weight (h).
        modeled_hours: Total modelled window length (h), for annualising.

    Returns:
        Annualised loss-of-load expectation, hours/year.
    """
    return float(compute_adequacy(available, load, weights, modeled_hours=modeled_hours, hours_per_year=hours_per_year)["lole"])


def smallest_firm_block(
    lole_at: Callable[[float], float], block_mw: float, target_lole: float, *, tolerance_hours: float = _DEFAULT_TOLERANCE_HOURS, max_iters: int = _MAX_BISECTION_ITERS,
) -> float:
    """Smallest firm MW, at most ``block_mw``, with ``lole_at(MW) <= target_lole + tolerance_hours`` (h/yr): the bisection of :func:`_elcc_for_carrier`."""
    if block_mw <= _EPS:
        return 0.0

    lole_lo = lole_at(0.0)
    if lole_lo <= target_lole + tolerance_hours:
        # Removing the carrier didn't (meaningfully) worsen reliability — it
        # was never on the margin at scarcity snapshots. ELCC ~ 0.
        return 0.0

    lole_hi = lole_at(block_mw)
    if lole_hi > target_lole + tolerance_hours:
        # Even a full-nameplate firm block doesn't fully recover baseline
        # reliability (can happen with the discrete, member-based LOLE
        # kernel near a tight tolerance) — clamp to nameplate rather than
        # searching outside the resource's own physical size.
        return float(block_mw)

    # Bisect on the BRACKET width (not on "first F within tolerance"): LOLE is
    # a coarse step function of F (it only moves when a member/snapshot
    # crosses the shortfall threshold), so the first mid whose LOLE happens to
    # land within tolerance of baseline is not necessarily the smallest such
    # F — e.g. with a hard load threshold, any F past the gap gives LOLE=0,
    # and stopping at the first such mid overstates ELCC. Instead keep
    # narrowing [lo, hi] by the sign of (LOLE(mid) - baseline) every
    # iteration; `hi` is always a value known to reach baseline (within
    # tolerance) and `lo` is always known not to, so `hi` converges to the
    # minimal firm MW that restores baseline reliability. An early exit is
    # still safe once the bracket itself is tight relative to nameplate.
    lo, hi = 0.0, float(block_mw)
    min_bracket = max(block_mw * 1e-6, 1e-6)
    for _ in range(max_iters):
        mid = 0.5 * (lo + hi)
        lole_mid = lole_at(mid)
        if lole_mid > target_lole + tolerance_hours:
            # Still under-firmed relative to baseline reliability — need more F.
            lo = mid
        else:
            # At or below baseline (within tolerance) — F could be smaller;
            # hi tracks the tightest known "sufficient" F.
            hi = mid
        if (hi - lo) < min_bracket:
            break
    return float(np.clip(hi, 0.0, block_mw))


def _elcc_for_carrier(
    available_without: np.ndarray,
    load: np.ndarray,
    weights: np.ndarray,
    modeled_hours: float,
    nameplate_mw: float,
    baseline_lole: float,
    *,
    tolerance_hours: float = _DEFAULT_TOLERANCE_HOURS,
    max_iters: int = _MAX_BISECTION_ITERS,
    storage_fn: Callable[[np.ndarray], np.ndarray] | None = None,
    hours_per_year: float = 8760.0,
) -> float:
    """Bisect the firm MW block that restores baseline LOLE.

    Args:
        available_without: (M, T) system availability with the carrier's
            units removed.
        load: (T,) demand (MW).
        weights: (T,) snapshot weight (h).
        modeled_hours: Total modelled window length (h).
        nameplate_mw: Upper bracket for the firm block (the carrier's own
            nameplate capacity — a perfectly firm resource cannot be worth
            more than its own nameplate).
        baseline_lole: Full-system LOLE (h/yr) to match.
        tolerance_hours: Convergence tolerance on LOLE (h/yr).
        max_iters: Bisection iteration cap.
        storage_fn: Optional ``generation (M, T) -> storage discharge (M, T)``
            (the shared SOC-limited kernel over the *remaining* storage). It
            is re-run on ``available_without + F`` for every probed ``F``,
            because firm capacity changes how much the storage has to cover.

    Returns:
        ELCC in MW, clamped to ``[0, nameplate_mw]``.

    Algorithm:
        See module docstring. Bisection on F in [lo, hi] = [0, nameplate_mw].
        LOLE(without + F) is non-increasing in F (adding firm capacity never
        hurts reliability), so:
          - lole(0) <= baseline (removing the carrier didn't hurt reliability
            at all): ELCC is 0.
          - lole(nameplate_mw) > baseline (even the full nameplate, added
            firm, does not reach baseline — should not happen when the
            carrier's own presence achieved the baseline, but guarded):
            clamp to nameplate_mw.
          - otherwise: bisect on the BRACKET, not on "first F within
            tolerance". LOLE is a coarse step function of F (only moves when
            a member/snapshot crosses the shortfall threshold), so the first
            probed F whose LOLE happens to land within tolerance is not
            necessarily the *smallest* such F. Track `lo` (known
            under-firmed) and `hi` (known sufficient, within tolerance) each
            iteration by the sign of LOLE(mid) - baseline; `hi` converges to
            the minimal firm MW that restores baseline reliability, which is
            what "ELCC" means (the smallest firm-MW block giving equal
            reliability, not merely a sufficient one).
    """
    def lole_at(f: float) -> float:
        generation = available_without + f
        if storage_fn is not None:
            generation = generation + storage_fn(generation)
        return _lole_of(generation, load, weights, modeled_hours, hours_per_year)

    return smallest_firm_block(lole_at, nameplate_mw, baseline_lole, tolerance_hours=tolerance_hours, max_iters=max_iters)


def build_elcc(
    network: pypsa.Network,
    options: dict[str, Any] | None,
    model: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Effective Load-Carrying Capability per carrier, post-process.

    Reads ``options["elccConfig"]``; returns ``None`` when the feature is
    disabled/absent, the network has no successful solve, there are no
    snapshots/loads, or there is no target carrier with nameplate capacity to
    evaluate.

    Args:
        network: solved ``pypsa.Network``.
        options: run options; reads the ``elccConfig`` block.
        model: the run's workbook rows, for the per-unit outage columns (:mod:`backend.app.outages.outage_rates`).

    Returns:
        The ``"elcc"`` payload dict (see the algorithm docs for the contract),
        or ``None``.
    """
    cfg = (options or {}).get("elccConfig") or {}
    if not bool(cfg.get("enabled")):
        return None
    if not getattr(network, "is_solved", False):
        return None

    snapshots = network.snapshots
    T = len(snapshots)
    if T == 0 or len(network.loads) == 0:
        return None

    n_members = positive(cfg.get("nMembers"), _DEFAULT_N_MEMBERS, "nMembers")
    tolerance_hours = number(cfg.get("toleranceHours"), _DEFAULT_TOLERANCE_HOURS)
    seed = int(cfg.get("seed", _DEFAULT_SEED) if cfg.get("seed") is not None else _DEFAULT_SEED)
    for_fallback = float(
        cfg.get("forcedOutageRate", _DEFAULT_FOR) if cfg.get("forcedOutageRate") is not None else _DEFAULT_FOR
    )
    mttr_fallback = float(
        cfg.get("mttrHours", _DEFAULT_MTTR_HOURS) if cfg.get("mttrHours") is not None else _DEFAULT_MTTR_HOURS
    )

    scope = scope_of(network, options, model)
    gens = network.generators
    if len(gens) == 0:
        return None

    pmax = maintenance_available_pmax(network)
    cap_col = "p_nom_opt" if "p_nom_opt" in gens.columns else "p_nom"

    # ── Classify generators: thermal (Markov-outage-sampled) vs variable
    # renewable (deterministic solved availability — same split as
    # outage_mc.build_outage_mc, with includeRenewableEnsemble omitted here:
    # ELCC studies the resource's OWN contribution against a fixed, realistic
    # backdrop, so renewables (other than the carrier under study) are held at
    # their solved availability rather than perturbed. ──────────────────────
    thermal_names: list[str] = []
    thermal_cap_list: list[float] = []
    thermal_carrier_list: list[str] = []

    renewable_names: list[str] = []
    renewable_caps: list[float] = []
    renewable_base_cf: list[np.ndarray] = []
    renewable_carrier_list: list[str] = []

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
            renewable_names.append(name)
            renewable_caps.append(cap)
            renewable_base_cf.append(pmax[g].to_numpy())
            renewable_carrier_list.append(carrier)
            continue
        thermal_names.append(name)
        thermal_cap_list.append(cap)
        thermal_carrier_list.append(carrier)

    # Storage (StorageUnit, and Store + Link charger/discharger) is dispatched by
    # the shared SOC-limited kernel against each member's shortfall — a unit is
    # worth its power AND its energy, not its nameplate MW at every snapshot.
    fleet = scope.fleet(extract_storage_fleet(network))
    drawn = drawn_units(scope, thermal_names, thermal_cap_list, thermal_carrier_list, maintenance_available_pmax(network, draws=thermal_names),
                        default_rate=for_fallback, default_repair_hours=mttr_fallback)
    thermal_names, thermal_carrier_list, thermal_cap_list = drawn.names, drawn.carriers, list(drawn.capacity)
    storage_carrier_list = list(fleet.carriers)

    all_carriers_present = sorted(
        set(thermal_carrier_list) | set(renewable_carrier_list) | set(storage_carrier_list)
    )
    if not all_carriers_present:
        return None

    requested_carriers = cfg.get("carriers")
    if requested_carriers:
        target_carriers = [c for c in requested_carriers if c in all_carriers_present]
        missing = [c for c in requested_carriers if c not in all_carriers_present]
        if missing:
            scope.notes.append(f"No capacity of these carriers, so no capacity credit: {', '.join(missing)}.")
    else:
        # Default: variable-renewable carriers present, plus storage carriers
        # if present. Evaluating a thermal carrier is allowed (via an explicit
        # `carriers` override) but is not the default target — its own
        # near-nameplate ELCC is not usually the headline question.
        target_carriers = sorted(
            set(renewable_carrier_list) | set(storage_carrier_list)
        )
    if not target_carriers:
        raise ValueError(" ".join(scope.notes) or "the model has no weather-driven carrier and no storage: name the carriers")

    weights = network.snapshot_weightings["generators"].reindex(snapshots).fillna(1.0).to_numpy()
    load = scope.load()
    modeled_hours = float(weights.sum())

    # ── Build the full-system availability ensemble (M, T), identical
    # construction to outage_mc.build_outage_mc: thermal units under a shared
    # Markov outage mask, renewables at solved (deterministic) availability. ──
    thermal_cap, thermal_pmax = drawn.capacity, drawn.pmax

    if thermal_names:
        mask = sample_outage_masks(thermal_names, drawn.rates, drawn.repair_hours, maintenance_schedule.step_hours(snapshots, weights), n_members=n_members, seed=seed,
                                   counts=drawn.counts,
                                   partial=drawn.partial)  # (M, G, T)
        thermal_contrib = np.einsum("g,tg,mgt->mt", thermal_cap, thermal_pmax, mask)  # (M, T)
    else:
        thermal_contrib = np.zeros((n_members, T))

    renewable_contrib_by_carrier: dict[str, np.ndarray] = {}
    for _name, cap, base, carrier in zip(renewable_names, renewable_caps, renewable_base_cf, renewable_carrier_list):
        contrib = cap * np.broadcast_to(base, (n_members, T))
        renewable_contrib_by_carrier.setdefault(carrier, np.zeros((n_members, T)))
        renewable_contrib_by_carrier[carrier] = renewable_contrib_by_carrier[carrier] + contrib

    renewable_total = np.zeros((n_members, T))
    for contrib in renewable_contrib_by_carrier.values():
        renewable_total = renewable_total + contrib
    available_gen = thermal_contrib + renewable_total
    available_full = available_gen
    if len(fleet):
        available_full = available_gen + storage_dispatch(available_gen, load, weights, fleet)
    baseline_lole = _lole_of(available_full, load, weights, modeled_hours, scope.hours_per_year)

    # Per-carrier nameplate: thermal + renewable + storage members of that
    # carrier (a carrier may in principle span component types).
    thermal_cap_by_carrier: dict[str, float] = {}
    for cap, carrier in zip(thermal_cap_list, thermal_carrier_list):
        thermal_cap_by_carrier[carrier] = thermal_cap_by_carrier.get(carrier, 0.0) + cap
    renewable_cap_by_carrier: dict[str, float] = {}
    for cap, carrier in zip(renewable_caps, renewable_carrier_list):
        renewable_cap_by_carrier[carrier] = renewable_cap_by_carrier.get(carrier, 0.0) + cap
    storage_cap_by_carrier = fleet.nameplate_by_carrier()

    # Thermal contribution per carrier (needed only if a thermal carrier is an
    # explicit target); computed once, reused per carrier.
    thermal_contrib_by_carrier: dict[str, np.ndarray] = {}
    if thermal_names:
        for gi, carrier in enumerate(thermal_carrier_list):
            g_contrib = thermal_cap[gi] * thermal_pmax[:, gi][None, :] * mask[:, gi, :]  # (M, T)
            thermal_contrib_by_carrier.setdefault(carrier, np.zeros((n_members, T)))
            thermal_contrib_by_carrier[carrier] = thermal_contrib_by_carrier[carrier] + g_contrib

    by_carrier: list[dict[str, Any]] = []
    for carrier in target_carriers:
        nameplate = (
            thermal_cap_by_carrier.get(carrier, 0.0)
            + renewable_cap_by_carrier.get(carrier, 0.0)
            + storage_cap_by_carrier.get(carrier, 0.0)
        )
        if nameplate <= _EPS:
            continue
        contrib = np.zeros((n_members, T))
        if carrier in thermal_contrib_by_carrier:
            contrib = contrib + thermal_contrib_by_carrier[carrier]
        if carrier in renewable_contrib_by_carrier:
            contrib = contrib + renewable_contrib_by_carrier[carrier]

        # Remove the carrier's generation AND its storage; the remaining storage
        # re-dispatches against the weakened system.
        gen_without = available_gen - contrib
        fleet_without = fleet.without_carriers({carrier})
        storage_fn = (
            (lambda g, f=fleet_without: storage_dispatch(g, load, weights, f))
            if len(fleet_without) else None
        )
        elcc_mw = _elcc_for_carrier(
            gen_without, load, weights, modeled_hours, nameplate, baseline_lole,
            storage_fn=storage_fn, tolerance_hours=tolerance_hours, hours_per_year=scope.hours_per_year,
        )
        elcc_pct = 100.0 * elcc_mw / nameplate if nameplate > _EPS else 0.0
        by_carrier.append(
            {
                "carrier": carrier,
                "nameplateMw": round(nameplate, 2),
                "elccMw": round(elcc_mw, 2),
                "elccPct": round(elcc_pct, 2),
                "color": carrier_color(network, carrier),
            }
        )

    if not by_carrier:
        return None

    by_carrier.sort(key=lambda row: row["elccMw"], reverse=True)

    summary = [
        {
            "label": "Baseline LOLE",
            "value": f"{baseline_lole:,.2f} h/yr",
            "detail": f"full system, {n_members} outage-MC members, seed {seed}",
        },
    ]
    for row in by_carrier:
        summary.append(
            {
                "label": f"{row['carrier']} ELCC",
                "value": f"{row['elccMw']:,.1f} MW ({row['elccPct']:.1f}%)",
                "detail": f"nameplate {row['nameplateMw']:,.1f} MW",
            }
        )

    notes = [*scope.notes, *([f"{drawn.assumed} generator(s) state no forced_outage_rate: {for_fallback:g} used."] if drawn.assumed else [])]
    if not thermal_names:
        notes.append(
            "No thermal generator was found to sample forced outages over — "
            "the reliability backdrop reflects only the modelled resources' "
            "own (renewable/storage) availability."
        )
    note = " ".join(notes) or None

    _log.info(
        "elcc: %d members, baseline LOLE=%.2f h/yr, %d carrier(s) evaluated: %s",
        n_members, baseline_lole, len(by_carrier),
        ", ".join(f"{r['carrier']}={r['elccPct']:.1f}%" for r in by_carrier),
    )

    return {
        "enabled": True,
        "nMembers": n_members,
        "seed": seed,
        "byCarrier": by_carrier,
        "baselineLoleHrs": round(baseline_lole, 3),
        "summary": summary,
        "note": note,
    }
