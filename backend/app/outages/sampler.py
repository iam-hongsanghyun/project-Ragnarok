r"""The one forced-outage calculation: how a unit goes from one step to the next, and the two ways it gets its random numbers.

A unit is up, out, or partly out (:mod:`.outage_rates` has the columns). :func:`walk` takes it through the steps; everything that draws outages calls it.

Algorithm:
    $$ p^{rep} = \min(1, w_t/\tau), \qquad p^{fail} = p^{rep}\,\frac{f}{1-f} $$
    ASCII: p_rep = min(1, dt/MTTR); p_fail = p_rep * f/(1-f); both scaled down together when p_fail > 1.

    With a partial state, from up to either state and from each back to up, never from one to the other:

    $$ p^{fail}_o = p^{rep}_o\frac{f}{1-f-q},\quad p^{fail}_q = p^{rep}_q\frac{q}{1-f-q} $$
    ASCII: p_fail_o = p_rep_o * f/(1-f-q); p_fail_q = p_rep_q * q/(1-f-q); all four scaled down together when p_fail_o + p_fail_q > 1.

    :math:`w_t`: length of step ``t`` (h), :math:`\tau`: mean time to repair (h), :math:`f`: forced outage rate (share of time),
    :math:`q`: partial outage rate (share of time).

**Two ways to draw.** They give different outages for the same seed, and the figures of a chain and of a study rest on them, so both stay:

* :func:`unit_numbers` - a stream for each unit and sample, from the seed, the sample number and the unit's name. Another unit in the model does not
  change the outages of the rest. Used for the samples that a run obeys (:mod:`.samples`). A step is as long as the clock says.
* :func:`fleet_numbers` - one stream for the whole fleet, step by step. Another unit changes the outages of all. Used by :func:`sample_outage_masks`, so by the
  reliability studies, and by PASA, which asks for one unit at a time with a seed of its own. A study's step is as long as the weight of the snapshot.
"""
from __future__ import annotations

import hashlib
from collections.abc import Iterable, Iterator

import numpy as np

from backend.app.outages.outage_rates import PartialOutages

#: States of a unit. OUT is 1, so a walk without a partial state can give True and False.
UP, OUT, PARTIAL = 0, 1, 2
_DEFAULT_MTTR_HOURS = 48.0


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


# ── the two ways to draw ─────────────────────────────────────────────────────


def unit_numbers(seed: int, sample: int, component: str, name: str, count: int, steps: int) -> np.ndarray:
    """``(count, steps)`` uniform numbers of one row of the model, from a stream of its own."""
    words = np.frombuffer(hashlib.sha256(f"{component}/{name}".encode()).digest(), dtype=np.uint32)
    return np.random.default_rng([seed, sample, *(int(w) for w in words)]).random((count, steps))


def fleet_numbers(seed: int, members: int, units: int, steps: int) -> Iterator[np.ndarray]:
    """Per step ``(members, units)`` uniform numbers, all from one stream."""
    rng = np.random.default_rng(seed)
    return (rng.random((members, units)) for _ in range(steps))


def sample_outage_masks(
    for_rates: np.ndarray,
    mttr_hours: np.ndarray,
    weights: np.ndarray,
    *,
    n_members: int,
    seed: int,
    partial: PartialOutages | None = None,
) -> np.ndarray:
    """What is available of a fleet in many samples, drawn from one stream (:func:`fleet_numbers`).

    Args:
        for_rates: (G,) forced-outage rate per generator, in [0, 1).
        mttr_hours: (G,) mean time to repair per generator, hours (> 0).
        weights: (T,) length of each step (h): the snapshot weight in the studies.
        n_members: Number of Monte-Carlo members M.
        seed: RNG seed (reproducible; one ``default_rng`` for the whole draw).
        partial: the partial state of the units; ``None`` = up and out only.

    Returns:
        Boolean array (M, G, T), True where the unit is UP (available). With ``partial`` the share of the capacity that is
        available, 0 to 1. The same numbers are drawn either way, so a unit without a partial state has the same outages.
    """
    for_rates = np.asarray(for_rates, dtype=float)
    mttr_hours = np.asarray(mttr_hours, dtype=float)
    weights = np.asarray(weights, dtype=float)
    G, T = for_rates.shape[0], weights.shape[0]
    if G == 0 or T == 0 or n_members <= 0:
        return np.ones((max(0, n_members), G, T), dtype=bool)
    for_rates = np.clip(for_rates, 0.0, 0.999999)
    mttr_hours = np.where(mttr_hours > 0, mttr_hours, _DEFAULT_MTTR_HOURS)
    left = np.empty((n_members, G, T), dtype=bool if partial is None else float)
    for t, state in enumerate(walk(fleet_numbers(seed, n_members, G, T), for_rates, mttr_hours, weights, partial)):
        left[:, :, t] = ~state if partial is None else np.where(state == OUT, 0.0, np.where(state == PARTIAL, partial.capacity, 1.0))
    return left
