"""How a market run is set: a project setting (``_app_state``), nothing chosen for the user.

===============  ==========================================================================================
``stages``       ``{LT, PASA, MT, ST: off | optimise | simulate}``, in any combination; one not stated = ``simulate``
``order``        ``loop``: LT, PASA, MT and ST of a time before the next LT, which sees their results; ``once``: LT of all years first, then
                 the later stages with what it decided. Not stated = ``loop``
``timing``       ``{stage: {every, ahead, hours}}``: how often a stage decides, how far it looks beyond that, both in years (LT), months
                 (PASA, MT) or days (ST), and the length of its time steps in hours. See :data:`EVERY` for what is not stated
``ltPlan``       of an optimised LT. ``yearly``: solved at every LT with what is known then; ``whole``: all years solved together in the first one, and
                 carried out year by year. Not stated = ``whole`` with ``order`` = ``once``, else ``yearly``
``years``        ``[{year, standsFor}]``: with LT less often than every year, the years from one LT to the next that the later stages run,
                 counted from 1, and how many years each stands for. Not stated = all of them
``fromYear``     first year
``toYear``       last year
``days``         of ST. ``all``: every day that has snapshots; ``periods``: the stated periods
``periods``      ``[{from: MM-DD, to: MM-DD, weight}]``: every day from .. to stands for ``weight`` days
``seriesYear``   the year whose snapshots and series every simulated year uses; blank = each year has its own
``policy``       the policy set of ``RAGNAROK_SimPolicies``; blank = none
``policies``     two or more sets to compare in the place of ``policy``, each in a run of its own; ``""`` = no policy
``seed``         whole number the seed of each step is made from
``actors``       where decisions come from (a name of :mod:`.parts`)
===============  ==========================================================================================

The clock runs every stage that is not off. An optimised one is solved for the least cost of the whole system (:mod:`..market_optimise`) and asks nobody.
A run is only asked for what a stage that runs needs: ``days`` and ``periods`` for ST, ``seed`` and ``actors`` for a simulated LT, MT or ST.
"""

from __future__ import annotations

import calendar
import json
import math
import re
from datetime import date
from typing import Any

from backend.app.hook_registry.table import use

is_blank = use("exchange.is_blank")

#: The key in the project's app state (the screen's ``localStorage`` key).
STATE_KEY = "ragnarok:market:settings"
KEYS = ("stages", "order", "ltPlan", "timing", "years", "fromYear", "toYear", "days", "periods", "seriesYear", "policy", "policies", "seed", "actors")
DAYS = ("all", "periods")
#: The stages a user can switch, in the order of a run.
STAGES = ("LT", "PASA", "MT", "ST")
#: How a stage is done.
OFF, OPTIMISE, SIMULATE = WAYS = ("off", "optimise", "simulate")
LOOP, ONCE = ORDERS = ("loop", "once")
#: How an optimised LT looks at the years.
YEARLY, WHOLE = LT_PLANS = ("yearly", "whole")
#: What ``every`` and ``ahead`` of a stage count, and the most it can be: the steps of a year lie within the year.
UNITS = {"LT": "years", "PASA": "months", "MT": "months", "ST": "days"}
_MOST = {"PASA": 12, "MT": 12, "ST": 366}
#: How often a stage decides when it is not stated. PASA has an interval of its own only where neither LT nor MT runs.
EVERY = {"LT": 1, "PASA": 12, "MT": 1, "ST": 1}
#: Stages in which somebody decides when they are simulated.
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
    """The stages the clock runs, optimised or simulated."""
    return tuple(s for s, way in choices(settings).items() if way != OFF)


def optimised(settings: dict[str, Any]) -> tuple[str, ...]:
    """The stages that are solved for the least cost of the whole system."""
    return tuple(s for s, way in choices(settings).items() if way == OPTIMISE)


def simulated(settings: dict[str, Any]) -> tuple[str, ...]:
    """The stages in which companies decide, and a PASA that only looks."""
    return tuple(s for s, way in choices(settings).items() if way == SIMULATE)


def deciding(settings: dict[str, Any]) -> tuple[str, ...]:
    """The stages in which somebody is asked."""
    return tuple(s for s in simulated(settings) if s in DECIDING)


def lt_plan(settings: dict[str, Any]) -> str:
    """How an optimised LT looks at the years, one of :data:`LT_PLANS`."""
    return settings.get("ltPlan", WHOLE if settings.get("order") == ONCE else YEARLY)


def _timing(value: Any) -> dict[str, dict[str, Any]]:
    """What is stated of each stage, in the order of a run."""
    if not isinstance(value, dict) or any(v is not None and not isinstance(v, dict) for v in value.values()):
        raise SettingsError("timing: must give a stage its every, ahead and hours")
    if unknown := [s for s in value if s not in STAGES]:
        raise SettingsError(f"timing: {unknown[0]!r} is not one of {', '.join(STAGES)}")
    out: dict[str, dict[str, Any]] = {}
    for stage in (s for s in STAGES if value.get(s)):
        own: dict[str, Any] = {}
        for key, v in value[stage].items():
            where = f"timing of {stage}, {key}"
            if key not in ("every", "ahead", "hours"):
                raise SettingsError(f"{where}: not one of every, ahead, hours")
            if is_blank(v):
                continue
            if key == "hours":
                own[key] = _hours(where, v)
            elif key == "every":
                own[key] = _whole(where, v, 1)
                if own[key] > _MOST.get(stage, own[key]):
                    raise SettingsError(f"{where}: {own[key]} {UNITS[stage]} is more than a year. The steps of {stage} lie within a year; {_MOST[stage]} is the whole year")
            elif ahead := _whole(where, v, 0):
                own[key] = ahead
        if own:
            out[stage] = own
    return out


def _hours(where: str, value: Any) -> float:
    try:
        hours = float(value)
    except (TypeError, ValueError):
        raise SettingsError(f"{where}: {value!r} is not a number") from None
    if not math.isfinite(hours) or hours <= 0 or abs(24 / hours - round(24 / hours)) > 1e-9:
        raise SettingsError(f"{where}: {value!r} h does not divide the 24 h of a day, and every step of a run has whole days")
    return hours


def _run_years(value: Any) -> list[dict[str, int]]:
    if not isinstance(value, list) or any(not isinstance(r, dict) or set(r) - {"year", "standsFor"} for r in value):
        raise SettingsError("years: must be a list of rows with year and standsFor")
    rows = [{k: _whole(f"years, row {i}, {k}", r.get(k), 1) for k in ("year", "standsFor")} for i, r in enumerate(value, start=1)]
    return sorted(rows, key=lambda r: r["year"])


def every(settings: dict[str, Any], stage: str) -> int:
    """How often a stage decides, in :data:`UNITS`."""
    return settings.get("timing", {}).get(stage, {}).get("every", EVERY[stage])


def ahead(settings: dict[str, Any], stage: str) -> int:
    """How far a stage looks beyond the time it decides for, in :data:`UNITS`."""
    return settings.get("timing", {}).get(stage, {}).get("ahead", 0)


def step_hours(settings: dict[str, Any], stage: str) -> float | None:
    """Length of the time steps of a stage (h). ``None``: the snapshots of the project."""
    return settings.get("timing", {}).get(stage, {}).get("hours")


def is_once(settings: dict[str, Any]) -> bool:
    """Whether LT decides all years before the later stages run."""
    return settings.get("order") == ONCE and "LT" in running(settings)


def pasa_alone(settings: dict[str, Any]) -> bool:
    """Whether PASA has steps at an interval of its own: where LT or MT runs it looks at the end of theirs, and an optimised one always takes a whole year."""
    stages = running(settings)
    return "PASA" in simulated(settings) and not {"LT", "MT"} & set(stages)


def lt_year(settings: dict[str, Any], year: int) -> int:
    """Which year it is since the last LT, from 1. Without LT every year is the first."""
    return 1 + (year - settings["fromYear"]) % every(settings, "LT") if "LT" in running(settings) else 1


def stand_in(settings: dict[str, Any], year: int) -> int | None:
    """The year that is run in the place of ``year``; ``None`` when it is run itself."""
    at = lt_year(settings, year)
    if every(settings, "LT") == 1 or not settings.get("years"):
        return None
    of = max((r["year"] for r in settings["years"] if r["year"] <= at), default=at)
    return None if of == at else year - at + of


def period(settings: dict[str, Any]) -> tuple[int, str]:
    """How long one round of the loop is: the interval of LT, without LT the longest of the stages that run."""
    if running(settings) == ("PASA",) and not pasa_alone(settings):
        return EVERY["PASA"], UNITS["PASA"]
    stage = next((s for s in running(settings) if s != "PASA" or pasa_alone(settings)), "LT")
    return every(settings, stage), UNITS[stage]


def _nested(settings: dict[str, Any]) -> list[str]:
    """Stages that decide more often than one below them, and years that do not fill the time from one LT to the next."""
    stages, out = running(settings), []
    above = "MT" if "MT" in stages else "PASA" if pasa_alone(settings) else None
    if above and "ST" in stages:
        months, days = every(settings, above), every(settings, "ST")
        lengths = [calendar.monthrange(2032, m)[1] for m in range(1, 13)]
        most = max(sum(lengths[k:k + months]) for k in range(0, 12, months))
        if days > most:
            out.append(f"timing: {above} decides every {months} months, which is at most {most} days, and ST every {days} days; a stage above must not decide more often "
                       "than one below it")
    rows, whole = settings.get("years"), every(settings, "LT")
    if rows and "LT" in stages and whole > 1:
        at = 1
        for r in rows:
            if r["year"] != at:
                out.append(f"years: year {at} must be run, and year {r['year']} is stated. A year stands for itself and for those after it, because a later year is not "
                           "known yet")
                return out
            at += r["standsFor"]
        if at != whole + 1:
            out.append(f"years: they stand for {at - 1} years, and LT decides every {whole}")
    return out


def changed(settings: dict[str, Any], more: dict[str, Any]) -> dict[str, Any]:
    """Settings with others over them, checked. Of ``stages`` only the stages that are named change, of ``timing`` only the values; ``null`` removes one.
    ``policy`` and ``policies`` take each other's place."""
    for key, other in (("policy", "policies"), ("policies", "policy")):
        if key in more and other not in more:
            more = more | {other: None}
    if isinstance(more.get("timing"), dict):
        old = settings.get("timing", {})
        more = more | {"timing": old | {s: (old.get(s, {}) | v if isinstance(v, dict) else v) for s, v in more["timing"].items()}}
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
        if is_blank(value) or value == [] or value == {}:
            continue
        if key == "timing":
            if timing := _timing(value):
                out[key] = timing
            continue
        if key in ("fromYear", "toYear", "seriesYear"):
            out[key] = _whole(key, value, 1, 9999)
        elif key == "seed":
            out[key] = _whole(key, value, 0)
        elif key == "years":
            out[key] = _run_years(value)
        elif key == "policies":
            out[key] = _policies(value)
        elif key == "order":
            if value not in ORDERS:
                raise SettingsError(f"order: {value!r} is not one of {', '.join(ORDERS)}")
            out[key] = value
        elif key == "ltPlan":
            if value not in LT_PLANS:
                raise SettingsError(f"ltPlan: {value!r} is not one of {', '.join(LT_PLANS)}")
            out[key] = value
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
    if "policies" in out and "policy" in out:
        raise SettingsError("policy and policies: state one of them")
    if len(out.get("policies", [])) == 1:
        [only] = out.pop("policies")
        out |= {"policy": only} if only else {}
    return out


def _policies(value: Any) -> list[str]:
    if not isinstance(value, list):
        raise SettingsError("policies: must be a list of names, '' for no policy")
    names = ["" if is_blank(v) else str(v) for v in value]
    if twice := [n for n in names if names.count(n) > 1]:
        raise SettingsError(f"policies: {twice[0] or 'no policy'} is named twice")
    return names


def one_each(settings: dict[str, Any]) -> list[dict[str, Any]]:
    """The settings of each run a start makes: one for every policy set of ``policies``."""
    if "policies" not in settings:
        return [settings]
    rest = {k: v for k, v in settings.items() if k != "policies"}
    return [rest | ({"policy": name} if name else {}) for name in settings["policies"]]


def missing(settings: dict[str, Any]) -> list[str]:
    """What the stages that run need and is not stated."""
    stages, asked = running(settings), deciding(settings)
    if not stages:
        return [f"stages: every stage is off; at least one of {', '.join(STAGES)} must run"]
    needed = [("fromYear", "first year", stages), ("toYear", "last year", stages), ("days", "which days ST does: all or periods", "ST" in stages),
              ("seed", "seed", asked), ("actors", "where the decisions come from", asked)]
    out = [f"{key} is not set ({text})" for key, text, by in needed if by and key not in settings]
    if "ST" in stages and settings.get("days") == "periods" and not settings.get("periods"):
        out.append("periods is not set (days is periods)")
    if "fromYear" in settings and "toYear" in settings and settings["toYear"] < settings["fromYear"]:
        out.append("toYear is before fromYear")
    return out + _nested(settings)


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
