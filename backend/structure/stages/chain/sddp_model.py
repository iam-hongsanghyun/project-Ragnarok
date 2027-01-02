r"""SDDP on a solved MT run: its LP is read from the solver model, divided into stages, and the answer becomes plans and cuts.

What a stage keeps from MT: everything. The LP is the one MT solved, with its network, limits, reserve, flexible demand and relaxed unit commitment, so
no rule is written twice. Only the inflow differs between the outcomes, and it is the inflow of the stated scenarios.

What is not as in the LP of MT:

* Ramp limits and the rows of relaxed unit commitment that reach from one stage into the next are left out at the border (:data:`LOOSE`); within a stage they hold. A
  state per unit would make the problem much larger for one hour in a week. The bound stays a lower bound.
* A storage unit that has no inflow in one scenario has no variable for spilled water there; it gets one that is 0 (:func:`align`).
* The outcome of a stage is known when the stage is decided, not the ones after it.

Algorithm (what ST gets):
    The value of water in storage :math:`s` at instant :math:`t` is the mean over the simulated paths of the dual of its energy balance in the
    snapshot that follows, and the planned level is their mean:

    $$ \bar v_s(t) = \sum_n \pi_n\, \phi_s\, \lambda_{s,n}(t^+), \qquad \bar E_s(t) = \sum_n \pi_n\, E_{s,n}(t) $$
    ASCII: value[s,t] = sum_n pi[n] * factor[s] * dual[s,n,next snapshot]; level[s,t] = sum_n pi[n] * E[s,n,t]

    The cuts (:mod:`.water_cuts`) are functions of the levels of the storages that get a plan. Every other state (a battery, the use of a limit, water in a river)
    counts at its simulated mean :math:`\bar y`: :math:`\alpha' = \alpha + \sum_{r \notin S} g_r \bar y_r`. That is the function on a plane through that mean, so it stays convex and
    below the true one there.

    :math:`\pi_n`: chance of a path, :math:`\lambda`: dual (currency per unit), :math:`\phi_s`: share of a level that is left one snapshot later, :math:`g`: slope of a cut.
"""
from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd
import scipy.sparse as sp

from backend.app.hook_registry.table import use

from . import handoff, sddp

CUTS = use("engine.plan_paths_CUTS")
STORAGE = use("engine.plan_paths_STORAGE")
end_instants = use("engine.plan_paths_end_instants")
storage_unit = use("engine.plan_paths_storage_unit")

#: Parts of the names of rows that may be left out where they reach over a border.
LOOSE = ("ramp_limit", "-com-")
#: Two costs closer than this are the same (share of the cost).
_SAME = 1e-9
_LEVEL = {"StorageUnit": "StorageUnit-state_of_charge", "Store": "Store-e"}


@dataclass
class Read:
    """The LP of one solved run. ``level`` and ``balance``: column of the level and row of the energy balance by storage, one per snapshot (-1 = none)."""

    lp: sddp.Lp
    snapshot: np.ndarray  # of each column, -1 for one without a time
    loose: np.ndarray  # rows that may be left out at a border
    level: dict[str, np.ndarray]
    balance: dict[str, np.ndarray]
    solution: np.ndarray
    columns: dict[str, np.ndarray]  # by variable: place of each of its cells, -1 where it has none
    rows: dict[str, np.ndarray]  # by constraint


def _positions(labels: np.ndarray, known: np.ndarray) -> np.ndarray:
    at = np.searchsorted(known, np.maximum(labels, 0))
    return np.where((labels >= 0) & (at < len(known)) & (known[np.minimum(at, len(known) - 1)] == labels), at, -1)


def read(n: Any) -> Read:
    """The LP that ``n.model`` holds. Raises :class:`sddp.SddpError` when it is not linear."""
    m = n.model
    found = m.matrices
    linear = not (m.is_quadratic or list(m.binaries) or list(m.integers) or list(m.variables.semi_continuous) or list(m.variables.sos) or found.indicator_A is not None)
    lp = sddp.Lp(found.A, found.sense, found.b, found.c, found.lb, found.ub, linear=linear)
    columns = np.asarray(found.vlabels)
    known, order = np.sort(columns), np.argsort(columns)

    def column(labels: np.ndarray) -> np.ndarray:
        at = _positions(labels, known)
        return np.where(at >= 0, order[at], -1)

    snapshot = np.full(len(columns), -1)
    placed = {}
    for variable in m.variables:
        labels = m.variables[variable].labels
        placed[str(variable)] = column(labels.values.ravel())
        if "snapshot" not in labels.dims:
            continue
        when = n.snapshots.get_indexer(labels.indexes["snapshot"])
        shape = [-1 if d == "snapshot" else 1 for d in labels.dims]
        at = placed[str(variable)]
        spread = np.broadcast_to(when.reshape(shape), labels.shape).ravel()
        snapshot[at[at >= 0]] = spread[at >= 0]
    rows = np.asarray(found.clabels)
    known_rows, order_rows = np.sort(rows), np.argsort(rows)

    def row(labels: np.ndarray) -> np.ndarray:
        at = _positions(labels, known_rows)
        return np.where(at >= 0, order_rows[at], -1)

    loose = np.zeros(len(rows), dtype=bool)
    held = {str(c): row(m.constraints[c].labels.values.ravel()) for c in m.constraints}
    for constraint, at in held.items():
        if any(part in constraint for part in LOOSE):
            loose[at[at >= 0]] = True
    level, balance = {}, {}
    for component, variable in _LEVEL.items():
        if variable not in m.variables:
            continue
        labels = m.variables[variable].labels.transpose("snapshot", "name")
        balances = m.constraints[f"{component}-energy_balance"].labels.transpose("snapshot", "name")
        for i, name in enumerate(labels.indexes["name"]):
            level[str(name)] = column(labels.values[:, i])
            balance[str(name)] = row(balances.sel(name=name).values)
    return Read(lp, snapshot, loose, level, balance, np.nan_to_num(np.asarray(found.sol, dtype=float)), placed, held)


def align(reads: list[Read]) -> list[Read]:
    """The same LPs with the same columns in the same order. A variable that one of them lacks is 0 there.

    PyPSA makes the variable of spilled water only in the hours with an inflow, so scenarios may differ in it."""
    first = reads[0]
    if any(r.rows.keys() != first.rows.keys() or any(not np.array_equal(r.rows[c], at) for c, at in first.rows.items()) for r in reads[1:]):
        raise sddp.SddpError("the scenarios have different constraints, so they are not outcomes of one problem.")
    if all(r.columns.keys() == first.columns.keys() and all(np.array_equal(r.columns[v], at) for v, at in first.columns.items()) for r in reads[1:]):
        return reads
    cells = {v: at for r in reads for v, at in r.columns.items()}
    if any(len(r.columns[v]) != len(at) for r in reads for v, at in cells.items() if v in r.columns):
        raise sddp.SddpError("the scenarios have different assets, so they are not outcomes of one problem.")
    moved: list[np.ndarray] = [np.full(len(r.snapshot), -1) for r in reads]
    count, columns = 0, {}
    for v, cell in cells.items():
        here = np.zeros(len(cell), dtype=bool)
        for r in reads:
            if v in r.columns:
                here |= r.columns[v] >= 0
        columns[v] = np.where(here, count + np.cumsum(here) - 1, -1)
        count += int(here.sum())
        for r, to in zip(reads, moved, strict=True):
            if v in r.columns:
                own = r.columns[v] >= 0
                to[r.columns[v][own]] = columns[v][own]

    def spread(values: np.ndarray, to: np.ndarray, blank: float) -> np.ndarray:
        out = np.full(count, blank, dtype=values.dtype)
        out[to] = values
        return out

    wide = []
    for r, to in zip(reads, moved, strict=True):
        a = r.lp.A.tocoo()
        wide.append(sp.csc_array((a.data, (a.row, to[a.col])), shape=(a.shape[0], count)))
    missing = [np.setdiff1d(np.arange(count), to) for to in moved]
    out = []
    for r, to, matrix, gone in zip(reads, moved, wide, missing, strict=True):
        cost, snapshot, more = spread(r.lp.c, to, 0.0), spread(r.snapshot, to, -1), sp.csc_array(matrix.shape)
        for other, other_to, other_matrix, other_gone in zip(reads, moved, wide, missing, strict=True):
            take = np.setdiff1d(gone, other_gone)
            if len(take):
                pick = sp.diags_array(np.isin(np.arange(count), take).astype(float))
                more = more + other_matrix @ pick
                cost[take], snapshot[take] = spread(other.lp.c, other_to, 0.0)[take], spread(other.snapshot, other_to, -1)[take]
                gone = np.setdiff1d(gone, take)
        lp = sddp.Lp((matrix + more).tocsr(), r.lp.sense, r.lp.b, cost, spread(r.lp.lb, to, 0.0), spread(r.lp.ub, to, 0.0))
        level = {name: np.where(at >= 0, to[at], -1) for name, at in r.level.items()}
        out.append(Read(lp, snapshot, r.loose, level, r.balance, spread(r.solution, to, 0.0), columns, r.rows))
    return out


@dataclass
class Answer:
    """``rows``: plans of the storages. ``cuts``: rows of ``RAGNAROK_WaterCuts``. ``report``: what the screen and MCP show."""

    rows: list[dict[str, Any]]
    cuts: list[dict[str, Any]]
    report: dict[str, Any]


def solve(
    n: Any, outcomes: list[tuple[str, float, Read]], follow: list[str], without: dict[str, str], borders: list[pd.Timestamp], inside: list[bool], *, stay: float, negative: str = "zero",
    options: sddp.Options, start: pd.Timestamp, end: pd.Timestamp, progress: Callable[[int, float], None] | None = None,
) -> Answer:
    """Water values and cuts for the storages of one MT run.

    Args:
        n: the network of the run (its snapshots and storages).
        outcomes: ``(name, probability, LP)`` of each different inflow.
        follow: storages that get a plan.
        without: reason of each storage that gets none.
        borders: where one stage ends and the next begins, each a snapshot of the run.
        inside: borders that lie inside a stage of the user, where a window of ST ends; the inflow outcome is the same on both sides.
        stay: chance that the outcome of a stage goes on in the next one.
        negative: ``zero`` plans a value of stored energy below 0 as 0, ``keep`` keeps it. The report has the lowest one either way (``lowest``). The cuts always have it.
        options: the settings of the solver.
        start: start of the run.
        end: end of the run.
        progress: called with ``(iteration, lower bound)``.
    """
    began = time.perf_counter()
    reads = align([r for *_, r in outcomes])
    base, chance = reads[0], np.array([p for _, p, _ in outcomes], dtype=float)
    chance = chance / chance.sum()
    begins = pd.DatetimeIndex(n.snapshots)
    at = begins.get_indexer(pd.DatetimeIndex(borders))
    stage = np.where(base.snapshot < 0, -1, np.searchsorted(at, base.snapshot, side="right"))
    steps = sddp.chain_steps(chance, len(borders), stay, np.array(inside, dtype=bool))
    problem = sddp.Sddp([r.lp for r in reads], stage, chance, steps, loose=base.loose, options=options)

    names = [*follow, *(x for x in without if x in base.level)]
    ends = end_instants(begins)
    ends = ends.where(ends <= end, end)
    show = handoff.daily(start, ends)
    show[at - 1] = True  # also the levels at the borders, where a storage that follows another method counts with its plan
    shown = np.flatnonzero(show)
    last = len(begins) - 1
    columns = np.array([base.level[s][shown] for s in names]).ravel() if names else np.array([], dtype=int)
    following = np.append(0, np.minimum(shown + 1, last))  # the value at an instant is that of the snapshot after it
    rows = np.array([base.balance[s][following] for s in names]).ravel() if names else np.array([], dtype=int)
    wanted_columns, back_columns = np.unique(columns, return_inverse=True)
    wanted_rows, back_rows = np.unique(rows, return_inverse=True)
    result = problem.solve(start=[r.solution for r in reads], columns=wanted_columns, rows=wanted_rows, progress=progress)
    sim = result.simulated
    share = sim.share

    storages, plan, factors = [], [], {}
    times = [start, *ends[shown]]
    for i, name in enumerate(names):
        unit = storage_unit(n, name)
        factors[name] = _factor(base, name)
        first = _initial(n, name)
        seen = np.maximum(sim.values[:, back_columns[i * len(shown):(i + 1) * len(shown)]], 0.0)
        level = np.column_stack([np.full(len(share), first), seen])
        worth = sim.duals[:, back_rows[i * len(following):(i + 1) * len(following)]] * factors[name]
        worth[:, -1] = 0.0  # nothing comes after the run
        lowest = float(worth.min())
        worth = worth if negative == "keep" else np.maximum(worth, 0.0)
        value, mean = share @ worth, share @ level
        p10, p90 = _quantiles(level, share, (0.1, 0.9))
        storages.append({
            "name": name, "unit": unit, "reason": without.get(name), "times": [t.isoformat() for t in times], "value": value.tolist(),
            "valueLow": worth.min(axis=0).tolist(), "valueHigh": worth.max(axis=0).tolist(), "lowest": min(lowest, 0.0), "level": mean.tolist(), "levelLow": level.min(axis=0).tolist(),
            "levelP10": p10.tolist(), "levelP90": p90.tolist(), "levelHigh": level.max(axis=0).tolist(), "capacity": _capacity(n, name),
        })
        if name in follow:
            plan += [
                {"kind": STORAGE, "name": name, "time": t.isoformat(), "value": float(v), "unit": unit, "price": float(p), "method": CUTS}
                for t, v, p in zip(times, mean, value, strict=True)
            ]
    level_columns = {int(c): name for name in follow for c in base.level[name] if c >= 0}
    cuts, kept = _cut_rows(problem, sim, follow, level_columns, chance, borders, {s: storage_unit(n, s) for s in follow})
    counts = [sum(s.column in level_columns for s in states) for states in problem.states]
    half = sim.half_width(options.confidence)
    report = {
        "status": result.status, "iterations": len(result.bounds), "bound": result.bounds[-1], "mean": sim.mean, "halfWidth": half, "confidence": options.confidence,
        "gapPercent": 100.0 * (sim.mean - result.bounds[-1]) / abs(result.bounds[-1]) if result.bounds[-1] else None,
        "exact": sim.exact, "paths": len(sim.cost), "missed": sim.missed, "bounds": result.bounds, "forward": result.forward, "checks": result.checks,
        "stages": problem.stages, "borders": [{"time": t.isoformat(), "inside": bool(x)} for t, x in zip(borders, inside, strict=True)],
        "states": max((len(s) for s in problem.states), default=0), "levelStates": max(counts, default=0), "leftOut": len(problem.left_out),
        "outcomes": [{"name": name, "probability": float(p)} for (name, _, _), p in zip(outcomes, chance, strict=True)],
        "cuts": kept, "solves": result.solves, "seconds": round(time.perf_counter() - began, 3), "storages": storages,
    }
    return Answer(plan, cuts, report)


def _factor(r: Read, name: str) -> float:
    """What the dual of an energy balance is multiplied with to give the value of the level before it: the factor of that level in the row."""
    if len(r.balance[name]) < 2:
        return 1.0
    row, column = int(r.balance[name][1]), int(r.level[name][0])
    here = slice(r.lp.A.indptr[row], r.lp.A.indptr[row + 1])
    found = r.lp.A.data[here][r.lp.A.indices[here] == column]
    return float(found[0]) if len(found) else 1.0


def _initial(n: Any, name: str) -> float:
    return float(n.storage_units.at[name, "state_of_charge_initial"] if name in n.storage_units.index else n.stores.at[name, "e_initial"])


def _capacity(n: Any, name: str) -> float:
    if name in n.storage_units.index:
        return float(n.storage_units.at[name, "p_nom"]) * float(n.storage_units.at[name, "max_hours"])
    return float(n.stores.at[name, "e_nom"])


def _quantiles(values: np.ndarray, share: np.ndarray, which: tuple[float, ...]) -> list[np.ndarray]:
    """Quantiles over the paths (rows of ``values``) with their chances: the lowest value that at least that share of the paths does not exceed."""
    order = np.argsort(values, axis=0)
    ranked, below = np.take_along_axis(values, order, axis=0), np.cumsum(share[order], axis=0)
    return [np.take_along_axis(ranked, np.argmax(below >= q - 1e-12, axis=0)[None, :], axis=0)[0] for q in which]


def _needed(alpha: np.ndarray, g: np.ndarray, full: np.ndarray) -> list[int]:
    """The lines ``alpha + g x`` that are not everywhere in ``0 <= x <= full`` at or below one other line."""
    left = np.ones(len(alpha), dtype=bool)
    for i in range(len(alpha)):
        above = (alpha[i] - alpha) + np.maximum((g[i] - g) * full, 0.0).sum(axis=1)  # the most line i is above each other one
        above[i] = np.inf
        left[i] = not (above[left] <= _SAME * max(1.0, abs(alpha[i]))).any()
    return [int(i) for i in np.flatnonzero(left)]


def _cut_rows(
    problem: sddp.Sddp, sim: sddp.Simulated, follow: list[str], level_columns: dict[int, str], chance: np.ndarray, borders: list[pd.Timestamp], units: dict[str, str],
) -> tuple[list[dict[str, Any]], int]:
    """``(rows of the sheet, number of cuts in it)``. A cut that another one is never below, at any level from empty to full, is left out: the function stays the same."""
    out: list[dict[str, Any]] = []
    number = 0
    if not follow:
        return out, 0
    for k, states in enumerate(problem.states):
        where = {level_columns[s.column]: i for i, s in enumerate(states) if s.column in level_columns}
        mean = sim.share @ sim.states[k]
        others = [i for i in range(len(states)) if i not in where.values()]
        own = [where.get(name) for name in follow]
        for q, cuts in enumerate(problem.cuts[k]):
            weight = float(chance[problem.pool_of[k] == q].sum())
            if weight <= 0 or not cuts:
                continue
            slope, at = np.array([c.slope for c in cuts]), np.array([c.at for c in cuts])
            alpha = np.array([c.alpha for c in cuts]) + slope[:, others] @ mean[others]
            pick = [i for i in own if i is not None]
            g, trial = slope[:, pick], at[:, pick]
            full = np.array([max(upper[states[i].column] for upper in problem.upper) for i in pick])
            for c, i in enumerate(_needed(alpha, g, np.where(np.isfinite(full), full, np.maximum(trial.max(axis=0), 1.0))), start=1):
                cost = float(alpha[i] + g[i] @ trial[i])
                number += 1
                for name, index in zip(follow, own, strict=True):
                    j = None if index is None else pick.index(index)
                    out.append({
                        "time": borders[k].isoformat(), "group": q + 1, "probability": weight, "cut": c, "cost": cost, "name": name,
                        "level": 0.0 if j is None else float(trial[i, j]), "value": 0.0 if j is None else -float(g[i, j]), "unit": units[name],
                    })
    return out, number
