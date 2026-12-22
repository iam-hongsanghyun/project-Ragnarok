"""Thermal forced-outage Monte Carlo — outage-aware LOLE/EUE with a distribution.

A resource-adequacy study (see ``adequacy.py``) asks how the system copes with
renewable *variability*. This module asks a complementary question: how does it
cope with thermal *unavailability* — generators forced offline by unplanned
failures? It is a strict post-process (no re-solve): it samples an on/off
availability chain per thermal unit per Monte-Carlo member over the solved
network's snapshots, feeds the resulting available-generation ensemble through
the same ``compute_adequacy`` kernel used by the renewable-ensemble study, and
— because outages are a per-member draw, not just a per-snapshot probability —
also reports the *distribution* of annualised LOLE/EUE across members (P50,
P90, P95, mean, max), not just the ensemble mean.

**Two-state Markov forced-outage sampler.** Each thermal generator is modelled
as a two-state continuous-time-like chain (up / down) discretised at the
snapshot resolution, parameterised by its forced-outage rate (FOR — the
long-run probability of being on forced outage) and mean-time-to-repair (MTTR,
hours). Standard reliability-engineering identities:

Algorithm:
    Per-step repair probability (down -> up), from MTTR and the step length
    Δt (the snapshot's weight, hours) — the chain "repairs" with intensity
    1/MTTR per hour:
        $$ p_{\\text{repair}} = \\operatorname{clip}\\!\\left(\\frac{\\Delta t}{\\text{MTTR}},\\, 0,\\, 1\\right) $$
        ASCII: p_repair = clip(dt / MTTR, 0, 1)

    Per-step failure probability (up -> down), chosen so the chain's
    *stationary* down-probability equals FOR exactly (detailed balance of a
    2-state Markov chain: stationary_down = p_fail / (p_fail + p_repair) = FOR
    solved for p_fail):
        $$ p_{\\text{fail}} = p_{\\text{repair}} \\cdot \\frac{\\text{FOR}}{1-\\text{FOR}} $$
        ASCII: p_fail = p_repair * FOR / (1 - FOR)

    Initial state drawn from the stationary distribution (so the ensemble is
    already "warmed up" at t=0 rather than biased to all-up):
        $$ P(\\text{up at } t=0) = 1 - \\text{FOR} $$
        ASCII: P(up@0) = 1 - FOR

    Symbols: Δt = snapshot weight (h); MTTR = mean time to repair (h); FOR =
    forced-outage rate, dimensionless in [0, 1); p_repair, p_fail =
    per-step transition probabilities, dimensionless in [0, 1].

**Partial outages.** A unit may have a third state, partly out, with its own share of time, capacity left and repair time
(columns in :mod:`.outage_rates`, chain in :mod:`backend.pypsa.chain.outages`). ``mask`` below is then a number: 1 up, 0 out, and the
share of the capacity that is left when partly out. Without such a unit nothing changes.

**Opt-in physical-risk uplift (damage-ratio-as-availability-loss).** When
``options["outageMcConfig"]["forRateUplift"]`` is present (injected by the
app-layer coupling in ``backend/app/risk/physical_risk/uplift.py`` from a Physical
Risk portfolio's climate-damage run — see that module for the eai/value
derivation), each matching thermal generator's resolved FOR is raised by its
uplift fraction before sampling, clipped so the total never reaches certain
outage:
    $$ \\text{FOR}'_g = \\operatorname{clip}\\!\\left(\\text{FOR}_g + u_g,\\, 0,\\, 0.95\\right) $$
    ASCII: FOR'[g] = clip(FOR[g] + u[g], 0, 0.95)

    A unit that is partly out a share q of the time has at most ``0.95 - q``, so that the shares of time still add up to less than 1.

    Symbols: FOR_g = the generator's base forced-outage rate resolved above
    (per-generator override or fallback), dimensionless in [0, 1); u_g =
    physical-risk-derived uplift fraction for generator g, dimensionless in
    [0, 0.5] (capped upstream); FOR'_g = effective FOR used by the sampler,
    clipped to [0, 0.95] so a generator is never modelled as permanently
    unavailable. This reinterprets a year of expected climate damage (as a
    fraction of asset value) as additional forced unavailability — a
    transparent, order-of-magnitude proxy, not an engineering fragility
    curve; its provenance (session id, run id, perils) is always surfaced
    alongside the result rather than silently baked into the FOR.

**Reliability metrics with a distribution.** Given the (M, G, T) availability
mask and each generator's rated MW, available generation per member/snapshot
is:
        $$ \\text{avail}_{m,t} = \\sum_g p_{nom,g} \\cdot pmax_{g,t} \\cdot \\text{mask}_{m,g,t} $$
        ASCII: avail[m,t] = sum_g p_nom[g] * p_max_pu[g,t] * mask[m,g,t]

    The ensemble-aggregate LOLE/EENS come from ``compute_adequacy`` (shared
    kernel with the renewable-ensemble study). In addition, **per member** m,
    this module computes that member's own annualised loss-of-load hours and
    unserved energy:
        $$ \\text{LOLE}_m = \\Big(\\sum_t w_t \\cdot \\mathbb{1}[\\text{avail}_{m,t} < \\text{load}_t]\\Big) \\cdot s $$
        $$ \\text{EUE}_m = \\Big(\\sum_t w_t \\cdot \\max(\\text{load}_t - \\text{avail}_{m,t},\\, 0)\\Big) \\cdot s $$
        ASCII: LOLE_m = sum_t w_t * 1[avail<load] * s ; EUE_m = sum_t w_t * max(load-avail,0) * s
        (s = annualising scale, 8760 / modelled_hours)

    Quantiles of {LOLE_m} and {EUE_m} across m give the P50/P90/P95/mean/max
    "outputs are a distribution" headline.

Symbols: p_nom (MW) rated capacity (p_nom_opt when expansion solved it);
pmax (dimensionless, 0-1) the switchable ``p_max_pu`` availability signal;
w_t (h) snapshot weight; load_t (MW) system demand.
"""
from __future__ import annotations
from backend.pypsa.utils.shedding import is_shedding

import logging
from typing import Any

import numpy as np
import pandas as pd
import pypsa

from backend.pypsa.chain.outages import OUT, PARTIAL, first_state, next_state, state_chances, step_chances
from backend.pypsa.constants import carrier_color
from backend.app.studies.adequacy.adequacy import (
    compute_adequacy,
    maintenance_available_pmax,
    extract_storage_fleet,
    reservoir_inflow,
    generate_renewable_ensemble,
    storage_dispatch,
)
from backend.app.studies.adequacy.outage_rates import PartialOutages, partial_outages, unit_outage_rates

_log = logging.getLogger("pypsa.solver")

# Carrier-name substrings treated as variable (non-dispatchable) renewables —
# not subject to forced outage (their unavailability is intermittency, not
# FOR) unless includeRenewableEnsemble explicitly perturbs them separately.
# Mirrors modules/reserves/reserves.py's _VARIABLE_RENEWABLE_MARKERS.
_VARIABLE_RENEWABLE_MARKERS = ("solar", "pv", "wind")

_EPS = 1e-9

_DEFAULT_N_MEMBERS = 200
_DEFAULT_SEED = 42
_DEFAULT_FOR = 0.05
_DEFAULT_MTTR_HOURS = 48.0
_N_HISTOGRAM_BINS = 12

# Ceiling on the *total* (base + physical-risk uplift) forced-outage rate —
# a generator is never modelled as permanently unavailable, however large the
# upstream damage-ratio uplift (itself already capped at 0.5 — see
# backend/app/risk/physical_risk/uplift.py).
_MAX_TOTAL_FOR = 0.95


def _is_variable_renewable(carrier: str) -> bool:
    key = str(carrier).strip().lower()
    return any(marker in key for marker in _VARIABLE_RENEWABLE_MARKERS)


def _snapshot_label(snapshot: Any) -> str:
    """ISO-format a snapshot, handling multi-investment-period tuples."""
    if isinstance(snapshot, tuple) and len(snapshot) == 2:
        _period, timestep = snapshot
        return pd.Timestamp(timestep).isoformat() if not isinstance(timestep, str) else timestep
    try:
        return pd.Timestamp(snapshot).isoformat()
    except Exception:
        return str(snapshot)


def sample_outage_masks(
    for_rates: np.ndarray,
    mttr_hours: np.ndarray,
    weights: np.ndarray,
    *,
    n_members: int,
    seed: int,
    partial: PartialOutages | None = None,
) -> np.ndarray:
    """Markov up/down chains for a fleet of generators.

    Args:
        for_rates: (G,) forced-outage rate per generator, in [0, 1).
        mttr_hours: (G,) mean time to repair per generator, hours (> 0).
        weights: (T,) snapshot weight (hours) — the per-step Δt of the chain.
        n_members: Number of Monte-Carlo members M.
        seed: RNG seed (reproducible; one ``default_rng`` for the whole draw).
        partial: the partial state of the units; ``None`` = up and out only.

    Returns:
        Boolean array (M, G, T), True where the unit is UP (available). With ``partial`` the share of the capacity that is
        available, 0 to 1. The same numbers are drawn either way, so a unit without a partial state has the same outages.

    Algorithm:
        See module docstring. One shared RNG draws, per member per generator,
        the t=0 state from the stationary distribution and then a uniform
        draw per subsequent step compared against p_repair (if down) or
        p_fail (if up) to decide whether the state flips.
    """
    for_rates = np.asarray(for_rates, dtype=float)
    mttr_hours = np.asarray(mttr_hours, dtype=float)
    weights = np.asarray(weights, dtype=float)
    G = for_rates.shape[0]
    T = weights.shape[0]
    if G == 0 or T == 0 or n_members <= 0:
        return np.ones((max(0, n_members), G, T), dtype=bool)

    rng = np.random.default_rng(seed)

    for_rates = np.clip(for_rates, 0.0, 0.999999)
    mttr_hours = np.where(mttr_hours > 0, mttr_hours, _DEFAULT_MTTR_HOURS)

    if partial is not None:
        chances = state_chances(for_rates, mttr_hours, partial.rate, partial.repair_hours, weights)
        left = np.empty((n_members, G, T))
        state = first_state(rng.random((n_members, G)), for_rates, partial.rate)
        for t in range(T):
            if t:
                state = next_state(state, rng.random((n_members, G)), tuple(c[None, :, t] for c in chances))
            left[:, :, t] = np.where(state == OUT, 0.0, np.where(state == PARTIAL, partial.capacity, 1.0))
        return left

    # Per-step transition probabilities, shape (G, T): p_repair from Δt/MTTR,
    # p_fail scaled so the chain's stationary down-probability equals FOR.
    p_repair, p_fail = step_chances(for_rates, mttr_hours, weights)

    mask = np.empty((n_members, G, T), dtype=bool)
    # t = 0: draw from the stationary distribution (up with prob 1 - FOR).
    u0 = rng.random((n_members, G))
    up = u0 >= for_rates[None, :]  # (M, G) — True == up
    mask[:, :, 0] = up

    for t in range(1, T):
        draw = rng.random((n_members, G))
        # If currently up: flips down when draw < p_fail[:, t]. If currently
        # down: flips up (repairs) when draw < p_repair[:, t].
        flip_down = up & (draw < p_fail[None, :, t])
        flip_up = (~up) & (draw < p_repair[None, :, t])
        up = np.where(flip_down, False, np.where(flip_up, True, up))
        mask[:, :, t] = up

    return mask


def _per_member_metrics(
    available: np.ndarray,
    load: np.ndarray,
    weights: np.ndarray,
    *,
    annual_scale: float,
) -> tuple[np.ndarray, np.ndarray]:
    """Per-member annualised LOLE (h/yr) and EUE (MWh/yr).

    Args:
        available: (M, T) available generation (MW) per member/snapshot.
        load: (T,) demand (MW).
        weights: (T,) snapshot weight (h).
        annual_scale: 8760 / modelled_hours.

    Returns:
        (lole_per_member, eue_per_member), each shape (M,).
    """
    shortfall = np.clip(load[None, :] - available, 0.0, None)  # (M, T)
    short_flag = shortfall > _EPS
    lole_per_member = (short_flag * weights[None, :]).sum(axis=1) * annual_scale
    eue_per_member = (shortfall * weights[None, :]).sum(axis=1) * annual_scale
    return lole_per_member, eue_per_member


def _distribution(values: np.ndarray) -> dict[str, float]:
    """P50/P90/P95/mean/max of a per-member metric array."""
    if values.size == 0:
        return {"p50": 0.0, "p90": 0.0, "p95": 0.0, "mean": 0.0, "max": 0.0}
    return {
        "p50": round(float(np.percentile(values, 50)), 3),
        "p90": round(float(np.percentile(values, 90)), 3),
        "p95": round(float(np.percentile(values, 95)), 3),
        "mean": round(float(values.mean()), 3),
        "max": round(float(values.max()), 3),
    }


def _eue_histogram(eue_per_member: np.ndarray, n_bins: int = _N_HISTOGRAM_BINS) -> list[dict[str, Any]]:
    """Small histogram of per-member EUE (MWh) for the UI."""
    if eue_per_member.size == 0:
        return []
    lo, hi = float(eue_per_member.min()), float(eue_per_member.max())
    if hi - lo < _EPS:
        # Degenerate (all members identical, e.g. an overbuilt system at 0) —
        # a single bin still conveys the (trivial) distribution.
        return [{"bin": round(lo, 3), "count": int(eue_per_member.size)}]
    counts, edges = np.histogram(eue_per_member, bins=n_bins, range=(lo, hi))
    return [
        {"bin": round(float(edges[i]), 3), "count": int(counts[i])}
        for i in range(len(counts))
    ]


def _by_carrier_lost_load(
    network: pypsa.Network,
    thermal_names: list[str],
    thermal_carriers: list[str],
    thermal_cap: np.ndarray,
    mask: np.ndarray,
    shortfall: np.ndarray,
    short_flag: np.ndarray,
    weights: np.ndarray,
    *,
    annual_scale: float,
) -> list[dict[str, Any]]:
    """Attribute unserved energy to the carriers that were out, heuristically.

    In each (member, snapshot) with a shortfall, the outaged thermal MW is
    split across carriers by their share of total outaged thermal MW at that
    (member, snapshot); that share of the snapshot's shortfall energy is
    credited to each carrier. Snapshots where nothing thermal is out (the
    shortfall is driven purely by load exceeding total nameplate, e.g. an
    undersized system with no outages at all) are not attributable to any
    carrier and are silently excluded from this breakdown — the aggregate EUE
    in ``eueDistribution`` still counts them.
    """
    if not thermal_names or not short_flag.any():
        return []
    M, G, T = mask.shape
    down = 1.0 - mask  # (M, G, T) share that is out
    outaged_mw = thermal_cap[None, :, None] * down  # (M, G, T) MW out, per unit
    total_outaged = outaged_mw.sum(axis=1)  # (M, T)

    totals: dict[str, float] = {}
    with np.errstate(invalid="ignore", divide="ignore"):
        for gi, carrier in enumerate(thermal_carriers):
            share = np.where(total_outaged > _EPS, outaged_mw[:, gi, :] / total_outaged, 0.0)  # (M, T)
            credited = share * shortfall * weights[None, :] * annual_scale  # (M, T) MWh/yr-scaled contribution
            total_mwh = float(credited.sum()) / M if M else 0.0
            if total_mwh > _EPS:
                totals[carrier] = totals.get(carrier, 0.0) + total_mwh

    return [
        {"label": c, "value": round(v, 1), "color": carrier_color(network, c)}
        for c, v in sorted(totals.items(), key=lambda kv: kv[1], reverse=True)
        if v > 0.0
    ]


def build_outage_mc(
    network: pypsa.Network,
    options: dict[str, Any] | None,
    model: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Thermal forced-outage Monte Carlo, post-process, over a solved network.

    Reads ``options["outageMcConfig"]``; returns ``None`` when the feature is
    disabled/absent, the network has no successful solve, there are no
    snapshots/loads, or there are no thermal (non-variable-renewable)
    generators to sample outages over.

    Args:
        network: solved ``pypsa.Network``.
        options: run options; reads the ``outageMcConfig`` block.
        model: the run's workbook rows, for the per-unit outage columns (:mod:`.outage_rates`).

    Returns:
        The ``"outageMc"`` payload dict (see module docstring for the
        contract), or ``None``.
    """
    cfg = (options or {}).get("outageMcConfig") or {}
    if not bool(cfg.get("enabled")):
        return None
    if not getattr(network, "is_solved", False):
        return None

    snapshots = network.snapshots
    T = len(snapshots)
    if T == 0 or len(network.loads) == 0:
        return None

    n_members = int(cfg.get("nMembers", _DEFAULT_N_MEMBERS) or _DEFAULT_N_MEMBERS)
    seed = int(cfg.get("seed", _DEFAULT_SEED) if cfg.get("seed") is not None else _DEFAULT_SEED)
    for_fallback = float(cfg.get("forcedOutageRate", _DEFAULT_FOR) if cfg.get("forcedOutageRate") is not None else _DEFAULT_FOR)
    mttr_fallback = float(cfg.get("mttrHours", _DEFAULT_MTTR_HOURS) if cfg.get("mttrHours") is not None else _DEFAULT_MTTR_HOURS)
    include_renewable_ensemble = bool(cfg.get("includeRenewableEnsemble", False))

    if n_members <= 0:
        return None

    gens = network.generators
    if len(gens) == 0:
        return None

    pmax = maintenance_available_pmax(network)
    cap_col = "p_nom_opt" if "p_nom_opt" in gens.columns else "p_nom"

    thermal_names: list[str] = []
    thermal_cap_list: list[float] = []
    thermal_carrier_list: list[str] = []

    renewable_deterministic = np.zeros(T)  # renewables at solved (deterministic) availability
    renewable_names: list[str] = []
    renewable_caps: list[float] = []
    renewable_base_cf: list[np.ndarray] = []

    _, not_power = reservoir_inflow(network)
    for g in gens.index:
        name = str(g)
        if is_shedding(name) or name in not_power:  # water of a reservoir is counted by the storage kernel
            continue
        carrier = str(gens.at[g, "carrier"]) if "carrier" in gens.columns else ""
        cap = float(gens.at[g, cap_col]) if cap_col in gens.columns else 0.0
        if cap <= 0:
            continue
        if _is_variable_renewable(carrier):
            if include_renewable_ensemble:
                renewable_names.append(name)
                renewable_caps.append(cap)
                renewable_base_cf.append(pmax[g].to_numpy())
            else:
                renewable_deterministic += cap * pmax[g].to_numpy()
            continue
        thermal_names.append(name)
        thermal_cap_list.append(cap)
        thermal_carrier_list.append(carrier)

    if not thermal_names:
        return None

    thermal_cap = np.asarray(thermal_cap_list, dtype=float)
    for_rates, mttr_hours = unit_outage_rates(
        network, model, thermal_names, default_rate=for_fallback, default_repair_hours=mttr_fallback
    )
    partial = partial_outages(network, model, thermal_names, for_rates, mttr_hours)

    # Opt-in physical-risk uplift — see module docstring's "Opt-in physical-risk
    # uplift" section. Only generators present in the uplift map (matched by
    # name to a Physical Risk portfolio asset) are affected; report exactly
    # which ones so the provenance is visible in the result payload. Entries
    # with a non-positive uplift are no-ops and are neither applied nor
    # reported (they would inflate the "N unit(s)" summary count).
    uplift_map = cfg.get("forRateUplift")
    uplift_applied: dict[str, float] = {}
    if isinstance(uplift_map, dict) and uplift_map:
        for i, name in enumerate(thermal_names):
            uplift = uplift_map.get(name)
            if uplift is None:
                continue
            uplift = float(uplift)
            if uplift <= 0.0:
                continue
            base = for_rates[i]
            highest = _MAX_TOTAL_FOR if partial is None else max(0.0, _MAX_TOTAL_FOR - partial.rate[i])
            for_rates[i] = float(np.clip(base + uplift, 0.0, highest))
            uplift_applied[name] = uplift
    for_rate_uplift_note = cfg.get("forRateUpliftNote") if isinstance(cfg.get("forRateUpliftNote"), str) else None

    weights = network.snapshot_weightings["generators"].reindex(snapshots).fillna(1.0).to_numpy()
    load = network.get_switchable_as_dense("Load", "p_set").sum(axis=1).reindex(snapshots).fillna(0.0).to_numpy()

    thermal_pmax = pmax.reindex(columns=thermal_names).to_numpy()  # (T, G)

    mask = sample_outage_masks(for_rates, mttr_hours, weights, n_members=n_members, seed=seed, partial=partial)  # (M, G, T)

    # Available thermal generation per member/snapshot: p_nom * p_max_pu * mask,
    # summed over generators. thermal_pmax is (T, G); broadcast against mask (M, G, T).
    available = np.einsum("g,tg,mgt->mt", thermal_cap, thermal_pmax, mask)

    if include_renewable_ensemble and renewable_names:
        for i, (name, cap, base) in enumerate(zip(renewable_names, renewable_caps, renewable_base_cf)):
            ens = generate_renewable_ensemble(base, n_members=n_members, seed=seed + 1000 + i)
            available += cap * ens
    else:
        available += renewable_deterministic[None, :]

    # Storage serves shortfall through the one shared SOC-limited kernel (power,
    # energy, efficiency, recharge only from surplus) — the same model adequacy,
    # ELCC and the convergence sampler use, so they report one reliability.
    fleet = extract_storage_fleet(network)
    if len(fleet):
        available = available + storage_dispatch(available, load, weights, fleet)

    modeled_hours = float(weights.sum())
    metrics = compute_adequacy(available, load, weights, modeled_hours=modeled_hours)
    annual_scale = metrics["annualScale"]

    lole_per_member, eue_per_member = _per_member_metrics(
        available, load, weights, annual_scale=annual_scale
    )
    lole_dist = _distribution(lole_per_member)
    eue_dist = _distribution(eue_per_member)

    labels = [_snapshot_label(s) for s in snapshots]
    lolp_series = [
        {"label": labels[t], "value": round(float(metrics["loloProbability"][t]), 5)}
        for t in range(T)
    ]

    shortfall = np.clip(load[None, :] - available, 0.0, None)
    short_flag = shortfall > _EPS
    by_carrier_lost_load = _by_carrier_lost_load(
        network, thermal_names, thermal_carrier_list, thermal_cap, mask,
        shortfall, short_flag, weights, annual_scale=annual_scale,
    )

    eue_histogram = _eue_histogram(eue_per_member)

    summary = [
        {
            "label": "LOLE (P50)",
            "value": f"{lole_dist['p50']:,.2f} h/yr",
            "detail": f"aggregate (mean-member) LOLE {metrics['lole']:,.2f} h/yr across {n_members} samples",
        },
        {
            "label": "LOLE (P95)",
            "value": f"{lole_dist['p95']:,.2f} h/yr",
            "detail": f"max {lole_dist['max']:,.2f} h/yr",
        },
        {
            "label": "EUE (P50)",
            "value": f"{eue_dist['p50']:,.1f} MWh/yr",
            "detail": f"aggregate EENS {metrics['eens']:,.1f} MWh/yr across {n_members} samples",
        },
        {
            "label": "EUE (P95)",
            "value": f"{eue_dist['p95']:,.1f} MWh/yr",
            "detail": f"max {eue_dist['max']:,.1f} MWh/yr",
        },
        {
            "label": "Thermal units sampled",
            "value": str(len(thermal_names)),
            "detail": f"seed {seed}, {n_members} Monte-Carlo members",
        },
    ]
    if partial is not None:
        summary.append({
            "label": "Units with partial outages",
            "value": str(int((partial.rate > 0).sum())),
            "detail": "partly out for a share of the time, with the capacity that is left",
        })
    if uplift_applied:
        summary.append({
            "label": "Physical-risk FOR uplift",
            "value": f"{len(uplift_applied)} unit(s)",
            "detail": for_rate_uplift_note or "uplift applied — see forRateUpliftNote.",
        })

    notes: list[str] = []
    if include_renewable_ensemble and not renewable_names:
        notes.append(
            "includeRenewableEnsemble was set but no variable-renewable generator "
            "was found — renewables (if any) were included at their solved "
            "(deterministic) availability."
        )
    if for_rate_uplift_note:
        notes.append(for_rate_uplift_note)
    note = " ".join(notes) if notes else None

    _log.info(
        "outage_mc: %d members, %d thermal units, LOLE P50=%.2f P95=%.2f h/yr, "
        "EUE P50=%.1f P95=%.1f MWh/yr",
        n_members, len(thermal_names), lole_dist["p50"], lole_dist["p95"],
        eue_dist["p50"], eue_dist["p95"],
    )

    return {
        "enabled": True,
        "nMembers": n_members,
        "seed": seed,
        "loleDistribution": lole_dist,
        "eueDistribution": eue_dist,
        "lolpSeries": lolp_series,
        "byCarrierLostLoad": by_carrier_lost_load,
        "eueHistogram": eue_histogram,
        "summary": summary,
        "note": note,
        "upliftApplied": uplift_applied,
        "forRateUpliftNote": for_rate_uplift_note,
    }
