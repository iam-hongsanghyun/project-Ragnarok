"""The rows of the time axis that one day needs: the day, its look-ahead, and the row on each side."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from backend.app.exchange import Row, Tables
from backend.app.hook_registry.table import use

from .settings import date_of

ExchangeError = use("exchange.ExchangeError")
is_blank = use("exchange.is_blank")
parse_snapshot_labels = use("network_engine.parse_snapshot_labels")

LABELS = ("snapshot", "datetime", "name", "timestep", "index")


def _label(row: Row) -> Any:
    return next((row[k] for k in LABELS if not is_blank(row.get(k))), None)


def times_of(rows: Iterable[Row], sheet: str) -> pd.DatetimeIndex:
    labels = [_label(r) for r in rows]
    for i, label in enumerate(labels, start=1):
        if label is None:
            raise ExchangeError(f"{sheet}, row {i}: snapshot is blank")
    try:
        return parse_snapshot_labels([str(x) for x in labels])
    except (ValueError, TypeError):
        raise ExchangeError(f"{sheet}: a snapshot is not a date and time") from None


@dataclass
class Window:
    """Rows of the ``snapshots`` sheet.

    ``taken`` are the rows the network is built with. The one before the day tells what ramps and outages change at its start; the one after the
    look-ahead tells the plans of long storage that time goes on. Neither is solved.
    """

    labels: list[str]  # as the sheet writes them; the results repeat them
    all_times: pd.DatetimeIndex
    all_hours: np.ndarray  # length of each row (h)
    first: int  # of the day
    kept: int  # end of the day
    end: int  # end of the look-ahead

    @property
    def taken(self) -> slice:
        return slice(max(0, self.first - 1), min(len(self.all_times), self.end + 1))

    @property
    def times(self) -> pd.DatetimeIndex:
        """The solved rows: the day and its look-ahead."""
        return self.all_times[self.first : self.end]

    @property
    def day(self) -> pd.DatetimeIndex:
        return self.all_times[self.first : self.kept]

    @property
    def day_labels(self) -> list[str]:
        return self.labels[self.first : self.kept]

    @property
    def hours(self) -> np.ndarray:
        return self.all_hours[self.first : self.end]

    @property
    def days(self) -> int:
        """Rows of the day."""
        return self.kept - self.first

    def cut(self, rows: list[Row], sheet: str) -> list[Row]:
        """The rows of a series that the network is built with, by time and not by position."""
        at = self.taken
        near = rows[at]
        wanted = self.all_times[at]
        if len(rows) == len(self.all_times) and len(near) == len(wanted) and times_of(near, sheet).equals(wanted):
            return near
        found = pd.Series(np.arange(len(rows)), index=times_of(rows, sheet))
        found = found[~found.index.duplicated()].reindex(wanted)
        if found.isna().any():
            raise ExchangeError(f"{sheet}: no row for {found.index[found.isna()][0]}")
        return [rows[int(i)] for i in found]


def of_step(tables: Tables, step: Row, lookahead_hours: float) -> Window:
    """The window of the day or days ``step`` asks for: ``start`` is its first snapshot and ``end`` its last one.

    What is solved after them reaches to ``look_to`` of the step or over ``lookahead_hours``, whichever is later.
    """
    rows = tables.get("snapshots") or []
    if not rows:
        raise ExchangeError("snapshots: the table is empty")
    times = times_of(rows, "snapshots")
    if not times.is_monotonic_increasing or times.has_duplicates:
        raise ExchangeError("snapshots: the rows must be in the order of time, each once")
    stated = [next((r[c] for c in ("generators", "objective") if not is_blank(r.get(c))), 1.0) for r in rows]
    hours = np.asarray(stated, dtype=float)
    start, last = (date_of(step.get(k), f"step: {k}") for k in ("start", "end"))
    first, kept = int(times.searchsorted(start, side="left")), int(times.searchsorted(last, side="right"))
    if first >= kept:
        raise ExchangeError(f"snapshots: no row from {start} to {last}")
    ahead = np.cumsum(hours[kept:])
    more = 0 if lookahead_hours <= 0 else int(np.searchsorted(ahead, lookahead_hours - 1e-9, side="left")) + 1
    if not is_blank(step.get("look_to")):
        more = max(more, int(times.searchsorted(date_of(step["look_to"], "step: look_to"), side="right")) - kept)
    return Window([str(_label(r)) for r in rows], times, hours, first, kept, min(len(times), kept + more))


def rows_at(window: Window, value: Any, where: str) -> list[int]:
    """The rows of the day that a decision is about: its ``time``, or the whole day when it is blank."""
    if is_blank(value):
        return list(range(window.days))
    at = date_of(value, where)
    row = window.day.get_indexer([at])[0]
    if row < 0:
        raise ExchangeError(f"{where}: {value} is not a snapshot of the day {window.day[0]} to {window.day[-1]}")
    return [int(row)]
