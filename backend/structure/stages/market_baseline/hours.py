r"""Which hours of a year the investment solve sees, and what each stands for. The user states it; it is never reduced silently.

Algorithm:
    $$ w_t = h_t\,m_t\,\frac{H_y - \sum_{t \in peak} h_t}{\sum_{t \notin peak} h_t m_t}, \qquad w_t = h_t \text{ on an added peak day} $$
    ASCII: w[t] = h[t]*m[t] * (H[y] - hours of added peak days) / sum(h*m over the other rows);  w[t] = h[t] on an added peak day

    h: length of a row (h), m: days that a day of the period stands for (1 with all hours), H: hours of the calendar year (h), w: hours the row stands for (h/yr).

A stated period is a run of days in their true order. Storage ends each period as it began it, so what it moves within a period keeps its value, and what it
moves between periods does not. The days with the highest demand are added as periods of one day that stand for themselves, so the peak is always built for.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass

import numpy as np

from backend.app.exchange import Tables
from backend.app.hook_registry.table import use

from .inputs import PERIODS, SETTINGS, Settings, hours_in_year

ExchangeError = use("exchange.ExchangeError")
rows_of = use("exchange.rows_of")


@dataclass(frozen=True)
class Hours:
    """The solved rows of a year. ``take`` points into the year's snapshots; a day may be there twice (in a period and as peak day)."""

    take: np.ndarray
    hours: np.ndarray  # length of each row (h)
    weight: np.ndarray  # hours of the year it stands for (h)
    before: np.ndarray  # position of the row before it in its period; the first row has the last
    notes: tuple[str, ...] = ()


def lengths(series: Tables) -> np.ndarray:
    """Hours of each snapshot: column ``generators``, blank = 1, as in PyPSA."""
    return np.array([c.optional("generators", 1.0, 0) for c in rows_of(series, "snapshots")])


def choose(tables: Tables, settings: Settings, year: int, series: Tables, load: np.ndarray, every: bool = False,
           rank: np.ndarray | None = None) -> Hours:
    """The rows to solve.

    Args:
        tables: the exchanged tables.
        settings: rows of ``RAGNAROK_SimBaseline``.
        year: the simulated year.
        series: its time series.
        load: demand of the whole system on every row (MW).
        rank: what the ``peak_days`` are the highest of (MW); ``None``: ``load``.
        every: all hours, whatever the setting says (to check the periods).
    """
    labels = [str(r["snapshot"]) for r in series["snapshots"]]
    if labels != sorted(set(labels)):
        raise ExchangeError(f"snapshots: the rows of {year} are not in order, or one is there twice")
    h, H = lengths(series), hours_in_year(year)
    if every or settings.word("time") == "all":
        notes = [] if abs(h.sum() - H) < 1e-6 * H else [f"{year}: the snapshots hold {h.sum():g} h, which stand for the {H:g} h of the year"]
        n = len(labels)
        return Hours(np.arange(n), h, h * H / h.sum(), np.roll(np.arange(n), 1), tuple(notes))

    days: dict[str, list[int]] = {}
    for i, label in enumerate(labels):
        days.setdefault(label[5:10], []).append(i)
    blocks: list[tuple[list[int], float]] = []
    rows = rows_of(tables, PERIODS)
    if not rows:
        raise ExchangeError(f"{PERIODS}: no rows, and time is periods")
    total = 0.0
    used: dict[str, int] = {}
    for c in rows:
        first, last, weight = c.text("from"), c.text("to"), c.number_in("weight")
        over = last < first  # over the new year: the last days of the year, then its first ones
        inside = [d for d in days if d >= first] + [d for d in days if d <= last] if over else [d for d in days if first <= d <= last]
        want = (np.datetime64(f"2032-{last}") - np.datetime64(f"2032-{first}")).astype(int) + 1 + 366 * over  # a leap year knows every day
        want -= int((first <= "02-29" or last >= "02-29" if over else first <= "02-29" <= last) and H < 8784)
        if want < 1 or len(inside) != want:
            raise c.stop(f"{first} to {last} has {len(inside)} of its {want} days in the snapshots of {year}")
        if weight <= 0:
            raise c.stop("weight must be above 0")
        if both := [d for d in inside if d in used]:
            raise c.stop(f"{both[0]} is in row {used[both[0]]} too")
        used |= dict.fromkeys(inside, c.number)
        blocks.append(([i for d in inside for i in days[d]], weight))
        total += weight * len(inside)
    if abs(total - H / 24) > 1.01:
        raise ExchangeError(f"{PERIODS}: the days stand for {total:g} days; they must stand for the {H / 24:g} days of a year")
    stated = list(dict.fromkeys(settings.names("peak_dates")))
    if lost := [d for d in stated if d not in days]:
        raise ExchangeError(f"{SETTINGS}: peak_dates names {lost[0]}, which is no day (MM-DD) of the snapshots of {year}")
    peak = settings.whole("peak_days", 0, "time is periods") if settings.has("peak_days") or not stated else 0
    by = load if rank is None else rank
    highest = stated + sorted((d for d in days if d not in stated), key=lambda d: (-max(by[i] for i in days[d]), d))[:peak]
    extra = float(sum(h[days[d]].sum() for d in highest))
    scale = (H - extra) / sum(w * h[b].sum() for b, w in blocks)
    blocks = [(b, w * scale) for b, w in blocks] + [(days[d], 1.0) for d in highest]
    take = np.concatenate([b for b, _ in blocks])
    starts = np.cumsum([0, *(len(b) for b, _ in blocks)])
    before = np.concatenate([np.roll(np.arange(a, b), 1) for a, b in itertools.pairwise(starts)])
    weight = np.concatenate([h[b] * w for b, w in blocks])
    notes = [f"{year}: {len(days)} days are solved as {sum(len(b) for b, _ in blocks)} rows in {len(blocks)} periods; each storage ends a period as it began it"]
    if load[take].max(initial=0) < load.max(initial=0) * (1 - 1e-9):
        notes.append(f"{year}: the solved rows reach {load[take].max():.6g} MW of demand, the year {load.max():.6g} MW. State peak_days to build for the peak")
    return Hours(take, h[take], weight, before, tuple(notes))
