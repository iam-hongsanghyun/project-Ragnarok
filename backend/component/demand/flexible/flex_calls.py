"""Limits on the calls of a ``reduce`` resource: how many, how long, how far apart, and at which levels.

A call is a run of snapshots with a reduction. Outside a call the reduction is 0, in it it is at least the lower limit, or one of the
levels. That needs on/off variables, which exist only for a resource that states such a limit. They are added to the solve here;
PyPSA's unit commitment is not used, because it knows no longest run, no number of starts and no levels.

Algorithm:
    $$ u_t - u_{t-1} \\le v_t \\le \\min(u_t,\\ 1 - u_{t-1}), \\qquad \\underline r_t u_t \\le r_t \\le \\overline r_t u_t
       \\quad\\text{or}\\quad r_t = \\sum_l L_{l,t} y_{l,t},\\ \\sum_l y_{l,t} = u_t $$

    ASCII: u[t] - u[t-1] <= v[t] <= min(u[t], 1 - u[t-1]);  rlo[t]*u[t] <= r[t] <= rhi[t]*u[t]  or  r[t] = sum_l L[l,t]*y[l,t], sum_l y[l,t] = u[t]

    u (0/1) call lasts, v start of a call, y (0/1) level in use, r reduction (MW). Number, lengths and rest: ``docs/ALGORITHM.md``.

Rolling windows: a window reads the calls before it from the committed results. After its last snapshot it also holds the hours that a
call started in it still has to last, for the resource alone, so that the next window can always finish or end the call.

Relaxed (LT and MT of a chain, Force LP): no on/off variables. What is kept is the time that calls can last in all, see :func:`hours_in_calls`.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd
import xarray as xr
from linopy import LinearExpression

from backend.app.hook_registry.table import use

share_of = use("engine.share_of")

_EPS = 1e-9
_T = "flex_call_t"


@dataclass
class Calls:
    """The limits of one resource. Arrays have one entry per snapshot of the run; power in MW, time in hours."""

    low: np.ndarray
    high: np.ndarray
    hours: np.ndarray
    #: Stretches of snapshots that follow each other: a new one starts with an investment period and after a gap. A call lies inside one.
    stretch: np.ndarray
    #: MW of each level by snapshot (levels x snapshots), 0 where it cannot be used; ``None``: any power between the limits.
    levels: np.ndarray | None = None
    most: int | None = None
    shortest: float = 0.0
    longest: float | None = None
    rest: float = 0.0
    #: Largest change between two snapshots of one call (MW).
    ramp: float | None = None
    relaxed: bool = False
    #: A run that goes on from another one: calls begun in its first period, hours the call that lasts may go on, hours in calls that are left there.
    begun: int = 0
    going_on: float | None = None
    hours_left: float | None = None

    def __post_init__(self) -> None:
        self.can = (self.high >= self.low - _EPS) & (self.high > 0) & (self.low > 0)
        self.begin = np.concatenate([[0.0], np.cumsum(self.hours)[:-1]])
        self.end = self.begin + self.hours
        #: Snapshots that a call which starts here has to last; 0 where none can start.
        self.lasts = np.array([self._lasts(t) for t in range(len(self.can))], dtype=int)

    def _lasts(self, t: int) -> int:
        s = t
        while s < len(self.can) and self.can[s] and self.stretch[s] == self.stretch[t]:
            if self.end[s] - self.begin[t] >= self.shortest - _EPS:
                return s - t + 1
            s += 1
        return 0

    def is_on(self, power: np.ndarray) -> np.ndarray:
        """Snapshots of a result in which a call lasts."""
        return power > np.where(self.can, self.low / 2.0, np.inf)

    def smallest(self) -> float:
        """Energy of the smallest call (MWh)."""
        return min((float(self.low[t:t + k] @ self.hours[t:t + k]) for t, k in enumerate(self.lasts) if k), default=0.0)

    def hours_in_calls(self, group: np.ndarray, k: int) -> float:
        r"""Longest time that calls can last in period :math:`k`, for the relaxed problem.

        $$ \tau_k = \min\left( H_k,\; (N + [k > 0])\,D,\; D\,\frac{H_k + R}{D + R} \right) $$

        ASCII: tau = min(H, (N + (k > 0))*D, D*(H + R)/(D + R)); H hours that can hold a call, N most calls, D longest call, R rest.
        A call that runs over from the period before is the 1 in the second term. In a run that goes on from another one, the first period has
        the calls that are left and the hours the running call may still last.
        """
        in_period = (group == k) & self.can
        room = float(self.hours[in_period].sum())
        out, most = room, None if self.most is None else self.most - (self.begun if k == 0 else 0)
        over = (self.going_on or 0.0) if k == 0 else (self.longest or 0.0)
        if self.longest is not None:
            spells = 1 + np.count_nonzero(np.diff(self.stretch[group == k])) if in_period.any() else 1
            span = float(self.hours[group == k].sum())
            out = min(room, self.longest * (span + spells * self.rest) / (self.longest + self.rest))
        if most is not None and (self.longest is not None or (k == 0 and most <= 0)):
            out = min(out, max(most, 0) * (self.longest or 0.0) + over)
        return out if self.hours_left is None or k > 0 else min(out, self.hours_left)


@dataclass
class _Past:
    """What the windows before left: whether a call lasts, since when, its power, and until when nothing may start."""

    on: bool = False
    since: int = 0
    power: float = 0.0
    rested: float = -math.inf


def past(c: Calls, done: np.ndarray, first: int) -> _Past:
    if first == 0 or c.stretch[first - 1] != c.stretch[first]:
        return _Past()
    on = c.is_on(done)
    before = np.flatnonzero(on[:first] & (c.stretch[:first] == c.stretch[first]))
    if not before.size:
        return _Past()
    rested = float(c.end[before[-1]]) + c.rest
    if not on[first - 1]:
        return _Past(rested=rested)
    since = first - 1
    while since > 0 and on[since - 1] and c.stretch[since - 1] == c.stretch[first]:
        since -= 1
    return _Past(True, since, float(done[first - 1]), rested)


def must_finish(c: Calls, done: np.ndarray, first: int) -> np.ndarray:
    """Least power (MW, by snapshot of the run) that a call which lasts at ``first`` still has to reduce."""
    out = np.zeros(len(done))
    seen = past(c, done, first)
    if seen.on:
        power = seen.power
        for t in range(first, seen.since + c.lasts[seen.since]):
            power = max(c.low[t], power - c.ramp if c.ramp is not None else 0.0)
            if c.levels is not None:
                power = min((x for x in c.levels[:, t] if x >= power - 1e-6), default=power)
            out[t] = power
    return out


def allowed(whole: float, used: float, step: float, c: Calls, period: np.ndarray, last: int) -> float:
    r"""What a window that ends at ``last`` may use of a total: in proportion to the hours so far, rounded up to whole ``step``.

    $$ \min\left( X,\; s \left\lceil \frac{X}{s} \frac{H_{\le L}}{H} \right\rceil \right) - U $$

    ASCII: min(X, s*ceil(X/s * H[<=L]/H)) - U
    """
    can = c.hours * (c.can & period)
    share = float(can[:last + 1].sum()) / total if (total := float(can.sum())) > 0 else 1.0
    return max(0.0, min(whole, step * math.ceil(whole / step * share - 1e-6)) - used) if step > 0 else whole - used


def contribute(n: Any, name: str, generator: str, c: Calls, group: np.ndarray, totals: np.ndarray | None, at: np.ndarray, prefix: str) -> None:
    """Add the on/off variables and rows of one resource for the snapshots ``at`` (positions in the run)."""
    m, tag = n.model, f"{prefix}-call-{name}"
    first, last = int(at[0]), int(at[-1])
    done = n.generators_t.p[generator].to_numpy(float) if generator in n.generators_t.p.columns else np.zeros(len(c.can))
    seen = past(c, done, first)
    ends = np.arange(len(c.can)) + c.lasts - 1
    stop = max(last, int(ends[first:last + 1].max()), seen.since + int(c.lasts[seen.since]) - 1 if seen.on else 0)
    pos = np.arange(first, stop + 1)
    size, inside = len(pos), pos <= last
    axis = pd.RangeIndex(size, name=_T)

    def arr(values: Any) -> xr.DataArray:
        return xr.DataArray(np.asarray(values), coords=[axis])

    def gather(variable: Any, rows: list[np.ndarray]) -> Any:
        """Row ``i``: the sum of ``variable`` over the positions ``rows[i]``."""
        wide = max((len(r) for r in rows), default=0) or 1
        labels, held = np.full((len(rows), wide), -1), variable.labels.to_numpy()
        for i, r in enumerate(rows):
            labels[i, :len(r)] = held[r]
        data = xr.Dataset({"coeffs": ((_T, "_term"), np.where(labels >= 0, 1.0, np.nan)), "vars": ((_T, "_term"), labels)},
                          coords={_T: pd.RangeIndex(len(rows), name=_T)})
        return LinearExpression(data, m)

    # u: a call lasts. A call that began before the window has to reach its shortest length.
    forced = seen.on & (pos < seen.since + (c.lasts[seen.since] if seen.on else 0))
    may_start = inside & (c.lasts[pos] > 0) & (c.begin[pos] >= seen.rested - _EPS)
    if seen.on:
        may_start[0] = False
    if c.levels is None:
        on = m.add_variables(binary=True, coords=[axis], name=f"{tag}-on")
        m.add_constraints(on <= arr(c.can[pos].astype(float)), name=f"{tag}-can")
    else:
        on = m.add_variables(lower=0, upper=1, coords=[axis], name=f"{tag}-on")
    m.add_constraints(on >= arr(forced.astype(float)), name=f"{tag}-goes_on", mask=arr(forced))
    start = m.add_variables(lower=0, upper=arr(may_start.astype(float)), name=f"{tag}-start")
    follows = np.append(False, c.stretch[pos[1:]] == c.stretch[pos[:-1]])
    known = np.zeros(size)
    known[0] = float(seen.on)
    before = gather(on, [np.array([i - 1]) if follows[i] else np.array([], dtype=int) for i in range(size)])
    m.add_constraints(1.0 * on - before - start <= arr(known), name=f"{tag}-begins")
    m.add_constraints(start - on <= 0, name=f"{tag}-begins_on")
    m.add_constraints(before + start <= arr(1.0 - known), name=f"{tag}-begins_after")

    # the power, by the resource alone after the window
    top = float(c.high.max())
    power = m.add_variables(lower=0, coords=[axis], name=f"{tag}-power")
    here = m["Generator-p"].sel(name=generator, drop=True)
    window = pd.RangeIndex(len(at), name=_T)
    solved = LinearExpression(xr.Dataset({"coeffs": ((_T, "_term"), np.ones((len(at), 1))), "vars": ((_T, "_term"), here.labels.to_numpy().reshape(-1, 1))}, coords={_T: window}), m)
    m.add_constraints(gather(power, [np.array([i]) for i in range(len(at))]) - solved == 0, name=f"{tag}-power_is")
    if c.levels is None:
        m.add_constraints(power - on * arr(c.high[pos]) <= 0, name=f"{tag}-most")
        m.add_constraints(power - on * arr(np.where(c.can[pos], c.low[pos], 0.0)) >= 0, name=f"{tag}-least")
    else:
        ids = pd.RangeIndex(len(c.levels), name="flex_level")
        mw = xr.DataArray(c.levels[:, pos], coords=[ids, axis])
        level = m.add_variables(binary=True, coords=[ids, axis], name=f"{tag}-level")
        m.add_constraints(level <= (mw > 0).astype(float), name=f"{tag}-level_can")
        m.add_constraints(level.sum("flex_level") - on == 0, name=f"{tag}-one_level")
        m.add_constraints((level * mw).sum("flex_level") - power == 0, name=f"{tag}-level_power")
    if c.ramp is not None:
        previous = gather(power, [np.array([i - 1]) if follows[i] else np.array([], dtype=int) for i in range(size)])
        earlier = known * seen.power
        m.add_constraints(1.0 * power - previous - top * start <= arr(c.ramp + earlier), name=f"{tag}-up")
        m.add_constraints(previous - power + top * on <= arr(c.ramp + top - earlier), name=f"{tag}-down")

    # shortest and longest call, and the rest between two
    was = c.is_on(done)
    if (c.lasts[pos] > 1).any():
        m.add_constraints(gather(start, _covering(c.lasts[pos])) - on <= 0, name=f"{tag}-shortest")
    if c.longest is not None:
        rows, limit = [], []
        for t in pos:
            s = t
            while s >= 0 and c.stretch[s] == c.stretch[t] and c.end[t] - c.begin[s] <= c.longest + _EPS:
                s -= 1
            if s < 0 or c.stretch[s] != c.stretch[t]:
                continue
            old = np.count_nonzero(was[s:first]) if s < first else 0
            rows.append(np.arange(max(s, first), t + 1) - first)
            limit.append(float(t - s - old))
        if rows:
            m.add_constraints(gather(on, rows) <= xr.DataArray(limit, coords=[pd.RangeIndex(len(rows), name=_T)]), name=f"{tag}-longest")
    if c.rest > 0:
        rows = []
        for t in pos:
            s = int(np.searchsorted(c.begin, c.end[t] + c.rest - _EPS))
            rows.append(np.array([p - first for p in range(t + 1, min(s, stop + 1)) if c.stretch[p] == c.stretch[t]], dtype=int))
        m.add_constraints(gather(start, rows) + on <= 1, name=f"{tag}-rest")

    # number of calls, and the energy that is left for calls which run on after the window
    begun = starts(was, c.stretch)
    if c.most is not None:
        share = share_of(n, n.snapshots[at])
        for k in np.unique(group[at]):
            if k < 0:
                continue
            used = np.count_nonzero(begun[:share.first] & (group[:share.first] == k))
            limit = allowed(float(c.most), used, 1.0, c, group == k, share.end - 1)
            limit = max(0.0, limit - np.count_nonzero(begun & share.known & (group == k)))
            m.add_constraints(start.isel({_T: np.flatnonzero(inside & (group[pos] == k))}).sum() <= limit, name=f"{tag}-number-{k}")
    if totals is not None and stop > last:
        counted = n.snapshot_weightings["generators"].to_numpy(float)
        for k in np.unique(group[pos[~inside]]):
            rows = np.flatnonzero(group[pos] == k)
            used = float((done * counted)[:first][group[:first] == k].sum())
            energy = (power * arr(counted[pos])).isel({_T: rows}).sum()
            m.add_constraints(energy <= max(0.0, float(totals[k]) - used), name=f"{tag}-energy-{k}")


def _covering(lasts: np.ndarray) -> list[np.ndarray]:
    """For each position the starts (itself and before) whose shortest call covers it."""
    out: list[list[int]] = [[] for _ in lasts]
    for s, k in enumerate(lasts):
        for t in range(s, min(s + int(k), len(lasts))):
            out[t].append(s)
    return [np.array(x, dtype=int) for x in out]


def starts(on: np.ndarray, stretch: np.ndarray) -> np.ndarray:
    """True where a call begins."""
    return on & ~np.concatenate([[False], on[:-1] & (stretch[1:] == stretch[:-1])])


def count(on: np.ndarray, stretch: np.ndarray, hours: np.ndarray) -> tuple[np.ndarray, float]:
    """``(starts: True where a call begins, longest call in hours)`` of a result."""
    begins = starts(on, stretch)
    number = np.cumsum(begins)
    longest = max((float(hours[on & (number == i)].sum()) for i in range(1, int(number[-1]) + 1)), default=0.0) if len(on) else 0.0
    return begins, longest
