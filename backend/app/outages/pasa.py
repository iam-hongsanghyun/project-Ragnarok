r"""Place planned outages on days where the system has most room (docs/optimisation-chain.md §1.8, step 1).

One bus, whole days. :math:`NL_d` is the highest net load of day :math:`d` (MW: load minus wind and solar) plus what is already
out; unit :math:`g` takes :math:`\mu_g P_g` (MW) out for :math:`L_g` days, :math:`n_g` times.

Algorithm:
    $$ \min Z \quad \text{s.t.}\quad NL_d + \sum_g \mu_g P_g m_{g,d} \le Z,\quad m_{g,d} = \sum_{d'=d-L_g+1}^{d}\sigma_{g,d'},\quad
       \sum_d \sigma_{g,d} = n_g,\quad \sum_{d'=d-L_g-\Gamma_g+1}^{d}\sigma_{g,d'} \le 1 $$
    $$ \sum_{g\in G_j} m_{g,d} \le k_j - k^{fix}_{j,d}, \qquad \sum_{g\in G_j}\mu_g P_g m_{g,d} \le Q_j - Q^{fix}_{j,d} $$
    ASCII: min Z; NL[d] + sum MW out[d] <= Z; n[g] starts per unit, at least gap[g] days between two outages of a unit;
    per limit j: units out[d] <= k[j] - already out; MW out[d] <= Q[j] - already out.

    :math:`\sigma_{g,d}` = 1 when an outage of ``g`` starts on day ``d``, :math:`m_{g,d}` = 1 while it is out, :math:`\Gamma_g` the least
    gap (days), :math:`k_j` / :math:`Q_j` the most units / MW of group :math:`G_j` out at once.

:func:`place_by_rule` takes the units with the fewest possible starts first, then the largest, each into the window with the lowest
peak, and then moves one outage at a time while that lowers the peak of its own window. :func:`place_exactly` solves the problem above
as a MILP (HiGHS through scipy) and then levels with the same moves, which never raise :math:`Z`.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from scipy import sparse
from scipy.optimize import Bounds, LinearConstraint, milp

_EPS = 1e-6


@dataclass(frozen=True)
class Unit:
    """``mw``: what its outage takes away (share x capacity). ``allowed``: the days it may be out, shape (D,)."""

    name: str
    mw: float
    days: int
    events: int
    allowed: np.ndarray
    gap: int = 0


@dataclass(frozen=True)
class Limit:
    """At most ``units`` / ``mw`` of ``members`` (positions in ``Problem.units``) out on a day, after what is already out. ``inf`` = none."""

    members: tuple[int, ...]
    units: np.ndarray  # (D,) room left
    mw: np.ndarray  # (D,) MW left


@dataclass(frozen=True)
class Problem:
    stress: np.ndarray  # (D,) MW: daily peak net load plus the outages that are fixed
    units: list[Unit]
    limits: list[Limit] = field(default_factory=list)


Starts = list[list[int]]


class Unplaced(Exception):
    """No placement was found. ``proven``: there is none."""

    def __init__(self, proven: bool) -> None:
        super().__init__("no placement" if proven else "no placement found in the time given")
        self.proven = proven


def outage_mw(p: Problem, starts: Starts) -> np.ndarray:
    out = np.zeros(len(p.stress))
    for u, own in zip(p.units, starts):
        for d in own:
            out[d:d + u.days] += u.mw
    return out


def peak(p: Problem, starts: Starts) -> float:
    """``Z`` (MW)."""
    return float((p.stress + outage_mw(p, starts)).max())


def _all_days(ok: np.ndarray, length: int) -> np.ndarray:
    """For every start, whether the whole outage falls on days that are ``ok``."""
    if length > len(ok):
        return np.zeros(0, dtype=bool)
    good = np.concatenate([[0], np.cumsum(ok)])
    return (good[length:] - good[:-length]) == length


def _permitted(p: Problem, starts: Starts, i: int) -> np.ndarray:
    """Starts for one more outage of unit ``i`` that break no limit, given the others."""
    u, ok = p.units[i], p.units[i].allowed.copy()
    for limit in p.limits:
        if i not in limit.members:
            continue
        units, mw = limit.units.astype(float).copy(), limit.mw.astype(float).copy()
        for j in limit.members:
            for d in starts[j]:
                units[d:d + p.units[j].days] -= 1
                mw[d:d + p.units[j].days] -= p.units[j].mw
        ok &= (units >= 1) & (mw >= u.mw - _EPS)
    possible = _all_days(ok, u.days)
    reach = u.days + u.gap
    for d in starts[i]:
        possible[max(0, d - reach + 1):d + reach] = False
    return possible


def _best(p: Problem, starts: Starts, i: int) -> tuple[float, int] | None:
    """Lowest window peak (without the unit itself) and its start; equal peaks: lowest mean, then earliest."""
    possible = np.flatnonzero(_permitted(p, starts, i))
    if not len(possible):
        return None
    windows = np.lib.stride_tricks.sliding_window_view(p.stress + outage_mw(p, starts), p.units[i].days)[possible]
    top, mean = windows.max(axis=1), windows.mean(axis=1)
    k = np.lexsort((possible, np.round(mean, 6), np.round(top, 6)))[0]
    return float(top[k]), int(possible[k])


def _level(p: Problem, starts: Starts) -> Starts:
    """Move one outage at a time while the peak of its window falls. The sorted daily stress falls with every move, so it ends."""
    moved = True
    while moved:
        moved = False
        for i, u in enumerate(p.units):
            for d in list(starts[i]):
                starts[i].remove(d)
                now = float((p.stress + outage_mw(p, starts))[d:d + u.days].max())
                best = _best(p, starts, i)
                better = best is not None and best[0] < now - _EPS
                starts[i].append(best[1] if better and best is not None else d)
                moved |= better
    return [sorted(s) for s in starts]


def place_by_rule(p: Problem) -> Starts | None:
    """Start days per unit, or ``None`` when the rule leaves an outage without a place (there may still be one)."""
    starts: Starts = [[] for _ in p.units]
    choice = [int(_permitted(p, starts, i).sum()) for i in range(len(p.units))]
    for i in sorted(range(len(p.units)), key=lambda i: (choice[i], -p.units[i].mw)):
        for _ in range(p.units[i].events):
            best = _best(p, starts, i)
            if best is None:
                return None
            starts[i].append(best[1])
    return _level(p, starts)


def _milp(p: Problem, seconds: float, *, allow_missing: bool) -> tuple[Starts, np.ndarray]:
    """Solve the MILP. ``allow_missing``: minimise the outage days that find no place instead of ``Z``. ``(starts, missing per unit)``."""
    days, count = len(p.stress), len(p.units)
    var = [(i, int(d)) for i, u in enumerate(p.units) for d in np.flatnonzero(_all_days(u.allowed, u.days))]
    n = len(var)
    unit = np.array([i for i, _ in var], dtype=int)
    start = np.array([d for _, d in var], dtype=int)
    size = n + count + 1  # starts, missing outages, Z

    def covered(select: np.ndarray, length: np.ndarray, weight: np.ndarray) -> sparse.csr_matrix:
        """(D, size): sum of ``weight`` over the selected starts of the last ``length`` days."""
        col = np.repeat(np.flatnonzero(select), length[select])
        day = np.concatenate([np.arange(d, d + k) for d, k in zip(start[select], length[select])] or [np.zeros(0, dtype=int)])
        keep = day < days
        return sparse.csr_matrix((np.repeat(weight[select], length[select])[keep], (day[keep], col[keep])), shape=(days, size))

    length, mw = np.array([u.days for u in p.units])[unit], np.array([u.mw for u in p.units])[unit]
    reach, one = length + np.array([u.gap for u in p.units])[unit], np.ones(n)
    each = sparse.csr_matrix(
        (np.ones(n + count), (np.concatenate([unit, np.arange(count)]), np.arange(n + count))), shape=(count, size),
    )
    events = np.array([u.events for u in p.units], dtype=float)
    rules = [LinearConstraint(each, events, events)]
    rules += [LinearConstraint(covered(unit == i, reach, one), -np.inf, 1.0) for i in range(count) if p.units[i].events > 1]
    for limit in p.limits:
        mine = np.isin(unit, limit.members)
        if np.isfinite(limit.units).any():
            rules.append(LinearConstraint(covered(mine, length, one), -np.inf, np.maximum(0.0, limit.units)))
        if np.isfinite(limit.mw).any():
            rules.append(LinearConstraint(covered(mine, length, mw), -np.inf, np.maximum(0.0, limit.mw)))
    cost, upper = np.zeros(size), np.concatenate([np.ones(n), events if allow_missing else np.zeros(count), [np.inf]])
    if allow_missing:
        cost[n:n + count] = [u.days for u in p.units]
    else:
        cost[-1] = 1.0
        stress = covered(np.ones(n, dtype=bool), length, mw).tolil()
        stress[:, size - 1] = -1.0
        rules.append(LinearConstraint(stress.tocsr(), -np.inf, -p.stress))
    lower = np.concatenate([np.zeros(n + count), [min(0.0, float(p.stress.min()))]])
    whole = np.concatenate([np.ones(n + count), [0.0]])
    found = milp(cost, constraints=rules, bounds=Bounds(lower, upper), integrality=whole, options={"time_limit": seconds})
    if found.x is None:
        raise Unplaced(proven=found.status == 2)
    starts: Starts = [[] for _ in p.units]
    for k in np.flatnonzero(found.x[:n] > 0.5):
        starts[unit[k]].append(int(start[k]))
    return starts, np.round(found.x[n:n + count]).astype(int)


def place_exactly(p: Problem, seconds: float) -> Starts:
    """The placement with the lowest ``Z``, or the best one found in ``seconds``. :class:`Unplaced` when there is none."""
    return _level(p, _milp(p, seconds, allow_missing=False)[0]) if p.units else []


def missing_outages(p: Problem, seconds: float) -> np.ndarray:
    """Per unit, how many outages stay without a place when as many outage days as possible are placed."""
    return _milp(p, seconds, allow_missing=True)[1]
