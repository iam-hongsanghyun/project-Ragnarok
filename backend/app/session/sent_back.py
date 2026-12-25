"""Sheets a client read and sends back: what only changed its form on the way is put back as it is stored.

JSON has no infinity and no NaN, so an answer shows both as ``null``; the screen writes every snapshot as an ISO time and has an empty list for each
sheet it knows. Written as they come, an unlimited ``p_nom_max`` would be lost and labels would differ from those of the series.
"""
from __future__ import annotations

import math
from collections.abc import Callable
from datetime import datetime
from typing import Any

Row = dict[str, Any]
SNAPSHOT = "snapshot"
#: Run settings that the screen writes as a row of defaults when it opens a project without them.
MADE_BY_SCREEN = ("RAGNAROK_Pathway", "RAGNAROK_Rolling", "RAGNAROK_Sampling", "RAGNAROK_Scenarios")


def _time(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None


def _cell(column: str, sent: Any, stored: Any) -> Any:
    if sent is None and isinstance(stored, float) and not math.isfinite(stored):
        return stored
    if column == SNAPSHOT and sent != stored and (time := _time(sent)) is not None and time == _time(stored):
        return stored
    return sent


def _by_name(rows: list[Row]) -> dict[Any, Row] | None:
    """The rows by name; None where a name is missing or stands twice."""
    found = {r["name"]: r for r in rows if r.get("name") not in (None, "")}
    return found if len(found) == len(rows) else None


def _rows(sent: list[Row], stored: list[Row]) -> list[Row]:
    if not all(isinstance(r, dict) for r in sent):
        return sent
    named = _by_name(stored) if _by_name(sent) is not None else None
    if named is None and len(sent) != len(stored):
        return sent  # nothing tells which row is which
    before = [named.get(r["name"], {}) for r in sent] if named is not None else stored
    return [{c: _cell(c, v, old.get(c)) for c, v in row.items()} for row, old in zip(sent, before, strict=True)]


def as_stored(model: dict[str, list[Row]], read: Callable[[str], list[Row] | None]) -> dict[str, list[Row]]:
    """``model`` with the stored form of every value that is the same one.

    Args:
        model: The sheets as a client sent them.
        read: The rows of a sheet as stored; None where the session has no such sheet.

    Returns:
        The sheets to write. An empty sheet that the session does not have is left out.
    """
    out: dict[str, list[Row]] = {}
    for sheet, rows in model.items():
        stored = read(sheet)
        if isinstance(rows, list):
            if not rows and stored is None:
                continue
            rows = _rows(rows, stored) if stored else rows
        out[sheet] = rows
    return out
