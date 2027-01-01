"""What an optimised stage of a run needs, what it cannot do with the settings of the run, and what a user should know about it, before the run begins.

A problem is what would stop the run: the solve is asked for it here (:mod:`..market_optimise`, :mod:`..market_baseline`) and says it in its own words.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from typing import Any, Protocol

import pandas as pd

from backend.app.exchange import Row, Tables
from backend.app.hook_registry.table import use

from ..market_baseline.demand import yearly_use
from ..market_baseline.inputs import (
    DEMANDS,
    FIXED,
    PERIODS,
    rows_of,
    settings_of,
    year_of_series,
)
from ..market_baseline.inputs import SETTINGS as BASELINE
from ..market_dispatch import settings as day_rules
from ..market_dispatch.limits import ANNUAL_SHEET as ANNUAL
from ..market_dispatch.supply import LIMIT_SHEETS
from ..market_optimise.mt import chosen
from ..market_optimise.st import market_of
from .calendar import Entry
from .optimised import PLANS, needing, with_series_year
from .settings import (
    LT_PLANS,
    ORDERS,
    WHOLE,
    ahead,
    every,
    lt_plan,
    optimised,
    running,
    simulated,
    step_hours,
)

ExchangeError = use("exchange.ExchangeError")
is_blank = use("exchange.is_blank")
days_in = use("exchange.days_in")
when = use("exchange.when")


class Found(Protocol):
    problems: list[str]
    notes: list[str]

    def attempt(self, work: Callable[[], Any]) -> Any: ...


def check(sheets: Tables, settings: dict[str, Any], entries: list[Entry], found: Found) -> None:
    """Add the problems and notes of the stages that are optimised, and of maintenance that nobody places."""
    solved = optimised(settings)
    for stage, look in (("LT", _lt), ("PASA", _pasa), ("MT", _mt), ("ST", _st)):
        if stage in solved:
            look(sheets, settings, entries, found)
    if "LT" in simulated(settings) and settings.get("actors") in LT_PLANS:  # the baselines as the source of decisions solve LT with the same settings
        _lt(sheets, settings, entries, found)
    if "PASA" not in solved and (names := needing(sheets)):
        found.notes.append(f"{', '.join(names)}: maintainable is on, and nobody places this maintenance, because only an optimised PASA does. The outages of the run are those that "
                           "companies decide in MT and those of RAGNAROK_MaintenanceSchedule")


def _lt(sheets: Tables, settings: dict[str, Any], entries: list[Entry], found: Found) -> None:
    actors = "LT" not in optimised(settings)
    whole, first = (settings["actors"] if actors else lt_plan(settings)) == WHOLE, settings["fromYear"]
    given = sheets if actors else with_series_year(sheets, settings)
    who = f"LT (actors: {settings['actors']})" if actors else "LT optimised"
    own = found.attempt(lambda: settings_of(given))
    if own is None:
        return
    # Every setting the solve reads, asked for in the way it asks.
    asks: list[Callable[[], Any]] = [lambda: own.word("time"), lambda: own.word("demand"), lambda: own.word("retirement")]
    asks += [lambda: own.word("project_cost")] if sheets.get("RAGNAROK_SimProjects") else []
    asks += [lambda: own.number("discount_rate", 0)] if whole else []
    for ask in asks:
        found.attempt(ask)
    last = found.attempt(lambda: own.whole("last_year", 1))

    def said(name: str) -> Any:
        return own.rows[name].row.get("value") if own.has(name) else None

    if said("retirement") == "whole":
        found.attempt(lambda: own.whole("retire_years", 0, "retirement is whole"))
    if said("time") == "periods":
        found.attempt(lambda: own.whole("peak_days", 0, "time is periods"))
        if not sheets.get(PERIODS):
            found.problems.append(f"{PERIODS}: no rows, and time is periods")
    if said("demand") == "run":
        if not sheets.get(FIXED):
            found.problems.append(f"{FIXED}: no rows, and demand is run. Put the demand table of the run there whose hourly demand LT plans with")
        found.notes.append(f"{who}: demand is run in {BASELINE}, so LT plans with the hourly demand of that run. MT and ST have the yearly use of LT in its shape, and what companies move")
    if last is None:
        return
    decided = max(min(e.year + every(settings, "LT") - 1, settings["toYear"]) for e in entries if e.stage == "LT")
    if whole and last < decided:
        found.problems.append(f"{BASELINE}: last_year is {last}, and LT decides for {decided}. All years are solved together, so last_year must reach the last of them")
    elif last < first:
        found.problems.append(f"{BASELINE}: last_year is {last}, before {first}")
    else:
        found.notes.append(f"{who}: {'all years are solved together in ' + str(first) if whole else 'solved at every LT with what is known then'}; what comes online after "
                           f"last_year ({last}, {BASELINE}) is not decided" + (f". ltPlan is not stated, and order is {settings.get('order', ORDERS[0])}" if "ltPlan" not in settings and not actors else ""))
        labels = {"snapshots": sheets.get("snapshots", [])}
        for year in range(first, last + 1):
            if found.attempt(lambda year=year: year_of_series(labels, own, year)) is None:  # type: ignore[misc]
                break
        for d in rows_of(sheets, DEMANDS) if said("demand") != "run" else ():  # the first LT asks for all of them, as they are known then
            for year in range(first, last + 1):
                if found.attempt(lambda d=d, year=year: yearly_use(sheets, d, year, first)) is None:  # type: ignore[misc]
                    break
    if settings.get("seriesYear") and said("series_year") is not None and float(said("series_year")) != settings["seriesYear"]:
        found.notes.append(f"{who}: it plans with the series of {float(said('series_year')):g} (series_year in {BASELINE}), and the run has those of {settings['seriesYear']}")
    if every(settings, "LT") > 1:
        found.notes.append(f"{who} decides {every(settings, 'LT')} years at a time with what is known in the first; what it decides for a later one begins in that year")


def _pasa(sheets: Tables, settings: dict[str, Any], entries: list[Entry], found: Found) -> None:
    names = needing(sheets)
    if not names:
        found.notes.append("PASA optimised: no unit has maintainable on, so there is no maintenance to place; what is short is looked at")
        return
    found.notes.append(f"PASA optimised places the maintenance of {', '.join(names)} at the begin of each year, for the least shortage")
    outage = [i for i, r in enumerate(sheets.get("RAGNAROK_SimRules", []), start=1) if (r.get("stage"), r.get("decision")) == ("MT", "outage") and str(r.get("active", "")).strip().lower() not in ("false", "no", "0", "0.0")]
    if "MT" in simulated(settings) and outage:
        found.notes.append(f"PASA places maintenance, and companies decide outages in MT too (RAGNAROK_SimRules, row {', '.join(map(str, outage))}): a plant can be out twice. Switch these rows off if "
                           "their outages are the same maintenance")


def _mt(sheets: Tables, settings: dict[str, Any], entries: list[Entry], found: Found) -> None:
    found.attempt(lambda: chosen(sheets))
    if sheets.get(PLANS):
        found.notes.append(f"MT optimised makes the plans anew; the rows of {PLANS} in the project are not used")
    if "ST" not in running(settings):
        found.notes.append("MT optimised without ST: no day follows the plans or moves a storage, so each plan begins with the opening levels")
        return
    names = [str(r["name"]) for s in LIMIT_SHEETS if s != ANNUAL for r in sheets.get(s) or [] if not is_blank(r.get("name"))]
    if twice := [n for n in dict.fromkeys(names) if names.count(n) > 1]:
        found.problems.append(f"{', '.join(twice)}: several limits have this name ({', '.join(s for s in LIMIT_SHEETS if sheets.get(s))}). MT makes a plan for each, which the days find by its "
                              "name, so give each a name of its own")
    if any(sheets.get(s) for s in LIMIT_SHEETS) and (short := _too_short(sheets, entries)):
        found.problems.append(short)


def _too_short(sheets: Tables, entries: list[Entry]) -> str | None:
    """The first plan that ends before the look-ahead of a day that follows it."""
    end = ""
    for e in entries:
        if e.stage == "MT":
            end = max(e.end, e.look_to or "")
        elif e.stage == "ST":
            far = max(e.end, e.look_to or "")
            rule = found if (found := _lookahead(sheets, e)) else 0.0
            year_ends = max(x.end for x in entries if x.year == e.year)
            far = min(max(far, f"{when(e.end) + timedelta(hours=rule):%Y-%m-%d %H:%M}"), year_ends) if rule else far
            if far > end:
                return (f"timing of MT, ahead: the plan from MT ends at {end}, and ST from {e.start[:10]} looks at the time to {far}. A limit over a longer time needs a plan that far: "
                        "let MT look further ahead (1 month or more), or ST less")
    return None


def _lookahead(sheets: Tables, e: Entry) -> float:
    try:
        return day_rules.read(sheets.get("RAGNAROK_SimMarket", []), pd.Timestamp(e.start), priced=False).lookahead_hours
    except ExchangeError:
        return 0.0  # said with the rules


def _st(sheets: Tables, settings: dict[str, Any], entries: list[Entry], found: Found) -> None:
    dates = {str(r["from_date"])[:10] for r in sheets.get("RAGNAROK_SimMarket", []) if not is_blank(r.get("from_date"))}
    seen: set[int] = set()
    for e in (x for x in entries if x.stage == "ST"):
        step: Row = {"start": e.start, "end": e.end}
        if e.year in seen and not any(e.start[:10] <= d <= e.end[:10] for d in dates):
            continue
        seen.add(e.year)
        if found.attempt(lambda step=step: market_of(sheets, [pd.Timestamp(d) for d in days_in(step)])) is None:  # type: ignore[misc]
            return
    if limits := [n for n in ("price_cap", "price_floor") if any(r.get("name") == n and not is_blank(r.get("value")) for r in sheets.get("RAGNAROK_SimMarket", []))]:
        found.notes.append(f"ST optimised: {' and '.join(limits)} of RAGNAROK_SimMarket: no effect, because they are limits on offers and nobody offers. Prices can lie beyond them")
    if "LT" in simulated(settings) or "MT" in simulated(settings):
        found.notes.append("ST optimised: nobody offers and nothing is held back by the grid after a market, so companies see prices and income, and no accepted or refused amounts")


def timing(settings: dict[str, Any]) -> list[str]:
    """What the timing of an optimised stage does, where it is not what it does in a simulated one."""
    solved, stated, out = optimised(settings), settings.get("timing", {}), []
    if "LT" in solved:
        if ahead(settings, "LT"):
            out.append(f"timing of LT, ahead: has no effect on an optimised LT, which looks to last_year of {BASELINE}")
        if step_hours(settings, "LT"):
            out.append("timing of LT, hours: LT is solved on these time steps")
    if "PASA" in solved:
        out += [f"timing of PASA, {k}: has no effect on an optimised PASA, which places the maintenance of a whole year when it begins" for k in ("every", "ahead") if k in stated.get("PASA", {})]
    if "MT" in solved:
        if far := ahead(settings, "MT"):
            out.append(f"timing of MT, ahead: the plan reaches {far} months after those the days follow before the next one")
        if hours := step_hours(settings, "MT"):
            out.append(f"timing of MT, hours: the plan is made on steps of {hours:g} h")
    if "ST" in solved and every(settings, "ST") > 1:
        out.append(f"timing of ST, every: {every(settings, 'ST')} days are solved together")
    return out

