r"""The one forced-outage calculation: how a unit goes from one step to the next, and how its outages are drawn.

A unit is up, out, or partly out (:mod:`.outage_rates` has the columns). :func:`walk` takes it through the steps; everything that draws outages calls it.

Algorithm:
    $$ p^{rep} = \min(1, w_t/\tau), \qquad p^{fail} = p^{rep}\,\frac{f}{1-f} $$
    ASCII: p_rep = min(1, dt/MTTR); p_fail = p_rep * f/(1-f); both scaled down together when p_fail > 1.

    With a partial state, from up to either state and from each back to up, never from one to the other:

    $$ p^{fail}_o = p^{rep}_o\frac{f}{1-f-q},\quad p^{fail}_q = p^{rep}_q\frac{q}{1-f-q} $$
    ASCII: p_fail_o = p_rep_o * f/(1-f-q); p_fail_q = p_rep_q * q/(1-f-q); all four scaled down together when p_fail_o + p_fail_q > 1.

    :math:`w_t`: length of step ``t`` (h), :math:`\tau`: mean time to repair (h), :math:`f`: forced outage rate (share of time),
    :math:`q`: partial outage rate (share of time).

**One way to draw.** :func:`states` draws for the samples that a run obeys (:mod:`.samples`), for the LOLE of PASA and for the reliability studies. The same seed,
sample number, unit and steps give the same outages in all of them.

* Each unit has a stream of its own per sample, from the seed, the sample number and the unit's name. Another unit in the model does not change the
  outages of the rest, and one sample can be drawn again alone.
* A step is as long as the clock says (:func:`backend.app.outages.maintenance_schedule.step_hours`), not as long as the weight of the snapshot: the weight says how
  many hours of the year a snapshot stands for, and a repair takes no longer because of it.
* A row that stands for several units (``outage_unit_mw``) has as many streams. A further unit in the row leaves those before it as they are.
"""
from __future__ import annotations

import hashlib
from collections.abc import Iterable, Iterator, Sequence

import numpy as np

from backend.app.outages.outage_rates import PartialOutages

#: States of a unit. OUT is 1, so a walk without a partial state can give True and False.
UP, OUT, PARTIAL = 0, 1, 2


def step_chances(rates: np.ndarray, repair_hours: np.ndarray, hours: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Chance per step of being repaired and of failing, both ``(units, steps)``.

    Args:
        rates: ``(G,)`` forced outage rates, 0 <= rate < 1.
        repair_hours: ``(G,)`` mean time to repair (h), above 0.
        hours: ``(T,)`` length of each step (h).
    """
    none = np.zeros(len(rates))
    return state_chances(rates, repair_hours, none, none + 1.0, hours)[:2]


def state_chances(
    rates: np.ndarray, repair_hours: np.ndarray, partial_rates: np.ndarray, partial_repair_hours: np.ndarray, hours: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Chance per step of leaving and of entering each state of a unit: ``(repair, fail, partial repair, partial fail)``, each ``(units, steps)``.

    Args:
        rates: ``(G,)`` share of time out.
        repair_hours: ``(G,)`` mean length of a full outage (h), above 0.
        partial_rates: ``(G,)`` share of time partly out; ``rates + partial_rates < 1``.
        partial_repair_hours: ``(G,)`` mean length of a partial outage (h), above 0.
        hours: ``(T,)`` length of each step (h).
    """
    up = 1.0 - rates - partial_rates
    repair, partial_repair = (np.clip(hours[None, :] / h[:, None], 0.0, 1.0) for h in (repair_hours, partial_repair_hours))
    fail, partial_fail = repair * (rates / up)[:, None], partial_repair * (partial_rates / up)[:, None]
    # Scaling all keeps fail/repair, and with it the long-run share of time in each state. Clipping fail alone would understate it.
    over = np.maximum(1.0, fail + partial_fail)
    return repair / over, fail / over, partial_repair / over, partial_fail / over


def first_state(draw: np.ndarray, rates: np.ndarray, partial_rates: np.ndarray) -> np.ndarray:
    """The state at the start, from uniform numbers ``draw``: each state as often as its long-run share of time."""
    return np.where(draw < rates, OUT, np.where(draw < rates + partial_rates, PARTIAL, UP))


def next_state(state: np.ndarray, draw: np.ndarray, chances: tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]) -> np.ndarray:
    """One step of every unit. ``chances``: :func:`state_chances` of this step."""
    repair, fail, partial_repair, partial_fail = chances
    failing = np.where(draw < fail, OUT, np.where(draw < fail + partial_fail, PARTIAL, UP))
    return np.where(state == UP, failing, np.where(draw < np.where(state == OUT, repair, partial_repair), UP, state))


def walk(
    numbers: Iterable[np.ndarray], rates: np.ndarray, repair_hours: np.ndarray, hours: np.ndarray, partial: PartialOutages | None = None,
) -> Iterator[np.ndarray]:
    """The state of every unit in each step, starting in the long-run state.

    Args:
        numbers: per step an array of uniform numbers whose last axis is the units: ``(G,)`` or ``(members, G)``.
        rates: ``(G,)`` forced outage rates, 0 <= rate < 1.
        repair_hours: ``(G,)`` mean time to repair (h), above 0.
        hours: ``(T,)`` length of each step (h).
        partial: the partial state of the units; ``None`` = up and out only.

    Yields:
        Per step an array like ``numbers``: :data:`UP`, :data:`OUT` or :data:`PARTIAL`; without ``partial`` True where the unit is out.
    """
    state = np.zeros(0)
    if partial is not None:
        chances = state_chances(rates, repair_hours, partial.rate, partial.repair_hours, hours)
        for t, draw in enumerate(numbers):
            state = next_state(state, draw, (chances[0][:, t], chances[1][:, t], chances[2][:, t], chances[3][:, t])) if t else first_state(draw, rates, partial.rate)
            yield state
        return
    repair, fail = step_chances(rates, repair_hours, hours)  # the same with two states, without the work for the third
    for t, draw in enumerate(numbers):
        state = np.where(state, draw >= repair[:, t], draw < fail[:, t]) if t else draw < rates
        yield state


# ── the draw ─────────────────────────────────────────────────────────────────


def unit_numbers(seed: int, sample: int, component: str, name: str, count: int, steps: int) -> np.ndarray:
    """``(count, steps)`` uniform numbers of one row of the model, from a stream of its own."""
    words = np.frombuffer(hashlib.sha256(f"{component}/{name}".encode()).digest(), dtype=np.uint32)
    return np.random.default_rng([seed, sample, *(int(w) for w in words)]).random((count, steps))


def states(
    rows: Sequence[tuple[str, str]], counts: np.ndarray, rates: np.ndarray, repair_hours: np.ndarray, hours: np.ndarray, *,
    seed: int, samples: Iterable[int], partial: PartialOutages | None = None,
) -> Iterator[np.ndarray]:
    """The state of every single unit in every sample, step by step: everything that draws outages comes here.

    Args:
        rows: ``(component, name)`` of each row of the model.
        counts: ``(G,)`` units in each row that fail one by one, at least 1.
        rates: ``(G,)`` forced outage rate of the units of a row, 0 <= rate < 1.
        repair_hours: ``(G,)`` mean time to repair (h), above 0.
        hours: ``(T,)`` length of each step (h).
        seed: the user's seed, 0 or above.
        samples: numbers of the samples, from 1.
        partial: the partial state of the rows; ``None`` = up and out only.

    Yields:
        Per step ``(samples, units)`` as :func:`walk` gives it, the units in the order of the rows.
    """
    of_row = [(component, name, int(count)) for (component, name), count in zip(rows, counts, strict=True)]
    numbers = np.stack([np.vstack([unit_numbers(seed, k, component, name, count, len(hours)) for component, name, count in of_row]) for k in samples])
    owner = np.repeat(np.arange(len(rows)), counts)
    third = None if partial is None else PartialOutages(partial.rate[owner], partial.capacity[owner], partial.repair_hours[owner])
    return walk(np.moveaxis(numbers, -1, 0), rates[owner], repair_hours[owner], hours, third)


def sample_outage_masks(
    names: Sequence[str],
    for_rates: np.ndarray,
    mttr_hours: np.ndarray,
    hours: np.ndarray,
    *,
    n_members: int,
    seed: int,
    partial: PartialOutages | None = None,
    counts: np.ndarray | None = None,
    component: str = "generators",
    first: int = 1,
) -> np.ndarray:
    """What is available of a fleet in many samples (:func:`states`). Member ``m`` is sample ``first + m`` of the seed.

    Args:
        names: (G,) names of the rows.
        for_rates: (G,) forced-outage rate per row, in [0, 1).
        mttr_hours: (G,) mean time to repair per row, hours (> 0).
        hours: (T,) length of each step (h).
        n_members: Number of Monte-Carlo members M.
        seed: the user's seed, 0 or above.
        partial: the partial state of the rows; ``None`` = up and out only.
        counts: (G,) units in each row that fail one by one (:func:`backend.app.outages.outage_rates.unit_counts`); ``None`` = one each.
        component: the list the rows are in, ``generators`` or ``links``.
        first: number of the first sample.

    Returns:
        Boolean array (M, G, T), True where the row is UP (available). With ``partial`` or several units in a row the share of the
        capacity that is available, 0 to 1. A unit without a partial state has the same outages either way.
    """
    for_rates = np.asarray(for_rates, dtype=float)
    mttr_hours = np.asarray(mttr_hours, dtype=float)
    hours = np.asarray(hours, dtype=float)
    G, T = for_rates.shape[0], hours.shape[0]
    if G == 0 or T == 0 or n_members <= 0:
        return np.ones((max(0, n_members), G, T), dtype=bool)
    for_rates = np.clip(for_rates, 0.0, 0.999999)
    if (bad := (for_rates > 0) & ~(mttr_hours > 0)).any():
        raise ValueError(f"no mean time to repair above 0 h for {', '.join(str(names[g]) for g in np.flatnonzero(bad))}.")
    mttr_hours = np.where(mttr_hours > 0, mttr_hours, 1.0)  # a row that never fails needs none
    counts = np.ones(G, dtype=int) if counts is None else np.asarray(counts, dtype=int)
    whole = partial is None and bool((counts == 1).all())
    left = np.empty((n_members, G, T), dtype=bool if whole else float)
    # A random number takes 8 bytes and a flag of the result 1, so the rows go in 8 parts: the numbers of one part take no more than the result.
    for part in np.array_split(np.arange(G), min(G, 8)):
        third = None if partial is None else PartialOutages(partial.rate[part], partial.capacity[part], partial.repair_hours[part])
        drawn = states([(component, str(names[g])) for g in part], counts[part], for_rates[part], mttr_hours[part], hours,
                       seed=seed, samples=range(first, first + n_members), partial=third)
        capacity = None if third is None else np.repeat(third.capacity, counts[part])
        starts = np.cumsum(counts[part]) - counts[part]
        for t, state in enumerate(drawn):
            up = ~state if capacity is None else np.where(state == OUT, 0.0, np.where(state == PARTIAL, capacity, 1.0))
            left[:, part, t] = up if len(starts) == up.shape[1] else np.add.reduceat(up.astype(float), starts, axis=1) / counts[part]
    return left
