r"""Maintenance with fixed dates: the sheet ``RAGNAROK_MaintenanceSchedule``, obeyed by every run.

================ =====================================================================================================
``component``    ``generators``, ``links`` or ``processes``
``name``         the unit
``start``        first day (or instant) of the outage
``end``          last day of the outage, that day included; or, with a time of day, the instant it ends
``share_out``    share of the capacity that is out, above 0 to 1. Blank = 1
``source``       ``placed``, ``series`` or ``none``: written by the placement, which may replace it. Anything else, or
                 blank: the user's own row, which the placement keeps
``period``       optional: the investment period the outage belongs to, where periods use the same dates. Blank = every one
================ =====================================================================================================

A unit with rows here is never placed into maintenance by PyPSA as well: ``maintainable`` is off for it in the run. A row without
dates says just that: the unit gets no outage beyond what its own ``p_max_pu`` series holds.

Algorithm:
    $$ \bar p_{g,t} \leftarrow \bar p_{g,t}\,\max\Bigl(0,\ 1 - \sum_o \mu_o\,\frac{|T_t \cap O_o|}{|T_t|}\Bigr) $$
    ASCII: p_max_pu[g,t] *= max(0, 1 - sum_o share[o] * hours of t inside outage o / hours of t); p_min_pu the same.

    :math:`T_t`: the time snapshot ``t`` stands for, :math:`O_o`: outage ``o``, :math:`\mu_o`: its ``share_out`` (per unit). A coarse
    snapshot that an outage covers in part is reduced in part, so an MT run loses the same energy as an hourly one.

    A unit with a minimum output goes from there to 0 and back in one step, also when its ramp limit is smaller. Without that the run
    has no solution. In the steps where the outage changes the limits are therefore at least

    $$ \bar u_{g,t} = \max\bigl(u_{g,t},\ m_{g,t} - \max(m_{g,t-1}, 0)\bigr), \qquad
       \bar v_{g,t} = \max\bigl(v_{g,t},\ m_{g,t-1} - \max(\bar p_{g,t}, 0)\bigr) $$
    ASCII: up[g,t] = max(up[g,t], m[g,t] - max(m[g,t-1], 0)); down[g,t] = max(down[g,t], m[g,t-1] - max(p_max_pu[g,t], 0)).

    :math:`u, v`: ``ramp_limit_up`` / ``ramp_limit_down`` (share of ``p_nom`` per step), :math:`m`: ``p_min_pu`` after the outage (per unit).
    Rolling windows: a window does not see an outage that begins with the next one, so there the limit on the way down is lifted
    (:func:`open_window`).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd
import pypsa

from backend.app.hook_registry.table import use

parse_snapshot_labels = use("network_engine.parse_snapshot_labels")

SHEET = "RAGNAROK_MaintenanceSchedule"
COMPONENTS = ("generators", "links", "processes")
#: ``source`` of a row the placement wrote.
PLACED, SERIES, NONE = "placed", "series", "none"
_DAY = pd.Timedelta(days=1)
_HOUR = pd.Timedelta(hours=1)  # of a time that stands alone


@dataclass(frozen=True)
class Outage:
    """One row. ``start`` / ``end`` (exclusive) are ``None`` for a row without dates."""

    component: str
    name: str
    start: pd.Timestamp | None
    end: pd.Timestamp | None
    share: float
    source: str
    period: int | None = None

    @property
    def by_user(self) -> bool:
        return self.source not in (PLACED, SERIES, NONE)

    def row(self) -> dict[str, Any]:
        out: dict[str, Any] = {"component": self.component, "name": self.name, "start": None, "end": None, "share_out": self.share, "source": self.source}
        if self.period is not None:
            out["period"] = self.period
        if self.start is not None and self.end is not None:
            whole = self.start == self.start.normalize() and self.end == self.end.normalize()
            out["start"] = self.start.date().isoformat() if whole else self.start.isoformat()
            out["end"] = (self.end - _DAY).date().isoformat() if whole else self.end.isoformat()
        return out


def blank(value: Any) -> bool:
    return value is None or (isinstance(value, float) and np.isnan(value)) or str(value).strip() == ""


def instant(value: Any, where: str) -> pd.Timestamp:
    try:
        return pd.Timestamp(parse_snapshot_labels([str(value).strip()])[0])
    except (ValueError, TypeError, IndexError):
        raise ValueError(f"{where}: {value!r} is not a date (YYYY-MM-DD).") from None


def read(model: dict[str, Any]) -> list[Outage]:
    """The rows of the sheet, checked. A row that cannot be obeyed is a ``ValueError`` that names it."""
    out = []
    for i, r in enumerate(model.get(SHEET) or [], start=1):
        if not isinstance(r, dict) or all(blank(v) for v in r.values()):
            continue
        component, name = str(r.get("component") or "").strip().lower(), str(r.get("name") or "").strip()
        where = f"{SHEET} row {i} ({name or 'no name'})"
        if component not in COMPONENTS or not name:
            raise ValueError(f"{where}: needs a name, and a component that is one of {', '.join(COMPONENTS)}.")
        try:
            share = 1.0 if blank(r.get("share_out")) else float(r["share_out"])
        except (TypeError, ValueError):
            share = -1.0
        if not 0.0 < share <= 1.0:
            raise ValueError(f"{where}: share_out must be above 0 and at most 1, got {r.get('share_out')!r}.")
        start = end = None
        if blank(r.get("start")) != blank(r.get("end")):
            raise ValueError(f"{where}: needs both a start and an end, or neither.")
        if not blank(r.get("start")):
            start, end = instant(r["start"], where), instant(r["end"], where)
            if end == end.normalize():  # a day, not an instant
                end += _DAY
            if end <= start:
                raise ValueError(f"{where}: the end is before the start.")
        source = "" if blank(r.get("source")) else str(r["source"]).strip().lower()
        try:
            period = None if blank(r.get("period")) else int(float(r["period"]))
        except (TypeError, ValueError):
            raise ValueError(f"{where}: period {r['period']!r} is not a year.") from None
        out.append(Outage(component, name, start, end, share, source, period))
    return out


def covers(model: dict[str, Any], component: str, name: str) -> bool:
    """Whether the sheet decides the maintenance of this unit."""
    return any(
        isinstance(r, dict) and str(r.get("component") or "").strip().lower() == component and str(r.get("name") or "").strip() == name
        for r in model.get(SHEET) or []
    )


def spans(times: pd.DatetimeIndex, single: pd.Timedelta = _HOUR) -> tuple[pd.DatetimeIndex, pd.DatetimeIndex]:
    """Start and end of the time each snapshot stands for: until the next one, at most the usual step (so a gap is not covered). ``single``: the length
    of a time that stands alone."""
    if len(times) < 2:
        return times, times + single
    steps = times[1:] - times[:-1]
    usual = steps[steps > pd.Timedelta(0)].to_series().median()
    until = pd.DatetimeIndex(np.where((steps > pd.Timedelta(0)) & (steps < usual), times[1:], times[:-1] + usual))
    return times, until.append(pd.DatetimeIndex([times[-1] + usual]))


def step_hours(index: pd.Index, weights: np.ndarray | None = None) -> np.ndarray:
    """``(T,)`` length of each step by the clock (h), as :func:`spans` has it. ``weights`` stand in when the snapshots are not dates and times."""
    times = index.get_level_values(-1) if isinstance(index, pd.MultiIndex) else index
    if weights is not None and not isinstance(times, pd.DatetimeIndex):
        return np.asarray(weights, dtype=float)
    start, end = spans(times)
    return np.asarray((end - start) / pd.Timedelta(hours=1), dtype=float)


def out_share(outages: list[Outage], times: pd.DatetimeIndex, years: np.ndarray | None = None, single: pd.Timedelta = _HOUR) -> np.ndarray:
    """Share of one unit that is out in each snapshot (0 to 1). ``years``: the investment period of each snapshot, if there are any. ``single``: as in :func:`spans`."""
    start, end = spans(times, single)
    share = np.zeros(len(times))
    for o in outages:
        if o.start is None or o.end is None:
            continue
        inside = np.minimum(end.to_numpy(), o.end.to_datetime64()) - np.maximum(start.to_numpy(), o.start.to_datetime64())
        here = 1.0 if o.period is None or years is None else years == o.period
        share += o.share * here * np.clip(inside / (end - start).to_numpy(), 0.0, 1.0)
    return np.clip(share, 0.0, 1.0)


#: ``n.meta`` key: ``{component: {name: rows in which a planned outage begins or grows}}``.
META_BEGINS = "ragnarok_maintenance_begins"


def reachable_ramps(up: np.ndarray, down: np.ndarray, p_min: np.ndarray, p_max: np.ndarray, share: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The ramp limits of a unit with outages, wide enough to stop from its minimum output and to come back to it (see the module docstring).

    Args:
        up: ``ramp_limit_up`` per snapshot, share of ``p_nom`` per step. NaN = no limit, which stays.
        down: ``ramp_limit_down``, the same.
        p_min: ``p_min_pu`` after the outages, per unit.
        p_max: ``p_max_pu`` after the outages, per unit.
        share: share of the unit that is out per snapshot, per unit.

    Returns:
        ``(up, down)`` as new arrays.
    """
    change = np.concatenate(([0.0], np.diff(share)))
    before = np.concatenate((p_min[:1], p_min[:-1]))
    back, begins = change < -1e-9, change > 1e-9
    return (
        np.where(back & (up < p_min - np.maximum(before, 0.0)), p_min - np.maximum(before, 0.0), up),
        np.where(begins & (down < before - np.maximum(p_max, 0.0)), before - np.maximum(p_max, 0.0), down),
    )


def _values(network: pypsa.Network, component: str, name: str, attr: str) -> np.ndarray:
    static, series = network.components[component].static, network.components[component].dynamic[attr]
    if name in series.columns:
        return series[name].to_numpy(dtype=float, copy=True)
    return np.full(len(network.snapshots), float(static.at[name, attr]))


def open_window(network: pypsa.Network, row: int) -> None:
    """Lift ``ramp_limit_down`` in ``row``, the first of a window, for the units whose planned outage begins there."""
    begins = network.meta.get(META_BEGINS) or {} if isinstance(network.meta, dict) else {}
    for component, name, rows in ((c, unit, r) for c, units in begins.items() for unit, r in units.items()):
        if row in rows and "ramp_limit_down" in network.components[component].static.columns:
            limit = _values(network, component, name, "ramp_limit_down")
            if not np.isnan(limit[row]):
                limit[row] = np.nan
                network.components[component].dynamic["ramp_limit_down"][name] = pd.Series(limit, index=network.snapshots)


def derate(network: pypsa.Network, component: str, name: str, share: np.ndarray) -> None:
    """Multiply ``p_max_pu`` and ``p_min_pu`` of one unit by ``1 - share``, snapshot by snapshot, and keep its ramp limits wide enough for that."""
    static, dynamic = network.components[component].static, network.components[component].dynamic
    for attr in ("p_max_pu", "p_min_pu"):
        series = dynamic[attr]
        base = series[name].to_numpy(dtype=float) if name in series.columns else np.full(len(share), float(static.at[name, attr]))
        if base.any():
            series[name] = pd.Series(base * (1.0 - share), index=network.snapshots)
    if "ramp_limit_up" not in static.columns:
        return
    old = [_values(network, component, name, a) for a in ("ramp_limit_up", "ramp_limit_down")]
    new = reachable_ramps(*old, _values(network, component, name, "p_min_pu"), _values(network, component, name, "p_max_pu"), share)
    for attr, was, now in zip(("ramp_limit_up", "ramp_limit_down"), old, new, strict=True):
        if not np.array_equal(was, now, equal_nan=True):
            dynamic[attr][name] = pd.Series(now, index=network.snapshots)


def apply_to_network(network: pypsa.Network, model: dict[str, Any], notes: list[str]) -> None:
    """Reduce ``p_max_pu`` / ``p_min_pu`` during the outages and switch ``maintainable`` off for the units of the sheet."""
    rows = read(model)
    if not rows:
        return
    index = network.snapshots
    times = index.get_level_values(-1) if isinstance(index, pd.MultiIndex) else index
    years = index.get_level_values(0).to_numpy() if isinstance(index, pd.MultiIndex) else None
    dated = any(o.start is not None for o in rows)
    if dated and not isinstance(times, pd.DatetimeIndex):
        raise ValueError(f"{SHEET}: the snapshots must be dates and times.")
    units: dict[tuple[str, str], list[Outage]] = {}
    for o in rows:
        units.setdefault((o.component, o.name), []).append(o)
    missing, out = [], 0
    for (component, name), outages in units.items():
        static = network.components[component].static
        if name not in static.index:
            missing.append(f"{component} {name}")
            continue
        if "maintainable" in static.columns:
            static.loc[name, "maintainable"] = False
        share = out_share(outages, pd.DatetimeIndex(times), years) if dated else np.zeros(len(times))
        if not share.any():
            continue
        out += 1
        derate(network, component, name, share)
        begins = np.flatnonzero(np.diff(share) > 1e-9) + 1
        if len(begins) and isinstance(network.meta, dict):
            network.meta.setdefault(META_BEGINS, {}).setdefault(component, {})[name] = begins.tolist()
    notes.append(f"Maintenance schedule: {out} unit(s) are out on fixed dates in this run ({SHEET}).")
    if missing:
        notes.append(f"Warning: {SHEET} names units that are not in this run, and they are ignored: {', '.join(missing[:6])}{' ...' if len(missing) > 6 else ''}.")
