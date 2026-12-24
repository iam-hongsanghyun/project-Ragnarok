"""The stages that are optimised, as the clock calls them: what each is given of the run, and its notes taken out of what it returns.

The solves are those of :mod:`..market_optimise`. A stage gives the same tables whoever makes them, so the clock goes on in the same way after it.
"""

from __future__ import annotations

import math
from typing import Any

import pandas as pd

from backend.app.hook_registry.table import use
from backend.market.structure.stages.chain import paths

from backend.app.exchange import Row, Tables
from ..market_baseline.inputs import SETTINGS as BASELINE
from ..market_dispatch import settings as day_rules
from ..market_optimise import lt, mt, notes, of_year, pasa, st
from .settings import every, lt_plan, step_hours

schedule = use("outages_app.maintenance_schedule")
_as_bool = use("network_engine._as_bool")
is_blank = use("exchange.is_blank")

#: The sheet of the plans that MT makes and the days follow.
PLANS = paths.SHEET
#: How the notes of an optimised stage begin. They are said once in a run.
SAID = " optimised: "


def _split(stage: str, found: Tables) -> tuple[Tables, list[str]]:
    """The tables without the notes, and the notes."""
    memory = found.get("state_memory", [])
    kept = [r for r in memory if r["decision"] != notes.DECISION]
    out = {k: v for k, v in found.items() if k != "state_memory"} | ({"state_memory": kept} if kept else {})
    return out, [f"{stage}{SAID}{t}" for t in notes.read(memory, stage)]


def with_series_year(sheets: Tables, settings: dict[str, Any]) -> Tables:
    """The settings of the yearly optimisation with the series year of the run, where they name none."""
    own = sheets.get(BASELINE, [])
    if not settings.get("seriesYear") or any(r.get("name") == "series_year" for r in own):
        return sheets
    return {**sheets, BASELINE: [*own, {"name": "series_year", "value": settings["seriesYear"]}]}


def years(tables: Tables, step: Row, settings: dict[str, Any]) -> tuple[list[Row], list[Row], list[Row], list[str]]:
    """The decisions of LT for the year of the step, those for the years up to the next LT, the memory, and the notes.

    ``tables`` has the series of all years: LT solves later ones.
    """
    year = int(str(step["start"])[:4])
    last = min(year + every(settings, "LT") - 1, settings["toYear"])
    whole = {k: v for k, v in step.items() if k != "look_to"} | {"end": f"{last:04d}-12-31"}
    found, said = _split("LT", lt(with_series_year(tables, settings), whole, lt_plan(settings)))
    now = of_year(found["decisions"], year)
    later = [d for d in found["decisions"] if d["kind"] != "retire" and int(str(d["time"])[:4]) > year]
    return now, later, found.get("state_memory", []), said


def maintenance(tables: Tables, step: Row) -> tuple[list[Row], list[Row], list[str]]:
    """The outages PASA places in the year of the step, its rows of ``pasa``, and the notes."""
    found, said = _split("PASA", pasa(tables, {k: v for k, v in step.items() if k != "look_to"}))
    return found["decisions"], found["pasa"], said


def plans(tables: Tables, step: Row, settings: dict[str, Any]) -> tuple[list[Row], list[str]]:
    """The plans of MT to the end of its look-ahead, for the days that follow, and the notes. Plans of the project are not read."""
    hours = step_hours(settings, "MT")
    found, said = _split("MT", mt({k: v for k, v in tables.items() if k != PLANS}, step, 0.0, None if hours is None else {"stepHours": hours}))
    rows = found[PLANS]
    made = list(dict.fromkeys(str(r["name"]) for r in rows))
    return rows, [*said, f"MT{SAID}{f'the days follow a plan for {', '.join(made)}' if made else 'there is nothing to plan, no long storage and no limit over a longer time'}"]


def days(tables: Tables, step: Row) -> tuple[Tables, list[str]]:
    """The results of the days of a step, solved as one window with the look-ahead of the step, and the notes."""
    ahead = day_rules.read(tables.get("RAGNAROK_SimMarket", []), pd.Timestamp(str(step["start"]))).lookahead_hours
    return _split("ST", st(tables, step, math.inf, ahead))


def due(coming: list[Row], step: Row) -> list[Row]:
    """What an earlier LT decided for the year of this step, as decisions of it."""
    return [{**d, "step": step["step"]} for d in of_year(coming, int(str(step["start"])[:4]))] if coming else []


def is_note(text: str) -> bool:
    """Whether a note is one of an optimised stage."""
    return SAID in text[:20]


def placed(standing: list[Row], step: Row) -> list[Row]:
    """The outages that PASA placed in this step."""
    return [d for d in standing if d["step"] == step["step"] and d["kind"] == "outage" and not is_blank(d.get("time"))]


def needing(sheets: Tables) -> list[str]:
    """The units that state a need of maintenance which somebody has to place (``maintainable``)."""
    return [str(r.get("name")) for s in schedule.COMPONENTS for r in sheets.get(s) or [] if _as_bool(r.get("maintainable"), False)]


def without_needs(sheets: Tables) -> Tables:
    """The sheets for a run in which nobody places maintenance: a need is no outage, and a day cannot place one."""
    if not needing(sheets):
        return sheets
    return {**sheets, **{s: [r | {"maintainable": False} if _as_bool(r.get("maintainable"), False) else r for r in sheets[s]] for s in schedule.COMPONENTS if sheets.get(s)}}
