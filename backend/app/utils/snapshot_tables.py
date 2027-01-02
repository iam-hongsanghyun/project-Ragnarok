"""Sheets with one row per snapshot and one column per name: their labels and their numbers."""
from __future__ import annotations

import math
from typing import Any

import pandas as pd
from fastapi import HTTPException

from .coerce import number
from .date_text import column_to_iso

INDEX = "snapshot"


def parse_snapshot_labels(labels: Any) -> pd.DatetimeIndex:
    """Parse snapshot labels to a **naive** ``DatetimeIndex`` (wall-clock time).

    A timezone designator (``Z``, ``+09:00``) is dropped keeping the wall-clock
    reading, so a time-series sheet stamped ``2025-01-01T00:00:00Z`` lines up
    with a snapshots sheet stamped ``2025-01-01 00:00`` instead of silently
    failing to match (every value would reindex to NaN and the bound vanish).
    Raises ``ValueError``/``TypeError`` when the labels are not datetimes — the
    caller falls back to string labels - and ``UnclearDateError`` (HTTP 400, no
    ``ValueError``) when a label could be read day-first or month-first.
    """
    labels = column_to_iso(labels)
    try:
        idx = pd.DatetimeIndex(pd.to_datetime(labels))
    except (ValueError, TypeError):
        # Mixed offsets: normalise each stamp to its own wall-clock reading.
        idx = pd.DatetimeIndex([pd.Timestamp(str(v)).tz_localize(None) for v in labels])
    if idx.tz is not None:
        idx = idx.tz_localize(None)
    return idx


def _blank(value: Any) -> bool:
    return value is None or value == "" or (isinstance(value, float) and math.isnan(value))


def read_snapshot_table(model: dict[str, Any] | None, sheet: str, word: str) -> pd.DataFrame:
    """A sheet of powers as a frame: index = snapshot labels (parsed to datetimes when they are), one column per name, MW.

    Blank cells are ``NaN``. ``word`` is what a message calls a value. Raises ``HTTPException(400)`` on a value that is not a number or is
    negative, a duplicate snapshot label, or a row without a label.
    """
    rows = [r for r in ((model or {}).get(sheet) or []) if isinstance(r, dict)]
    if not rows:
        return pd.DataFrame()
    columns: list[str] = []
    for r in rows:
        for k in r:
            if k != INDEX and str(k).strip() and k not in columns:
                columns.append(k)
    labels: list[str] = []
    data: dict[str, list[float]] = {c: [] for c in columns}
    for i, r in enumerate(rows):
        label = r.get(INDEX)
        if _blank(label):
            raise HTTPException(status_code=400, detail=f"{sheet}: row {i + 1} has no `{INDEX}` label.")
        labels.append(str(label))
        for c in columns:
            v = r.get(c)
            if _blank(v):
                data[c].append(float("nan"))
                continue
            try:
                x = float(v)
            except (TypeError, ValueError):
                raise HTTPException(status_code=400, detail=f"{sheet}: {word} for '{c}' at {label} is not a number ({v!r}).") from None
            if not math.isfinite(x) or x < 0:
                raise HTTPException(status_code=400, detail=f"{sheet}: {word} for '{c}' at {label} must be a finite MW >= 0, got {v!r}.")
            data[c].append(x)
    try:
        index: pd.Index = parse_snapshot_labels(labels)
    except Exception:  # noqa: BLE001 - non-datetime labels: keep them as text
        index = pd.Index(labels, dtype="object")
    if index.has_duplicates:
        raise HTTPException(status_code=400, detail=f"{sheet}: duplicate `{INDEX}` labels (e.g. {index[index.duplicated()][0]}).")
    return pd.DataFrame(data, index=index)


def rows_of_period(rows: list[dict[str, Any]], period: int) -> list[dict[str, Any]]:
    """Rows of one period, without the column. A sheet without the column holds for every period."""
    if not any(r.get("period") not in (None, "") for r in rows):
        return rows
    return [{k: v for k, v in r.items() if k != "period"} for r in rows if r.get("period") not in (None, "") and int(number(r["period"])) == period]
