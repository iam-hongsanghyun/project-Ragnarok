"""Maintenance as the convergence study places it: one outage of the same length for each unit, on snapshots.

The chain places maintenance with :mod:`.pasa` instead: whole days, each unit's own need, and limits. This rule knows none of these. The two give different
dates, so both stay.

**One planned outage, not two.** Both keep what is already decided (:func:`decided`). Such a unit gets no outage here: its own is in its availability. The
others are placed around it.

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

from collections.abc import Sequence
from typing import Any

import numpy as np
import pandas as pd
import pypsa

from backend.app.outages import maintenance_schedule as ms
from backend.app.outages.samples import before_outages

_EPS = 1e-9
_HOURS_PER_WEEK = 168.0


def decided(network: pypsa.Network, model: dict[str, Any] | None, names: Sequence[str]) -> tuple[np.ndarray, np.ndarray]:
    """Generators whose maintenance is decided before a study places any, and the share of each that is out for it.

    Decided, as in the placement of the chain (:mod:`.maintenance`): the unit has a row in ``RAGNAROK_MaintenanceSchedule`` (the sheet then decides, also when
    its dates are outside the run), or its ``maintenance_source`` is ``series``. Also: PyPSA placed its maintenance in this run.

    Args:
        network: the solved network.
        model: the run's workbook rows; ``None`` reads the network only.
        names: (G,) names of generators.

    Returns:
        ``(is_decided, out)``: (G,) bool, and (G, T) share of the unit that is out for planned maintenance (0 to 1), 0 for a unit that is not decided.
    """
    index = network.snapshots
    times = index.get_level_values(-1) if isinstance(index, pd.MultiIndex) else index
    years = index.get_level_values(0).to_numpy() if isinstance(index, pd.MultiIndex) else None
    rows = [o for o in ms.read(model or {}) if o.component == "generators"]
    in_series = {str(r.get("name")) for r in (model or {}).get("generators") or [] if isinstance(r, dict) and str(r.get("maintenance_source") or "").strip().lower() == ms.SERIES}
    solved = network.generators_t.get("maintenance", pd.DataFrame())
    limit, before = network.get_switchable_as_dense("Generator", "p_max_pu"), before_outages(network, "generators")
    found, out = np.zeros(len(names), dtype=bool), np.zeros((len(names), len(index)))
    for i, name in enumerate(names):
        own = [o for o in rows if o.name == name]
        if own:
            found[i] = True
            if any(o.start is not None for o in own):
                out[i] = ms.out_share(own, pd.DatetimeIndex(times), years)
        elif name in in_series:
            found[i] = True
            out[i] = np.asarray(before.get(name, limit[name])) <= _EPS
        elif name in solved.columns and (solved[name] > 0.5).any():
            found[i] = True
            out[i] = solved[name].to_numpy(dtype=float) * float(network.generators["maintenance_pu"].get(name, 1.0))
    return found, out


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
    is_decided: np.ndarray | None = None,
    already_out_mw: np.ndarray | None = None,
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
        is_decided: (G,) units that get no outage here (:func:`decided`). Their
            row of the mask stays True. ``None`` = no unit.
        already_out_mw: (T,) MW out for the maintenance that is decided, of the
            whole fleet; the placement avoids it. ``None`` = none.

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
    if G == 0 or T == 0 or maintenance_weeks <= 0:  # no maintenance takes nobody out
        return mask, schedule

    window_len = _maintenance_window_length(weights, maintenance_weeks)
    window_len = min(window_len, T)
    n_starts = T - window_len + 1
    if n_starts <= 0:
        return mask, schedule

    committed_outage_mw = np.zeros(T) if already_out_mw is None else np.array(already_out_mw, dtype=float)  # running sum of already-placed units' MW, per snapshot
    order = sorted((i for i in range(G) if is_decided is None or not is_decided[i]), key=lambda i: -unit_caps[i])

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
