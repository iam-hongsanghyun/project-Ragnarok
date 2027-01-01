r"""The calendar months of a run, and whether its hours can show a highest power.

Algorithm:
    $$ s_m = \frac{\sum_{t \in m} w_t}{H_m} $$
    ASCII: s[m] = sum of w[t] for t in m / H[m]

    s: part of month m that the run stands for [-]; w: hours of a snapshot in the cost [h]; H: hours of the calendar month [h].

An amount that is due for a month is charged s times, and a quantity that is stated for a month (a tier) is s times as large: a run of one day in January pays
24/744 of the month, a run of whole months pays each once. So own equipment, whose yearly cost is charged for the same hours, meets a demand charge of the
same length. The fixed part of a tariff has no peak and no quantity of its own and stays with the rule for yearly amounts (hours of the run / 8760).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

LEAP_DAY = 24.0


@dataclass(frozen=True)
class Month:
    """A calendar month of a run. ``count``: months since year 0, so two months next to each other differ by 1; ``year``: place of its year among those of the run."""

    label: str
    number: int
    count: int
    at: np.ndarray
    share: float
    year: int = 0


def spacing(index: pd.DatetimeIndex) -> np.ndarray:
    """Hours from each snapshot to the next one (the last has none)."""
    return np.diff(index.to_numpy()).astype("timedelta64[s]").astype(float) / 3600.0


def _leap_days_left_out(index: pd.DatetimeIndex, hours: np.ndarray) -> np.ndarray:
    """Snapshots after which 29 February is not there, as in weather years of 8760 h."""
    out = np.zeros(len(index), dtype=bool)
    for i, (gap, own) in enumerate(zip(spacing(index), hours, strict=False)):
        at = index[i]
        out[i] = at.is_leap_year and at.month == 2 and at.day <= 28 and index[i + 1].month >= 3 and abs(gap - own - LEAP_DAY) < 1e-6
    return out


def months_of(index: pd.Index, hours: np.ndarray) -> list[Month]:
    """The months in which the run has a snapshot, in order. Raises ``ValueError`` when the snapshots have no dates."""
    if not isinstance(index, pd.DatetimeIndex):
        raise ValueError("a demand charge and tiers are counted by month, and need snapshots with a date and time.")
    short = {(index[i].year, 2) for i in np.flatnonzero(_leap_days_left_out(index, hours))}
    out = []
    for year, number in dict.fromkeys(zip(index.year, index.month, strict=True)):
        at = np.asarray((index.year == year) & (index.month == number))
        long = pd.Period(year=year, month=number, freq="M").days_in_month * 24.0 - (LEAP_DAY if (year, number) in short else 0.0)
        out.append(Month(f"{year}-{number:02d}", int(number), int(year) * 12 + int(number) - 1, at, float(hours[at].sum()) / long))
    return sorted(out, key=lambda m: m.count)


def broken(index: pd.DatetimeIndex, hours: np.ndarray) -> str:
    """Why the snapshots cannot show the highest power: hours are left out between them, or one stands for others. Blank = they follow each other.

    The last snapshot has no next one; it may stand for as long as the longest before it, or to the end of a month.
    """
    gaps = spacing(index)
    own, left_out = hours[:-1], _leap_days_left_out(index, hours)[:-1]
    wrong = np.flatnonzero(np.abs(gaps - own) > 1e-6 * np.maximum(gaps, 1.0) + LEAP_DAY * left_out)
    if len(wrong):
        i = int(wrong[0])
        return f"the snapshot {index[i]} stands for {own[i]:g} h, and the next one comes after {gaps[i]:g} h"
    longest = max([*gaps, index[-1].days_in_month * 24.0])
    return "" if hours[-1] <= longest * (1 + 1e-6) else f"the snapshot {index[-1]} stands for {hours[-1]:g} h, which is more than its month"
