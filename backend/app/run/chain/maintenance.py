"""PASA, step 1: give every unit that states a maintenance need its dates, before MT and ST run.

The result is rows of ``RAGNAROK_MaintenanceSchedule`` (:mod:`backend.pypsa.maintenance_schedule`). Nothing is solved for the
dispatch here: the days come from the daily net load (:mod:`backend.pypsa.chain.pasa`).

Each unit falls in one class; the first line that fits decides:

* ``schedule`` - the user typed rows for it. They are kept, and the rest is placed around them.
* ``series``   - ``maintenance_source`` says so, or its ``p_max_pu`` is 0 for at least ``zeroRunHours`` without a break (never read
  from wind and solar). The outage is in the series; nothing is added.
* ``place``    - it states a need: ``maintainable`` with a ``maintenance_duration``.
* ``none``     - anything else.

``maintenance_source`` (optional column: ``series``, ``place`` or ``none``) overrules the reading of the series.

Limits are rows of ``RAGNAROK_MaintenanceRules`` (:data:`RULE_COLUMNS`). They count every unit that is out, the fixed ones too.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd
from fastapi import HTTPException

from backend.app.studies.adequacy.outage_mc import _is_variable_renewable
from backend.pypsa import maintenance_schedule as ms
from backend.pypsa.chain import pasa
from backend.pypsa.chain.paths import Settings
from backend.pypsa.network import build_components

from . import reserve_share
from .capacities import is_on

RULES_SHEET = "RAGNAROK_MaintenanceRules"
RULES = ("group", "crew", "gap", "allowed", "excluded")
RULE_COLUMNS = ("rule", "column", "values", "per", "max_units", "max_mw", "min_days", "start", "end")
SOURCES = ("series", "place", "none")
_ELECTRIC = ("ac", "dc", "", "electricity")
_DAY = pd.Timedelta(days=1)


def _bad(detail: str) -> HTTPException:
    return HTTPException(status_code=400, detail=f"Maintenance: {detail}")


@dataclass
class _Unit:
    component: str
    name: str
    row: dict[str, Any]
    mw: float  # electric capacity
    kind: str
    reason: str
    hours: float  # per outage
    events: int
    share: float
    zero: np.ndarray  # (D,) the series is 0 all day
    fixed: np.ndarray  # (D,) share that is out by the schedule or the series


def _number(value: Any, default: float) -> float:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return default
    return default if math.isnan(out) else out


def electric_buses(n: Any) -> set[str]:
    """Buses of the electric system, by carrier; every bus when none has such a carrier."""
    return {str(b) for b, c in n.buses["carrier"].items() if str(c).strip().lower() in _ELECTRIC} or set(map(str, n.buses.index))


def electric_share(n: Any, component: str, name: str, electric: set[str]) -> float:
    """MW a unit adds to the electric buses at full output, per MW of capacity: 0 for an interconnector or an electrolyser."""
    row = n.components[component].static.loc[name]
    if component == "generators":
        net = 1.0 if row["bus"] in electric else 0.0
    elif component == "links":
        net = (float(row["efficiency"]) if row["bus1"] in electric else 0.0) - (1.0 if row["bus0"] in electric else 0.0)
    else:
        net = sum(
            _number(row.get(f"rate{c[3:]}"), 0.0) for c in row.index
            if c.startswith("bus") and c[3:].isdigit() and row[c] in electric
        )
    return max(0.0, net)


def _capacity(n: Any, component: str, name: str, electric: set[str]) -> float:
    """MW the unit adds to the electric buses at full output."""
    return electric_share(n, component, name, electric) * float(n.components[component].static.at[name, "p_nom"])


def _longest_zero(values: np.ndarray, hours: np.ndarray) -> float:
    best = run = 0.0
    for v, h in zip(values, hours):
        run = run + h if v <= 1e-9 else 0.0
        best = max(best, run)
    return best


class _System:
    """The workbook on whole days: net load, and the units that maintenance may touch."""

    def __init__(self, model: dict[str, Any], settings: Settings, keep_placed: bool, options: dict[str, Any] | None = None) -> None:
        try:
            self.schedule = ms.read(model)
        except ValueError as exc:
            raise _bad(str(exc)) from None
        #: Rows that stay: the user's own, and in a chain also those placed before.
        self.kept = [o for o in self.schedule if o.by_user or keep_placed]
        n, _ = build_components({k: v for k, v in model.items() if k != ms.SHEET})
        if not isinstance(n.snapshots, pd.DatetimeIndex) or len(n.snapshots) < 2:
            raise _bad("the snapshots must be dates and times.")
        start, end = ms.spans(n.snapshots)
        hours = np.asarray((end - start) / pd.Timedelta(hours=1), dtype=float)
        self.days = pd.date_range(n.snapshots[0].normalize(), (end[-1] - pd.Timedelta(seconds=1)).normalize(), freq="D")
        day = (n.snapshots.normalize() - self.days[0]) // _DAY
        electric = electric_buses(n)

        def daily(values: np.ndarray) -> np.ndarray:
            """Highest value of each day; a day without its own snapshot has the value of the last one before it."""
            return pd.Series(values).groupby(np.asarray(day)).max().reindex(range(len(self.days))).ffill().to_numpy(dtype=float)

        loads = [x for x in n.loads.index if n.loads.at[x, "bus"] in electric]
        net = n.get_switchable_as_dense("Load", "p_set")[loads].sum(axis=1).to_numpy(dtype=float)
        wind = [g for g in n.generators.index if _is_variable_renewable(str(n.generators.at[g, "carrier"])) and n.generators.at[g, "bus"] in electric]
        if wind:
            net = net - (n.get_switchable_as_dense("Generator", "p_max_pu")[wind] * n.generators.loc[wind, "p_nom"]).sum(axis=1).to_numpy(dtype=float)
        self.share = reserve_share.of(n, model, options, settings)
        self.net_load = daily(net if self.share.mw is None else net + self.share.mw)

        typed: dict[tuple[str, str], list[ms.Outage]] = {}
        for o in self.kept:
            typed.setdefault((o.component, o.name), []).append(o)
        self.units: list[_Unit] = []
        for component in ms.COMPONENTS:
            static = n.components[component].static
            series = n.components[component].dynamic["p_max_pu"] if len(static) else pd.DataFrame()
            rows = {str(r.get("name")): r for r in model.get(component) or [] if isinstance(r, dict)}
            for name in static.index:
                row = rows.get(str(name), {})
                said = "" if ms.blank(row.get("maintenance_source")) else str(row["maintenance_source"]).strip().lower()
                if said and said not in SOURCES:
                    raise _bad(f"{component} {name}: maintenance_source must be one of {', '.join(SOURCES)}, got {said!r}.")
                duration = _number(row.get("maintenance_duration"), 0.0)
                events = int(_number(row.get("maintenance_events"), 1.0))
                need = is_on(row.get("maintainable")) and duration > 0 and events > 0
                zero, zeros = np.zeros(len(self.days), dtype=bool), 0.0
                weather = _is_variable_renewable(str(row.get("carrier") or ""))
                if name in series.columns and (said == "series" or not weather):
                    values = series[name].to_numpy(dtype=float)
                    zeros = _longest_zero(values, hours)
                    if said != "none" and zeros >= settings.zero_run_hours:
                        zero = daily(values) <= 1e-9
                own = typed.get((component, str(name)), [])
                if own:
                    kind, reason = "schedule", "has its own rows in the schedule"
                elif said == "series" or (said == "" and zeros >= settings.zero_run_hours):
                    kind = "series"
                    reason = "maintenance_source = series" if said else f"its p_max_pu is 0 for {zeros:g} h without a break"
                    reason += ". The stated need is not used" if need else ""
                elif said == "none":
                    kind, reason = "none", "maintenance_source = none"
                elif need:
                    kind, reason = "place", "states a need"
                else:
                    kind, reason = "none", "maintainable without a maintenance_duration" if is_on(row.get("maintainable")) else "states no need"
                self.units.append(_Unit(
                    component, str(name), row, _capacity(n, component, name, electric), kind, reason, duration, events,
                    min(1.0, max(0.0, _number(row.get("maintenance_pu"), 1.0))), zero,
                    np.maximum(zero.astype(float), ms.out_share(own, self.days) if own else 0.0),
                ))


# ── limits ───────────────────────────────────────────────────────────────────


def rule_rows(model: dict[str, Any]) -> list[dict[str, Any]]:
    """The limits, checked and without blanks."""
    out = []
    for i, raw in enumerate(model.get(RULES_SHEET) or [], start=1):
        row = {k: raw.get(k) for k in RULE_COLUMNS if not ms.blank(raw.get(k))} if isinstance(raw, dict) else {}
        if not row:
            continue
        where = f"{RULES_SHEET} row {i}"
        rule = row["rule"] = str(row.get("rule") or "").strip().lower()
        if rule not in RULES:
            raise _bad(f"{where}: rule must be one of {', '.join(RULES)}, got {rule!r}.")
        if ("column" in row) != ("values" in row):
            raise _bad(f"{where}: state both column and values, or neither (all units).")
        for key in ("max_units", "max_mw", "min_days"):
            if key in row:
                row[key] = _number(row[key], -1.0)
                if row[key] < 0:
                    raise _bad(f"{where}: {key} must be a number of at least 0.")
        if rule in ("group", "crew") and not {"max_units", "max_mw"} & row.keys():
            raise _bad(f"{where}: a {rule} limit needs max_units or max_mw.")
        if rule == "gap" and "min_days" not in row:
            raise _bad(f"{where}: a gap needs min_days.")
        if rule in ("allowed", "excluded"):
            if not {"start", "end"} <= row.keys():
                raise _bad(f"{where}: an {rule} period needs start and end.")
            row["start"], row["end"] = (str(row[k]).strip() for k in ("start", "end"))
            _period(row, pd.date_range("2028-01-01", periods=1), where)
        out.append(row)
    return out


def _period(row: dict[str, Any], days: pd.DatetimeIndex, where: str = RULES_SHEET) -> np.ndarray:
    """Which days fall in ``start`` .. ``end`` (both included). ``MM-DD`` repeats every year and may cross New Year."""
    a, b = row["start"], row["end"]
    if len(a) == len(b) == 5 and a[2] == b[2] == "-":
        for text in (a, b):
            if not _is_month_day(text):
                raise _bad(f"{where}: {text!r} is not a day (MM-DD or YYYY-MM-DD).")
        label = days.strftime("%m-%d").to_numpy()
        return (label >= a) & (label <= b) if a <= b else (label >= a) | (label <= b)
    try:
        first, last = ms.instant(a, where).normalize(), ms.instant(b, where).normalize()
    except ValueError as exc:
        raise _bad(str(exc)) from None
    if last < first:
        raise _bad(f"{where}: the end is before the start.")
    return np.asarray((days >= first) & (days <= last))


def _is_month_day(text: str) -> bool:
    try:
        pd.Timestamp(f"2028-{text}")
    except ValueError:
        return False
    return True


def _groups(rule: dict[str, Any], units: list[_Unit]) -> dict[str, list[int]]:
    """Units a rule is for: ``{label: positions}``, one entry per value of ``per``."""
    column = str(rule.get("column") or "").strip()
    wanted = {v.strip() for v in str(rule.get("values") or "").split(",") if v.strip()}

    def cell(u: _Unit, key: str) -> str:
        return u.component if key == "component" else "" if ms.blank(u.row.get(key)) else str(u.row[key]).strip()

    mine = [i for i, u in enumerate(units) if not column or cell(u, column) in wanted]
    if not mine:
        raise _bad(f"the {rule['rule']} limit finds no unit with {column} = {', '.join(sorted(wanted))}.")
    per = str(rule.get("per") or "").strip()
    if not per:
        return {"": mine}
    out: dict[str, list[int]] = {}
    for i in mine:
        if cell(units[i], per):
            out.setdefault(f"{per} {cell(units[i], per)}", []).append(i)
    if not out:
        raise _bad(f"the {rule['rule']} limit is per {per}, and no unit has a value in that column.")
    return out


def describe(rule: dict[str, Any]) -> str:
    who = f" for {rule['column']} = {rule['values']}" if rule.get("column") else ""
    per = f" per {rule['per']}" if rule.get("per") else ""
    most = " and ".join(f"{rule[k]:g} {unit}" for k, unit in (("max_units", "unit(s)"), ("max_mw", "MW")) if k in rule)
    if rule["rule"] in ("group", "crew"):
        return f"{rule['rule']} limit{who}{per} ({most})"
    if rule["rule"] == "gap":
        return f"gap of {rule['min_days']:g} days{who}"
    return f"{rule['rule']} period {rule['start']} to {rule['end']}{who}"


def _problem(system: _System, rules: list[dict[str, Any]]) -> tuple[pasa.Problem, list[_Unit], list[str]]:
    """The placement problem under ``rules``, its units in order, and what the fixed outages already break."""
    units, days = system.units, system.days
    place = [i for i, u in enumerate(units) if u.kind == "place"]
    at = {i: k for k, i in enumerate(place)}
    gap = dict.fromkeys(place, 0)
    open_days: dict[int, np.ndarray] = {}
    closed = {i: units[i].zero.copy() for i in place}
    limits: list[pasa.Limit] = []
    broken: list[str] = []
    for rule in rules:
        for label, members in _groups(rule, units).items():
            if rule["rule"] == "gap":
                for i in set(members) & at.keys():
                    gap[i] = max(gap[i], math.ceil(rule["min_days"]))
            elif rule["rule"] in ("allowed", "excluded"):
                inside = _period(rule, days)
                for i in set(members) & at.keys():
                    if rule["rule"] == "allowed":
                        open_days[i] = open_days.get(i, np.zeros(len(days), dtype=bool)) | inside
                    else:
                        closed[i] |= inside
            else:
                fixed = np.array([units[i].fixed for i in members])
                room = rule.get("max_units", np.inf) - (fixed > 0).sum(axis=0)
                mw = rule.get("max_mw", np.inf) - (fixed * np.array([[units[i].mw] for i in members])).sum(axis=0)
                over = (room < 0) | (mw < -1e-6)
                if over.any():
                    broken.append(f"The dates already entered break the {describe(rule)}{' at ' + label if label else ''} on {int(over.sum())} day(s), "
                                  f"first {days[int(np.argmax(over))].date()}. They are kept.")
                limits.append(pasa.Limit(tuple(at[i] for i in members if i in at), np.broadcast_to(room, days.shape), np.broadcast_to(mw, days.shape)))
    stress = system.net_load + sum((u.fixed * u.mw for u in units), np.zeros(len(days)))
    made = [
        pasa.Unit(units[i].name, units[i].share * units[i].mw, math.ceil(units[i].hours / 24.0 - 1e-9), units[i].events,
                  open_days.get(i, np.ones(len(days), dtype=bool)) & ~closed[i], gap[i])
        for i in place
    ]
    return pasa.Problem(stress, made, [x for x in limits if x.members]), [units[i] for i in place], broken


def _why_not(system: _System, rules: list[dict[str, Any]], problem: pasa.Problem, seconds: float) -> HTTPException:
    """The 400 that names the units without a place and each limit that would make room on its own."""
    too_long = [f"{u.name} ({u.days} days)" for u in problem.units if u.days > len(problem.stress)]
    if too_long:
        return _bad(f"an outage is longer than the {len(problem.stress)} days of the model: {', '.join(too_long)}.")
    try:
        missing = pasa.missing_outages(problem, seconds)
    except pasa.Unplaced:
        return _bad("no placement was found, and the units that do not fit could not be named in the time given. Loosen a limit, or raise placeSeconds.")
    short = [f"{u.name} ({u.days} days{f', {q} of {u.events} outages' if u.events > 1 else ''})" for u, q in zip(problem.units, missing) if q]
    if not short:  # everything has a place after all: the first solve ran out of time
        return _bad("no placement was found in the time given. Raise placeSeconds.")
    frees = []
    for i, rule in enumerate(rules):
        try:
            if not pasa.missing_outages(_problem(system, rules[:i] + rules[i + 1:])[0], seconds).any():
                frees.append(describe(rule))
        except pasa.Unplaced:
            continue
    if frees:
        return _bad(f"cannot be placed for {', '.join(short)}. It would fit without: {'; '.join(frees)}.")
    return _bad(f"cannot be placed for {', '.join(short)}. No single limit is the cause"
                + (f"; together they leave no room: {'; '.join(describe(r) for r in rules)}." if rules else "; the days of the model are not enough."))


# ── the plan ─────────────────────────────────────────────────────────────────


def needs(model: dict[str, Any]) -> list[str]:
    """Units that still wait for dates: ``maintainable`` and not in the schedule (a run with fixed windows cannot place them)."""
    return [
        f"{s} {r.get('name')}" for s in ms.COMPONENTS for r in model.get(s) or []
        if isinstance(r, dict) and is_on(r.get("maintainable")) and not ms.covers(model, s, str(r.get("name")))
    ]


def make(model: dict[str, Any], settings: Settings, *, keep_placed: bool = False, options: dict[str, Any] | None = None) -> dict[str, Any]:
    """Place the outages. ``rows`` is the whole new schedule sheet; the workbook is not touched.

    ``keep_placed``: leave earlier placements as they are and only fill in what is missing (a chain run); otherwise place them anew.
    ``options``: the run's options, for the operating reserve that ``pasaReserve`` keeps free on every day.
    """
    system, rules = _System(model, settings, keep_placed, options), rule_rows(model)
    problem, placed, notes = _problem(system, rules)
    method = "rule"
    starts = pasa.place_by_rule(problem) if settings.place_method == "rule" else None
    if starts is None:
        method = "exact"
        try:
            starts = pasa.place_exactly(problem, settings.place_seconds)
        except pasa.Unplaced:
            raise _why_not(system, rules, problem, settings.place_seconds) from None
        if settings.place_method == "rule":
            notes.append("The rule left an outage without a place, so the exact method was used.")

    found = {id(u): [ms.Outage(u.component, u.name, system.days[d], system.days[d] + p.days * _DAY, u.share, ms.PLACED) for d in own]
             for u, p, own in zip(placed, problem.units, starts)}
    rows = [o.row() for o in system.kept]
    shown = []
    for u in system.units:
        own = [o for o in system.kept if (o.component, o.name) == (u.component, u.name)]
        new = found.get(id(u), [])
        stated = is_on(u.row.get("maintainable"))
        if stated and not own and not new:
            new = [ms.Outage(u.component, u.name, None, None, 1.0, ms.SERIES if u.kind == "series" else ms.NONE)]
        rows += [o.row() for o in new]
        if stated or own or u.zero.any():
            shown.append({
                "component": u.component, "name": u.name, "class": u.kind, "reason": u.reason, "mw": round(u.share * u.mw, 6),
                "outages": [o.row() for o in own or new if o.start is not None],
            })
    return {
        "rows": rows, "units": shown, "placed": sum(map(len, starts)), "method": method, "notes": notes,
        "peakBefore": float(problem.stress.max()), "peakAfter": pasa.peak(problem, starts),
        "reserve": system.share.about(),
        "firstDay": system.days[0].date().isoformat(), "lastDay": system.days[-1].date().isoformat(),
    }
