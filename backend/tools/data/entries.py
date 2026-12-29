"""Reading what the user typed into the settings of an importer.

An empty field takes the default of the importer; every value that is there is used as it is, 0 and negative ones too. What cannot be read is refused by name,
so that nothing is replaced without a word.
"""
from __future__ import annotations

import math
from datetime import datetime
from itertools import pairwise
from typing import Any

from .protocol import Filter

#: Whether a source that publishes half hours or quarters is brought to hours.
RESOLUTION_FILTER = Filter(
    id="resolution", label="Time step", kind="select", default="hour",
    options=[{"value": "hour", "label": "Hourly mean"}, {"value": "published", "label": "As published (30 or 15 min where the source has it)"}],
)


def number(filters: dict[str, Any], key: str, default: float) -> float:
    """The number of a field, ``default`` when it is empty."""
    raw = filters.get(key)
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return default
    try:
        value = float(raw)
    except (TypeError, ValueError):
        value = math.nan
    if not math.isfinite(value):
        raise ValueError(f"{key}: {raw!r} is not a number.")
    return value


def text(filters: dict[str, Any], key: str, default: str = "") -> str:
    """The text of a field without spaces around it, ``default`` when it is empty."""
    raw = filters.get(key)
    return str(raw).strip() if raw is not None and str(raw).strip() else default


def by_step(points: list[tuple[datetime, float]], filters: dict[str, Any]) -> list[tuple[str, float]]:
    """``[(snapshot, value)]`` in order of time: the mean of each hour, or with ``resolution`` = ``published`` every point as it came.

    Algorithm:
        $$ x_h = \\frac{1}{n_h} \\sum_{t \\in h} x_t $$
        ASCII: x_h = mean of the points t in hour h
    """
    label = "%Y-%m-%dT%H:%M:00" if text(filters, "resolution", "hour") == "published" else "%Y-%m-%dT%H:00:00"
    found: dict[str, list[float]] = {}
    for time, value in points:
        found.setdefault(time.strftime(label), []).append(value)
    return [(key, sum(values) / len(values)) for key, values in sorted(found.items())]


def step_note(snapshots: list[str]) -> list[str]:
    """Said when snapshots are closer than an hour: their weightings are set apart from an import."""
    if len(snapshots) < 2:
        return []
    minutes = min((datetime.fromisoformat(b) - datetime.fromisoformat(a)).total_seconds() / 60 for a, b in pairwise(snapshots))
    return [] if minutes >= 60 else [f"The snapshots are {minutes:g} minutes apart: set their weightings to {minutes / 60:g} h."]


def pairs(filters: dict[str, Any], key: str, sign: str = "=") -> dict[str, str]:
    """``{left: right}`` of a field such as ``petcoke = oil, tidal = marine``; pairs stand between commas, semicolons or lines."""
    out: dict[str, str] = {}
    for part in text(filters, key).replace(";", ",").replace("\n", ",").split(","):
        if not part.strip():
            continue
        left, found, right = part.partition(sign)
        if not found or not left.strip() or not right.strip():
            raise ValueError(f"{key}: {part.strip()!r} is not of the form 'name {sign} value'.")
        out[left.strip()] = right.strip()
    return out
