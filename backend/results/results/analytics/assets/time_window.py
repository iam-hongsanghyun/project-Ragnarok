"""Part of a run's time axis: calendar buckets and the hours each snapshot stands for.

The server twin of ``getTimeBucket`` / ``aggregateMetricRows`` in the screen's
``results/results/analytics/logic/analytics.ts``. The pivot table and the chart metrics share it, so both
integrate over time the same way.
"""
from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any

from .details import Row, number_value, string_value

#: The steps a card offers; ``hourly`` = one row per snapshot, ``aggregated`` = one row for the window.
TIMEFRAMES = ("hourly", "daily", "weekly", "monthly", "yearly", "aggregated")


def total(values: Sequence[float]) -> float:
    """Left-to-right sum. ``sum()`` compensates rounding since Python 3.12 and would differ from the browser in the last digit."""
    out = 0.0
    for value in values:
        out += value
    return out


def time_bucket(stamp: str, timeframe: str) -> str:
    """Name of the bucket ``stamp`` falls in; a week is named after its Monday (``2030-W01-07``).

    A label that is not a date is its own bucket, as on the screen.
    """
    if not stamp or timeframe == "hourly":
        return stamp
    try:
        day = datetime.fromisoformat(stamp.strip())
    except ValueError:
        return stamp
    if timeframe == "aggregated":
        return "aggregated"
    if timeframe == "yearly":
        return f"{day.year}"
    if timeframe == "monthly":
        return f"{day.year}-{day.month:02d}"
    if timeframe == "daily":
        return f"{day.year}-{day.month:02d}-{day.day:02d}"
    monday = day - timedelta(days=day.weekday())
    return f"{monday.year}-W{monday.month:02d}-{monday.day:02d}"


def bucket_positions(stamps: Sequence[str], timeframe: str) -> list[tuple[str, list[int]]]:
    """``(bucket label, row positions)`` in order of first appearance; ``aggregated`` is one bucket ``Total``."""
    if timeframe == "aggregated":
        return [("Total", list(range(len(stamps))))] if stamps else []
    buckets: dict[str, list[int]] = {}
    for i, stamp in enumerate(stamps):
        buckets.setdefault(time_bucket(stamp, timeframe), []).append(i)
    return list(buckets.items())


def rows_with_hours(
    rows: list[Row], weights: Sequence[float] | None, fallback_hours: float, period: int | None = None,
) -> list[tuple[Row, float]]:
    """``(row, hours it stands for)`` of one output sheet, for one investment period when given.

    ``weights`` (``runMeta.snapshotWeights``) belong to the rows of every period; where they do not fit the sheet,
    each row stands for ``fallback_hours``. Rows without a period belong to every period.
    """
    hours = list(weights) if weights is not None and len(weights) == len(rows) else [fallback_hours] * len(rows)
    return [(row, h) for row, h in zip(rows, hours)
            if period is None or row.get("period") in (None, "") or number_value(row.get("period")) == period]


def _reduce_metric(values: list[float], hours: list[float], reducer: str) -> float:
    if reducer == "sum":
        return total([v * h for v, h in zip(values, hours)])
    if reducer == "last":
        return values[-1]
    return total(values) / len(values)


def window_metric_rows(
    rows: list[Row], series: list[Row], reducer: str, hours: Sequence[float], start: int, timeframe: str,
) -> list[Row]:
    """Rows of one chart metric from position ``start`` on, reduced to ``timeframe``.

    Algorithm:
        $$ y_b = \\sum_{t \\in b} w_t\\, y_t \\;(\\text{sum}),\\quad
           y_b = \\frac{1}{|b|}\\sum_{t \\in b} y_t \\;(\\text{mean}),\\quad y_b = y_{\\max b} \\;(\\text{last}) $$
        ASCII: y_b = sum(w_t * y_t) | mean(y_t) | y at the last t, over snapshots t in bucket b

    Args:
        rows: rows of the metric, one per snapshot (``label``, ``timestamp`` and a value per series key).
        series: its series (``key`` names the value column).
        reducer: ``sum``, ``mean`` or ``last``.
        hours: ``w_t``, hours each row stands for, aligned to ``rows`` (else their mean is used for every row).
        start: first row kept.
        timeframe: one of :data:`TIMEFRAMES`.

    Returns:
        The kept rows for ``hourly``, else one row per bucket with the timestamp of its last snapshot.
    """
    if len(hours) != len(rows):  # rows merged across periods line up with no single snapshot: their mean, as ``weightAt``
        hours = [total(hours) / len(hours) if hours else 1.0] * len(rows)
    kept, weights = rows[start:], list(hours[start:])
    if timeframe == "hourly":
        return kept
    out: list[Row] = []
    for label, positions in bucket_positions([string_value(r.get("timestamp")) for r in kept], timeframe):
        row: dict[str, Any] = {"label": label, "timestamp": kept[positions[-1]].get("timestamp")}
        for item in series:
            values = [number_value(kept[i].get(item["key"])) for i in positions]
            row[item["key"]] = _reduce_metric(values, [weights[i] for i in positions], reducer)
        out.append(row)
    return out
