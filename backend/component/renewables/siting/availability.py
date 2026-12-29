r"""Hourly availability of the places on the snapshots of the model.

Algorithm:
    $$ a_i(t) = a_i^{file}(t - \Delta), \qquad \bar a_i = \frac{\sum_t w_t\, a_i(t)}{\sum_t w_t} $$
    ASCII: a[i](t) = a_file[i](t - shift);  mean a[i] = sum of w[t] a[i](t) / sum of w[t]

    :math:`a`: availability (0-1); :math:`t`: snapshot, on the clock of the model; :math:`\Delta`: hours the model's clock is ahead of UTC;
    :math:`w_t`: weight of the snapshot (h).

    A snapshot takes the value of its own time. What one without such a value takes is the user's choice: nothing (``none``); a line between the values
    before and after it (``between``); or (``other_year``) the value of the same month, day and hour of another year (the last one in the file); the mean
    of its hour of the day over the file. How many took which is counted and shown.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd

from backend.app.hook_registry.table import use

column_to_iso = use("utils.column_to_iso")

HOW = {"exact": "their own time", "month_day_hour": "the same month, day and hour of another year", "hour_of_day": "the mean of their hour of the day", "between": "a line between the values before and after"}


def times_of(labels: list[Any]) -> pd.DatetimeIndex:
    """Labels as times without a zone; ``NaT`` where a label is no time."""
    text = pd.Series(column_to_iso([str(x) for x in labels], keep_bad=True), dtype=object).str.replace("T", " ")
    at = pd.to_datetime(text, errors="coerce", format="ISO8601")
    if at.isna().any():
        at = at.fillna(pd.to_datetime(text.where(at.isna()), errors="coerce", format="mixed"))
    at = pd.DatetimeIndex(at)
    return at.tz_localize(None) if at.tz is not None else at


def _code(at: pd.DatetimeIndex, key: str) -> np.ndarray:
    """One number for each month, day and hour, or for each hour of the day; -1 where there is no time."""
    code = at.hour if key == "hour_of_day" else at.month * 10_000 + at.day * 100 + at.hour
    return np.nan_to_num(np.asarray(code, float), nan=-1).astype(int)


@dataclass
class Aligned:
    """Series on the snapshots: ``values`` is snapshots x columns (0-1), ``counts`` says how the values were found."""

    values: np.ndarray
    columns: list[str]
    counts: dict[str, int] = field(default_factory=dict)
    unmatched: int = 0


def align(series: pd.DataFrame, utc_offset: float, labels: list[Any], fill: str = "none") -> Aligned:
    """Series with a UTC index on the snapshots of the model, see the module text.

    A file finer than an hour is averaged to hours when the snapshots are an hour or more apart.

    Args:
        series: One column per place, 0-1, index in UTC without a zone. Blank values are looked for by the next rule.
        utc_offset: Hours the model's clock is ahead of UTC.
        labels: Snapshots of the model, in order; the same label may come in several investment periods.
        fill: What a snapshot without a value of its own takes: ``other_year``, ``between`` or ``none``, see the module text.
    """
    at = times_of(labels)
    frame = series.copy()
    frame.index = pd.DatetimeIndex(frame.index) + pd.Timedelta(hours=float(utc_offset))
    frame = frame[~frame.index.duplicated()].sort_index()
    steps = pd.Series(at.unique().sort_values()).diff().dropna()
    if len(frame) > 1 and pd.Series(frame.index).diff().median() < pd.Timedelta(hours=1) and (steps.empty or steps.median() >= pd.Timedelta(hours=1)):
        frame = frame.resample("h").mean()
    values = frame.reindex(at).to_numpy(float, copy=True)
    counts = dict.fromkeys(HOW, 0)
    counts["exact"] = int(np.isfinite(values).sum())
    if fill == "between" and len(frame):
        known = frame.reindex(frame.index.union(at.dropna().unique())).interpolate("time", limit_area="inside").reindex(at).to_numpy(float)
        found = ~np.isfinite(values) & np.isfinite(known)
        values[found] = known[found]
        counts["between"] = int(found.sum())
    for key in ("month_day_hour", "hour_of_day") if fill == "other_year" else ():
        gaps = ~np.isfinite(values) & ~np.asarray(at.isna())[:, None]
        if not gaps.any():
            break
        grouped = frame.groupby(_code(frame.index, key))
        table = grouped.last() if key == "month_day_hour" else grouped.mean()
        other = table.reindex(_code(at, key)).to_numpy(float)
        found = gaps & np.isfinite(other)
        values[found] = other[found]
        counts[key] = int(found.sum())
    return Aligned(values, [str(c) for c in series.columns], counts, int((~np.isfinite(values)).sum()))


def weighted_mean(values: np.ndarray, weights: np.ndarray) -> np.ndarray:
    """Mean of each column (0-1) with the weights of the snapshots (h)."""
    total = float(weights.sum())
    return (weights @ values) / total if total > 0 else values.mean(axis=0)
