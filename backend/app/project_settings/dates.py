"""Snapshot labels written as day/month text, read in the project's date format.

The screen turns such labels into ISO before it sends a model (``app/workbook/workbook.ts``); this is the same rule for
a model that reaches the server another way (an agent's import, a plug-in). Labels that begin with a four-digit year
are plain already and are left as they are, and so is a text that is no calendar date in the chosen order.
"""
from __future__ import annotations

import json
import re
from collections.abc import Iterable
from datetime import datetime
from typing import Any

from . import app_state
from backend.run.scenarios import run_settings

_DATE = re.compile(r"^(\d{1,4})[-/.](\d{1,2})[-/.](\d{1,4})(?:[ T](\d{1,2}):(\d{1,2})(?::(\d{1,2}))?)?$", re.ASCII)


def format_of(state: dict[str, str] | None) -> str:
    """The date format set in ``state`` (``auto`` when none is)."""
    return str(run_settings.read(state).get("dateFormat") or "auto")


def order_of(labels: Iterable[Any], date_format: str = "auto") -> str:
    """The component order of a whole column: the set format, else the order its values prove, else month first."""
    if date_format != "auto":
        return date_format
    found = [m for m in map(_match, labels) if m]
    first_is_day = any(int(m[1]) > 12 for m in found)
    second_is_day = any(int(m[2]) > 12 for m in found)
    return "dmy" if first_is_day and not second_is_day else "mdy"


def to_iso(label: Any, order: str) -> Any:
    """``label`` as ISO text, or unchanged when it is no such date."""
    m = _match(label)
    if m is None:
        return label
    year, month, day = (int(m[order.index(c) + 1]) for c in "ymd")
    try:
        when = datetime(year + 2000 if year < 100 else year, month, day, int(m[4] or 0), int(m[5] or 0), int(m[6] or 0))
    except ValueError:
        return label
    return when.isoformat() if m[4] else when.date().isoformat()


def read_model(model: dict[str, Any], state: dict[str, str] | None) -> dict[str, Any]:
    """``model`` with the ``snapshot`` column of every sheet read in the format of its own settings, else of ``state``."""
    own = model.get(app_state.SHEET)
    own_state = app_state.from_rows(own) if isinstance(own, list) else {}
    fmt = format_of(own_state if "dateFormat" in _settings(own_state) else state)
    out = dict(model)
    for name, rows in model.items():
        if not isinstance(rows, list):
            continue
        labels = [r["snapshot"] for r in rows if isinstance(r, dict) and "snapshot" in r]
        if any(map(_match, labels)):
            order = order_of(labels, fmt)
            out[name] = [{**r, "snapshot": to_iso(r["snapshot"], order)} if isinstance(r, dict) and "snapshot" in r else r for r in rows]
    return out


def read_fragment(fragment: dict[str, Any], state: dict[str, str] | None) -> dict[str, Any]:
    """An importer's fragment (``sheets`` and a list ``snapshots``), read the same way."""
    out = dict(fragment)
    if isinstance(fragment.get("sheets"), dict):
        out["sheets"] = read_model(fragment["sheets"], state)
    if isinstance(fragment.get("snapshots"), list):
        order = order_of(fragment["snapshots"], format_of(state))
        out["snapshots"] = [to_iso(s, order) for s in fragment["snapshots"]]
    return out


def _match(label: Any) -> re.Match[str] | None:
    m = _DATE.match(label.strip()) if isinstance(label, str) else None
    return None if m is None or len(m[1]) == 4 else m


def _settings(state: dict[str, str]) -> dict[str, Any]:
    try:
        value = json.loads(state.get(run_settings.SETTINGS_KEY) or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}
