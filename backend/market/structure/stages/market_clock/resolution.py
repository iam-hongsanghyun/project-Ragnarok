r"""The sheets of a year on longer time steps than those of the project.

Algorithm:
    A block :math:`B` is ``hours`` long and begins at a whole number of them after midnight, so a day holds whole blocks.

    $$ h_B = \sum_{t \in B} h_t, \qquad \bar x_B = \frac{\sum_{t \in B} h_t\,x_t}{h_B} $$
    ASCII: h[B] = sum of h[t];  x[B] = sum(h[t]*x[t]) / h[B]

    :math:`h`: hours of a snapshot (h), :math:`x`: a series (load, availability, price; its own unit).

The energy of a block stays, and what is highest in it does not: :math:`\bar x_B \le \max_{t \in B} x_t`, so a peak shorter than a block is lower and lasts longer.
It is the mean that the optimisation chain takes (:mod:`backend.market.structure.stages.chain.stages`), weighted by the hours where they differ. As there, a block with a blank
hour stays blank, and ramp limits and minimum times that are stated per snapshot are converted by :func:`~backend.run.engine.network.time_units.loosen`.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd

from backend.app.exchange import Row, Tables
from backend.app.hook_registry.table import use

ExchangeError = use("exchange.ExchangeError")
snapshot_hours = use("exchange.snapshot_hours")
when = use("exchange.when")

#: Columns of ``snapshots`` that hold hours; the others keep the value of the first row of a block.
_HOURS = ("objective", "stores", "generators")
_NEAR = 1e-6


def blocks(labels: list[str], hours: float, span: np.ndarray) -> np.ndarray:
    """For every label the position of the first row of its block.

    A row lasts to the next one of its day. The last one of a day lasts its own ``span`` (h), at least as long as the row before it and not beyond midnight.

    Raises:
        ExchangeError: a row lasts beyond its block: the steps asked for are shorter than the snapshots, or do not hold whole ones.
    """
    first = np.zeros(len(labels), dtype=int)
    times = [when(label, "snapshots", i) for i, label in enumerate(labels, start=1)]
    clock = [t.hour + t.minute / 60 + t.second / 3600 for t in times]
    for i, t in enumerate(times):
        same_after, same_before = i + 1 < len(times) and times[i + 1].date() == t.date(), i > 0 and times[i - 1].date() == t.date()
        long = clock[i + 1] - clock[i] if same_after else min(24 - clock[i], max(clock[i] - clock[i - 1], span[i])) if same_before else 24 - clock[i]
        block = math.floor(clock[i] / hours + _NEAR)
        begins = not same_before or math.floor(clock[i - 1] / hours + _NEAR) != block
        if clock[i] + long > (block + 1) * hours + _NEAR or (begins and same_before and abs(clock[i] - block * hours) > _NEAR):
            raise ExchangeError(f"{hours:g} h is {'finer than' if long > hours + _NEAR else 'not a whole number of'} the snapshots of the project, which are {long:g} h long at {labels[i]}")
        first[i] = i if begins else first[i - 1]
    return first


def coarser(sheets: Tables, hours: float | None) -> Tables:
    """The sheets with every series on steps of ``hours``. A block has the label of its first row. ``None``: the sheets as they are."""
    if hours is None:
        return sheets
    loosen = use("network_engine.loosen")

    rows = sheets["snapshots"]
    labels = [str(r["snapshot"]) for r in rows]
    span = np.array([snapshot_hours(r, i) for i, r in enumerate(rows, start=1)])
    first = blocks(labels, hours, span)
    starts = np.flatnonzero(first == np.arange(len(first)))
    if len(starts) == len(labels):
        return sheets
    of = np.searchsorted(starts, first)
    out: dict[str, Any] = loosen(sheets, len(labels) / len(starts))
    lengths = {c: _sums(rows, c, of, len(starts)) for c in _HOURS}
    out["snapshots"] = [{**rows[s], **{c: float(v[k]) for c, v in lengths.items()}} for k, s in enumerate(starts)]
    at = {label: i for i, label in enumerate(labels)}
    for name, own in sheets.items():
        if name != "snapshots" and own and "snapshot" in own[0]:
            out[name] = _means(name, own, at, of, span, [labels[s] for s in starts])
    return out


def _sums(rows: list[Row], column: str, of: np.ndarray, count: int) -> np.ndarray:
    """A blank length is 1 h, as in PyPSA."""
    values = pd.to_numeric(pd.Series([r.get(column) for r in rows], dtype=object), errors="coerce").fillna(1.0).to_numpy(dtype=float)
    return np.bincount(of, values, count)


def _means(name: str, rows: list[Row], at: dict[str, int], of: np.ndarray, span: np.ndarray, starts: list[str]) -> list[Row]:
    frame = pd.DataFrame(rows)
    where = [at.get(str(t)) for t in frame.pop("snapshot")]
    if None in where:
        raise ExchangeError(f"{name}, row {where.index(None) + 1}: {rows[where.index(None)]['snapshot']} is not in snapshots")
    try:
        frame = frame.replace("", np.nan).infer_objects(copy=False).apply(pd.to_numeric)
    except (ValueError, TypeError) as exc:
        raise ExchangeError(f"{name}: a value is not a number, so it has no mean over a longer step ({exc})") from None
    place = np.array(where, dtype=int)
    weight = pd.Series(span[place])
    if not (weight > 0).all():
        weight[:] = 1.0  # rows without hours have no other weight than being there
    block = of[place]
    total = frame.mul(weight, axis=0).groupby(block).sum(min_count=1)
    mean = total.div(weight.groupby(block).sum(), axis=0).mask(frame.isna().groupby(block).any())
    columns, values = list(mean.columns), mean.to_numpy(dtype=float)
    return [{"snapshot": starts[b], **{c: None if math.isnan(v) else float(v) for c, v in zip(columns, line)}} for b, line in zip(mean.index, values)]
