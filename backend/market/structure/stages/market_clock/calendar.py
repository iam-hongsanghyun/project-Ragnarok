"""The order of the steps of a run, and the sheets of a simulated year.

A year is: ``LT``, then for every month with a simulated day ``MT`` and its days ``ST``, then the end of the year (``END``), which closes
the books with the year's ``LT`` step. Numbers count years, months and days from 1; a step has the number of the first of them.

How often LT, MT and ST decide is a setting: a step of MT may hold several months, one of ST several days that follow each other. They are cut where
a step above begins and at the end of the year. A year in which LT does not decide begins with ``OPEN``, and may be left out: then it has only its
``OPEN`` and ``END``. With ``order`` = ``once`` the ``LT`` steps of all years come first, and every year begins with an ``OPEN`` that takes what they decided.

Any of the stages can be off (``stages`` of the settings):

* without ``LT`` the year begins with ``OPEN``, which decides nothing and carries out what is due;
* ``PASA`` looks at the end of the steps ``LT`` and ``MT``; it is a step of its own, over the whole year, when neither of them runs;
* a ``PASA`` that is optimised places the maintenance of a year at its begin: at the end of ``LT``, and in a step of its own in a year without one;
* without ``MT`` the days follow each other; without ``ST`` ``MT`` has every month that has snapshots.

Every year, month and day takes its number whatever runs and however often, and ``PASA`` and ``END`` use the one of their year. So a day has the
same number, and draws the same, with and without LT, PASA and MT, and in both orders.
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass, replace
from datetime import timedelta
from typing import Any

import numpy as np

from backend.app.exchange import Row, Tables
from backend.app.hook_registry.table import use

from .settings import (
    STAGES,
    ahead,
    every,
    is_once,
    lt_year,
    optimised,
    pasa_alone,
    running,
    stand_in,
)

ExchangeError = use("exchange.ExchangeError")
when = use("exchange.when")

END = "END"
#: The begin of a year in which LT does not run.
OPEN = "OPEN"


@dataclass(frozen=True)
class Entry:
    """One thing the clock does."""

    number: int
    stage: str
    year: int
    start: str
    end: str
    weight: float = 1.0
    #: The stages whose results there are at this step; ``None``: those of the run.
    stages: tuple[str, ...] | None = None
    #: The last snapshot (LT: the last day) the step looks at, when that is after its end.
    look_to: str | None = None
    #: A year of LT that is decided before the later stages of any year run (``order`` = ``once``).
    early: bool = False
    #: The begin of a year whose fleet LT decided in such a step.
    given: bool = False
    #: Of an ``END``: the year whose days stand for this one, which is not run itself.
    like: int | None = None

    @property
    def month(self) -> str:
        return self.start[:7]

    @property
    def days(self) -> int:
        """Days from the first to the last one of the step."""
        return (when(self.end[:10]) - when(self.start[:10])).days + 1

    @property
    def months(self) -> list[str]:
        """The months of the step, all of one year."""
        return [f"{self.start[:4]}-{m:02d}" for m in range(int(self.start[5:7]), int(self.end[5:7]) + 1)]


def moved(label: str, year: int) -> str | None:
    """A date or snapshot in another year; ``None`` for a 29 February that the year does not have."""
    return None if label[5:10] == "02-29" and not calendar.isleap(year) else f"{year:04d}{label[4:]}"


def series_sheets(sheets: Tables) -> list[str]:
    """Names of the sheets with one row per snapshot."""
    return [name for name, rows in sheets.items() if rows and "snapshot" in rows[0]]


def year_sheets(sheets: Tables, year: int, series_year: int | None) -> Tables:
    """The sheets with the time series of one year only, moved from ``series_year`` when one is stated."""
    source = f"{series_year or year:04d}"
    leap = calendar.isleap(year)
    out = dict(sheets)
    for name in series_sheets(sheets):
        rows = [r for r in sheets[name] if str(r["snapshot"])[:4] == source]
        if series_year and series_year != year:
            rows = [{**r, "snapshot": f"{year:04d}{str(r['snapshot'])[4:]}"} for r in rows if leap or str(r["snapshot"])[5:10] != "02-29"]
        out[name] = rows
    if not out.get("snapshots"):
        raise ExchangeError(f"snapshots: no row in {source}")
    return out


def days_of(sheets: Tables, year: int, settings: dict[str, Any]) -> list[tuple[str, str, str, float]]:
    """The simulated days of a year in order: date, first and last snapshot, and how many days it stands for."""
    spans: dict[str, list[str]] = {}
    before = ""
    for i, row in enumerate(year_sheets({"snapshots": sheets.get("snapshots", [])}, year, settings.get("seriesYear"))["snapshots"], start=1):
        label = str(row["snapshot"])
        when(label, "snapshots", i)
        if label <= before:
            raise ExchangeError(f"snapshots: {label} does not come after {before}")
        before = label
        spans.setdefault(label[:10], []).append(label)
    if settings["days"] == "all":
        return [(d, s[0], s[-1], 1.0) for d, s in spans.items()]
    out = []
    for i, p in enumerate(settings["periods"], start=1):
        over = p["to"] < p["from"]  # over the new year: the last days and the first days of the same year, each on its own date
        inside = [d for d in spans if (d[5:] >= p["from"] or d[5:] <= p["to"] if over else p["from"] <= d[5:] <= p["to"])]
        first, last = (when(f"{year:04d}-{_real_day(p[k], year)}") for k in ("from", "to"))
        want = (last - first).days + 1 + ((365 + calendar.isleap(year)) if over else 0)
        if len(inside) != want:
            raise ExchangeError(f"snapshots: period {i} ({p['from']} to {p['to']}) has {len(inside)} of its {want} days in {year}")
        out += [(d, spans[d][0], spans[d][-1], p["weight"]) for d in inside]
    return sorted(out)


def _real_day(day: str, year: int) -> str:
    return "02-28" if day == "02-29" and not calendar.isleap(year) else day


def plan(sheets: Tables, settings: dict[str, Any]) -> list[Entry]:
    """Every step of a run, in order."""
    before: list[Entry] = []
    out: list[Entry] = []
    number, stages, once = 0, running(settings), is_once(settings)
    decided = tuple(s for s in stages if s != "ST" or not once)  # what LT can have results of
    for year in range(settings["fromYear"], settings["toYear"] + 1):
        days = days_of(sheets, year, settings) if "ST" in stages else []
        labels = [str(r["snapshot"]) for r in year_sheets({"snapshots": sheets["snapshots"]}, year, settings.get("seriesYear"))["snapshots"]]
        first, last, like = labels[0], labels[-1], stand_in(settings, year)
        number += 1
        whole = number
        if "LT" in stages and lt_year(settings, year) == 1:
            far = every(settings, "LT") - 1 + ahead(settings, "LT")
            begin = Entry(whole, "LT", year, first, last, stages=decided if once else None, look_to=f"{year + far:04d}-12-31" if far else None)
        else:
            begin = Entry(whole, OPEN, year, first, last, stages=tuple(s for s in decided if s != "LT") if "LT" in stages else None)
        alone = "PASA" in optimised(settings) and begin.stage != "LT"
        if once:
            before.append(replace(begin, early=True))
            begin = Entry(whole, OPEN, year, first, last, given=True)
        steps, number = _within(labels, days, settings, year, number)
        if alone:
            steps = [Entry(whole, "PASA", year, first, last), *steps]
        out += [begin, *(steps if like is None else []), Entry(whole, END, year, first, last, like=like)]
    return before + out


def _within(labels: list[str], days: list[tuple[str, str, str, float]], settings: dict[str, Any], year: int, number: int) -> tuple[list[Entry], int]:
    """The steps of the later stages in a year, and the last number used. Every month and day has its number, whatever steps they are in."""
    out: list[Entry] = []
    whole, stages, alone, block = number, running(settings), pasa_alone(settings), 0
    months: dict[str, list[str]] = {}
    for label in labels:
        months.setdefault(label[:7], []).append(label)

    def span(stage: str, month: str) -> tuple[int, str, str, str | None]:
        """Which interval of the year a month is in, its first and last snapshot, and the last that is looked at."""
        size = every(settings, stage)
        k = (int(month[5:]) - 1) // size
        own = [t for t in labels if (int(t[5:7]) - 1) // size == k]
        far = [t for t in labels if int(t[5:7]) <= (k + 1) * size + ahead(settings, stage)][-1]
        return k, own[0], own[-1], far if far > own[-1] else None

    done: dict[str, int] = {}
    for month in months:
        own = [d for d in days if d[0][:7] == month]
        if alone and done.get("PASA") != (at := span("PASA", month))[0]:
            done["PASA"] = at[0]
            out.append(Entry(whole, "PASA", year, at[1], at[2], look_to=at[3]))
        if "ST" in stages and not own:
            continue
        number += 1
        if "MT" in stages and done.get("MT") != (at := span("MT", month))[0]:
            done["MT"] = at[0]
            out.append(Entry(number, "MT", year, at[1], at[2], look_to=at[3]))
        for day, start, end, weight in own:
            number += 1
            old = out[-1] if out and out[-1].stage == "ST" else None
            follows = old is not None and old.weight == weight and when(day) - when(old.end[:10]) == timedelta(days=1)
            if old is not None and follows and block < every(settings, "ST"):
                out[-1], block = replace(old, end=end), block + 1
            else:
                out.append(Entry(number, "ST", year, start, end, weight))
                block = 1
    if more := ahead(settings, "ST"):
        for i, e in enumerate(out):
            if e.stage == "ST":
                until = f"{when(e.end[:10]) + timedelta(days=more):%Y-%m-%d}"
                far = next(t for t in reversed(labels) if t[:10] <= until)
                out[i] = replace(e, look_to=far if far > e.end else None)
    return out, number


def step_row(entry: Entry, run: str, settings: dict[str, Any]) -> Row:
    """The ``step`` table of an entry. Whatever is done for a whole year has the year's ``LT`` step.

    ``stages`` is there when not all of them give results by then, so that a part knows what nobody works out, and ``optimised`` when one of them is.
    ``look_to`` is there when the step looks beyond its end.
    """
    seed, stages = settings.get("seed"), entry.stages if entry.stages is not None else running(settings)
    out: Row = {
        "step": entry.number, "stage": "LT" if entry.stage in (END, OPEN, "PASA") else entry.stage, "start": entry.start, "end": entry.end, "run": run,
        "policy": settings.get("policy"), "seed": None if seed is None else step_seed(seed, entry.number), "weight": entry.weight,
    }
    out |= {"optimised": ", ".join(solved)} if (solved := optimised(settings)) else {}
    out |= {} if entry.look_to is None else {"look_to": entry.look_to}
    out |= {} if entry.like is None or "ST" not in stages else {"like": entry.like}
    return out if stages == STAGES else out | {"stages": ", ".join(stages)}


def step_seed(seed: int, number: int) -> int:
    """The seed of a step, from the seed of the run and the number of the step alone, so a run that goes on draws the same."""
    return int(np.random.SeedSequence([seed, number]).generate_state(1)[0])
