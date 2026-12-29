"""Tables and time series from uploaded files (CSV, XLSX), for the potentials of Siting and the datasets of its screening."""
from __future__ import annotations

import io
import re
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import numpy as np
import pandas as pd

from backend.app.hook_registry.table import use

column_to_iso = use("utils.column_to_iso")
UnclearDateError = use("utils.UnclearDateError")

#: Slack allowed around 0 and 1 before a capacity factor counts as out of range.
CF_TOLERANCE = 1e-3

_ID_GUARD = re.compile(r"^[A-Za-z0-9._\-]+$")
_TS_ALIASES = ("timestamp", "time", "datetime", "date", "snapshot", "datetime_utc", "time_utc", "utc")
_SITE_ALIASES = ("site", "name", "site_name", "id", "site_id", "location")
_VALUE_ALIASES = ("value", "cf", "capacity_factor", "cf_value", "mw", "power", "load", "price", "load_mw", "output")
_TZ_SUFFIX = re.compile(r"(?:Z|[+-]\d{2}:?\d{2})\s*$")


class TableError(ValueError):
    """An upload that cannot be read or stored; ``report`` carries the full validation findings."""

    def __init__(self, message: str, report: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.report = report or {}


def is_safe(name: str) -> bool:
    """Whether a session or an id can be the name of a folder."""
    return bool(name) and ".." not in name and bool(_ID_GUARD.match(name))


def read_table(data: bytes, filename: str) -> pd.DataFrame:
    """Read a CSV or xlsx upload into a frame (first sheet of a workbook).

    Raises:
        TableError: unsupported extension, empty file or unreadable content.
    """
    if not data:
        raise TableError(f"{filename or 'file'} is empty.")
    ext = Path(filename or "").suffix.lower()
    try:
        if ext in (".xlsx", ".xlsm", ".xls"):
            df = pd.read_excel(io.BytesIO(data), sheet_name=0)
        elif ext in (".csv", ".txt", ".tsv", ""):
            df = pd.read_csv(io.BytesIO(data), sep=None, engine="python")
        else:
            raise TableError(f"Unsupported file type {ext!r}; upload .csv or .xlsx.")
    except TableError:
        raise
    except Exception as exc:
        raise TableError(f"Could not read {filename}: {exc}") from exc
    df.columns = [str(c).strip() for c in df.columns]
    if df.empty:
        raise TableError(f"{filename} has no rows.")
    return df


def find_column(columns: list[str], aliases: tuple[str, ...]) -> str | None:
    """The first column with one of the names, whatever its capitals and spaces."""
    lower = {c.lower().replace(" ", "_"): c for c in columns}
    for alias in aliases:
        if alias in lower:
            return lower[alias]
    return None


def is_blank(v: Any) -> bool:
    """A cell with nothing in it."""
    return v is None or (isinstance(v, float) and np.isnan(v)) or str(v).strip() == "" or str(v).lower() == "nan"


def _parse_timestamps(col: pd.Series, tz_name: str | None) -> tuple[pd.DatetimeIndex, str, int]:
    """Timestamps to naive UTC; ``tz_name`` is needed when they carry no offset. Returns ``(index with NaT for unparseable, how, n_unparseable)``."""
    try:
        zone = ZoneInfo(tz_name) if tz_name else None
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise TableError(f"Unknown time zone {tz_name!r} (use an IANA name such as 'UTC' or 'Europe/Berlin').") from exc
    how = f"read in {tz_name}, converted to UTC" if (tz_name or "").upper() != "UTC" else "read as UTC"
    if pd.api.types.is_datetime64_any_dtype(col):
        ts = pd.DatetimeIndex(col)
    else:
        try:  # a value that is no date in the order of the column stays, and counts as unreadable below
            text = pd.Series(column_to_iso(col.astype(str).str.strip(), column=str(col.name), ways="in the file", keep_bad=True), index=col.index, dtype=object).astype(str)
        except UnclearDateError as exc:
            raise TableError(str(exc)) from exc
        has_offset = text.str.contains(_TZ_SUFFIX).mean() > 0.5
        utc = True if has_offset else None
        ts = pd.DatetimeIndex(pd.to_datetime(text, errors="coerce", utc=utc, format="ISO8601"))
        if pd.isna(ts).mean() > 0.5:  # not ISO: fall back to per-element parsing (slower)
            ts = pd.DatetimeIndex(pd.to_datetime(text, errors="coerce", utc=utc, format="mixed"))
        if has_offset:
            how = "timestamps carry a UTC offset; converted to UTC (selected zone ignored)"
    if ts.tz is None:
        if not tz_name:
            raise TableError("The time zone is missing: the timestamps of the file carry no UTC offset. Enter it in the field Time zone (timezone), an IANA name such as UTC or Europe/Berlin.")
        if tz_name.upper() != "UTC":
            ts = ts.tz_localize(zone, ambiguous="NaT", nonexistent="NaT")
            ts = ts.tz_convert("UTC").tz_localize(None)
    else:
        ts = ts.tz_convert("UTC").tz_localize(None)
    bad = int(pd.isna(ts).sum() - col.isna().sum())
    return ts, how, max(0, bad)


def to_wide(
    df: pd.DataFrame, layout: str, tz_name: str | None, kind: str
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Reshape an upload into a UTC-indexed wide frame + the timestamp / duplicate findings."""
    cols = list(df.columns)
    report: dict[str, Any] = {"layout": layout}
    if layout == "long":
        ts_col = find_column(cols, _TS_ALIASES)
        val_col = find_column([c for c in cols if c != ts_col], _VALUE_ALIASES)
        site_col = find_column([c for c in cols if c not in (ts_col, val_col)], _SITE_ALIASES)
        if kind == "reference" and site_col is None:
            df = df.assign(__site__="reference")
            site_col = "__site__"
        if not (ts_col and val_col and site_col):
            raise TableError(f"Long layout needs columns site, timestamp, value; found {cols}.")
        ts, how, n_bad = _parse_timestamps(df[ts_col], tz_name)
        value = pd.to_numeric(df[val_col], errors="coerce")
        n_non_numeric = int(value.isna().sum() - df[val_col].isna().sum())
        long = pd.DataFrame({"site": df[site_col].astype(str).str.strip(), "ts": ts, "value": value})
        n_in = len(long)
        long = long[long["ts"].notna()]
        dup = int(long.duplicated(["site", "ts"]).sum())
        wide = long.pivot_table(index="ts", columns="site", values="value", aggfunc="mean", dropna=False)
        wide = wide.reindex(columns=list(dict.fromkeys(long["site"])))
    elif layout == "wide":
        ts_col = find_column(cols, _TS_ALIASES) or cols[0]
        site_cols = [c for c in cols if c != ts_col]
        if not site_cols:
            raise TableError("Wide layout needs a timestamp column and one column per site.")
        ts, how, n_bad = _parse_timestamps(df[ts_col], tz_name)
        values = df[site_cols].apply(pd.to_numeric, errors="coerce")
        n_non_numeric = int(values.isna().sum().sum() - df[site_cols].isna().sum().sum())
        n_in = len(df)
        wide = values.copy()
        wide.index = ts
        wide = wide[wide.index.notna()]
        dup = int(wide.index.duplicated().sum())
        wide = wide.groupby(level=0).mean()
    else:
        raise TableError("layout must be 'long' or 'wide'.")
    if n_in and n_bad >= n_in:  # some that cannot be read are left out and counted in the report
        raise TableError(
            f"None of the {n_in} timestamps could be parsed; check the timestamp column and the layout.",
            {"timestamps": {"unparseable": n_bad, "rows": n_in}},
        )
    report["timestamps"] = {"interpretation": how, "unparseable": n_bad, "rowsRead": n_in}
    report["duplicates"] = {"count": dup, "resolution": "averaged" if dup else "none"}
    report["nonNumericValues"] = n_non_numeric
    wide = wide.sort_index()
    wide.index.name = "timestamp"
    wide.columns = [str(c) for c in wide.columns]
    return wide, report
