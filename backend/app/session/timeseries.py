"""Shared time-series windowing + downsampling for the thin-client API.

Both the working-model session store (:mod:`session_store`) and the stored-run
results (:mod:`run_store`) serve time-series the same way: the client asks for a
row window ``[start, end)`` and a maximum number of points, and the server slices
and reduces server-side so the browser only ever receives what it draws.

Centralising the maths here keeps the two call sites identical and gives the
downsampling one well-tested home.
"""
from __future__ import annotations

import math
from typing import Any, Literal

import numpy as np
import pandas as pd

from backend.app.hook_registry.table import use

read_time = use("utils.read_time")

# Candidate index columns for a time-series sheet, in priority order. A series
# row is ``{<index>: <timestamp>, <assetA>: value, …}``.
INDEX_KEYS = ("snapshot", "name", "datetime", "period")

#: Module-owned temporal sheets whose names do not follow the PyPSA ``<component>-<attribute>`` convention.
#: They are wide, one row per snapshot (``snapshot`` + one column per entity), and are stored, windowed,
#: retargeted and read as series like any ``<list>-<attr>`` sheet. One home for the list: the stores
#: (``session_store`` / ``sqlite_store`` / ``run_store``), the fragment merge and the frontend mirror
#: (``isSeriesSheet`` in ``app/session/api/session.ts``) all read it.
MODULE_SERIES_SHEETS = frozenset({
    "RAGNAROK_CarrierOutputCap", "RAGNAROK_CarrierOutputFloor", "RAGNAROK_FuelPrices", "RAGNAROK_FlexDemandMin", "RAGNAROK_FlexDemandMax",
    "RAGNAROK_ForecastLoad", "RAGNAROK_ForecastAvailability", "RAGNAROK_InflowSeries", "RAGNAROK_LogSeries", "RAGNAROK_BuySeries",
})

#: The points and branches of the log (:mod:`backend.app.log.tree`). They are stored like a series, so the screen does not hold them, but have no row per snapshot.
LOG_TREE_SHEETS = frozenset({"RAGNAROK_LogTree", "RAGNAROK_LogBranches", "RAGNAROK_LogChanges"})


def is_series_sheet_name(name: str) -> bool:
    """True for a temporal sheet by name: ``<component>-<attribute>`` (not ``-pw``, not ``snapshots``) or a registered module sheet."""
    if name == "snapshots":
        return False
    if name in MODULE_SERIES_SHEETS or name in LOG_TREE_SHEETS:
        return True
    return "-" in name and not name.endswith("-pw")  # -pw = piecewise table


def snapshot_labels(model: dict[str, Any]) -> list[str]:
    rows = model.get("snapshots") if isinstance(model.get("snapshots"), list) else []
    return [str(r.get("snapshot") or r.get("name") or r.get("datetime") or "") for r in rows if isinstance(r, dict)]


def step_hours_of(model: dict[str, Any]) -> float:
    """Hours one snapshot stands for: the ``generators`` (else ``objective``) weighting of the first snapshot, else the
    spacing of the first two labels, else 1."""
    rows = model.get("snapshots") if isinstance(model.get("snapshots"), list) else []
    if rows and isinstance(rows[0], dict):
        for col in ("generators", "objective"):
            try:
                v = float(rows[0].get(col))
                if math.isfinite(v) and v > 0:
                    return v
            except (TypeError, ValueError):
                pass
    labels = snapshot_labels(model)
    if len(labels) >= 2:
        try:
            parse_snapshot_labels = use("network_engine.parse_snapshot_labels")

            t = parse_snapshot_labels(labels[:2])
            hours = (pd.Timestamp(t[1]) - pd.Timestamp(t[0])).total_seconds() / 3600.0
            if hours > 0:
                return hours
        except (ValueError, TypeError):
            pass
    return 1.0


Agg = Literal["mean", "point", "max", "min"]
VALID_AGG = ("mean", "point", "max", "min")


def series_index_col(columns: list[str]) -> str:
    """Return the index (time-axis) column among ``columns``."""
    for key in INDEX_KEYS:
        if key in columns:
            return key
    return columns[0] if columns else "snapshot"


def df_to_records(df: pd.DataFrame) -> list[dict[str, Any]]:
    """DataFrame → JSON-safe list of row dicts (NaN/NaT → None)."""
    return df.replace({np.nan: None}).to_dict(orient="records")


def generate_snapshots(start: str, end: str, step_hours: float) -> list[str]:
    """Snapshot timestamps for ``[start, end]`` at ``step_hours`` (T1 retarget).

    Returns ``"YYYY-MM-DDTHH:MM:SS"`` strings (the app's canonical snapshot form).
    """
    seconds = round(step_hours * 3600)  # a snapshot is written to the second
    if seconds < 1:
        raise ValueError(f"the time step (stepHours) must be above 0 hours and at least one second, got {step_hours:g}")
    freq = f"{seconds}s"
    idx = pd.date_range(start=read_time(start, "start"), end=read_time(end, "end"), freq=freq)
    return [ts.strftime("%Y-%m-%dT%H:%M:%S") for ts in idx]


def year_of(value: Any) -> int | None:
    """Calendar year of a snapshot value, or None if unparseable."""
    try:
        return int(read_time(str(value)).year)
    except Exception:  # noqa: BLE001
        return None


def downsample(df: pd.DataFrame, max_points: int, agg: Agg, index_col: str) -> pd.DataFrame:
    """Reduce ``df`` to at most ``max_points`` rows using ``agg``.

    Algorithm:
        Split the N rows into ``min(N, max_points)`` contiguous buckets
        (``numpy.array_split``). Each bucket yields one output row, labelled by
        the bucket's first index value:
          * ``mean`` — arithmetic mean of each numeric column over the bucket
          * ``max`` / ``min`` — extremum of each numeric column over the bucket
          * ``point`` — the bucket's first row verbatim (decimation)
        ASCII: out[k] = reduce(rows[bucket_k]); buckets partition [0, N).

    Non-numeric value cells coerce to NaN under mean/max/min (not meaningful to
    aggregate); ``point`` preserves them.
    """
    n = len(df)
    if max_points <= 0 or n <= max_points:
        return df.reset_index(drop=True)

    value_cols = [c for c in df.columns if c != index_col]
    buckets = np.array_split(np.arange(n), max_points)
    out_rows: list[dict[str, Any]] = []
    for bucket in buckets:
        if len(bucket) == 0:
            continue
        sub = df.iloc[bucket]
        first = sub.iloc[0]
        row: dict[str, Any] = {index_col: first[index_col]}
        if agg == "point":
            for col in value_cols:
                row[col] = first[col]
        else:
            for col in value_cols:
                numeric = pd.to_numeric(sub[col], errors="coerce")
                if agg == "mean":
                    value = numeric.mean()
                elif agg == "max":
                    value = numeric.max()
                else:  # min
                    value = numeric.min()
                row[col] = None if pd.isna(value) else float(value)
        out_rows.append(row)
    return pd.DataFrame(out_rows)


def checked_agg(agg: str) -> str:
    """``agg`` as given. Raises ``ValueError`` for one that is not known: another way of thinning would give other numbers without a word."""
    if agg not in VALID_AGG:
        raise ValueError(f"Aggregation {agg!r} is not known. Choose from: {', '.join(VALID_AGG)}.")
    return agg


def checked_window(start: int, end: int | None, total: int) -> tuple[int, int]:
    """``(start, end)`` of the rows asked for; a longer ``end`` stops at the last row.

    Raises:
        ValueError: a position that no row has (negative, past the last row, or an end before the start).
    """
    start, stop = int(start), total if end is None else min(total, int(end))
    if start < 0 or (total and start >= total):
        raise ValueError(f"start {start} is no row of this sheet: its rows are 0 to {total - 1}.")
    if end is not None and int(end) < start:
        raise ValueError(f"end {end} is before start {start}.")
    return start, stop


def slice_and_reduce(
    df: pd.DataFrame,
    *,
    start: int,
    end: int | None,
    max_points: int,
    agg: str,
    index_col: str,
) -> dict[str, Any]:
    """Window ``df`` to ``[start, end)`` then downsample to ``max_points``.

    Returns ``{indexCol, total, window:{start,end}, returned, agg, columns, rows}``.
    Column selection (pushdown) is the caller's job — do it at the Parquet read so
    only needed columns are loaded.
    """
    agg = checked_agg(agg)
    max_points = max(1, int(max_points))
    total = len(df)
    start, end = checked_window(start, end, total)
    window = df.iloc[start:end]
    reduced = downsample(window, max_points, agg, index_col)  # type: ignore[arg-type]
    return {
        "indexCol": index_col,
        "total": total,
        "window": {"start": start, "end": end},
        "returned": len(reduced),
        "agg": agg,
        "columns": [str(c) for c in reduced.columns],
        "rows": df_to_records(reduced),
    }


def retarget_rows(
    rows: list[dict[str, Any]],
    index_col: str,
    new_snapshots: list[str],
    fill: str | None = None,
) -> list[dict[str, Any]]:
    """Reindex wide series ``rows`` onto ``new_snapshots`` positionally (T1).

    Each new snapshot takes the source row at the same position; when the new
    window is longer, ``tile`` cycles the source (reuse a base year to fill future
    years) and ``pad`` repeats the last row; with neither, a longer window is a
    ``ValueError``. Shorter windows truncate. The value
    columns carry over; the index column is set to the new snapshot.
    """
    out: list[dict[str, Any]] = []
    n_src = len(rows)
    if fill is None and 0 < n_src < len(new_snapshots):
        raise ValueError(f"the series has {n_src} rows and the new window {len(new_snapshots)}: state fill, tile (repeat the series) or pad (repeat its last row).")
    for i, snap in enumerate(new_snapshots):
        row: dict[str, Any] = {}
        if n_src:
            if i < n_src:
                src = rows[i]
            elif fill == "pad":
                src = rows[-1]
            else:  # tile
                src = rows[i % n_src]
            row = {k: v for k, v in src.items() if k != index_col}
        row[index_col] = snap
        out.append(row)
    return out


def shift_snapshot_year(s: str, delta: int) -> str:
    """Shift a snapshot's year by ``delta``, preserving month/day/hour.

    Feb 29 in a source year that lands on a non-leap target falls back to Feb 28.
    Unparseable values pass through unchanged.
    """
    try:
        ts = read_time(s)
    except Exception:  # noqa: BLE001
        return s
    try:
        return ts.replace(year=ts.year + delta).strftime("%Y-%m-%dT%H:%M:%S")
    except ValueError:  # e.g. 29 Feb → 28 Feb
        return ts.replace(year=ts.year + delta, day=28).strftime("%Y-%m-%dT%H:%M:%S")
