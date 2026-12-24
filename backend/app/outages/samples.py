r"""Forced outages drawn as events, and the runs that obey them: the sheet ``RAGNAROK_OutageSamples``.

================ =====================================================================================================
``sample``       number of the sample, from 1. 0 = the expected loss, without events
``component``    ``generators`` or ``links``
``name``         the unit
``start``        instant the outage starts. Blank (with ``end``) = the whole run
``end``          instant the unit is back
``share_out``    share of the capacity that is out, above 0 to 1. Below 1 for one of several units in a row
================ =====================================================================================================

A run obeys the rows of one sample, named by its option ``outageSample``; without that option the sheet does nothing.

Algorithm:
    The steps of a unit: :mod:`.sampler`. The part of the unit that is out is 1 when it is out and :math:`1-a` when it is partly out.

    The run multiplies ``p_max_pu`` and ``p_min_pu`` by what is left:

    $$ \bar p_{g,t} \leftarrow \bar p_{g,t}\,(1 - o_{g,t}) $$
    ASCII: p_max_pu[g,t] *= 1 - out[g,t]; p_min_pu the same.

    :math:`o_{g,t}`: share of the row that is out (per unit), :math:`a`: capacity that is left in the partial state (per unit).

    ``ramp_limit_down`` is blank in every step in which :math:`o` rises. With the limit, the solver would lower the unit before the
    trip, as if it were known. PyPSA links the first step of a rolling window to the last output before it, so this holds there too.
    The limit on the way up stays: after a repair the unit climbs at its normal rate. Only the first step after the repair may reach the
    minimum output of the unit, also when that is more than the limit (:func:`backend.app.outages.maintenance_schedule.reachable_ramps`).

**Random numbers.** Those of :func:`.sampler.states`, as in the LOLE of PASA and in the reliability studies: sample 3 of a seed is the same everywhere.

**Outages only once.** The run keeps the ``p_max_pu`` from before its forced outages (:func:`before_outages`). The outage studies draw on that, so the forced
outage rate acts once and the sample the run obeys does not change what they draw. Planned outages stay in it. The level at which a cyclic storage unit
starts is still that of the solved run.
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd
import pypsa

from backend.app.outages import maintenance_schedule as ms
from backend.app.outages.outage_rates import PartialOutages
from backend.app.outages.sampler import (
    OUT,
    PARTIAL,
    UP,
    state_chances,
    states,
)

SHEET = "RAGNAROK_OutageSamples"
#: Run option: the sample whose rows the run obeys.
OPTION_KEY = "outageSample"
COMPONENTS = ("generators", "links")
#: Sample number of the rows that hold the average loss.
AVERAGE = 0
_EPS = 1e-9
#: Attribute of a network: ``{(component, name): (p_max_pu before the forced outages of the run, p_max_pu with them)}``. It is not in ``n.meta``, which is saved with the run.
_BEFORE = "ragnarok_before_forced_outages"


@dataclass(frozen=True)
class Unit:
    """One row of the model that can fail.

    Attributes:
        component: ``generators`` or ``links``.
        name: name of the row.
        rate: forced outage rate, share of time, 0 <= rate < 1.
        repair_hours: mean length of an outage (h).
        count: units in this row that fail independently, at least 1.
        partial_rate: share of time in the partial state, 0 = the unit has none; ``rate + partial_rate < 1``.
        partial_capacity: share of the capacity that is left in the partial state, above 0 and below 1.
        partial_repair_hours: mean length of a partial outage (h).
    """

    component: str
    name: str
    rate: float
    repair_hours: float
    count: int = 1
    partial_rate: float = 0.0
    partial_capacity: float = 1.0
    partial_repair_hours: float = 1.0

    @property
    def fails(self) -> bool:
        """Whether it can be out, in whole or in part."""
        return self.rate > 0 or self.partial_rate > 0

    @property
    def mean_out(self) -> float:
        r"""Mean share of the capacity that is out: $f + q\,(1-a)$. ASCII: f + q*(1-a)"""
        return self.rate + self.partial_rate * (1.0 - self.partial_capacity)


def _states(units: list[Unit], times: pd.DatetimeIndex, seed: int, sample: int) -> tuple[list[Unit], np.ndarray]:
    """``(owner, out)``: for each single unit its row of the model, and ``(units, steps)`` the share of it that is out."""
    failing = [u for u in units if u.fails]
    if not failing or not len(times):
        return [], np.zeros((0, len(times)), dtype=bool)
    counts, rates, repair_hours, rate, left, length = (
        np.array([getattr(u, name) for u in failing]) for name in ("count", "rate", "repair_hours", "partial_rate", "partial_capacity", "partial_repair_hours"))
    partial = PartialOutages(rate, left, length) if (rate > 0).any() else None
    drawn = states([(u.component, u.name) for u in failing], counts, rates, repair_hours, ms.step_hours(times), seed=seed, samples=(sample,), partial=partial)
    state, owner = np.stack([step[0] for step in drawn], axis=1), [u for u in failing for _ in range(u.count)]
    return owner, state if partial is None else np.where(state == OUT, 1.0, np.where(state == PARTIAL, np.repeat(1.0 - left, counts)[:, None], 0.0))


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
        edges = np.concatenate(([0], np.flatnonzero(np.diff(line)) + 1, [len(line)]))
        for a, b in ((a, b) for a, b in itertools.pairwise(edges) if line[a]):
            rows.append({
                "sample": sample, "component": u.component, "name": u.name, "start": start[a].isoformat(), "end": end[b - 1].isoformat(),
                "share_out": float(line[a]) / u.count,
            })
    return rows


def average_rows(units: list[Unit]) -> list[dict[str, Any]]:
    """Each unit reduced by its mean loss (:attr:`Unit.mean_out`) in the whole run: what LT and MT see, which must not know when a unit fails."""
    return [
        {"sample": AVERAGE, "component": u.component, "name": u.name, "start": None, "end": None, "share_out": u.mean_out} for u in units if u.fails
    ]


def states_at(units: list[Unit], events: dict[tuple[str, str], list[ms.Outage]], at: pd.Timestamp) -> np.ndarray:
    """How many single units of each row are up, out and partly out at ``at``, as shares of the row: ``(rows, 3)`` in the order of the states."""
    shares = np.zeros((len(units), 3))
    for i, u in enumerate(units):
        lost = 1.0 - u.partial_capacity
        for o in events.get((u.component, u.name), []):
            if o.start is None or o.end is None or not o.start <= at < o.end:
                continue
            size = o.share * u.count  # of one unit: 1 when it is out, ``lost`` when it is partly out
            shares[i, PARTIAL if u.partial_rate > 0 and abs(size - lost) < abs(size - 1.0) else OUT] += 1.0 / u.count
        shares[i, UP] = max(0.0, 1.0 - shares[i, OUT] - shares[i, PARTIAL])
    return shares


def expected_shares(units: list[Unit], states: np.ndarray, hours: np.ndarray) -> np.ndarray:
    r"""Mean share of each row that is out in the steps after a known state, ``(rows, steps)``: what can be said of outages not yet seen.

    $$ \pi_t = \pi_{t-1} P_t, \qquad E[o_t] = \pi_{t,out} + (1-a)\,\pi_{t,partial} $$
    ASCII: pi[t] = pi[t-1] P[t]; E[out[t]] = pi_out + (1-a)*pi_partial. It tends to :attr:`Unit.mean_out`.

    :math:`\pi_t`: chance of each state at step ``t``, :math:`P_t`: the chances of :func:`state_chances`, :math:`a`: capacity left in the partial state.

    Args:
        units: the rows; each must be able to fail.
        states: ``pi`` before the first step (:func:`states_at`).
        hours: length of each step (h).
    """
    column = [np.array([getattr(u, name) for u in units], dtype=float) for name in ("rate", "repair_hours", "partial_rate", "partial_repair_hours")]
    repair, fail, partial_repair, partial_fail = state_chances(*column, hours)
    lost = np.array([1.0 - u.partial_capacity for u in units])
    up, out, partial = (states[:, k].astype(float) for k in (UP, OUT, PARTIAL))
    seen = np.empty((len(units), len(hours)))
    for t in range(len(hours)):
        up, out, partial = (
            up * (1.0 - fail[:, t] - partial_fail[:, t]) + out * repair[:, t] + partial * partial_repair[:, t],
            out * (1.0 - repair[:, t]) + up * fail[:, t],
            partial * (1.0 - partial_repair[:, t]) + up * partial_fail[:, t],
        )
        seen[:, t] = out + lost * partial
    return seen


def read(model: dict[str, Any], sample: int) -> dict[tuple[str, str], list[ms.Outage]]:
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


def _availability(network: pypsa.Network, component: str, name: str) -> np.ndarray:
    return network.get_switchable_as_dense(network.components[component].name, "p_max_pu")[name].to_numpy(dtype=float, copy=True)


def before_outages(network: pypsa.Network, component: str) -> dict[str, np.ndarray]:
    """``p_max_pu`` (T,) of the units of ``component`` that carry forced outages in this run, as it was before them. Empty for a run without outages.

    A unit whose availability was replaced after the outages were written, for instance by a stochastic scenario, carries none any more and is left out.
    """
    kept = getattr(network, _BEFORE, {})
    return {name: whole for (c, name), (whole, left) in kept.items() if c == component and np.array_equal(left, _availability(network, component, name))}


def apply_to_network(network: pypsa.Network, model: dict[str, Any], sample: int, notes: list[str]) -> None:
    """Take the units of one sample out during its events. ``sample``: 0 = the average loss."""
    units = read(model, sample)
    times, before = network.snapshots, {}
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
        whole = _availability(network, component, name)
        ms.derate(network, component, name, out)
        before[component, name] = (whole, _availability(network, component, name))
        trips = np.concatenate(([out[0] > always + _EPS], np.diff(out) > _EPS))
        if sample == AVERAGE or not trips.any() or "ramp_limit_down" not in static.columns:
            continue
        series = dynamic["ramp_limit_down"]
        limit = series[name].to_numpy(dtype=float, copy=True) if name in series.columns else np.full(len(times), float(static.at[name, "ramp_limit_down"]))
        if not np.isnan(limit).all():
            limit[trips] = np.nan
            series[name] = pd.Series(limit, index=times)
    setattr(network, _BEFORE, before)
    if sample == AVERAGE:
        notes.append(f"Forced outages: {len(units) - len(missing)} unit(s) are reduced by their average outage loss in this run.")
    else:
        events = sum(len(o) for o in units.values())
        notes.append(f"Forced outages: this run has the {events} outage(s) of sample {sample} ({SHEET}).")
    if missing:
        notes.append(f"Warning: {SHEET} names units that are not in this run, and they are ignored: {', '.join(missing[:6])}{' ...' if len(missing) > 6 else ''}.")
