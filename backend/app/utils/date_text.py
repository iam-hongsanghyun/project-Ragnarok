"""Dates written as text. ISO 8601 is the one form that is read without a stated format; nothing is guessed.

A column in another form is read when a format is stated, or when its own values leave one reading (``13/04/2030`` has no 13th month).
A column that can be read two ways, and a year of two digits, stop with a message.
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import datetime
from typing import Any

import pandas as pd
from fastapi import HTTPException

STATE_FORMAT = "or state the format in Settings, Project defaults, Date format (run setting dateFormat)"
FORMATS = {"dmy": "day-month-year", "mdy": "month-day-year", "ymd": "year-month-day"}

_DATE = re.compile(r"^(\d{1,4})[-/.](\d{1,2})[-/.](\d{1,4})(?:[ T]+(\S.*))?$", re.ASCII)
_TIME = re.compile(r"^(\d{1,2}):(\d{1,2})(?::(\d{1,2})(\.\d+)?)?\s*([AaPp][Mm])?\s*(Z|[+-]\d{2}:?\d{2})?$", re.ASCII)
_SPACED_ISO = re.compile(r"^(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2})(:\d{2})?(\.\d+)?(Z|[+-]\d{2}:?\d{2})?$", re.ASCII)


def iso_text(value: Any) -> str:
    """Format a timestamp, datetime or spaced ISO label as ISO 8601 with ``T``."""
    if isinstance(value, (datetime, pd.Timestamp)):
        return value.isoformat()
    s = str(value)
    m = _SPACED_ISO.match(s.strip())
    if m is not None:
        return f"{m[1]}T{m[2]}{m[3] or ':00'}{m[4] or ''}{m[5] or ''}"
    return s


class UnclearDateError(HTTPException):
    """A date that cannot be read without a guess. No ``ValueError``: "the labels are no dates" must not hide it."""

    def __init__(self, detail: str) -> None:
        super().__init__(status_code=400, detail=detail)

    def __str__(self) -> str:
        return str(self.detail)


def match(label: Any) -> re.Match[str] | None:
    """The parts of a date that does not begin with a four-digit year; ``None`` for any other text."""
    m = _DATE.match(label.strip()) if isinstance(label, str) else None
    return None if m is None or len(m[1]) > 2 or len(m[3]) == 3 else m


def _reads(m: re.Match[str], order: str) -> bool:
    year, month, day = (int(m[order.index(c) + 1]) for c in "ymd")
    try:
        datetime(year + 2000 if year < 100 else year, month, day)  # the century decides only whether it can be a date
    except ValueError:
        return False
    return True


def order_of(labels: Iterable[Any], date_format: str = "auto", column: str = "snapshot", ways: str = STATE_FORMAT) -> str:
    """The order of the parts in a whole column: the stated format, else the only one its values can be read in.

    Args:
        labels: The column.
        date_format: ``dmy``, ``mdy`` or ``ymd`` as stated by the user, or ``auto``.
        column: What a message calls the column.
        ways: What a message offers besides ISO.

    Raises:
        UnclearDateError: the values can be read two ways, contradict each other or the stated format, or have a year of two digits.
    """
    proof: dict[str, str] = {}
    unclear = None
    for m in filter(None, map(match, labels)):
        text = m[0]
        fits = [o for o in ("dmy", "mdy") if _reads(m, o)]
        if len(m[3]) <= 2:
            if fits or _reads(m, "ymd"):
                raise UnclearDateError(f"{column}: {text!r} has a year of two digits. Write the date as ISO 8601 with a four-digit year, such as 2030-04-03T00:00:00.")
            continue
        if date_format in fits or not fits:
            continue
        if date_format != "auto":
            raise UnclearDateError(f"{column}: {text!r} is no date in the stated format {FORMATS.get(date_format, date_format)}. Write ISO 8601 (2030-04-03T00:00:00) {ways}.")
        if len(fits) == 1:
            proof[fits[0]] = text
        elif int(m[1]) != int(m[2]):
            unclear = text
    if len(proof) == 2:
        raise UnclearDateError(f"{column}: {proof['dmy']!r} can only be day-month-year and {proof['mdy']!r} only month-day-year. Write ISO 8601 (2030-04-03T00:00:00).")
    if unclear and not proof:
        raise UnclearDateError(f"{column}: {unclear!r} can be day-month-year or month-day-year. Write ISO 8601 (2030-04-03T00:00:00) {ways}.")
    return date_format if date_format != "auto" else next(iter(proof), "dmy")  # without proof every value reads the same in both


def to_iso(label: Any, order: str) -> Any:
    """``label`` as ISO text, or unchanged when it is no such date."""
    m = match(label)
    if m is None or not _reads(m, order) or len(m[order.index("y") + 1]) != 4:
        return label
    year, month, day = (int(m[order.index(c) + 1]) for c in "ymd")
    if m[4] is None:
        return f"{year:04d}-{month:02d}-{day:02d}"
    t = _TIME.match(m[4])
    if t is None:
        return label
    hour = int(t[1])
    if t[5]:
        if not 1 <= hour <= 12:
            return label
        hour = hour % 12 + (12 if t[5].lower() == "pm" else 0)
    try:
        when = datetime(year, month, day, hour, int(t[2]), int(t[3] or 0))
    except ValueError:
        return label
    return f"{when.isoformat()}{t[4] or ''}{t[6] or ''}"


def column_to_iso(labels: Any, date_format: str = "auto", column: str = "snapshot", ways: str = STATE_FORMAT, keep_bad: bool = False) -> Any:
    """``labels`` ready for pandas: the same object when nothing needs reading, else a list of ISO texts.

    Raises:
        UnclearDateError: see :func:`order_of`.
        ValueError: a value looks like a date and is none; with ``keep_bad`` it stays as it is, for a reader that counts such values.
    """
    if isinstance(labels, pd.DatetimeIndex) or (isinstance(labels, pd.Series) and labels.dtype.kind == "M"):
        return labels
    values = list(labels)
    if not any(map(match, values)):
        return labels
    order = order_of(values, date_format, column, ways)
    out = [to_iso(v, order) for v in values]
    if not keep_bad and (bad := next((v for v in out if match(v)), None)):
        raise ValueError(f"{column}: {bad!r} is not a date.")
    return out


def read_time(value: Any, column: str = "date") -> pd.Timestamp:
    """One date or time the user entered. ``ValueError`` when it is none, :class:`UnclearDateError` when it can be read two ways."""
    return pd.Timestamp(column_to_iso([value], column=column)[0] if isinstance(value, str) else value)


def snapshot_text(snapshot: Any) -> str:
    """ISO-format a snapshot, handling multi-investment-period tuples."""
    if isinstance(snapshot, tuple) and len(snapshot) == 2:
        _period, timestep = snapshot
        return iso_text(timestep)
    try:
        return pd.Timestamp(snapshot).isoformat()
    except Exception:
        return iso_text(snapshot)
