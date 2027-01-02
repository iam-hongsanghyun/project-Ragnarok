r"""The future cost of stored water as lines over the levels (sheet ``RAGNAROK_WaterCuts``), and how a window of ST uses them.

MT with SDDP (:mod:`.sddp_model`) writes the sheet, one row per cut and storage:

=============== ======================================================================================================
``time``        the instant the cut holds at: the end of a stage
``group``       cuts of one group belong together. There is more than one where the inflow of a stage says something about the next one
``probability`` chance of the group; those of one ``time`` add up to 1
``cut``         number of the cut in its group
``cost``        cost of everything after ``time`` at the levels ``level`` (currency)
``name``        storage unit or store
``level``       level the cut was found at (MWh; thousand m3 in a reservoir of a cascade)
``value``       value of one more unit there (currency per unit)
``unit``        ``MWh`` or ``1000 m3``
``period``      investment period, as in ``RAGNAROK_ChainPaths``
=============== ======================================================================================================

A storage follows them when its plan in ``RAGNAROK_ChainPaths`` has the method ``cuts``.

Algorithm:
    The cost of what comes after the instant :math:`T` with levels :math:`E`, and what a window that ends at :math:`e` adds to its objective:

    $$ F_{T,q}(E) = \max_c \Big( \alpha_c - \sum_s v_{c,s}\,(E_s - \hat E_{c,s}) \Big), \qquad
       \min \dots + \sum_{T \in \{T_1, T_2\}} w_T \sum_q p_q\,\theta_{T,q}, \quad \theta_{T,q} \ge \alpha_c - \sum_s v_{c,s}\,(E_{s,e} - \hat E_{c,s}) $$
    ASCII: F(E) = max over cuts c of (cost[c] - sum_s value[c,s]*(E[s] - level[c,s])); objective += sum_T w[T] * sum_q p[q]*theta[T,q]

    :math:`T_1 \le e \le T_2` are the borders next to :math:`e`, with :math:`w_{T_1} = (T_2 - e)/(T_2 - T_1)` and :math:`w_{T_2} = 1 - w_{T_1}`. Where the window ends at a
    border, that border alone counts and nothing is estimated. Before the first border the first one counts, after the last one the last. At the end of
    the run nothing comes later, and nothing is added.

    :math:`\alpha`: cost (currency), :math:`v`: value (currency per unit), :math:`E, \hat E`: level and trial level (unit), :math:`p_q`: chance of the group.

The value is capped like the price of a plan (``priceCapShare``), so that no water is kept by shedding load; the capped line turns around its trial level.
A storage in the cuts that follows another method counts with the level of its own plan.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd
from fastapi import HTTPException

from backend.app.hook_registry.table import use
from backend.run.engine.plan_paths import Path

CUTS = use("engine.plan_paths_CUTS")
STORAGE = use("engine.plan_paths_STORAGE")
Settings = use("engine.Settings")
path_of = use("engine.path_of")
period_of = use("engine.period_of")
window_end = use("engine.plan_paths_window_end")

parse_snapshot_labels = use("network_engine.parse_snapshot_labels")

SHEET = "RAGNAROK_WaterCuts"
_COLUMNS = ("time", "group", "probability", "cut", "cost", "name", "level", "value")


def _bad(detail: str) -> HTTPException:
    return HTTPException(status_code=400, detail=f"{SHEET}: {detail}")


@dataclass
class Border:
    """The cuts of one instant. ``cost``: (cuts); ``level`` and ``value``: (cuts, storages); ``group``: position in ``chance`` of each cut."""

    time: int  # ns since epoch
    group: np.ndarray
    chance: np.ndarray
    cost: np.ndarray
    level: np.ndarray
    value: np.ndarray

    def later_cost(self, levels: np.ndarray) -> float:
        """Expected cost of what comes later at ``levels`` (one per storage)."""
        lines = self.cost - ((levels - self.level) * self.value).sum(axis=1)
        return float(sum(p * lines[self.group == q].max() for q, p in enumerate(self.chance)))


@dataclass
class Cuts:
    """The sheet of one investment period. A run may replace the part that is still to come (:meth:`renew`)."""

    names: list[str]
    units: list[str]
    borders: list[Border]

    def renew(self, now: pd.Timestamp, other: Cuts) -> None:
        """Follow the cuts of ``other`` from ``now`` on."""
        if other.names != self.names:
            order = [other.names.index(n) for n in self.names if n in other.names]
            if len(order) != len(self.names):
                raise ValueError(f"the new cuts have no {', '.join(n for n in self.names if n not in other.names)}.")
            for b in other.borders:
                b.level, b.value = b.level[:, order], b.value[:, order]
        at = _ns(now)
        self.borders = [b for b in self.borders if b.time <= at] + [b for b in other.borders if b.time > at]

    def near(self, end: pd.Timestamp) -> list[tuple[float, Border]]:
        """``(weight, border)`` for a window that ends at ``end``."""
        at = _ns(end)
        after = next((i for i, b in enumerate(self.borders) if b.time >= at), len(self.borders))
        if after == len(self.borders):
            return [(1.0, self.borders[-1])]
        if after == 0 or self.borders[after].time == at:
            return [(1.0, self.borders[after])]
        first, second = self.borders[after - 1], self.borders[after]
        w = (at - first.time) / (second.time - first.time)
        return [(1.0 - w, first), (w, second)]


def _ns(at: Any) -> int:
    return int(pd.Timestamp(at).as_unit("ns").value)


def rows_of_period(model: dict[str, Any] | None, period: int | None) -> list[dict[str, Any]]:
    """The rows of one investment period (``None``: those that state none), without the column."""
    return [{k: v for k, v in r.items() if k != "period"} for r in (model or {}).get(SHEET) or [] if isinstance(r, dict) and period_of(r) == period]


def read(model: dict[str, Any] | None, period: int | None = None) -> Cuts | None:
    """The cuts of the sheet; ``None`` when it holds none for the period. One that cannot be read is a 400."""
    rows = rows_of_period(model, period)
    if not rows:
        return None
    frame = pd.DataFrame(rows)
    missing = [c for c in _COLUMNS if c not in frame]
    if missing:
        raise _bad(f"the column(s) {', '.join(missing)} are missing. Let MT write the sheet again.")
    try:
        frame["time"] = pd.DatetimeIndex(parse_snapshot_labels(frame["time"].astype(str).tolist())).as_unit("ns").asi8
    except (ValueError, TypeError):
        raise _bad("a time is not a date/time.") from None
    for column in ("probability", "cost", "level", "value"):
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
        if not np.isfinite(frame[column]).all():
            raise _bad(f"{column} must be a number in every row.")
    names = [str(n) for n in dict.fromkeys(frame["name"])]
    units = [str(frame.loc[frame["name"].astype(str) == n, "unit"].iloc[0]) if "unit" in frame else "" for n in names]
    borders = []
    for time, at in frame.groupby("time", sort=True):
        tables = {c: at.pivot_table(index=["group", "cut"], columns="name", values=c, aggfunc="count" if c == "name" else "first") for c in ("level", "value", "cost", "probability")}
        if tables["level"].isna().any(axis=None) or tables["level"].shape[1] != len(names) or len(at) != tables["level"].size:
            raise _bad(f"at {pd.Timestamp(int(time))}, every cut needs one row for each of {', '.join(names)}.")
        level = tables["level"][names]
        group, labels = pd.factorize(level.index.get_level_values(0))
        chance = np.array([float(tables["probability"].iloc[int(np.flatnonzero(group == q)[0]), 0]) for q in range(len(labels))])
        if (chance < 0).any() or not math.isclose(chance.sum(), 1.0, rel_tol=1e-6):
            raise _bad(f"at {pd.Timestamp(int(time))}, the probabilities of the groups add up to {chance.sum():g}, not to 1.")
        borders.append(Border(int(time), group, chance, tables["cost"].iloc[:, 0].to_numpy(dtype=float), level.to_numpy(dtype=float), tables["value"][names].to_numpy(dtype=float)))
    return Cuts(names, units, borders)


def only(rows: list[dict[str, Any]], plan: list[dict[str, Any]], names: list[str]) -> list[dict[str, Any]]:
    """The cuts for the storages ``names`` alone; the others count with the level of ``plan`` (rows of ``RAGNAROK_ChainPaths`` of the same run)."""
    others = {str(r["name"]) for r in rows} - set(names)
    if not others:
        return rows
    levels = {name: path_of(STORAGE, name, own, Settings()) for name in others if (own := [r for r in plan if r["kind"] == STORAGE and r["name"] == name])}
    less: dict[tuple[Any, ...], float] = {}
    for r in rows:
        if r["name"] in others:
            key = (r["time"], r["group"], r["cut"])
            less[key] = less.get(key, 0.0) + r["value"] * (levels[r["name"]].value(pd.Timestamp(r["time"])) - r["level"])
    return [{**r, "cost": r["cost"] - less[r["time"], r["group"], r["cut"]]} for r in rows if r["name"] not in others]


def check(cuts: Cuts | None, plans: list[Path]) -> None:
    """A 400 when the plans and the cuts do not fit each other. ``plans``: the storage plans of the run."""
    following = [p.name for p in plans if p.method == CUTS]
    if not following:
        return
    if cuts is None:
        raise _bad(f"the plan of {', '.join(following)} has the method {CUTS}, but the sheet is empty. Apply an MT run made with SDDP, or choose another method.")
    if gone := [n for n in following if n not in cuts.names]:
        raise _bad(f"there are no cuts for {', '.join(gone)}, whose plan has the method {CUTS}. The sheet has: {', '.join(cuts.names)}.")
    if loose := [n for n in cuts.names if n not in {p.name for p in plans}]:
        raise _bad(f"the cuts count the level of {', '.join(loose)}, which has no storage plan. Apply the plans of the same MT run again.")


def apply(n: Any, cuts: Cuts, plans: dict[str, Path], window: pd.Index, follow: dict[str, tuple[str, float]]) -> None:
    """Add the cost of what comes after the window to the window being built. The rule is in the module docstring.

    Args:
        n: the network; ``n.model`` is the window's model.
        cuts: the cuts.
        plans: every storage plan by name.
        window: the snapshots of the window, with its look-ahead.
        follow: ``(component, highest value of a stored unit)`` of each storage with the method ``cuts``.
    """
    import xarray as xr

    if window[-1] == n.snapshots[-1]:
        return
    m, end = n.model, window_end(n, window)
    used = [i for i, name in enumerate(cuts.names) if name in follow]
    held = [i for i, name in enumerate(cuts.names) if name not in follow]
    level = {
        i: 1.0 * m["StorageUnit-state_of_charge" if follow[cuts.names[i]][0] == "StorageUnit" else "Store-e"].sel(snapshot=window[-1], name=cuts.names[i], drop=True) for i in used
    }
    for k, (weight, border) in enumerate(cuts.near(end)):
        if weight <= 0:
            continue
        value = border.value.copy()
        for i in used:
            value[:, i] = np.minimum(value[:, i], follow[cuts.names[i]][1])
        constant = border.cost + (value * border.level)[:, used].sum(axis=1)
        for i in held:
            constant = constant - value[:, i] * (plans[cuts.names[i]].value(pd.Timestamp(border.time)) - border.level[:, i])
        # Counted from the cost at the planned levels: a constant in the objective changes nothing, and large ones cost the solver digits.
        planned = np.array([plans[cuts.names[i]].value(end) for i in used])
        lines = constant - value[:, used] @ planned
        base = np.array([lines[border.group == q].max() for q in range(len(border.chance))])
        groups, rows = pd.RangeIndex(len(base), name="water_group"), pd.RangeIndex(len(lines), name="water_cut")
        theta = m.add_variables(coords=[groups], name=f"chain_cuts-{k}")
        total = 1.0 * theta.sel(water_group=xr.DataArray(border.group, coords={"water_cut": rows}, dims="water_cut"))
        for i in used:
            total = total + xr.DataArray(value[:, i], coords={"water_cut": rows}, dims="water_cut") * level[i]
        m.add_constraints(total >= xr.DataArray(constant - base[border.group], coords={"water_cut": rows}, dims="water_cut"), name=f"chain_cuts-{k}")
        m.objective.expression = m.objective.expression + (xr.DataArray(weight * border.chance, coords={"water_group": groups}, dims="water_group") * theta).sum()


def curve(border: Border, storage: int, levels: np.ndarray, highest: float) -> list[dict[str, float]]:
    """The cost of what comes later as a function of the level of one storage, the others at ``levels``: its corners from 0 to ``highest``, each with the value of one
    more unit just above it."""
    points = {0.0, float(highest)}
    lines = []
    others = [i for i in range(border.level.shape[1]) if i != storage]
    for q in range(len(border.chance)):
        own = border.group == q
        slope = -border.value[own, storage]
        start = border.cost[own] + border.value[own, storage] * border.level[own, storage] - ((levels - border.level[own]) * border.value[own])[:, others].sum(axis=1)
        lines.append((slope, start))
        x = 0.0
        while x < highest:  # walk along the upper envelope: the next line that rises above the present one
            now = slope * x + start
            best = np.flatnonzero(now >= now.max() - 1e-9 * max(1.0, abs(now.max())))
            i = best[np.argmax(slope[best])]
            steeper = slope > slope[i] + 1e-12
            if not steeper.any():
                break
            x = max(x, float(((start[i] - start[steeper]) / (slope[steeper] - slope[i])).min()))
            if x < highest:
                points.add(x)
    out = []
    for x in sorted(points):
        cost = worth = 0.0
        for (slope, start), p in zip(lines, border.chance, strict=True):
            now = slope * x + start
            best = now >= now.max() - 1e-9 * max(1.0, abs(now.max()))
            cost += float(p * now.max())
            worth -= float(p * slope[best].max())
        out.append({"level": x, "cost": cost, "value": worth})
    return out
