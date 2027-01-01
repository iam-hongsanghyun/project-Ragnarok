"""Scenarios of a buyer's price, load and output: the series as observed, joint day-keeping resamples of it, and stress cases.

Pure math, no I/O and no other part of the app: ``docs/plan-procurement.md`` moves this file to ``backend/market/procurement/``.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

_HOUR = 3600  # s; the clock is kept in whole seconds, so steps such as 1/3 h add up exactly
_DAY = 24 * _HOUR


@dataclass(frozen=True)
class Scenarios:
    """Scenarios of S rows over T snapshots.

    A scenario is a price row **and** the source snapshot of each of its positions. Every other series of the buyer (load, output,
    profile of a contract) has to be read with :meth:`along`, so that it stays with the price of its own snapshot.
    """

    prices: np.ndarray
    """(S, T), currency/MWh."""
    source: np.ndarray
    """(S, T), the snapshot of the series that stands at each position."""
    hours: np.ndarray
    """(T,), h that each position stands for, the same in every scenario."""
    labels: list[str]
    notes: list[str] = field(default_factory=list)
    """What the user has to know about the samples."""

    def along(self, series: np.ndarray) -> np.ndarray:
        """A series by snapshot (T,) in the order of each scenario (S, T)."""
        return np.asarray(series, dtype=float)[self.source]


def _hours_text(seconds: float) -> str:
    return f"{seconds / _HOUR:.4g} h"


def _blocks(steps: np.ndarray, block: int) -> tuple[np.ndarray, np.ndarray, list[np.ndarray]]:
    """Cut the axis into blocks and find what may stand in each.

    Args:
        steps: (T,) length of each snapshot in s.
        block: length of a block in s.

    Returns:
        First snapshot of each block, number of its snapshots, and the first snapshots of the blocks that may replace it
        (always including itself).
    """
    T = len(steps)
    begin = np.cumsum(steps) - steps  # s since the first price
    clock = begin % _DAY
    number = begin // block
    first = np.flatnonzero(np.r_[True, number[1:] != number[:-1]])
    count = np.diff(np.r_[first, T])
    even = bool((steps == steps[0]).all())
    places: list[np.ndarray] = []
    found: dict[tuple[int, int], np.ndarray] = {}
    for a, n in zip(first.tolist(), count.tolist()):
        key = (int(clock[a]), n)
        if even and key in found:
            places.append(found[key])
            continue
        starts = np.flatnonzero(clock[:T - n + 1] == clock[a])
        if not even:
            starts = starts[(steps[starts[:, None] + np.arange(n)] == steps[a:a + n]).all(axis=1)]
        found[key] = starts
        places.append(starts)
    return first, count, places


def _notes(steps: np.ndarray, block: int, first: np.ndarray, places: list[np.ndarray]) -> list[str]:
    total = int(steps.sum())
    lengths = np.add.reduceat(steps, first)
    notes: list[str] = []
    if len(lengths) > 1 and bool((lengths[:-1] != block).any()):
        low, high = lengths[:-1].min(), lengths[:-1].max()
        span = _hours_text(low) if low == high else f"{low / _HOUR:.4g} to {_hours_text(high)}"
        notes.append(f"Blocks of {_hours_text(block)} do not end where a snapshot ends: a snapshot is not cut, so the blocks last {span}.")
    fixed = np.array([len(p) == 1 for p in places])
    if fixed.all():
        why = (f"the prices cover {_hours_text(total)}, and at least two days are needed to exchange hours of one day for those of another"
               if total <= _DAY else
               f"no block of {_hours_text(block)} in these {_hours_text(total)} can be exchanged for another that starts at the same hour of the day and has the same snapshot lengths."
               " A shorter block or a longer series gives more")
        notes.append(f"Every sample is the series as observed, so the samples add no risk: {why}.")
        return notes
    if fixed.any():
        notes.append(f"{int(fixed.sum())} of the {len(places)} blocks of a sample ({_hours_text(lengths[fixed].sum())} of {_hours_text(total)}) are always as observed:"
                     " no other block starts at the same hour of the day, has the same snapshot lengths and ends within the series.")
    if total % _DAY:
        notes.append(f"The prices end with an incomplete day of {_hours_text(total % _DAY)}: its hours are drawn only in blocks that end within the series, so less often than others.")
    return notes


def generate_scenarios(
    prices: np.ndarray,
    *,
    n_bootstrap: int = 200,
    block_hours: float = 24,
    stress: list[dict[str, Any]] | None = None,
    seed: int = 7,
    hours: np.ndarray | None = None,
) -> Scenarios:
    """The observed series first, then resamples of it, then the user's stress cases.

    Algorithm (moving-block bootstrap that keeps the clock and draws all series together):
        The axis is cut into blocks $j$ of $B$ hours with first snapshot $a_j$ and $n_j$ snapshots. In scenario $s$ each block is
        replaced by the $n_j$ snapshots from $\\sigma_{sj}$, drawn with equal chance from those that start at the same hour of the day
        and have the same steps:

        $$ \\sigma_{sj} \\sim U\\{ i : \\; \\theta_i \\equiv \\theta_{a_j} \\; (\\mathrm{mod}\\; 24), \\;\\; h_{i+k} = h_{a_j+k} \\;\\; \\forall\\, 0 \\le k < n_j, \\;\\; i + n_j \\le T \\} $$
        $$ \\tau_s(a_j + k) = \\sigma_{sj} + k, \\qquad (P, L, g)_{s,t} = (P, L, g)_{\\tau_s(t)} $$

        ASCII: ``tau[s, a_j + k] = sigma[s, j] + k`` with ``clock(sigma) = clock(a_j)`` and equal steps;
        ``P[s,t] = P[tau[s,t]]``, and load and output with the same ``tau``.

        Symbols: $\\theta_i = \\sum_{k<i} h_k$ hours from the first price to snapshot $i$ [h]; $h$ hours a price stands for [h]; $B$ block
        length [h]; $T$ number of snapshots [-]; $P$ price [currency/MWh]; $L$ load [MW]; $g$ output factor [-]; $\\tau_s(t)$ source snapshot [-].

    What follows from it:
        * The hour of the day is kept for every block length, whole days or not. The clock counts from the first price; only
          differences of 24 h matter, so the series may start at any hour. The day of the week and the season are kept inside a block only.
        * Snapshots of any length, also of different lengths: only blocks with the same steps are exchanged, so each position
          stands for the same hours in every scenario. A snapshot is not cut: where a block ends inside one, the next block starts after it.
        * A series of one day or less, or a block as long as the series, has nothing to exchange: every sample is the observed series.
        * A last incomplete day takes part where a block fits before the end of the series. The series is not wrapped round.
        * A stress case changes the price of the observed series (multiplier, then adder in currency/MWh); load and output stay as observed.
        * The same seed gives the same samples, and more samples leave the first ones as they are.
        ``notes`` of the result says which of these limits the samples.

    Args:
        prices: (T,) observed prices, currency/MWh.
        n_bootstrap: number of resamples.
        block_hours: length of a block, h.
        stress: cases with ``label``, ``multiplier`` and ``adder``.
        seed: start of the random draws.
        hours: (T,) h that each price stands for; ``None`` = 1.

    Raises:
        ValueError: ``hours`` does not fit the prices, or the block has no length.
    """
    prices = np.asarray(prices, dtype=float)
    T = len(prices)
    h = np.ones(T) if hours is None else np.asarray(hours, dtype=float)
    if h.shape != (T,) or not bool((h > 0).all()):
        raise ValueError(f"hours needs one value above 0 for each of the {T} prices.")
    if not block_hours > 0:
        raise ValueError(f"The block length {block_hours} h is not above 0.")
    observed = np.arange(T)
    sources = [observed]
    labels = ["observed"]
    notes: list[str] = []
    if n_bootstrap > 0 and T > 0:
        steps = np.rint(h * _HOUR).astype(np.int64)
        block = max(1, round(block_hours * _HOUR))
        first, count, places = _blocks(steps, block)
        notes = _notes(steps, block, first, places)
        choices = np.array([len(p) for p in places])
        rng = np.random.default_rng(seed)
        for b in range(n_bootstrap):
            drawn = np.array([p[i] for p, i in zip(places, rng.integers(0, choices))])
            sources.append(np.repeat(drawn - first, count) + observed)
            labels.append(f"bootstrap_{b + 1}")
    rows = list(prices[np.vstack(sources)])
    for case in stress or []:
        mult, adder = float(case.get("multiplier", 1.0)), float(case.get("adder") or 0.0)
        rows.append(prices * mult + adder)
        sources.append(observed)
        labels.append(str(case.get("label") or f"stress ×{mult:g}" + (f" {adder:+g}" if adder else "")))
    return Scenarios(np.vstack(rows), np.vstack(sources), h, labels, notes)
