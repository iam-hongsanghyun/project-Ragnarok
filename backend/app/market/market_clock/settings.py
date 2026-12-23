"""How a market run is set: a project setting (``_app_state``), nothing chosen for the user.

===============  ==========================================================================================
``stages``       which of ``LT``, ``PASA``, ``MT``, ``ST`` run, in any combination; not stated = all four
``fromYear``     first year
``toYear``       last year
``days``         of ST. ``all``: every day that has snapshots; ``periods``: the stated periods
``periods``      ``[{from: MM-DD, to: MM-DD, weight}]``: every day from .. to stands for ``weight`` days
``seriesYear``   the year whose snapshots and series every simulated year uses; blank = each year has its own
``policy``       the policy set of ``RAGNAROK_SimPolicies``; blank = none
``seed``         whole number the seed of each step is made from
``actors``       where decisions come from (a name of :mod:`.parts`)
===============  ==========================================================================================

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
#: What the Chain tab shows (``features/run/chain/mode.ts``). It only chooses the screen: both calculations can be started whatever it says.
MODE_KEY = "ragnarok:market:mode"
MODES = ("optimisation", "simulation")
KEYS = ("stages", "fromYear", "toYear", "days", "periods", "seriesYear", "policy", "seed", "actors")
DAYS = ("all", "periods")
#: The stages a user can switch, in the order of a run.
STAGES = ("LT", "PASA", "MT", "ST")
#: Stages in which somebody decides.
DECIDING = ("LT", "MT", "ST")
_DAY = re.compile(r"^\d\d-\d\d$")


class SettingsError(ValueError):
    """A setting has a value it cannot have."""


def mode(state: dict[str, str]) -> str:
    """Optimisation or simulation, from the project's app state; a project that says nothing shows the optimisation."""
    try:
        now = json.loads(state.get(MODE_KEY, "null"))
    except ValueError:
        now = None
    return now if now in MODES else MODES[0]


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


def _stages(value: Any) -> list[str]:
    """The stages that run, each once and in the order of a run. An empty list is kept: no stage is on."""
    if not isinstance(value, (list, tuple)) or any(not isinstance(v, str) for v in value):
        raise SettingsError(f"stages: must be a list of {', '.join(STAGES)}")
    unknown = [v for v in value if v not in STAGES]
    if unknown:
        raise SettingsError(f"stages: {unknown[0]!r} is not one of {', '.join(STAGES)}")
    return [s for s in STAGES if s in value]


def running(settings: dict[str, Any]) -> tuple[str, ...]:
    """The stages of a run. A project or a run that does not say runs all four."""
    return tuple(settings.get("stages", STAGES))


def clean(values: dict[str, Any]) -> dict[str, Any]:
    """The stated settings, checked. A blank one is left out."""
    unknown = sorted(set(values) - set(KEYS))
    if unknown:
        raise SettingsError(f"unknown market setting {', '.join(unknown)}; known: {', '.join(KEYS)}")
    out: dict[str, Any] = {}
    for key, value in values.items():
        if key == "stages" and value is not None:
            out[key] = _stages(value)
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
    stages = running(settings)
    if not stages:
        return [f"stages: none is on; switch on at least one of {', '.join(STAGES)}"]
    needed = [("fromYear", "first year", STAGES), ("toYear", "last year", STAGES), ("days", "which days ST does: all or periods", ("ST",)),
              ("seed", "seed", DECIDING), ("actors", "where the decisions come from", DECIDING)]
    out = [f"{key} is not set ({text})" for key, text, by in needed if key not in settings and set(by) & set(stages)]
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
