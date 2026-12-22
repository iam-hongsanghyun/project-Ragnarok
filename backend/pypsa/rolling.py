from __future__ import annotations

import logging
import math
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any

import numpy as np
from fastapi import HTTPException

from .utils.coerce import number
from .utils.shedding import shedding_mask

#: Length of a window (snapshots) when the run states none.
WINDOW_SNAPSHOTS = 168
#: ``n.meta`` key: ``(first row, end of the committed rows, end)`` of the day-ahead window whose share of each limit real time uses up.
META_SHARE = "ragnarok_share_window"
#: ``n.meta`` key: set (to a dict) while the limits of :func:`add_limit` may give way; it gets the name of every limit by its variable.
META_GIVE_WAY = "ragnarok_limits_give_way"
#: ``n.meta`` key: the first row that holds a forecast in this solve; none without a day-ahead stage.
META_FORECAST_FROM = "ragnarok_forecast_from"
#: ``n.meta`` key: ``(first row, rows, share)`` of the reserve requirement that real time still holds.
META_RESERVE = "ragnarok_reserve_share"


@dataclass
class RollingHorizonConfig:
    enabled: bool
    horizon_snapshots: int
    overlap_snapshots: int
    step_snapshots: int
    #: Soft terminal-SOC target on the LAST window (see :func:`terminal_soc_hook`). A rolling-module OPTION, default OFF:
    #: it adds a penalised variable to the last window, so it is declared in the run notes when on.
    terminal_soc: bool = False
    #: Currency per MWh of terminal shortfall; ``None`` = auto (:func:`auto_terminal_penalty`).
    terminal_soc_penalty: float | None = None
    #: Window and overlap in HOURS (the UI / MCP unit). PyPSA counts snapshots, so :func:`resolve_rolling` converts them
    #: with the weights the run uses; ``None`` = the snapshot counts above are authoritative (old presets).
    horizon_hours: float | None = None
    overlap_hours: float | None = None
    #: ``"hours"`` (fixed-length windows, PyPSA's own rolling horizon) or ``"month"``: one window per calendar month of
    #: the snapshots, solved with ``lookahead_hours`` of the next month and committing the month only
    #: (:func:`month_windows`, :func:`optimize_windows`).
    window_mode: str = "hours"
    lookahead_hours: float = 0.0
    #: Snapshots the month windows look ahead, at the run's step (:func:`resolve_rolling`).
    lookahead_snapshots: int = 0


def parse_rolling_config(raw: dict[str, Any] | None) -> RollingHorizonConfig:
    """Parse ``rollingConfig``: ``horizonHours`` / ``overlapHours`` (preferred) or the snapshot counts (old presets)."""
    raw = raw or {}
    enabled = bool(raw.get("enabled"))
    h_hours = None if raw.get("horizonHours") in (None, "") else float(number(raw.get("horizonHours"), 0.0))
    o_hours = None if raw.get("overlapHours") in (None, "") else float(number(raw.get("overlapHours"), 0.0))
    if h_hours is not None and h_hours <= 0:
        raise HTTPException(status_code=400, detail="rollingConfig.horizonHours must be > 0.")
    if o_hours is not None and (o_hours < 0 or (h_hours is not None and o_hours >= h_hours)):
        raise HTTPException(status_code=400, detail="rollingConfig.overlapHours must satisfy 0 <= overlap < horizon.")
    horizon = max(1, int(number(raw.get("horizonSnapshots"), WINDOW_SNAPSHOTS)))
    overlap = max(0, int(number(raw.get("overlapSnapshots"), 24)))
    if h_hours is not None:  # provisional counts at a 1 h step; resolve_rolling redoes them with the run's weights
        horizon = max(1, math.ceil(h_hours - 1e-9))
        overlap = max(0, math.ceil((o_hours or 0.0) - 1e-9))
    step = max(1, horizon - overlap)
    mode = str(raw.get("window") or "hours").strip().lower()
    if mode not in ("hours", "month"):
        raise HTTPException(status_code=400, detail="rollingConfig.window must be 'hours' or 'month'.")
    look_days = 0.0 if raw.get("lookaheadDays") in (None, "") else float(number(raw.get("lookaheadDays"), 0.0))
    if look_days < 0:
        raise HTTPException(status_code=400, detail="rollingConfig.lookaheadDays must be >= 0.")
    terminal = raw.get("terminalSoc")
    penalty_raw = raw.get("terminalSocPenalty")
    penalty = None if penalty_raw in (None, "") else max(0.0, float(number(penalty_raw, 0.0)))
    return RollingHorizonConfig(
        enabled=enabled,
        horizon_snapshots=horizon,
        overlap_snapshots=overlap,
        step_snapshots=step,
        terminal_soc=False if terminal is None else bool(terminal),
        terminal_soc_penalty=penalty,
        horizon_hours=h_hours,
        overlap_hours=o_hours,
        window_mode=mode,
        lookahead_hours=look_days * 24.0,
    )


def resolve_rolling(cfg: RollingHorizonConfig, step_hours: float, notes: list[str] | None = None) -> RollingHorizonConfig:
    """Snapshot counts of a window given in hours, at the run's time step (hours between snapshots).

    $$ H_{snap} = \\lceil H_{h} / w \\rceil, \\qquad O_{snap} = \\lceil O_{h} / w \\rceil $$

    ASCII: horizon_snapshots = ceil(horizon_hours / w); overlap_snapshots = ceil(overlap_hours / w), kept below the
    horizon. ``w`` is the run's smallest ``stores`` weighting. A config given as snapshot counts is returned as is.
    """
    w = step_hours if step_hours > 0 else 1.0
    if cfg.window_mode == "month":
        look = max(0, math.ceil(cfg.lookahead_hours / w - 1e-9))
        if notes is not None:
            notes.append(
                f"Rolling horizon: one window per calendar month, each solved with {cfg.lookahead_hours:g} h "
                f"({look} snapshots) of the next month and committing its own month only."
            )
        return replace(cfg, lookahead_snapshots=look)
    if cfg.horizon_hours is None:
        return cfg
    horizon = max(1, math.ceil(cfg.horizon_hours / w - 1e-9))
    overlap = max(0, math.ceil((cfg.overlap_hours or 0.0) / w - 1e-9))
    if overlap >= horizon:
        overlap = horizon - 1
    out = replace(cfg, horizon_snapshots=horizon, overlap_snapshots=overlap, step_snapshots=max(1, horizon - overlap))
    if notes is not None:
        notes.append(
            f"Rolling horizon: {cfg.horizon_hours:g} h window / {(cfg.overlap_hours or 0.0):g} h overlap = {horizon} / {overlap} snapshots "
            f"at a {w:g} h step (ceil(hours / step))."
        )
    return out


def month_windows(snapshots: Any, lookahead: int) -> list[tuple[int, int, int]]:
    r"""Calendar-month windows of a snapshot index: ``(start, commit_end, solve_end)`` positions.

    Algorithm:
        $$ W_m = [s_m,\ \min(e_m + L,\ T)), \qquad C_m = [s_m,\ e_m) $$
        ASCII: window m solves rows s_m .. min(e_m + L, T) - 1 and commits rows s_m .. e_m - 1
        where s_m, e_m are the first row of month m and of the next month (positions), L the look-ahead in rows and
        T the number of rows. The committed ranges tile the run exactly once.

    Args:
        snapshots: the run's snapshots (datetime-like; a MultiIndex uses its last level).
        lookahead: rows of the next month each window also solves (not committed).

    Returns:
        One ``(start, commit_end, solve_end)`` per month present, in order.

    Raises:
        HTTPException: If a snapshot is not a date (calendar months cannot be found).
    """
    import pandas as pd

    idx = snapshots.get_level_values(-1) if isinstance(snapshots, pd.MultiIndex) else snapshots
    try:
        times = pd.DatetimeIndex(pd.to_datetime(idx))
    except Exception as exc:  # pragma: no cover - guarded by the HTTP error below
        raise HTTPException(status_code=400, detail="rollingConfig.window = 'month' needs dated snapshots.") from exc
    keys = [(t.year, t.month) for t in times]
    total = len(keys)
    starts = [i for i in range(total) if i == 0 or keys[i] != keys[i - 1]]
    out = []
    for j, s in enumerate(starts):
        e = starts[j + 1] if j + 1 < len(starts) else total
        out.append((s, e, min(total, e + max(0, int(lookahead)))))
    return out


def fixed_windows(total: int, horizon: int, overlap: int) -> list[tuple[int, int, int]]:
    """Fixed-length windows over ``total`` rows: ``(start, commit_end, solve_end)`` positions.

    The same windows as PyPSA's ``optimize_with_rolling_horizon``: one starts every ``horizon - overlap`` rows and
    solves ``horizon`` rows; the next window re-solves the overlap, so only the rows before it are committed.
    """
    step = horizon - overlap
    if step < 1:
        raise ValueError("overlap must be smaller than horizon")
    return [(s, min(total, s + step), min(total, s + horizon)) for s in range(0, total, step)]


@dataclass(frozen=True)
class WindowFailure:
    """The window a rolling run stopped at: its position in the window list and what the solver said."""

    index: int
    status: str
    condition: str


def carry_state(n: Any, row: int) -> None:
    """Start the storages from the level the row before ``row`` ended with, and let units stop whose planned outage begins in ``row``."""
    from .maintenance_schedule import (
        open_window,  # it imports the network package, which imports this module
    )

    open_window(n, row)
    if not n.c.stores.static.empty:
        n.c.stores.static.e_initial = n.c.stores.dynamic.e.loc[n.snapshots[row - 1]].values
    if not n.c.storage_units.static.empty:
        n.c.storage_units.static.state_of_charge_initial = n.c.storage_units.dynamic.state_of_charge.loc[n.snapshots[row - 1]].values


@dataclass(frozen=True)
class Share:
    r"""The rows whose share of a limit the solve in hand may use, and those among them that have used a part of it.

    A window of a rolling run uses its own share. A real-time solve (:mod:`.day_ahead`) uses the share of its day-ahead window: a new share for every
    interval would hand out more than there is.

    Algorithm:
        With the solved rows :math:`[\tau, h)` inside the window :math:`[s, e)`, a limit gets the right-hand side

        $$ B_{[s,e)} - \sum_{t \in [s,\tau) \cup [h,e)} w_t\,a\,p_t $$
        ASCII: B(s..e) - use in [s, tau) - use in [h, e)

        The first part is what real time did, the second what day-ahead still plans for the rows after a short look-ahead. Both are empty in a rolling run.
        :math:`B_{[s,e)}`: share of the window (MWh or t), :math:`w_t`: length of a row (h), :math:`a`: use per MWh, :math:`p`: output (MW).
    """

    first: int  # s
    committed: int  # end of the rows the window commits
    end: int  # e
    #: Rows of the run (bool) outside the solve whose use counts.
    known: np.ndarray

    @property
    def rows(self) -> slice:
        return slice(self.first, self.end)

    def has(self) -> bool:
        return bool(self.known.any())


def share_of(n: Any, snapshots: Any) -> Share:
    """The :class:`Share` of the solve over ``snapshots`` (consecutive rows of the run)."""
    at = n.snapshots.get_indexer(snapshots)
    first, end = int(at[0]), int(at[-1]) + 1
    known = np.zeros(len(n.snapshots), dtype=bool)
    meta = n.meta if isinstance(n.meta, dict) else {}
    stated = meta.get(META_SHARE)
    if stated is None:
        step = meta.get("ragnarok_rolling_step")
        return Share(first, end if not step else min(end, first + int(step)), end, known)
    start, committed, stop = (int(x) for x in stated)
    known[start:first] = known[end:stop] = True
    return Share(start, committed, stop, known)


def missed(n: Any, name: str, sense: str, *, label: str, per_mwh: float = 1.0) -> list[tuple[float, Any]]:
    r"""``(coefficient, variable)`` by which a limit gives way in this solve; empty unless real time has no other solution.

    Real time can find that a limit over the window cannot be kept any more: electricity was used for the wind that was forecast, and the wind stays
    away. What was done cannot be undone, so the limit is missed by as little as possible, at the price of lost load.

    $$ \sum_t w_t\,a\,p_t - s \le B, \qquad \text{cost} \mathrel{+}= \frac{VOLL}{a_{max}}\,s, \qquad s \ge 0 $$
    ASCII: use - s <= B (use + s >= B for a minimum, both for ==); cost += VOLL/a_max*s

    :math:`s`: what the limit is missed by (its unit), :math:`a_{max}`: ``per_mwh``, the largest use per MWh, :math:`VOLL`: price of lost load (currency/MWh).
    """
    names = n.meta.get(META_GIVE_WAY) if isinstance(n.meta, dict) else None
    voll = operating_cost_range(n)[1]
    if names is None or voll is None:
        return []
    out = []
    for coefficient, end in {"<=": [(-1.0, "over")], ">=": [(1.0, "under")]}.get(sense, [(-1.0, "over"), (1.0, "under")]):
        s = n.model.add_variables(lower=0, name=f"{name}_{end}")
        n.model.objective.expression = n.model.objective.expression + voll / (per_mwh if per_mwh > 0 else 1.0) * s
        names[f"{name}_{end}"] = label
        out.append((coefficient, s))
    return out


def add_limit(n: Any, use: Any, sense: str, rhs: float, name: str, *, label: str, per_mwh: float = 1.0) -> None:
    """``use`` (a linear expression over the window) ``sense`` ``rhs`` as a row of ``n.model`` that can give way in real time (:func:`missed`)."""
    for coefficient, s in missed(n, name, sense, label=label, per_mwh=per_mwh):
        use = use + coefficient * s
    n.model.add_constraints(use <= rhs if sense == "<=" else use >= rhs if sense == ">=" else use == rhs, name=name)


def optimize_windows(
    n: Any, windows: list[tuple[int, int, int]], *, before_window: Callable[[int, int, int], None] | None = None, **kwargs: Any,
) -> WindowFailure | None:
    """Solve rolling windows in order and stop at the first one that has no solution.

    The loop of PyPSA's ``optimize_with_rolling_horizon``, for fixed and calendar-month windows alike. Each window
    starts from the state the previous window committed (stores ``e_initial`` and storage units'
    ``state_of_charge_initial`` from the last committed row) and tells the budget rules how many rows it commits
    (``n.meta["ragnarok_rolling_step"]``, read by the DSL and annual-budget shares). The look-ahead rows are
    re-solved by the next window, whose results overwrite them.

    PyPSA's own loop logs a failed window and goes on, so every later window starts from a storage level (and spends
    a budget) that was never solved. Here nothing after the failed window is solved.

    Args:
        n: the network; results are written into it window by window.
        windows: ``(start, commit_end, solve_end)`` positions (:func:`fixed_windows`, :func:`month_windows`).
        before_window: ``before_window(i, start, solve_end)``, called before every window ``i`` but the first, when the
            state it starts from is set.
        **kwargs: passed to ``n.optimize``.

    Returns:
        ``None`` when every window was solved, else the failure.
    """
    log = logging.getLogger(__name__)
    sns_all = n.snapshots
    for i, (start, commit_end, solve_end) in enumerate(windows):
        sns = sns_all[start:solve_end]
        if i:
            carry_state(n, start)
            if before_window is not None:
                before_window(i, start, solve_end)
        if isinstance(n.meta, dict):
            n.meta["ragnarok_rolling_step"] = int(commit_end - start)
        log.info("Rolling window %s/%s: solving rows %s..%s, committing %s..%s", i + 1, len(windows), start, solve_end - 1, start, commit_end - 1)
        status, condition = n.optimize(sns, **kwargs)
        if status != "ok":
            log.warning("Rolling window %s/%s failed: status %s, condition %s; stopping", i + 1, len(windows), status, condition)
            return WindowFailure(index=i, status=str(status), condition=str(condition))
        if isinstance(n.meta, dict):
            n.meta["ragnarok_rolling_committed"] = int(commit_end)  # rows with a result, also when a later window fails
    return None


def rolling_maintenance_problem(network: Any) -> str | None:
    """Why a network with ``maintainable`` units cannot roll, or ``None``.

    PyPSA requires ``maintenance_events`` outages in every solve, and rolling horizon solves each window on its own: a
    unit with one outage a year would get one per window, and a window shorter than ``maintenance_duration`` has no
    solution. The visible way out is the existing workbook step that writes ``maintainable = False``.
    """
    hits: list[str] = []
    for sheet in ("generators", "links", "processes"):
        frame = getattr(network, sheet, None)
        if frame is None or not len(frame) or "maintainable" not in frame.columns:
            continue
        hits += [f"{sheet} {name}" for name in frame.index[frame["maintainable"].astype(bool)]]
    if not hits:
        return None
    return (
        "Rolling horizon cannot schedule maintenance (maintainable=true: " + ", ".join(hits[:4])
        + (f" and {len(hits) - 4} more" if len(hits) > 4 else "") + "). Each window is solved on its own and would place "
        "all maintenance_events of the run again. Give the units fixed dates (Chain -> Place maintenance), or run the visible step 'Relax maintenance' (Forge -> Operations; "
        "POST /api/model/relax-maintenance) to write maintainable = False and enter the outages as p_max_pu, or run "
        "without rolling horizon."
    )


#: Auto penalty = this x the dearest operating cost, so refilling storage in the last window
#: (cost = operating cost / charge efficiency) is always cheaper than paying the shortfall.
AUTO_PENALTY_FACTOR = 2.0
#: Auto penalty stays below this share of what a stored MWh saves when it avoids load shedding.
AUTO_PENALTY_SHED_SHARE = 0.9


def _energy_stores(network: Any) -> Any:
    """The stores that hold energy: a hydro cascade's reservoir counts water (thousand m3), so no price per MWh applies to it.

    Its end is the user's own "volume at the end" (:mod:`backend.app.model.plants.hydro_solve`).
    """
    from .network.load_shedding import energy_buses

    stores, buses = getattr(network, "stores", None), getattr(network, "buses", None)
    if stores is None or not len(stores) or buses is None or "bus" not in stores.columns:
        return stores
    water = set(buses.index) - set(energy_buses(network))
    return stores[~stores["bus"].isin(water)]


def _discharge_efficiency(network: Any) -> float:
    """The lowest share of a stored MWh that reaches the load: storage units' ``efficiency_dispatch`` and the
    efficiency of links leaving a store's bus. 1.0 without storage; values outside (0, 1] are ignored."""
    values: list[float] = []
    units = getattr(network, "storage_units", None)
    if units is not None and len(units) and "efficiency_dispatch" in units.columns:
        values += [float(v) for v in units["efficiency_dispatch"]]
    stores, links = _energy_stores(network), getattr(network, "links", None)
    if stores is not None and len(stores) and links is not None and len(links) and "efficiency" in links.columns:
        values += [float(v) for v in links.loc[links["bus0"].isin(set(stores["bus"])), "efficiency"]]
    return min([v for v in values if 0.0 < v <= 1.0], default=1.0)


def operating_cost_range(network: Any) -> tuple[float, float | None]:
    """``(dearest operating cost, value of lost load)`` in currency/MWh.

    The first is the highest marginal cost plus emission charges over the real generators (0.0 without any), the second the
    lowest cost of the load-shedding generators, ``None`` without load shedding. Price-elastic demand blocks are not
    lost load.
    """
    gens = getattr(network, "generators", None)
    if gens is None or not len(gens) or "marginal_cost" not in gens.columns:
        return 0.0, None
    cost = gens["marginal_cost"].astype(float)
    try:  # the cost actually charged: a series (or the fuel-costs module's fuel / efficiency + VOM) replaces the static column
        from ..app.modules.carbon_pricing import charge_frame

        dense = network.get_switchable_as_dense("Generator", "marginal_cost")
        if dense.shape[1]:
            charges = charge_frame(network)  # carbon and other pollutants: objective terms, not part of marginal_cost
            cost = dense.add(charges.reindex(index=dense.index, columns=dense.columns).fillna(0.0)).max()
    except Exception:  # noqa: BLE001 - a bare network stand-in: the static column stands
        pass
    shed = shedding_mask(gens)
    real = cost[~shed.reindex(cost.index, fill_value=False)]
    voll = [float(gens.at[g, "marginal_cost"]) for g in gens.index[shed] if not str(g).startswith("load_shedding_elastic_")]
    voll = [v for v in voll if v > 0]
    return (float(real.max()) if len(real) else 0.0), (min(voll) if voll else None)


def auto_terminal_penalty(network: Any) -> float:
    r"""Value of one stored MWh at the horizon end, between replacing it and shedding load for it.

    Energy left in storage at the end of the horizon would otherwise be worth nothing, so the last window dumps it,
    and earlier windows (which cannot see the end) have already drawn it down. The shortfall is valued above the cost
    of re-creating the energy, so the last window refills when capacity allows, and below the value of lost load, so
    it gives way when the load needs the energy.

    Algorithm:
        $$ \pi = \min\big(2\,\max_{g,t}(c_{g,t} + \kappa_{g,t}),\ 0.9\,\eta\,VOLL\big) $$
        ASCII: penalty = min(2 * max over real generators of (marginal_cost + emission charges), 0.9 * eta * VOLL)
        c: marginal cost, kappa: emission charges per MWh, carbon and other pollutants (both currency/MWh, load-shedding generators left
        out); eta: lowest discharge efficiency (per unit); VOLL: lowest cost of the load-shedding generators
        (currency/MWh; price-elastic demand blocks are not lost load). Without load shedding the second term is
        dropped. Floor 1.0 when no generator has a cost.
    """
    dearest, voll = operating_cost_range(network)
    penalty = AUTO_PENALTY_FACTOR * dearest if dearest > 0 else 1.0
    if voll is not None:
        penalty = min(penalty, AUTO_PENALTY_SHED_SHARE * _discharge_efficiency(network) * voll)
    return penalty


def terminal_soc_targets(network: Any) -> dict[str, dict[str, float]]:
    """Initial energy per storage unit / store (> 0 only), captured BEFORE any window runs.

    Rolling horizon overwrites ``state_of_charge_initial`` / ``e_initial`` with the previous
    window's end state, so the horizon-start values must be read up front. A storage that follows a
    plan (``RAGNAROK_ChainPaths``) is left out: the plan also says how it ends. So is a water reservoir (:func:`_energy_stores`).
    """
    meta = getattr(network, "meta", None)
    planned = set(meta.get("ragnarok_storage_paths") or []) if isinstance(meta, dict) else set()
    out: dict[str, dict[str, float]] = {"StorageUnit": {}, "Store": {}}
    su = getattr(network, "storage_units", None)
    if su is not None and len(su) and "state_of_charge_initial" in su.columns:
        out["StorageUnit"] = {str(k): float(v) for k, v in su["state_of_charge_initial"].items() if v and v > 0 and k not in planned}
    st = _energy_stores(network)
    if st is not None and len(st) and "e_initial" in st.columns:
        out["Store"] = {str(k): float(v) for k, v in st["e_initial"].items() if v and v > 0 and k not in planned}
    return out


def terminal_soc_hook(
    targets: dict[str, dict[str, float]],
    penalty: float,
    horizon_end: Any,
    notes: list[str] | None = None,
    every: bool = False,
):
    r"""``extra_functionality`` fragment: soft ``soc[end] + shortfall >= initial`` on the last window.

    Algorithm:
        $$ E_{u,T} + s_u \ge E_{u,0},\quad s_u \ge 0,\quad \min\ \dots + \pi \sum_u s_u $$
        ASCII: E[u,T] + s[u] >= E0[u]; s[u] >= 0; objective += penalty * sum(s)
        E_{u,T}: energy of unit u at the end of the horizon (MWh); E_{u,0}: its initial
        energy (MWh); s_u: shortfall (MWh); pi: penalty (currency/MWh).

    Because the shortfall is unbounded above (up to E0) the constraint can never make a
    window infeasible; it only prices draining the storage. Applied only when the window's
    last snapshot is the horizon's last snapshot. ``every``: in every such window, not only the first (a day-ahead and
    real-time run solves the end of the horizon many times).
    """
    state = {"done": False}

    def hook(n: Any, snapshots: Any) -> None:
        if len(snapshots) == 0 or snapshots[-1] != horizon_end or (state["done"] and not every):
            return
        m = n.model
        added = 0
        for comp, var_name in (("StorageUnit", "StorageUnit-state_of_charge"), ("Store", "Store-e")):
            tg = targets.get(comp) or {}
            if not tg or var_name not in m.variables:
                continue
            import pandas as pd

            names = [k for k in tg if k in set(m.variables[var_name].coords["name"].values)]
            if not names:
                continue
            idx = pd.Index(names, name="name")
            end = m.variables[var_name].loc[horizon_end].sel(name=names)
            target = pd.Series([tg[k] for k in names], index=idx)
            short = m.add_variables(lower=0, coords=[idx], name=f"terminal_soc_shortfall-{comp}")
            m.add_constraints(end + short >= target, name=f"terminal_soc-{comp}")
            m.objective.expression = m.objective.expression + penalty * short.sum()
            added += len(names)
        if added:
            first, state["done"] = not state["done"], True
            if notes is not None and first:
                notes.append(
                    f"Rolling horizon: last window ends with a soft terminal SOC target = initial energy "
                    f"for {added} storage unit(s), penalty {penalty:g}/MWh shortfall."
                )

    return hook


#: (sheet, flag) pairs that make a storage cyclic: the end state is tied to the start of the window.
CYCLIC_FLAGS: tuple[tuple[str, str], ...] = (
    ("storage_units", "cyclic_state_of_charge"),
    ("storage_units", "cyclic_state_of_charge_per_period"),
    ("stores", "e_cyclic"),
    ("stores", "e_cyclic_per_period"),
)


def rolling_cyclic_problem(network: Any) -> str | None:
    """Why a network with cyclic storage cannot roll, or ``None``.

    PyPSA solves each window on its own and carries the previous window's end state in as the initial state. A cyclic
    condition (end state = start state) is tied to each window's own start, so it forces every window - the shorter
    trailing one especially - to net-zero storage and is often infeasible. Ragnarok used to switch the flags off silently;
    it now refuses, and the visible workbook step :func:`make_noncyclic` (Forge -> Operations; ``POST /api/model/make-noncyclic``)
    writes the flags.
    """
    hits: list[str] = []
    for sheet, flag in CYCLIC_FLAGS:
        frame = getattr(network, sheet, None)
        if frame is None or not len(frame) or flag not in frame.columns:
            continue
        n_true = int(frame[flag].astype(bool).sum())
        if n_true:
            hits.append(f"{n_true} {sheet} with {flag}=true")
    if not hits:
        return None
    return (
        "Rolling horizon needs non-cyclic storage: " + "; ".join(hits) + ". Each window starts from the previous window's end "
        "state, so a cyclic end = start condition inside a window contradicts the carried state. Run the visible step "
        "'Make non-cyclic for rolling' (Forge -> Operations; POST /api/model/make-noncyclic) to write the flags into the "
        "workbook, or set them yourself, or run without rolling horizon."
    )


def make_noncyclic(model: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """The workbook step for rolling horizon: every cyclic flag set to False (input not mutated).

    Returns ``(model, changed)`` with ``changed`` = ``[{sheet, name, attribute}]``.
    """
    out = dict(model)
    changed: list[dict[str, Any]] = []
    truthy = {"true", "1", "yes", "y", "t", "on"}
    for sheet, flag in CYCLIC_FLAGS:
        rows = out.get(sheet)
        if not isinstance(rows, list):
            continue
        new_rows = []
        for row in rows:
            if isinstance(row, dict) and str(row.get(flag, "")).strip().lower() in truthy | {"1.0"}:
                row = {**row, flag: False}
                changed.append({"sheet": sheet, "name": str(row.get("name", "")), "attribute": flag})
            new_rows.append(row)
        out[sheet] = new_rows
    return out, changed


#: (component list name, attribute) pairs PyPSA's ``post_processing`` rewrites for the whole horizon although it
#: only solved the window: line flows (``p0 += losses / 2`` aligns the window's losses against every snapshot and
#: leaves NaN outside the window), and the bus injections and voltage angles it recomputes from them.
_WINDOW_ONLY_RESULTS = (("lines", "p0"), ("lines", "p1"), ("buses", "p"), ("buses", "v_ang"))


def keep_results_outside_window() -> None:
    r"""Make PyPSA's ``post_processing`` change only the snapshots of the window it solved.

    PyPSA (1.x) adds each window's line losses with ``n.c.lines.dynamic.p0 += losses / 2``. ``losses`` holds only
    the window's snapshots, so pandas alignment sets every other snapshot to NaN; after a rolling-horizon run only the
    last window keeps its line flows (and bus injections recomputed from them). A single-window solve is unaffected.
    The wrapper saves those results before ``post_processing`` and puts back every snapshot outside the window.

    Algorithm:
        $$x_t^{\text{after}} = \begin{cases} x_t^{\text{post}} & t \in W \\ x_t^{\text{before}} & t \notin W \end{cases}$$
        ASCII: x_after[t] = x_post[t] if t in window W else x_before[t], for x in lines p0/p1, buses p/v_ang.

    Idempotent: applying it twice wraps once.
    """
    from pypsa.optimization.optimize import OptimizationAccessor

    original = OptimizationAccessor.post_processing
    if getattr(original, "_ragnarok_window_only", False):
        return

    def post_processing(self: Any) -> None:
        n = self._n
        window = self._window.network_index
        before = {}
        for comp, attr in _WINDOW_ONLY_RESULTS:
            frame = getattr(n.c, comp).dynamic.get(attr)
            if frame is not None and not frame.empty:
                before[(comp, attr)] = frame.copy()
        original(self)
        for (comp, attr), saved in before.items():
            dyn = getattr(n.c, comp).dynamic
            after = dyn[attr]
            outside = ~after.index.isin(window)
            if not outside.any():
                continue
            cols = after.columns.intersection(saved.columns)
            after.loc[outside, cols] = saved.reindex(index=after.index[outside], columns=cols).to_numpy()
            dyn[attr] = after

    post_processing._ragnarok_window_only = True  # type: ignore[attr-defined]
    OptimizationAccessor.post_processing = post_processing  # type: ignore[method-assign]


keep_results_outside_window()
