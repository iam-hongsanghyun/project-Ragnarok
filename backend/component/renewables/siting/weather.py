"""Hourly availability from the weather, for the places whose file has none. Only on request, and the result says which places took it."""
from __future__ import annotations

import asyncio
import math
from typing import Any

import numpy as np
import pandas as pd

from backend.app.hook_registry.table import use

from . import sphere
from .plan import Weather
from .potential import Place, PotentialError

limits = use("project_settings.limits")
solar_cf = use("upstream.solar_cf")
wind_cf = use("upstream.wind_cf")
fetch_point = use("upstream.fetch_point")
AsyncClientWrapper = use("upstream.AsyncClientWrapper")
SOURCES = use("upstream.SOURCES")
read_time = use("utils.read_time")

#: Requests to a public weather service at one time.
AT_ONCE = 8


def grid(places: list[Place], n: int) -> list[tuple[float, float]]:
    """At most ``n`` points (latitude, longitude) in the middle of the cells of a grid over the places."""
    lat, lon = [p.lat for p in places], [p.lon for p in places]
    side = math.ceil(math.sqrt(n))
    south, west, high, wide = min(lat), min(lon), max(lat) - min(lat), max(lon) - min(lon)
    return [(round(south + (j + 0.5) / side * high, 4), round(west + (i + 0.5) / side * wide, 4)) for j in range(side) for i in range(side)][:n]


def _asked(places: list[Place], rule: Weather) -> None:
    kinds = {p.carrier for p in places}
    lost = [c for c in sorted(kinds) if not rule.kinds.get(c)]
    need = [x for x, ok in (("the weather source", rule.source), ("the first day", rule.dateFrom), ("the last day", rule.dateTo),
                            (f"solar or wind for {', '.join(lost)}", not lost), *((what, value is not None or not any(rule.kinds.get(c) == kind for c in kinds)) for what, kind, value in (
                                ("the performance ratio of solar (weather.performanceRatio)", "solar", rule.performanceRatio),
                                ("the cut-in wind speed of the turbine (m/s, weather.cutIn)", "wind", rule.cutIn),
                                ("the rated wind speed of the turbine (m/s, weather.ratedSpeed)", "wind", rule.ratedSpeed),
                                ("the cut-out wind speed of the turbine (m/s, weather.cutOut)", "wind", rule.cutOut)))) if not ok]
    if need:
        raise PotentialError(f"State {', '.join(need)}. Enter it in Component > Renewables > Siting, with the weather for places without a series.")
    if rule.source not in SOURCES:
        raise PotentialError(f"{rule.source!r} is no weather source; there are {', '.join(sorted(SOURCES))}.")
    try:
        if read_time(rule.dateFrom, "the first day") > read_time(rule.dateTo, "the last day"):
            raise PotentialError("The first day is after the last day.")
    except ValueError as exc:
        if isinstance(exc, PotentialError):
            raise
        raise PotentialError("The days are written like 2019-01-31.") from exc


async def fill(places: list[Place], rule: Weather, session: str) -> tuple[pd.DataFrame, dict[str, dict[str, Any]], list[str]]:
    """Availability of places from the weather.

    Args:
        places: Those without hourly availability.
        rule: Source, days, conversion and, where stated, a grid.
        session: Its limit on siting sites holds for the points that are fetched.

    Returns:
        Series with a UTC index and the row of a place as column, what each was made for, and notes.

    Raises:
        PotentialError: something is not stated, there are more points than the limit, or no point has weather.
    """
    _asked(places, rule)
    cap, notes = limits.of_session(session, "limitSitingCandidates"), []
    if rule.gridPoints:
        n = rule.gridPoints if cap is None else min(rule.gridPoints, cap)
        if n < rule.gridPoints:
            notes.append(f"{n} of the {rule.gridPoints} grid points asked for were taken: {limits.name_of('limitSitingCandidates')} is {cap}.")
        points = grid(places, n)
        v = sphere.unit([a for a, _ in points], [b for _, b in points])
        near = [int(np.argmax(v @ sphere.unit(p.lat, p.lon))) for p in places]
    else:
        points = list(dict.fromkeys((round(p.lat, 4), round(p.lon, 4)) for p in places))
        if cap is not None and len(points) > cap:
            raise PotentialError(f"The weather of {len(points)} places is needed; {limits.name_of('limitSitingCandidates')} is {cap}. State a number of grid points, or raise the limit.")
        at = {p: i for i, p in enumerate(points)}
        near = [at[round(p.lat, 4), round(p.lon, 4)] for p in places]
    wanted, gate, http = sorted(set(near)), asyncio.Semaphore(AT_ONCE), AsyncClientWrapper()

    async def one(i: int) -> dict[str, Any]:
        async with gate:
            return await fetch_point(http, *points[i], rule.dateFrom, rule.dateTo, rule.source)

    try:
        got = dict(zip(wanted, await asyncio.gather(*(one(i) for i in wanted), return_exceptions=True)))
    finally:
        await http.aclose()
    failed = [str(x) for x in got.values() if isinstance(x, BaseException)]
    columns: dict[str, pd.Series] = {}
    made: dict[str, dict[str, Any]] = {}
    for p, i in zip(places, near):
        w = got[i]
        if isinstance(w, BaseException) or not w.get("time"):
            continue
        kind = rule.kinds[p.carrier]
        cf = solar_cf(w.get("ghi") or [], rule.performanceRatio or 1.0) if kind == "solar" else wind_cf(w.get("wind_ms") or [], rule.cutIn, rule.ratedSpeed, rule.cutOut)
        times = pd.to_datetime(list(w["time"])[: len(cf)])
        columns[str(p.row)] = pd.Series(cf[: len(times)], index=times, dtype=float)
        made[str(p.row)] = {"lat": p.lat, "lon": p.lon, "kind": kind}
    if not columns:
        raise PotentialError("No place got any weather" + (f": {failed[0]}" if failed else ". The source may not have these places or days") + ".")
    if len(columns) < len(places):
        notes.append(f"{len(places) - len(columns)} place(s) got no weather and stay without availability" + (f" ({failed[0]})" if failed else "") + ".")
    notes.append(f"{len(columns)} place(s) got the weather of {len(wanted)} point(s), {rule.source}, {rule.dateFrom} to {rule.dateTo}.")
    return pd.DataFrame(columns), made, notes
