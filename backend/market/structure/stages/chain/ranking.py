r"""Which outage samples ST solves: PASA ranks many with the one-bus test, and ST gets a few of them (docs/optimisation-chain.md §1.9).

The samples that are ranked are the ones ST would draw itself: numbers 1 to N from ``outageSeed`` (:func:`backend.app.outages.samples.draw`).
A number therefore names the same outages here, in ST and in the sheet. The LT and PASA loop measures LOLE on the samples
of ``loleSeed``: the same ones when both seeds are equal.

Algorithm:
    For each sample ``n``, on one bus:

    $$ U_n = \frac{8760}{\sum_t w_t}\sum_t w_t \max(L_t - G_{n,t} - S_{n,t},\, 0), \qquad m_n = \min_t (G_{n,t} - L_t) $$
    ASCII: U[n] = 8760/sum(w) * sum_t w[t]*max(L[t]-G[n,t]-S[n,t], 0); m[n] = min_t (G[n,t]-L[t])

    Rank 1 has the largest :math:`U`; equal :math:`U`: the smallest :math:`m`; equal again: the lower number. The setting ``outageRankBy`` puts another
    figure first: ``hours`` the hours with a shortfall, ``margin`` the smallest margin; :math:`U` then breaks ties.

    $$ H_n = \frac{8760}{\sum_t w_t}\sum_t w_t\,\mathbb 1[L_t - G_{n,t} - S_{n,t} > 0] $$
    ASCII: H[n] = 8760/sum(w) * sum of w[t] where L[t]-G[n,t]-S[n,t] > 0 (hours per year)
    The ranking is cut into ``K`` groups of :math:`g = \lfloor N/K \rfloor` samples, and each group :math:`k = 0 \dots K-1` gives one rank:

    $$ r_k = k\,g + \lceil g/2 \rceil \ (\text{middle}), \qquad r_k = k\,g + 1 + u_k,\ u_k \sim \mathcal U\{0, \dots, g-1\}\ (\text{groups}) $$
    ASCII: middle: r = k*g + ceil(g/2); groups: r = k*g + 1 + random integer in 0..g-1

    :math:`L_t`: load (MW), :math:`G_{n,t}`: available power without storage (MW), :math:`S_{n,t}`: what storage adds (MW), :math:`w_t`: snapshot
    weight (h), :math:`U_n`: unserved energy (MWh per year), :math:`m_n`: smallest reserve margin (MW), :math:`N`: samples PASA draws,
    :math:`K`: samples ST solves.

    With ``pasaNetwork`` on, the shortfall is that of the worst cut between regions and the margin is what this cut has to spare (:mod:`.pasa_network`).

    The margin leaves storage out: storage only fills a shortfall, so with it the margin is 0 in every sample that storage saves.

**Equal groups.** With them, the plain mean over ``groups`` is a fair estimate of the mean over all years. When ``N`` is not a multiple of ``K``,
only the first :math:`K g` samples are ranked. ``middle`` always takes the same place in each group, so its mean can be a little off.
"""
from __future__ import annotations

from typing import Any

import numpy as np
from fastapi import HTTPException

from backend.app.hook_registry.table import use
from backend.market.structure.stages.chain.paths import Settings

from .adequacy_loop import System

samples = use("outages_app.samples")
run_times = use("network_engine.run_times")
outages = use("outages_app.units")

FIRST, MIDDLE = "first", "middle"
#: Shortfall below this is rounding (MW).
_EPS_MW = 1e-6


def check(settings: Settings) -> None:
    """A 400 when PASA draws fewer samples than ST must solve."""
    if settings.outages == "samples" and settings.outage_pick != FIRST and settings.lole_samples < settings.outage_samples:
        raise HTTPException(status_code=400, detail=f"Forced outages: ST cannot solve {settings.outage_samples:g} ranked samples (outageSamples) when PASA "
                                                    f"draws {settings.lole_samples:g} (loleSamples). Raise loleSamples, lower outageSamples, or set outagePick to first.")


def order(unserved: np.ndarray, margin: np.ndarray, hours: np.ndarray | None = None, by: str = "unserved") -> np.ndarray:
    """Positions (from 0) of the samples, the hardest first.

    Args:
        unserved: ``(N,)`` unserved energy (MWh per year).
        margin: ``(N,)`` smallest reserve margin (MW).
        hours: ``(N,)`` hours with a shortfall per year; needed by ``hours``.
        by: ``unserved``, ``hours`` or ``margin`` (setting ``outageRankBy``).
    """
    if by == "margin":
        return np.lexsort((-unserved, margin))
    if by == "hours":
        assert hours is not None
        return np.lexsort((margin, -unserved, -hours))
    return np.lexsort((margin, -unserved))  # stable, so equal samples stay in the order of their numbers


def places(rule: str, ranked: int, number: int, seed: int) -> list[int]:
    """Ranks (from 1) of the samples ST solves, one from each of ``number`` equal groups.

    Args:
        rule: ``middle`` or ``groups``.
        ranked: samples in the ranking, a multiple of ``number``.
        number: samples ST solves.
        seed: the user's seed of the outages.
    """
    size = ranked // number
    # Sample 0 has no events, so this stream is not one of a unit.
    inside = np.full(number, (size + 1) // 2 - 1) if rule == MIDDLE else np.random.default_rng([seed, samples.AVERAGE]).integers(size, size=number)
    return [k * size + int(i) + 1 for k, i in enumerate(inside)]


def measure(model: dict[str, Any], options: dict[str, Any], settings: Settings, number: int) -> tuple[np.ndarray, np.ndarray, np.ndarray, dict[str, Any], dict[str, Any] | None]:
    """The test on samples 1 to ``number``: ``(unserved energy in MWh per year, smallest reserve margin in MW, hours with a shortfall per year)``, each ``(number,)``, and
    whether the operating reserve was kept free (:meth:`.reserve_share.Share.about`); the margin is then what is left above it. Last, what
    the regions of PASA are (:meth:`.System.network_about`)."""
    units, times, seed = outages.units(model, settings), run_times(model, options), int(settings.outage_seed)
    system = System(model, options, settings, drawn=(samples.shares_out(units, times, seed=seed, sample=k) for k in range(1, number + 1)))
    short = system.load[None, :] - system.available
    short[short < _EPS_MW] = 0.0
    year = 8760.0 / float(system.weights.sum())
    return short @ system.weights * year, system.margin().min(axis=1), (short > 0) @ system.weights * year, system.share.about(), system.network_about()


def choose(model: dict[str, Any], options: dict[str, Any], settings: Settings) -> tuple[list[dict[str, Any]], int, dict[str, Any] | None, dict[str, Any] | None]:
    """The samples ST solves, how many were ranked (0 with ``first``), and whether the ranking counted the operating reserve and transmission limits.

    Returns:
        ``([{sample, rank, unservedMwh, marginMw, shortHours}], ranked, reserve, network)``, in the order of the ranking. Unserved energy is per year. With ``first``
        nothing is ranked, and the figures, ``reserve`` and ``network`` are ``None``.
    """
    number = int(settings.outage_samples)
    if settings.outage_pick == FIRST:
        return [{"sample": k, "rank": None, "unservedMwh": None, "marginMw": None, "shortHours": None} for k in range(1, number + 1)], 0, None, None
    check(settings)
    ranked = int(settings.lole_samples) // number * number
    unserved, margin, hours, reserve, network = measure(model, options, settings, ranked)
    at = order(unserved, margin, hours, settings.outage_rank_by)
    return [
        {"sample": int(at[r - 1]) + 1, "rank": r, "unservedMwh": float(unserved[at[r - 1]]), "marginMw": float(margin[at[r - 1]]), "shortHours": float(hours[at[r - 1]])}
        for r in places(settings.outage_pick, ranked, number, int(settings.outage_seed))
    ], ranked, reserve, network
