r"""What flexible demand has done so far, for a new MT plan over the rest of a rolling run (:mod:`backend.market.structure.stages.chain.mt_update`).

:func:`so_far` reads the results of the windows before snapshot :math:`t_0`; :class:`Rest` is what the build of the new run knows of one resource.

Algorithm:
    For the period :math:`k` of a resource that holds :math:`t_0`, and unchanged for the periods after it:

    $$ E'_k = E_k - U_k, \qquad N'_k = N - n_k, \qquad D' = D - (t_0 - a), \qquad R' = R - (t_0 - b) $$

    ASCII: E'[k] = E[k] - U[k];  N'[k] = N - n[k];  D' = D - (t0 - a);  R' = R - (t0 - b)

    :math:`E`: energy (MWh), :math:`U`: energy done in the period before :math:`t_0` (for ``serve`` with what was given up), :math:`N`: most calls,
    :math:`n`: calls begun in the period, :math:`D`: longest call (h), :math:`a`: start of the call that lasts at :math:`t_0`, :math:`R`: rest (h),
    :math:`b`: end of the last call. A ``shift`` keeps its level, and the lowest and highest level of its period, which bound the base of its buffer.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd

from . import flex_calls
from .flex_windows import Move

#: Name under which the chain hands this module's state from one run to the other.
NAME = "flex-demand"


@dataclass
class Rest:
    """What is left of one resource. One entry per period that has not ended; none = it has finished."""

    first: list[pd.Timestamp] = field(default_factory=list)
    last: list[pd.Timestamp] = field(default_factory=list)
    #: MWh left in each period; empty for a resource without a total.
    energy: list[float] = field(default_factory=list)
    #: ``serve``: MWh done before the run. ``shift``: the level at its start.
    level: float = 0.0
    #: ``shift``: lowest and highest level the period had before the run (MWh from the demand).
    past: tuple[float, float] | None = None
    #: Calls begun in the first period, hours that a running call may still last (``None``: none runs), and hours in which none may start.
    begun: int = 0
    going_on: float | None = None
    resting: float = 0.0
    #: Hours in calls that are left in the first period, when the run before had no on/off variables.
    hours_left: float | None = None

    def groups(self, instants: list[pd.Timestamp], hours: np.ndarray) -> np.ndarray:
        """The period of each snapshot, -1 outside all. A block of hours belongs to the period that holds its start, else to the first that begins in it."""
        out = np.full(len(instants), -1)
        for i, (t, h) in enumerate(zip(instants, hours)):
            end = t + pd.Timedelta(hours=float(h))
            out[i] = next((k for k, (a, b) in enumerate(zip(self.first, self.last)) if a < end and t <= b), -1)
        return out

    def energies(self, group: np.ndarray, instants: list[pd.Timestamp]) -> np.ndarray:
        """``energy`` of the periods found on the snapshots, numbered as they appear. A period shorter than a block has none of its own; its
        energy goes to the period of the block it lies in."""
        found = [int(k) for k in dict.fromkeys(group[group >= 0])]
        out = np.zeros(len(found))
        for k, value in enumerate(self.energy):
            if k in found:
                out[found.index(k)] += value
            elif (at := np.flatnonzero([t <= self.last[k] for t in instants])).size and group[at[-1]] >= 0:
                out[found.index(int(group[at[-1]]))] += value
        return out


def so_far(n: Any, moves: list[Move], start: int) -> dict[str, dict[str, Any]]:
    """The state of every resource before the snapshot ``start``, as plain data: resource -> fields of :class:`Rest`."""
    out: dict[str, dict[str, Any]] = {}
    counted = n.snapshot_weightings["generators"].to_numpy(float)

    def past(frame: pd.DataFrame, name: str) -> np.ndarray:
        return frame[name].to_numpy(float)[:start] if name in frame.columns else np.zeros(start)

    for move in moves:
        if move.power is None:  # sites do not move the load in time
            continue
        left = [int(k) for k in np.unique(move.group[start:]) if k >= 0]
        own = [np.flatnonzero(move.group == k) for k in left]
        state: dict[str, Any] = {"first": [str(n.snapshots[r[0]]) for r in own], "last": [str(n.snapshots[r[-1]]) for r in own]}
        before = move.group[:start] == left[0] if left else np.zeros(start, dtype=bool)
        if move.store:
            level = past(n.stores_t.e, move.store)
            state["level"] = float(level[-1]) if start else 0.0
            if move.reach is not None:
                state["past"] = [float(level[before].min()), float(level[before].max())] if before.any() else None
            else:  # serve: the level each period has to end at, less what is there
                ends = np.array([move.level_low[r[-1]] for r in own])
                state["energy"] = np.maximum(np.diff(ends, prepend=state["level"]), 0.0).tolist()
        elif move.power[0] == "Generator":
            done = past(n.generators_t.p, move.power[1])
            if move.totals is not None:
                state["energy"] = [max(0.0, float(move.totals[k]) - float((done * counted[:start])[move.group[:start] == k].sum())) for k in left]
            if move.calls is not None:
                state |= _calls(move, done, start, left)
        out[move.name] = state
    return out


def _calls(move: Move, done: np.ndarray, start: int, left: list[int]) -> dict[str, Any]:
    c = move.calls
    assert c is not None
    power = np.concatenate([done, np.zeros(len(c.can) - start)])
    if c.relaxed:
        if not left:
            return {}
        part = np.where(c.can, power * c.hours / np.where(c.can, c.high, 1.0), 0.0)
        return {"hours_left": max(0.0, c.hours_in_calls(move.group, left[0]) - float(part[move.group == left[0]].sum()))}
    was, seen = c.is_on(power), flex_calls.past(c, power, start)
    begun = flex_calls.starts(was, c.stretch)
    return {
        "begun": int(np.count_nonzero(begun[:start] & (move.group[:start] == left[0]))) if left else 0,
        "going_on": None if not seen.on else math.inf if c.longest is None else max(0.0, c.longest - float(c.end[start - 1] - c.begin[seen.since])),
        "resting": max(0.0, seen.rested - float(c.begin[start])) if start < len(c.begin) and not seen.on else 0.0,
    }


def read(state: dict[str, dict[str, Any]] | None) -> dict[str, Rest] | None:
    """The state another run handed over, by resource; ``None`` when this run starts from nothing."""
    if state is None:
        return None
    return {
        name: Rest(**{**s, "first": [pd.Timestamp(t) for t in s["first"]], "last": [pd.Timestamp(t) for t in s["last"]],
                      **({"past": tuple(s["past"])} if s.get("past") else {})})
        for name, s in state.items()
    }
