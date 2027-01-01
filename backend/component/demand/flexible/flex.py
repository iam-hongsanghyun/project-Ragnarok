"""Flexible demand: the common format of one resource, read from the project and checked.

A resource is a row of ``RAGNAROK_FlexDemand``; its power limits may vary by hour in ``RAGNAROK_FlexDemandMin`` /
``RAGNAROK_FlexDemandMax`` (one column per resource, MW). The old demand-response settings are read into the same record
(:mod:`.shift`), and :mod:`.flex_network` turns records into PyPSA components. Fields, units and what stops a run:
``docs/flexible-demand.md``; equations: ``docs/ALGORITHM.md``.

This file knows the sheets only. What needs the network (demand, snapshots of the run) is checked in :mod:`.flex_network`.
Every problem raises ``ValueError`` naming the resource; no row is passed over.
"""
from __future__ import annotations

import math
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from backend.app.hook_registry.table import use

parse_snapshot_labels = use("network_engine.parse_snapshot_labels")

Model = dict[str, Any]

SHEET = "RAGNAROK_FlexDemand"
SHEET_MIN = "RAGNAROK_FlexDemandMin"
SHEET_MAX = "RAGNAROK_FlexDemandMax"

SHIFT, REDUCE, SERVE, SITE = "shift", "reduce", "serve", "site"
KINDS = (SHIFT, REDUCE, SERVE, SITE)

TEXT_COLUMNS = ("name", "kind", "load", "bus", "per", "start", "end", "levels")
NUMBER_COLUMNS = ("p_min_mw", "p_max_mw", "energy_mwh", "ramp_mw_per_h", "cost", "factor", "max_calls", "min_call_h", "max_call_h", "rest_h")
COLUMNS = ("name", "kind", "load", "bus", "p_min_mw", "p_max_mw", "energy_mwh", "per", "start", "end", "ramp_mw_per_h", "cost", "factor",
           "max_calls", "min_call_h", "max_call_h", "rest_h", "levels")
#: Columns that limit the calls of a ``reduce`` resource. One of them set makes its reduction come in calls (:mod:`.flex_calls`).
CALL_COLUMNS = ("max_calls", "min_call_h", "max_call_h", "rest_h", "levels")

#: Periods of the calendar that ``per`` can name; any other length is given in hours, as ``36h``.
CALENDAR = ("day", "week", "month", "year")

#: (investment period or None, snapshot) -> MW
HourValues = dict[tuple[int | None, Any], float]


@dataclass(frozen=True)
class FlexResource:
    """One flexible demand resource. Power in MW, energy in MWh, ramp in MW/h, cost in currency/MWh; ``None`` = not stated.

    What the power, the energy and the cost belong to depends on ``kind`` (``docs/flexible-demand.md`` section 2).
    """

    name: str
    kind: str
    load: str = ""
    bus: str = ""
    p_min_mw: float | None = None
    p_max_mw: float | None = None
    energy_mwh: float | None = None
    per: str = ""
    start: str = ""
    end: str = ""
    ramp_mw_per_h: float | None = None
    cost: float | None = None
    factor: float | None = None
    max_calls: float | None = None
    min_call_h: float | None = None
    max_call_h: float | None = None
    rest_h: float | None = None
    levels: str = ""
    p_min_by_hour: HourValues = field(default_factory=dict, compare=False)
    p_max_by_hour: HourValues = field(default_factory=dict, compare=False)

    @property
    def in_calls(self) -> bool:
        """The reduction comes in calls: it is 0, or at least the lower limit or a level."""
        return any(getattr(self, c) not in (None, "") for c in CALL_COLUMNS)

    @property
    def place(self) -> str:
        """The load or bus it belongs to."""
        return self.bus if self.kind in (SERVE, SITE) else self.load


def blank(value: Any) -> bool:
    return value is None or (isinstance(value, float) and math.isnan(value)) or (isinstance(value, str) and not value.strip())


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def _rows(model: Model | None, sheet: str) -> list[dict[str, Any]]:
    rows = (model or {}).get(sheet) or []
    for i, r in enumerate(rows):
        if not isinstance(r, dict):
            raise ValueError(f"{sheet}: row {i + 1} cannot be read.")
    return [r for r in rows if any(not blank(v) for v in r.values())]


def instant(label: Any) -> Any:
    """A snapshot label as a comparable key: a Timestamp, or its text on an axis without dates."""
    try:
        return parse_snapshot_labels([str(label).strip()])[0]
    except (ValueError, TypeError):
        return str(label).strip()


def level_values(levels: str) -> list[tuple[float, bool]]:
    """``"10, 20"`` or ``"10%, 20%"`` as ``[(value, is a share of the load)]``. Raises ``ValueError`` on anything else."""
    out = []
    for part in re.split(r"[,;\s]+", levels.strip().replace(" %", "%")):
        value = _number(part.removesuffix("%"))
        if value is None or value <= 0 or (part.endswith("%") and value > 100):
            raise ValueError(f"levels {levels!r}: {part!r} is not a number of MW above 0, or a share of the load such as 20%.")
        out.append((value / 100 if part.endswith("%") else value, part.endswith("%")))
    return out


def per_hours(per: str) -> float | None:
    """Length in hours of a ``per`` that is not a calendar period (``36h``). ``None`` when it cannot be read."""
    hours = _number(per[:-1]) if per.endswith("h") else None
    return hours if hours and hours > 0 else None


_DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def calendar_of(per: str) -> tuple[str, int, int] | None:
    """``(period, month, day)`` of a ``per`` of the calendar; ``None`` when it is none.

    ``day``, ``week``, ``month``, ``year``, or with another first day: ``week@thu``, ``month@15`` (1 to 28), ``year@04-01`` (a fiscal or contract
    year). For a week ``day`` is the weekday, Monday 0."""
    name, at, first = per.partition("@")
    if name not in CALENDAR or (at and not first):
        return None
    if not first:
        return name, 1, 0 if name == "week" else 1
    if name == "week" and first[:3] in _DAYS:
        return name, 1, _DAYS.index(first[:3])
    if name == "month" and first.isdigit() and 1 <= int(first) <= 28:
        return name, 1, int(first)
    if name == "year" and re.fullmatch(r"\d{1,2}-\d{1,2}", first):
        month, day = map(int, first.split("-"))
        if 1 <= month <= 12 and 1 <= day <= pd.Period(year=2001, month=month, freq="M").days_in_month:
            return name, month, day
    return None


def _by_hour(model: Model | None, sheet: str) -> dict[str, HourValues]:
    """A series sheet as ``{resource: {(period or None, snapshot): MW}}``. Blank cells are left out."""
    out: dict[str, HourValues] = {}
    seen: set[tuple[int | None, Any]] = set()
    for i, r in enumerate(_rows(model, sheet)):
        if blank(r.get("snapshot")):
            raise ValueError(f"{sheet}: row {i + 1} has no snapshot.")
        stated = r.get("period")
        period = None if blank(stated) else _number(stated)
        if period is None and not blank(stated):
            raise ValueError(f"{sheet}: period {stated!r} in row {i + 1} is not a number.")
        key = (None if period is None else int(period), instant(r["snapshot"]))
        if key in seen:
            raise ValueError(f"{sheet}: snapshot {r['snapshot']} is stated twice.")
        seen.add(key)
        for column, value in r.items():
            if column in ("snapshot", "period"):
                continue
            values = out.setdefault(str(column), {})
            if blank(value):
                continue
            mw = _number(value)
            if mw is None:
                raise ValueError(f"{sheet}: the value of {column!r} at {r['snapshot']} is not a number ({value!r}).")
            values[key] = mw
    return out


def check(r: FlexResource) -> None:
    """The rules one record must meet by itself. Raises ``ValueError``."""
    who = f"Flexible demand {r.name!r}"
    if r.kind not in KINDS:
        raise ValueError(f"{who}: kind {r.kind!r} is not one of {', '.join(KINDS)}.")
    needed, other = ("bus", "load") if r.kind == SERVE else ("load", "bus")
    if r.kind == SITE and not (r.load and r.bus):
        raise ValueError(f"{who}: a site needs the column load (the load or the serve resource it draws for) and the column bus (where it draws).")
    if not getattr(r, needed):
        raise ValueError(f"{who}: a {r.kind} resource needs the column {needed}.")
    if r.kind != SITE and getattr(r, other):
        raise ValueError(f"{who}: a {r.kind} resource belongs to a {needed}; clear the column {other} ({getattr(r, other)!r}).")
    for column in NUMBER_COLUMNS:
        value = getattr(r, column)
        if value is not None and value < 0:
            raise ValueError(f"{who}: {column} is below 0 ({value:g}).")
    for values, column in ((r.p_min_by_hour, SHEET_MIN), (r.p_max_by_hour, SHEET_MAX)):
        if low := next(((k, v) for k, v in values.items() if v < 0), None):
            raise ValueError(f"{who}: {column} is below 0 at {low[0][1]} ({low[1]:g}).")
    if r.p_max_mw is None and not r.p_max_by_hour and not r.levels:
        raise ValueError(f"{who}: the upper power limit p_max_mw is needed, as a number or as a column of {SHEET_MAX}.")
    if r.p_min_mw is not None and r.p_max_mw is not None and not r.p_min_by_hour and not r.p_max_by_hour and r.p_min_mw > r.p_max_mw:
        raise ValueError(f"{who}: the lower limit ({r.p_min_mw:g} MW) is above the upper limit ({r.p_max_mw:g} MW).")
    if r.kind == SITE and (r.energy_mwh is not None or r.per):
        raise ValueError(f"{who}: energy_mwh and per belong to the demand and not to a site. Put them in the shift, reduce or serve row of {r.load!r}.")
    if r.kind != SITE and r.factor is not None:
        raise ValueError(f"{who}: factor belongs to a site (MWh drawn there per MWh served); clear it for a {r.kind} resource.")
    if r.factor == 0:
        raise ValueError(f"{who}: factor is 0. It is the MWh drawn per MWh served: 1 without loss, 1.2 for a fifth more.")
    if r.kind in (SHIFT, SERVE) and not r.energy_mwh:
        meaning = "how much energy can be ahead or behind" if r.kind == SHIFT else "how much energy the work needs"
        raise ValueError(f"{who}: energy_mwh above 0 is needed ({meaning}).")
    if r.kind == REDUCE and r.cost is None:
        raise ValueError(f"{who}: cost is needed, per MWh reduced (0 is allowed).")
    if r.per and calendar_of(r.per) is None and per_hours(r.per) is None:
        raise ValueError(f"{who}: per {r.per!r} is not {', '.join(CALENDAR)} or a number of hours such as 36h. "
                         "A period may start on another day: week@thu, month@15 (1 to 28), year@04-01.")
    if r.per and r.energy_mwh is None and r.max_calls is None:
        raise ValueError(f"{who}: per {r.per} needs energy_mwh, the energy of each period, or for a reduction max_calls.")
    if r.in_calls:
        _check_calls(r, who)
    if r.ramp_mw_per_h == 0:
        raise ValueError(f"{who}: ramp_mw_per_h is 0, so the power could never change. Leave it blank for no limit.")
    if r.start and r.end:
        first, last = instant(r.start), instant(r.end)
        if type(first) is type(last) and isinstance(first, pd.Timestamp) and first > last:
            raise ValueError(f"{who}: the window ends ({r.end}) before it starts ({r.start}).")


def _check_calls(r: FlexResource, who: str) -> None:
    if r.kind != REDUCE:
        stated = ", ".join(c for c in CALL_COLUMNS if getattr(r, c) not in (None, ""))
        raise ValueError(f"{who}: {stated} limit the calls of a reduction; clear them for a {r.kind} resource.")
    if r.max_calls is not None and (r.max_calls < 1 or r.max_calls != int(r.max_calls)):
        raise ValueError(f"{who}: max_calls is not a whole number of 1 or more ({r.max_calls:g}).")
    if r.max_call_h == 0:
        raise ValueError(f"{who}: max_call_h is 0, so no call could last. Leave it blank for no limit.")
    if r.min_call_h is not None and r.max_call_h is not None and r.min_call_h > r.max_call_h:
        raise ValueError(f"{who}: the shortest call ({r.min_call_h:g} h) is longer than the longest ({r.max_call_h:g} h).")
    if r.levels:
        try:
            levels = level_values(r.levels)
        except ValueError as exc:
            raise ValueError(f"{who}: {exc}") from exc
        if r.p_max_mw is not None and not r.p_max_by_hour and (high := max((v for v, share in levels if not share), default=0.0)) > r.p_max_mw:
            raise ValueError(f"{who}: the level {high:g} MW is above the upper limit ({r.p_max_mw:g} MW).")
    elif not r.p_min_mw and not r.p_min_by_hour:
        raise ValueError(f"{who}: limits on calls need p_min_mw above 0, the least that is reduced while a call lasts, or levels. "
                         "Without it an hour with no reduction could count as a call.")


def parse_row(row: dict[str, Any], where: str, by_hour: tuple[dict[str, HourValues], dict[str, HourValues]] = ({}, {})) -> FlexResource:
    """One row of the sheet as a checked record. ``where`` names the row in an error."""
    unknown = [str(k) for k, v in row.items() if k not in COLUMNS and not blank(v)]
    if unknown:
        raise ValueError(f"{where}: unknown column(s) {', '.join(unknown)}. The columns are {', '.join(COLUMNS)}.")
    text = {c: "" if blank(row.get(c)) else str(row[c]).strip() for c in TEXT_COLUMNS}
    if not text["name"]:
        raise ValueError(f"{where} has no name.")
    if text["name"] in ("snapshot", "period"):
        raise ValueError(f"{where}: the name {text['name']!r} is taken by a column of the hourly sheets.")
    numbers: dict[str, float | None] = {}
    for c in NUMBER_COLUMNS:
        numbers[c] = None if blank(row.get(c)) else _number(row[c])
        if numbers[c] is None and not blank(row.get(c)):
            raise ValueError(f"Flexible demand {text['name']!r}: {c} is not a number ({row[c]!r}).")
    lows, highs = by_hour
    out = FlexResource(**{**text, "kind": text["kind"].lower(), "per": text["per"].lower()}, **numbers,
                       p_min_by_hour=lows.get(text["name"], {}), p_max_by_hour=highs.get(text["name"], {}))
    check(out)
    return out


def has_resources(model: Model | None) -> bool:
    return any((model or {}).get(s) for s in (SHEET, SHEET_MIN, SHEET_MAX))


def read(model: Model | None) -> list[FlexResource]:
    """Every resource of the project. Raises ``ValueError`` on the first row or column that cannot be used."""
    by_hour = (_by_hour(model, SHEET_MIN), _by_hour(model, SHEET_MAX))
    out: list[FlexResource] = []
    names: set[str] = set()
    for i, row in enumerate(_rows(model, SHEET)):
        r = parse_row(row, f"{SHEET}: row {i + 1}", by_hour)
        if r.name in names:
            raise ValueError(f"{SHEET}: the name {r.name!r} is used twice.")
        names.add(r.name)
        out.append(r)
    for sheet, columns in zip((SHEET_MIN, SHEET_MAX), by_hour):
        if stray := sorted(set(columns) - names):
            raise ValueError(f"{sheet}: column(s) {', '.join(stray)} name no resource of {SHEET}.")
    moved: dict[str, str] = {}
    for r in out:
        if r.kind == SHIFT:
            if r.load in moved:
                raise ValueError(f"Flexible demand {r.name!r}: the load {r.load!r} already moves by {moved[r.load]!r}. One load can have one shift resource.")
            moved[r.load] = r.name
    _check_dates(out, model)
    return out


def _check_dates(resources: list[FlexResource], model: Model | None) -> None:
    """On a model with dated snapshots a window starts and ends at a date. Raises ``ValueError``."""
    first = next((row.get("snapshot") or row.get("name") for row in (model or {}).get("snapshots") or [] if isinstance(row, dict)), None)
    if first is None or not isinstance(instant(first), pd.Timestamp):
        return
    for r in resources:
        for column in ("start", "end"):
            label = getattr(r, column)
            if label and not isinstance(instant(label), pd.Timestamp):
                raise ValueError(f"Flexible demand {r.name!r}: {column} {label!r} is not a date and time.")


def check_places(resources: Iterable[FlexResource], loads: Iterable[str], buses: Iterable[str]) -> None:
    """Every resource names a load or bus that exists, and a site a load or ``serve`` resource. Raises ``ValueError``."""
    resources = list(resources)
    known = {"load": set(map(str, loads)), "bus": set(map(str, buses))}
    work = {r.name for r in resources if r.kind == SERVE}
    for r in resources:
        if r.kind == SITE:
            if r.load in known["load"] and r.load in work:
                raise ValueError(f"Flexible demand {r.name!r}: {r.load!r} is a load and also a serve resource, so the site cannot tell which it draws for. Rename the resource.")
            if r.load not in known["load"] | work:
                raise ValueError(f"Flexible demand {r.name!r}: {r.load!r} is neither a load of the model nor a serve resource.")
            if r.bus not in known["bus"]:
                raise ValueError(f"Flexible demand {r.name!r}: the bus {r.bus!r} is not in the model.")
            continue
        what = "bus" if r.kind == SERVE else "load"
        if r.place not in known[what]:
            raise ValueError(f"Flexible demand {r.name!r}: the {what} {r.place!r} is not in the model.")


# ── edits of the sheets ─────────────────────────────────────────────────────────────

def _series_rows(model: Model, sheet: str, name: str, values: list[Any] | None) -> list[dict[str, Any]] | None:
    """The rows of a series sheet with the column ``name`` replaced (``values`` in snapshot order) or, for ``[]``, removed.

    ``None`` leaves the column as it is and returns ``None``.
    """
    if values is None:
        return None
    rows = [{k: v for k, v in r.items() if k != name} for r in _rows(model, sheet)]
    if values:
        axis = [r for r in model.get("snapshots") or [] if isinstance(r, dict) and not blank(r.get("snapshot"))]
        if len(values) != len(axis):
            raise ValueError(f"Flexible demand {name!r}: {len(values)} hourly values for {len(axis)} snapshots. Give one per snapshot, in order.")

        def key(r: dict[str, Any]) -> tuple[Any, Any]:
            return (None if blank(r.get("period")) else int(float(r["period"])), instant(r["snapshot"]))

        old = {key(r): r for r in rows}
        rows = [{**{k: a[k] for k in ("period", "snapshot") if not blank(a.get(k))}, **(old.get(key(a)) or old.get((None, key(a)[1])) or {}), name: v}
                for a, v in zip(axis, values)]
    return rows if any(set(r) - {"snapshot", "period"} for r in rows) else []


def with_resource(model: Model, row: dict[str, Any], p_min: list[Any] | None = None, p_max: list[Any] | None = None) -> dict[str, list[dict[str, Any]]]:
    """The sheets that change when ``row`` is added, or replaces the resource of the same name.

    ``p_min`` / ``p_max``: MW by hour, one per snapshot in order; ``[]`` removes the hourly limit, ``None`` keeps it.
    The result is checked as a run would check it. Raises ``ValueError``.
    """
    name = "" if blank(row.get("name")) else str(row["name"]).strip()
    clean = {k: (v.strip() if isinstance(v, str) else v) for k, v in row.items() if not blank(v)}
    old = _rows(model, SHEET)
    at = next((i for i, r in enumerate(old) if str(r.get("name", "")).strip() == name), len(old))
    out = {SHEET: [*old[:at], clean, *old[at + 1:]]}
    for sheet, values in ((SHEET_MIN, p_min), (SHEET_MAX, p_max)):
        if (rows := _series_rows(model, sheet, name, values)) is not None:
            out[sheet] = rows
    after = {**model, **out}
    check_places(read(after), _names(model, "loads"), _names(model, "buses"))
    return out


def without_resource(model: Model, name: str) -> dict[str, list[dict[str, Any]]]:
    """The sheets that change when the resource ``name`` is removed. Raises ``ValueError`` for an unknown name."""
    rows = _rows(model, SHEET)
    left = [r for r in rows if str(r.get("name", "")).strip() != name.strip()]
    if len(left) == len(rows):
        raise ValueError(f"No flexible demand resource is called {name!r}. The project has: {', '.join(str(r.get('name')) for r in rows) or 'none'}.")
    out = {SHEET: left}
    for sheet in (SHEET_MIN, SHEET_MAX):
        if any(name.strip() in r for r in _rows(model, sheet)):
            out[sheet] = _series_rows(model, sheet, name.strip(), []) or []
    return out


def _names(model: Model, sheet: str) -> list[str]:
    return [str(r["name"]) for r in model.get(sheet) or [] if isinstance(r, dict) and not blank(r.get("name"))]
