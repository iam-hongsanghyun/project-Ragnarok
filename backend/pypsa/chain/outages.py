r"""Forced outages drawn as events, and the runs that obey them: the sheet ``RAGNAROK_OutageSamples``.

================ =====================================================================================================
``sample``       number of the sample, from 1. 0 = the average loss, without events
``component``    ``generators`` or ``links``
``name``         the unit
``start``        instant the outage starts. Blank (with ``end``) = the whole run
``end``          instant the unit is back
``share_out``    share of the capacity that is out, above 0 to 1. Below 1 for one of several units in a row
================ =====================================================================================================

A run obeys the rows of one sample, named by its option ``outageSample``; without that option the sheet does nothing.

Algorithm:
    Per step, with the chain of :mod:`backend.app.studies.adequacy.outage_mc`:

    $$ p^{rep} = \min(1, w_t/\tau), \qquad p^{fail} = p^{rep}\,\frac{f}{1-f} $$
    ASCII: p_rep = min(1, dt/MTTR); p_fail = p_rep * f/(1-f); both scaled down together when p_fail > 1.

    The run multiplies ``p_max_pu`` and ``p_min_pu`` by what is left:

    $$ \bar p_{g,t} \leftarrow \bar p_{g,t}\,(1 - o_{g,t}) $$
    ASCII: p_max_pu[g,t] *= 1 - out[g,t]; p_min_pu the same.

    :math:`w_t`: length of step ``t`` (h), :math:`\tau`: mean time to repair (h), :math:`f`: forced outage rate (share of time),
    :math:`o_{g,t}`: share of the row that is out (per unit).

    ``ramp_limit_down`` is blank in every step in which :math:`o` rises. With the limit, the solver would lower the unit before the
    trip, as if it were known. PyPSA links the first step of a rolling window to the last output before it, so this holds there too.
    The limit on the way up stays: after a repair the unit climbs at its normal rate.

**Random numbers.** Each unit has its own stream per sample, from the seed, the sample number and the unit's name. One sample can be
drawn again alone, and another unit in the model does not change the outages of the rest.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd
import pypsa

from backend.pypsa import maintenance_schedule as ms

SHEET = "RAGNAROK_OutageSamples"
#: Run option: the sample whose rows the run obeys.
OPTION_KEY = "outageSample"
COMPONENTS = ("generators", "links")
#: Sample number of the rows that hold the average loss.
AVERAGE = 0
_EPS = 1e-9


@dataclass(frozen=True)
class Unit:
    """One row of the model that can fail.

    Attributes:
        component: ``generators`` or ``links``.
        name: name of the row.
        rate: forced outage rate, share of time, 0 <= rate < 1.
        repair_hours: mean length of an outage (h).
        count: units in this row that fail independently, at least 1.
    """

    component: str
    name: str
    rate: float
    repair_hours: float
    count: int = 1


def step_chances(rates: np.ndarray, repair_hours: np.ndarray, hours: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Chance per step of being repaired and of failing, both ``(units, steps)``.

    Args:
        rates: ``(G,)`` forced outage rates, 0 <= rate < 1.
        repair_hours: ``(G,)`` mean time to repair (h), above 0.
        hours: ``(T,)`` length of each step (h).
    """
    repair = np.clip(hours[None, :] / repair_hours[:, None], 0.0, 1.0)
    fail = repair * (rates / (1.0 - rates))[:, None]
    # Scaling both keeps fail/repair, and with it the long-run share of time out, at the rate. Clipping fail alone would understate it.
    over = np.maximum(1.0, fail)
    return repair / over, fail / over


def _stream(seed: int, sample: int, component: str, name: str) -> np.random.Generator:
    words = np.frombuffer(hashlib.sha256(f"{component}/{name}".encode()).digest(), dtype=np.uint32)
    return np.random.default_rng([seed, sample, *(int(w) for w in words)])


def _states(units: list[Unit], times: pd.DatetimeIndex, seed: int, sample: int) -> tuple[list[Unit], np.ndarray]:
    """``(owner, out)``: for each single unit its row of the model, and ``(units, steps)`` whether it is out."""
    failing = [u for u in units if u.rate > 0]
    if not failing or not len(times):
        return [], np.zeros((0, len(times)), dtype=bool)
    start, end = ms.spans(times)
    hours = np.asarray((end - start) / pd.Timedelta(hours=1), dtype=float)
    owner = [u for u in failing for _ in range(u.count)]
    chance = np.vstack([_stream(seed, sample, u.component, u.name).random((u.count, len(times))) for u in failing])
    rates = np.array([u.rate for u in owner])
    repair, fail = step_chances(rates, np.array([u.repair_hours for u in owner]), hours)
    out = np.empty(chance.shape, dtype=bool)
    out[:, 0] = chance[:, 0] < rates  # in the long-run state from the start
    for t in range(1, len(times)):
        out[:, t] = np.where(out[:, t - 1], chance[:, t] >= repair[:, t], chance[:, t] < fail[:, t])
    return owner, out


def shares_out(units: list[Unit], times: pd.DatetimeIndex, *, seed: int, sample: int) -> dict[tuple[str, str], np.ndarray]:
    """Share of each row that is out in one sample, ``(component, name) -> (T,)`` per unit: the events of :func:`draw` on the snapshots.

    Args:
        units: what can fail.
        times: the snapshots of the run.
        seed: the user's seed, 0 or above.
        sample: number of the sample, from 1.
    """
    shares: dict[tuple[str, str], np.ndarray] = {}
    for u, line in zip(*_states(units, times, seed, sample)):
        shares[u.component, u.name] = shares.get((u.component, u.name), 0.0) + line / u.count
    return shares


def draw(units: list[Unit], times: pd.DatetimeIndex, *, seed: int, sample: int) -> list[dict[str, Any]]:
    """Outage events of one sample as rows of the sheet, one per event.

    Args:
        units: what can fail.
        times: the snapshots of the run.
        seed: the user's seed, 0 or above.
        sample: number of the sample, from 1.
    """
    owner, out = _states(units, times, seed, sample)
    if not owner:
        return []
    start, end = ms.spans(times)
    rows = []
    for u, line in zip(owner, out):
        edge = np.diff(np.concatenate(([0], line.astype(int), [0])))
        for a, b in zip(np.flatnonzero(edge == 1), np.flatnonzero(edge == -1)):
            rows.append({
                "sample": sample, "component": u.component, "name": u.name, "start": start[a].isoformat(), "end": end[b - 1].isoformat(),
                "share_out": 1.0 / u.count,
            })
    return rows


def average_rows(units: list[Unit]) -> list[dict[str, Any]]:
    """Each unit reduced by its rate in the whole run: what LT and MT see, which must not know when a unit fails."""
    return [
        {"sample": AVERAGE, "component": u.component, "name": u.name, "start": None, "end": None, "share_out": u.rate} for u in units if u.rate > 0
    ]


def _read(model: dict[str, Any], sample: int) -> dict[tuple[str, str], list[ms.Outage]]:
    units: dict[tuple[str, str], list[ms.Outage]] = {}
    for i, r in enumerate(model.get(SHEET) or [], start=1):
        if not isinstance(r, dict) or all(ms.blank(v) for v in r.values()):
            continue
        where = f"{SHEET} row {i} ({r.get('name') or 'no name'})"
        try:
            if int(float(r["sample"])) != sample:
                continue
            share = float(r["share_out"])
        except (KeyError, TypeError, ValueError):
            raise ValueError(f"{where}: sample and share_out must be numbers.") from None
        component, name = str(r.get("component") or "").strip().lower(), str(r.get("name") or "").strip()
        if component not in COMPONENTS or not name or not 0.0 < share <= 1.0:
            raise ValueError(f"{where}: needs a name, a component that is one of {', '.join(COMPONENTS)}, and share_out above 0 and at most 1.")
        if ms.blank(r.get("start")) != ms.blank(r.get("end")):
            raise ValueError(f"{where}: needs both a start and an end, or neither.")
        dated = not ms.blank(r.get("start"))
        start, end = (ms.instant(r["start"], where), ms.instant(r["end"], where)) if dated else (None, None)
        units.setdefault((component, name), []).append(ms.Outage(component, name, start, end, share, ""))
    return units


def apply_to_network(network: pypsa.Network, model: dict[str, Any], sample: int, notes: list[str]) -> None:
    """Take the units of one sample out during its events. ``sample``: 0 = the average loss."""
    units = _read(model, sample)
    times = network.snapshots
    if any(o.start is not None for outages in units.values() for o in outages) and not isinstance(times, pd.DatetimeIndex):
        raise ValueError(f"{SHEET}: the snapshots must be dates and times.")
    missing = []
    for (component, name), outages in units.items():
        static, dynamic = network.components[component].static, network.components[component].dynamic
        if name not in static.index:
            missing.append(f"{component} {name}")
            continue
        always = sum(o.share for o in outages if o.start is None)
        dated = [o for o in outages if o.start is not None]
        out = np.clip(always + (ms.out_share(dated, times) if dated else np.zeros(len(times))), 0.0, 1.0)
        ms.derate(network, component, name, out)
        trips = np.concatenate(([out[0] > always + _EPS], np.diff(out) > _EPS))
        if not trips.any() or "ramp_limit_down" not in static.columns:
            continue
        series = dynamic["ramp_limit_down"]
        limit = series[name].to_numpy(dtype=float, copy=True) if name in series.columns else np.full(len(times), float(static.at[name, "ramp_limit_down"]))
        if not np.isnan(limit).all():
            limit[trips] = np.nan
            series[name] = pd.Series(limit, index=times)
    if sample == AVERAGE:
        notes.append(f"Forced outages: {len(units) - len(missing)} unit(s) are reduced by their average outage loss in this run.")
    else:
        events = sum(len(o) for o in units.values())
        notes.append(f"Forced outages: this run has the {events} outage(s) of sample {sample} ({SHEET}).")
    if missing:
        notes.append(f"Warning: {SHEET} names units that are not in this run, and they are ignored: {', '.join(missing[:6])}{' ...' if len(missing) > 6 else ''}.")
