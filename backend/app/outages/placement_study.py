"""Maintenance as the convergence study places it: one outage of the same length for each unit, on snapshots.

The chain places maintenance with :mod:`.pasa` instead: whole days, each unit's own need, limits, and the dates that are already set. This rule knows none
of these. The two give different dates, so both stay.

Net load is the load the
dispatchable/thermal fleet must cover after subtracting the deterministic,
solved must-run/renewable output:
        $$ \\text{netLoad}_t = \\text{load}_t - \\sum_{g \\in \\text{renewables}} p_{nom,g}\\cdot pmax_{g,t} $$
        ASCII: net_load[t] = load[t] - sum_{g in renewables} p_nom[g] * p_max_pu[g,t]

    Each eligible unit requires ``maintenanceWeeks`` of planned outage per
    year, converted to a *contiguous run of snapshots* whose cumulative
    snapshot weight (hours) first reaches the requirement:
        $$ \\text{durationHours} = \\text{maintenanceWeeks} \\times 168,\\qquad
           n_{\\text{snap}} = \\min\\{k : \\textstyle\\sum_{i=0}^{k-1} w_{t_0+i} \\ge \\text{durationHours}\\} $$
        ASCII: duration_hours = maintenance_weeks * 168; find smallest window (in snapshots)
        whose cumulative weight covers duration_hours.

    For each unit (processed in a stable order — largest capacity first, a
    conventional PASA tie-break since taking the biggest unit off the
    margin first is the most consequential placement decision), the
    algorithm scans every feasible contiguous start position and picks the
    window minimising the *peak effective stress* — net load, plus the MW of
    every *already scheduled* unit's planned outage in that window, plus this
    unit's own capacity if it too were removed there. A window already
    crowded with other units' outages therefore looks worse (higher stress)
    than an empty window even when the raw net load there is mildly lower —
    exactly what pushes later units away from windows earlier units already
    claimed and produces the stagger:
        $$ t^\\*_u = \\operatorname*{arg\\,min}_{t_0} \\; \\max_{t \\in [t_0, t_0+n_{\\text{snap}})}
           \\Big(\\text{netLoad}_t + \\sum_{u' \\text{ scheduled}} p_{nom,u'}\\cdot\\mathbb{1}[t \\in \\text{window}_{u'}] + p_{nom,u}\\Big) $$
        ASCII: pick start minimizing the peak of (net_load + sum of already-committed
        outaged MW + this unit's own MW) over the candidate window; ties broken by
        earliest start.

Symbols: $p_{nom,g}$ (MW) rated capacity; $pmax_{g,t}$ (dimensionless, 0-1)
solved availability signal; $w_t$ (h) snapshot weight; 168 = hours/week.
"""
from __future__ import annotations

import numpy as np

_EPS = 1e-9
_HOURS_PER_WEEK = 168.0


def _maintenance_window_length(
    weights: np.ndarray,
    maintenance_weeks: float,
) -> int:
    """Smallest snapshot-count window whose cumulative weight covers the requirement.

    Args:
        weights: (T,) snapshot weight (h).
        maintenance_weeks: Planned-outage duration, weeks.

    Returns:
        Window length in snapshots, clamped to ``[1, T]``.
    """
    T = weights.shape[0]
    if T == 0:
        return 0
    duration_hours = max(0.0, maintenance_weeks) * _HOURS_PER_WEEK
    if duration_hours <= 0:
        return 1
    cumulative = np.cumsum(weights)
    idx = int(np.searchsorted(cumulative, duration_hours, side="left"))
    return int(np.clip(idx + 1, 1, T))


def place_maintenance(
    unit_names: list[str],
    unit_caps: np.ndarray,
    net_load: np.ndarray,
    weights: np.ndarray,
    *,
    maintenance_weeks: float,
) -> tuple[np.ndarray, list[tuple[str, int, int]]]:
    """Schedule each unit's planned outage into the lowest-impact window.

    Args:
        unit_names: (G,) eligible unit names, any stable order (re-sorted
            internally by descending capacity).
        unit_caps: (G,) rated capacity (MW), aligned with ``unit_names``.
        net_load: (T,) load minus deterministic renewable/must-run output
            (MW); may go negative (renewables exceeding load) — the
            algorithm only uses relative comparisons, so sign is fine.
        weights: (T,) snapshot weight (h).
        maintenance_weeks: Planned-outage duration per unit, weeks/yr.

    Returns:
        ``(mask, schedule)``: ``mask`` is a boolean (G, T) array (True =
        available; False = on planned outage), aligned with the ORIGINAL
        ``unit_names`` order; ``schedule`` is a list of
        ``(unit_name, start_index, window_length)`` in placement order
        (largest unit first).

    Algorithm:
        See module docstring. Greedy, largest-unit-first
        placement against a running "committed outaged MW" accumulator so
        later units see (and avoid) windows already crowded by earlier
        placements.
    """
    G = len(unit_names)
    T = net_load.shape[0]
    mask = np.ones((G, T), dtype=bool)
    schedule: list[tuple[str, int, int]] = []
    if G == 0 or T == 0:
        return mask, schedule

    window_len = _maintenance_window_length(weights, maintenance_weeks)
    window_len = min(window_len, T)
    n_starts = T - window_len + 1
    if n_starts <= 0:
        return mask, schedule

    committed_outage_mw = np.zeros(T)  # running sum of already-placed units' MW, per snapshot
    order = sorted(range(G), key=lambda i: -unit_caps[i])

    for i in order:
        name = unit_names[i]
        cap = unit_caps[i]
        # Effective stress if this unit is ALSO taken out at a given snapshot:
        # the net load the rest of the fleet must cover, plus whatever other
        # units are ALREADY committed to be out there (their MW is no longer
        # available either). Higher committed_outage_mw at a snapshot makes it
        # a WORSE (not better) place to add this unit's outage too — this is
        # what pushes later units away from windows already used.
        stress = net_load + committed_outage_mw  # (T,)

        best_start = 0
        best_peak = np.inf
        for start in range(n_starts):
            end = start + window_len
            # Peak stress in the window if this unit is ALSO removed here.
            peak = float((stress[start:end] + cap).max())
            if peak < best_peak - _EPS:
                best_peak = peak
                best_start = start
        end = best_start + window_len
        mask[i, best_start:end] = False
        committed_outage_mw[best_start:end] += cap
        schedule.append((name, best_start, window_len))

    return mask, schedule
