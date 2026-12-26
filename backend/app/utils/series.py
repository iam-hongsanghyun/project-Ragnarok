from __future__ import annotations

from typing import Any

import pandas as pd

from .coerce import number


def safe_series(frame: pd.DataFrame, name: str) -> pd.Series:
    """Return the named column or a zero-filled series with the same index."""
    if name in frame.columns:
        return frame[name]
    return pd.Series(0.0, index=frame.index)


def weighted_sum(series: pd.Series, weights: pd.Series) -> float:
    aligned = weights.reindex(series.index).fillna(1.0)
    return float((series * aligned).sum())


def filter_series_by_period(series: dict[str, list[dict[str, Any]]], period: int | None) -> dict[str, list[dict[str, Any]]]:
    """Keep only ``period`` rows (rows without a numeric period pass through)."""
    if period is None:
        return series
    out: dict[str, list[dict[str, Any]]] = {}
    for sheet, rows in series.items():
        kept = []
        for row in rows or []:
            raw = row.get("period")
            if raw is None or raw == "" or number(raw) == period:
                kept.append(row)
        out[sheet] = kept
    return out
