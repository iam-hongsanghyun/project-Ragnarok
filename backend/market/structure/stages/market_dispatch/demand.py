r"""Demand of the day by bus and hour. Companies and uses end here: the network gets one load per bus.

Algorithm:
    Demand that nobody decided on is its base demand:

    $$ D_{d,t} = \frac{E_d}{H_y}\,\frac{s_{d,t}}{\bar s_{d,y}}, \qquad \bar s_{d,y} = \frac{\sum_{t \in y} w_t s_{d,t}}{\sum_{t \in y} w_t} $$
    ASCII: D[d,t] = E[d] / H[y] * s[d,t] / mean(s[d] in year y, weighted by w)

    Decisions replace it, and the load of a bus is the sum:

    $$ L_{b,t} = \sum_{d,\,p:\ b(p) = b} \begin{cases} q_{d,p,t} & \text{somebody decided on } d \\ D_{d,t}\,[p = \text{home of } d] & \text{nobody did} \end{cases} $$
    ASCII: L[b,t] = sum over demands d and places p on bus b of the decided q[d,p,t], or of D[d,t] at its own site when nobody decided

    :math:`E_d`: annual use (MWh/a), :math:`H_y`: hours of the calendar year (h), :math:`s`: shape (-), :math:`w_t`: length of a row (h),
    :math:`q`: decided demand (MW), :math:`D, L`: demand and load (MW).

A demand that somebody decided on uses what the decisions say on the whole day, and 0 in an hour they leave out. The table ``demand`` of the clock says
the same for every demand and comes first when it is there; the hours after the day are always the base demand. A row of the PyPSA sheet ``loads`` is a
demand that does not move. A decision may name it.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from backend.app.exchange import Row, Tables
from backend.app.hook_registry.table import use

from .settings import number
from .window import Window, rows_at, times_of

ExchangeError = use("exchange.ExchangeError")
is_blank = use("exchange.is_blank")


def _by(tables: Tables, sheet: str, key: str) -> dict[str, tuple[int, Row]]:
    return {str(r[key]): (i, r) for i, r in enumerate(tables.get(sheet) or [], start=1) if not is_blank(r.get(key))}


def is_open(site: Row, year: int, where: str) -> bool:
    """Whether a site exists in ``year``: from ``open_year``, and not from ``close_year`` on."""
    begins, ends = site.get("open_year"), site.get("close_year")
    return (is_blank(begins) or number(begins, f"{where}: open_year") <= year) and (is_blank(ends) or year < number(ends, f"{where}: close_year"))


def year_hours(year: int) -> float:
    """Hours of a calendar year."""
    return 8784.0 if year % 4 == 0 and (year % 100 != 0 or year % 400 == 0) else 8760.0


def base_demand(tables: Tables, window: Window) -> dict[str, np.ndarray]:
    """MW of every row of ``RAGNAROK_SimDemands`` on the solved rows of ``window``, before anybody moves anything."""
    demands, sites = _by(tables, "RAGNAROK_SimDemands", "demand"), _by(tables, "RAGNAROK_SimSites", "site")
    if not demands:
        return {}
    shapes = tables.get("RAGNAROK_SimShapes") or []
    times = times_of(shapes, "RAGNAROK_SimShapes")
    years, wanted = times.year.to_numpy(), times.get_indexer(window.times)
    at = window.all_times.get_indexer(times)
    weight = np.where(at >= 0, window.all_hours[at], 1.0)
    read: dict[str, np.ndarray] = {}

    def shape(name: str, where: str) -> np.ndarray:
        """MW per MWh/a on the solved rows."""
        if name not in read:
            if (wanted < 0).any():
                raise ExchangeError(f"RAGNAROK_SimShapes: no row for {window.times[wanted < 0][0]}")
            if shapes and name not in shapes[0]:
                raise ExchangeError(f"{where}: RAGNAROK_SimShapes has no column {name}")
            used = np.isin(years, np.unique(years[wanted]))
            value = np.array([
                number(r.get(name), f"RAGNAROK_SimShapes, row {i}: {name}", least=0) if u else 0.0 for i, (r, u) in enumerate(zip(shapes, used, strict=True), start=1)
            ])
            out = np.empty(len(wanted))
            for y in np.unique(years[wanted]):
                own, here = years == y, years[wanted] == y
                mean = float((value * weight)[own].sum() / weight[own].sum())
                if mean <= 0:
                    raise ExchangeError(f"RAGNAROK_SimShapes: the column {name} is 0 in all of {y}")
                out[here] = value[wanted][here] / mean / year_hours(int(y))
            read[name] = out
        return read[name]

    out = {}
    for name, (i, row) in demands.items():
        where = f"RAGNAROK_SimDemands, row {i} ({name})"
        if str(row["site"]) not in sites:
            raise ExchangeError(f"{where}: RAGNAROK_SimSites has no site {row['site']}")
        j, site = sites[str(row["site"])]
        there = np.array([is_open(site, int(y), f"RAGNAROK_SimSites, row {j}") for y in window.times.year])
        out[name] = number(row["annual_mwh"], f"{where}: annual_mwh", least=0) * shape(str(row["shape"]), f"{where}: shape") * there
    return out


def _fixed_loads(tables: Tables, window: Window) -> dict[str, tuple[str, np.ndarray]]:
    """The PyPSA loads: ``name -> (bus, MW)``. A series replaces the static value, as in PyPSA."""
    _as_bool = use("network_engine._as_bool")

    rows = tables.get("loads") or []
    if not rows:
        return {}
    series = window.cut(tables["loads-p_set"], "loads-p_set") if tables.get("loads-p_set") else []
    skip = window.first - window.taken.start
    solved = series[skip : skip + len(window.times)]
    out = {}
    for i, row in enumerate(rows, start=1):
        if is_blank(row.get("name")):
            continue
        name, where = str(row["name"]), f"loads, row {i} ({row['name']})"
        if is_blank(row.get("bus")):
            raise ExchangeError(f"{where}: bus is blank")
        if not _as_bool(row.get("active"), True):
            continue
        static = 0.0 if is_blank(row.get("p_set")) else number(row["p_set"], f"{where}: p_set")
        if solved and name in solved[0]:
            mw = np.array([static if is_blank(r.get(name)) else number(r[name], f"loads-p_set: {name}") for r in solved])
        else:
            mw = np.full(len(window.times), static)
        sign = -1.0 if is_blank(row.get("sign")) else number(row["sign"], f"{where}: sign")
        out[name] = (str(row["bus"]), -sign * mw)
    return out


#: Units of power and energy a decision may be written in, as ``(unit of the tables, factor)``.
_UNITS = {
    "kW": ("MW", 1e-3), "GW": ("MW", 1e3), "kWh": ("MWh", 1e-3), "GWh": ("MWh", 1e3), "TWh": ("MWh", 1e6),
    "kWh/year": ("MWh/year", 1e-3), "GWh/year": ("MWh/year", 1e3), "TWh/year": ("MWh/year", 1e6),
}


def in_mw(row: Row, where: str = "decisions") -> Row:
    """A decision with its quantity in MW, MWh or MWh/year where it is written in a multiple of them; any other row as it is."""
    unit, factor = _UNITS.get(str(row.get("unit")).strip(), (None, 1.0))
    if unit is None or is_blank(row.get("quantity")):
        return row
    return {**row, "unit": unit, "quantity": number(row["quantity"], f"{where}: quantity") * factor}


def mw_quantity(row: Row, where: str) -> float:
    """The quantity of a decision in MW. It may be written in kW or GW."""
    row = in_mw(row, where)
    if str(row.get("unit")).strip() != "MW":
        raise ExchangeError(f"{where}: unit must be a power (MW, kW or GW), got {row.get('unit')!r}")
    return number(row["quantity"], f"{where}: quantity", least=0)


def of_kind(tables: Tables, kind: str, step: Row) -> list[tuple[str, Row]]:
    """``(where, row)`` of the decisions of one kind that answer this step. Decisions of earlier steps may be in the table too."""
    return [
        (f"decisions, row {i} ({kind} of {row['actor']}, {row['subject']})", row)
        for i, row in enumerate(tables.get("decisions") or [], start=1) if row["kind"] == kind and str(row["step"]) == str(step["step"])
    ]


class Demand:
    """Who uses how much where on the solved rows, and the load of each bus."""

    def __init__(self, tables: Tables, step: Row, window: Window) -> None:
        self.buses = {str(b["name"]) for b in tables.get("buses") or []}
        self.sites = _by(tables, "RAGNAROK_SimSites", "site")
        base, fixed = base_demand(tables, window), _fixed_loads(tables, window)
        if both := sorted(set(base) & set(fixed)):
            raise ExchangeError(f"RAGNAROK_SimDemands: {both[0]} is also a row of loads, so it would count twice")
        rows = _by(tables, "RAGNAROK_SimDemands", "demand")
        self.home = {name: str(row["site"]) for name, (_, row) in rows.items()}
        #: ``(demand, place) -> MW`` on the solved rows. The place of a PyPSA load is its bus.
        self.mw: dict[tuple[str, str], np.ndarray] = {(d, self.home[d]): v.copy() for d, v in base.items()}
        self.home |= {name: bus for name, (bus, _) in fixed.items()}
        self.mw |= {(name, bus): v.copy() for name, (bus, v) in fixed.items()}
        self._decide(tables, step, window)

    def place(self, subject: str, value: Any, where: str) -> str:
        """The site or bus of a decision; blank = where the demand is at home."""
        if subject not in self.home:
            raise ExchangeError(f"{where}: no demand has the name {subject}")
        place = self.home[subject] if is_blank(value) else str(value)
        if place not in self.sites and place not in self.buses:
            raise ExchangeError(f"{where}: place {place} is neither a site nor a bus")
        return place

    def bus(self, place: str) -> str:
        return str(self.sites[place][1]["bus"]) if place in self.sites else place

    def _decide(self, tables: Tables, step: Row, window: Window) -> None:
        said: dict[tuple[str, str], np.ndarray] = {}

        def put(where: str, subject: str, place: str, at: list[int], mw: float) -> None:
            given = said.setdefault((subject, place), np.full(window.days, np.nan))
            if not np.isnan(given[at]).all():
                raise ExchangeError(f"{where}: this hour is decided twice")
            given[at] = mw

        if tables.get("demand"):
            slot = {label: i for i, label in enumerate(window.day_labels)}
            for i, row in enumerate(tables["demand"], start=1):
                where, subject = f"demand, row {i} ({row['demand']})", str(row["demand"])
                if str(row["snapshot"]) not in slot:
                    raise ExchangeError(f"{where}: {row['snapshot']} is not in step {step['step']}")
                put(where, subject, self.place(subject, row["site"], f"{where}: site"), [slot[str(row["snapshot"])]], number(row["mw"], f"{where}: mw", least=0))
        else:
            for where, row in of_kind(tables, "demand", step):
                subject = str(row["subject"])
                place, mw = self.place(subject, row.get("place"), f"{where}: place"), mw_quantity(row, where)
                if mw and place in self.sites:
                    i, site = self.sites[place]
                    if not is_open(site, int(window.day[0].year), f"RAGNAROK_SimSites, row {i}"):
                        raise ExchangeError(f"{where}: the site {place} is not open on {window.day[0].date()}")
                put(where, subject, place, rows_at(window, row.get("time"), f"{where}: time"), mw)
        for subject in {s for s, _ in said}:
            self.mw[subject, self.home[subject]][: window.days] = 0.0
        for key, v in said.items():
            self.mw.setdefault(key, np.zeros(len(window.times)))[: window.days] = np.nan_to_num(v)

    def by_bus(self) -> dict[str, np.ndarray]:
        """MW of each bus that has a demand."""
        out: dict[str, np.ndarray] = {}
        for (subject, place), mw in self.mw.items():
            bus = self.bus(place)
            if bus not in self.buses:
                raise ExchangeError(f"buses: no bus {bus}, which has the demand {subject}")
            out[bus] = out.get(bus, 0.0) + mw
        return out
