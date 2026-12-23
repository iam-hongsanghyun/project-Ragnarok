"""How a market run is set: a project setting (``_app_state``), nothing chosen for the user.

===============  ==========================================================================================
``stages``       ``{LT, PASA, MT, ST: off | optimise | simulate}``, in any combination; one not stated = ``simulate``
``fromYear``     first year
``toYear``       last year
``days``         of ST. ``all``: every day that has snapshots; ``periods``: the stated periods
``periods``      ``[{from: MM-DD, to: MM-DD, weight}]``: every day from .. to stands for ``weight`` days
``seriesYear``   the year whose snapshots and series every simulated year uses; blank = each year has its own
``policy``       the policy set of ``RAGNAROK_SimPolicies``; blank = none
``seed``         whole number the seed of each step is made from
``actors``       where decisions come from (a name of :mod:`.parts`)
===============  ==========================================================================================

The clock runs what is ``simulate``. ``optimise`` can be stored and is not connected in a run of the clock yet, which :func:`missing` says.
A run is only asked for what a stage that runs needs: ``days`` and ``periods`` for ST, ``seed`` and ``actors`` for LT, MT and ST.
"""

from __future__ import annotations

import json
import math
import re
from datetime import date
from typing import Any

from ..exchange import is_blank

#: The key in the project's app state (the screen's ``localStorage`` key).
STATE_KEY = "ragnarok:market:settings"
KEYS = ("stages", "fromYear", "toYear", "days", "periods", "seriesYear", "policy", "seed", "actors")
DAYS = ("all", "periods")
#: The stages a user can switch, in the order of a run.
STAGES = ("LT", "PASA", "MT", "ST")
#: How a stage is done.
OFF, OPTIMISE, SIMULATE = WAYS = ("off", "optimise", "simulate")
#: Stages in which somebody decides.
DECIDING = ("LT", "MT", "ST")
_DAY = re.compile(r"^\d\d-\d\d$")


class SettingsError(ValueError):
    """A setting has a value it cannot have."""


def _whole(key: str, value: Any, low: int, high: int | None = None) -> int:
    try:
        out = float(value)
    except (TypeError, ValueError):
        raise SettingsError(f"{key}: {value!r} is not a number") from None
    if not out.is_integer() or out < low or (high is not None and out > high):
        raise SettingsError(f"{key}: {value!r} is not a whole number from {low}" + (f" to {high}" if high is not None else ""))
    return int(out)


def _period(i: int, row: Any) -> dict[str, Any]:
    if not isinstance(row, dict) or set(row) - {"from", "to", "weight"}:
        raise SettingsError(f"periods, row {i}: needs from, to and weight")
    out: dict[str, Any] = {}
    for key in ("from", "to"):
        text = str(row.get(key) or "")
        try:
            if not _DAY.match(text):
                raise ValueError
            date.fromisoformat(f"2032-{text}")  # a leap year: 02-29 is a day
        except ValueError:
            raise SettingsError(f"periods, row {i}: {key} is {text!r}, not a day such as 01-31") from None
        out[key] = text
    if out["to"] < out["from"]:
        raise SettingsError(f"periods, row {i}: to is before from")
    try:
        out["weight"] = float(row.get("weight"))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        raise SettingsError(f"periods, row {i}: weight is blank or not a number") from None
    if not math.isfinite(out["weight"]) or out["weight"] <= 0:
        raise SettingsError(f"periods, row {i}: weight must be above 0")
    return out


def _stages(value: Any) -> dict[str, str]:
    """How each stage is done, in the order of a run. A stage that is not stated is left out."""
    if not isinstance(value, dict):
        raise SettingsError(f"stages: must give each of {', '.join(STAGES)} one of {', '.join(WAYS)}")
    for name, way in value.items():
        if name not in STAGES:
            raise SettingsError(f"stages: {name!r} is not one of {', '.join(STAGES)}")
        if way is not None and way not in WAYS:
            raise SettingsError(f"stages: {name} is {way!r}, not one of {', '.join(WAYS)}")
    return {s: value[s] for s in STAGES if value.get(s) is not None}


def choices(settings: dict[str, Any]) -> dict[str, str]:
    """How each of the four stages is done. A project or a run that does not say simulates it."""
    return {s: SIMULATE for s in STAGES} | settings.get("stages", {})


def running(settings: dict[str, Any]) -> tuple[str, ...]:
    """The stages the clock runs."""
    return tuple(s for s, way in choices(settings).items() if way == SIMULATE)


def changed(settings: dict[str, Any], more: dict[str, Any]) -> dict[str, Any]:
    """Settings with others over them, checked. Of ``stages`` only the stages that are named change; ``null`` removes a setting."""
    if isinstance(more.get("stages"), dict):
        more = more | {"stages": settings.get("stages", {}) | more["stages"]}
    return clean(settings | more)


def clean(values: dict[str, Any]) -> dict[str, Any]:
    """The stated settings, checked. A blank one is left out."""
    unknown = sorted(set(values) - set(KEYS))
    if unknown:
        raise SettingsError(f"unknown market setting {', '.join(unknown)}; known: {', '.join(KEYS)}")
    out: dict[str, Any] = {}
    for key, value in values.items():
        if key == "stages" and value is not None:
            if found := _stages(value):
                out[key] = found
            continue
        if is_blank(value) or value == []:
            continue
        if key in ("fromYear", "toYear", "seriesYear"):
            out[key] = _whole(key, value, 1, 9999)
        elif key == "seed":
            out[key] = _whole(key, value, 0)
        elif key == "days":
            if value not in DAYS:
                raise SettingsError(f"days: {value!r} is not one of {', '.join(DAYS)}")
            out[key] = value
        elif key == "periods":
            if not isinstance(value, list):
                raise SettingsError("periods: must be a list")
            rows = [_period(i, r) for i, r in enumerate(value, start=1)]
            for i, a in enumerate(rows, start=1):
                for j, b in enumerate(rows[i:], start=i + 1):
                    if a["from"] <= b["to"] and b["from"] <= a["to"]:
                        raise SettingsError(f"periods: rows {i} and {j} share days")
            out[key] = rows
        else:
            out[key] = str(value)
    return out


def missing(settings: dict[str, Any]) -> list[str]:
    """What the stages that run need and is not stated."""
    stages, ways = running(settings), choices(settings)
    not_built = [f"stages: {s} is set to {OPTIMISE}, which is not connected yet; choose {SIMULATE} or {OFF}" for s in STAGES if ways[s] == OPTIMISE]
    if not stages:
        return not_built or [f"stages: every stage is off; at least one of {', '.join(STAGES)} must run"]
    needed = [("fromYear", "first year", STAGES), ("toYear", "last year", STAGES), ("days", "which days ST does: all or periods", ("ST",)),
              ("seed", "seed", DECIDING), ("actors", "where the decisions come from", DECIDING)]
    out = [f"{key} is not set ({text})" for key, text, by in needed if key not in settings and set(by) & set(stages)]
    out = not_built + out
    if "ST" in stages and settings.get("days") == "periods" and not settings.get("periods"):
        out.append("periods is not set (days is periods)")
    if "fromYear" in settings and "toYear" in settings and settings["toYear"] < settings["fromYear"]:
        out.append("toYear is before fromYear")
    return out


def stored(state: dict[str, str] | None) -> dict[str, Any]:
    """The settings of the project."""
    raw = (state or {}).get(STATE_KEY)
    if not raw:
        return {}
    try:
        values = json.loads(raw)
    except ValueError:
        raise SettingsError(f"project setting {STATE_KEY} is not JSON") from None
    if not isinstance(values, dict):
        raise SettingsError(f"project setting {STATE_KEY} is not an object")
    return clean(values)
