"""The order of the steps of a run, and the sheets of a simulated year.

A year is: ``LT``, then for every month with a simulated day ``MT`` and its days ``ST``, then the end of the year (``END``), which closes
the books with the year's ``LT`` step. Numbers count LT, MT and ST steps from 1.

Any of the stages can be off (``stages`` of the settings):

* without ``LT`` the year begins with ``OPEN``, which decides nothing and carries out what is due;
* ``PASA`` looks at the end of the steps ``LT`` and ``MT``; it is a step of its own, over the whole year, when neither of them runs;
* without ``MT`` the days follow each other; without ``ST`` ``MT`` has every month that has snapshots.

Every year and every month takes its number whether its stage runs or not, and ``PASA`` and ``END`` use the one of their year. So a day has the
same number, and draws the same, with and without LT, PASA and MT.
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from typing import Any

import numpy as np

from ..exchange import ExchangeError, Row, Tables
from ..exchange.lookups import when
from .settings import STAGES, running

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

    @property
    def month(self) -> str:
        return self.start[:7]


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
        inside = [d for d in spans if p["from"] <= d[5:] <= p["to"]]
        first, last = (when(f"{year:04d}-{_real_day(p[k], year)}") for k in ("from", "to"))
        if len(inside) != (last - first).days + 1:
            raise ExchangeError(f"snapshots: period {i} ({p['from']} to {p['to']}) has {len(inside)} of its {(last - first).days + 1} days in {year}")
        out += [(d, spans[d][0], spans[d][-1], p["weight"]) for d in inside]
    return sorted(out)


def _real_day(day: str, year: int) -> str:
    return "02-28" if day == "02-29" and not calendar.isleap(year) else day


def plan(sheets: Tables, settings: dict[str, Any]) -> list[Entry]:
    """Every step of a run, in order."""
    out: list[Entry] = []
    number, stages = 0, running(settings)
    for year in range(settings["fromYear"], settings["toYear"] + 1):
        days = days_of(sheets, year, settings) if "ST" in stages else []
        rows = year_sheets({"snapshots": sheets["snapshots"]}, year, settings.get("seriesYear"))["snapshots"]
        first, last = str(rows[0]["snapshot"]), str(rows[-1]["snapshot"])
        number += 1
        whole = Entry(number, "LT" if "LT" in stages else OPEN, year, first, last)
        out.append(whole)
        if "PASA" in stages and not {"LT", "MT"} & set(stages):
            out.append(Entry(number, "PASA", year, first, last))
        months: dict[str, list[str]] = {}
        for r in rows:
            months.setdefault(str(r["snapshot"])[:7], []).append(str(r["snapshot"]))
        for month, labels in months.items():
            own = [d for d in days if d[0][:7] == month]
            if "ST" in stages and not own:
                continue
            number += 1
            if "MT" in stages:
                out.append(Entry(number, "MT", year, labels[0], labels[-1]))
            for _, start, end, weight in own:
                number += 1
                out.append(Entry(number, "ST", year, start, end, weight))
        out.append(Entry(whole.number, END, year, first, last))
    return out


def step_row(entry: Entry, run: str, settings: dict[str, Any]) -> Row:
    """The ``step`` table of an entry. Whatever is done for a whole year has the year's ``LT`` step.

    ``stages`` is there when not all of them run, so that a part knows what nobody works out in this run.
    """
    seed, stages = settings.get("seed"), running(settings)
    out: Row = {
        "step": entry.number, "stage": "LT" if entry.stage in (END, OPEN, "PASA") else entry.stage, "start": entry.start, "end": entry.end, "run": run,
        "policy": settings.get("policy"), "seed": None if seed is None else step_seed(seed, entry.number), "weight": entry.weight,
    }
    return out if stages == STAGES else out | {"stages": ", ".join(stages)}


def step_seed(seed: int, number: int) -> int:
    """The seed of a step, from the seed of the run and the number of the step alone, so a run that goes on draws the same."""
    return int(np.random.SeedSequence([seed, number]).generate_state(1)[0])
