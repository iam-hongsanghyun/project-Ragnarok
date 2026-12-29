"""Reading what the user typed into the settings of an importer.

An empty field stays empty: the importer runs without it, or refuses it by name (``check``, ``need``). Every value that is there is used as it is, 0 and
negative ones too. What cannot be read is refused by name, so that nothing is replaced without a word.
"""
from __future__ import annotations

import math
from datetime import datetime
from itertools import pairwise
from typing import Any

from .protocol import DatabaseMeta, Filter

#: Whether a source that publishes half hours or quarters is brought to hours.
RESOLUTION_FILTER = Filter(
    id="resolution", label="Time step", kind="select", default="published",
    options=[{"value": "hour", "label": "Hourly mean"}, {"value": "published", "label": "As published (30 or 15 min where the source has it)"}],
)


def empty(filters: dict[str, Any], key: str) -> bool:
    """Whether a field holds nothing."""
    raw = filters.get(key)
    return raw is None or (isinstance(raw, str) and not raw.strip()) or (isinstance(raw, (list, tuple)) and not raw)


def require(meta: DatabaseMeta, filters: dict[str, Any], *keys: str, why: str = "") -> None:
    """Refuse the import when one of these fields is empty: the message names every empty one and where to enter it."""
    name = meta.short_name or meta.name
    labels = {f.id: f"{f.label} ({f.unit})" if f.unit else f.label for f in meta.filters}
    missing = [f"{labels.get(key, key)} [{key}]" for key in keys if empty(filters, key)]
    if missing:
        source = meta.source_label or meta.name
        raise ValueError(
            f"{name}: not given: {'; '.join(missing)}.{f' {why}' if why else ''} "
            f"Enter it in Data import, in the settings of {source} (over MCP: import_dataset, filters)."
        )


def check(meta: DatabaseMeta, filters: dict[str, Any]) -> None:
    """Refuse the import when a field the dataset cannot do without is empty."""
    require(meta, filters, *[f.id for f in meta.filters if f.required])


def need(meta: DatabaseMeta, filters: dict[str, Any], key: str, why: str = "") -> float:
    """The number of a field that has to be given."""
    require(meta, filters, key, why=why)
    return number(filters, key, math.nan)


def stated(filters: dict[str, Any], key: str) -> float | None:
    """The number of a field, ``None`` when it is empty."""
    return None if empty(filters, key) else number(filters, key, math.nan)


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
    """``[(snapshot, value)]`` in order of time: every point as it came, or with ``resolution`` = ``hour`` the mean of each hour.

    Algorithm:
        $$ x_h = \\frac{1}{n_h} \\sum_{t \\in h} x_t $$
        ASCII: x_h = mean of the points t in hour h
    """
    label = "%Y-%m-%dT%H:%M:00" if text(filters, "resolution", "published") == "published" else "%Y-%m-%dT%H:00:00"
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


#: Capacity per carrier of a source that publishes generation and no capacity.
OWN_CAPACITY = Filter(
    id="own_capacity", label="Capacity by carrier (MW)", kind="text", default="", required=True,
    description="Carrier = MW, such as onwind = 14000. The source has generation and no capacity: a carrier without an entry is left out.",
)


def capacities(meta: DatabaseMeta, filters: dict[str, Any], carriers: list[str], published: dict[str, float] | None = None) -> tuple[dict[str, float], list[str]]:
    """``({carrier: MW}, notes)`` for measured generation: what the user states, else what the source publishes; the others are named in the notes.

    Raises:
        ValueError: none of the carriers has a capacity, or a stated one is not above 0.
    """
    own, out = pairs(filters, "own_capacity"), {}
    for carrier in carriers:
        if carrier in own:
            out[carrier] = number(own, carrier, math.nan)
            if not out[carrier] > 0:
                raise ValueError(f"own_capacity: the capacity of {carrier} is above 0 MW, not {out[carrier]:g}.")
        elif (published or {}).get(carrier, 0.0) > 0:
            out[carrier] = (published or {})[carrier]
    without = [c for c in carriers if c not in out]
    if carriers and not out:
        require(meta, {}, "own_capacity", why=f"No capacity is known for {', '.join(without)}, and a profile is generation over capacity.")
    return out, [f"{c}: no capacity is given, so it is left out. State it under Capacity by carrier." for c in without]
