"""The power every demand uses: its base use from its yearly energy and shape, and what the actors decided.

Algorithm:
    $$P_{d,t} = \\frac{E_d}{H_y}\\,\\frac{s_{d,t}}{\\bar s_d},\\qquad \\bar s_d = \\frac{\\sum_{t \\in y} s_{d,t} h_t}{\\sum_{t \\in y} h_t}$$
    ASCII: P[d,t] = E[d] / H[y] * s[d,t] / mean(s[d]); mean weighted by the hours h[t] of the year's snapshots
    P: MW, E: MWh/year, H: hours of the calendar year (h), s: shape (-), h: hours of a snapshot (h)
"""

from __future__ import annotations

import calendar
from collections import defaultdict
from typing import Any

from . import ExchangeError, Row, Tables, is_blank
from .lookups import hours_in_year, number, snapshot_hours, step_year, window

#: demand -> month (``YYYY-MM``) -> MWh, from the ``monthly_demand`` decisions.
MonthlyUse = dict[str, dict[str, float]]


def is_open(site: Row, index: int, year: int) -> bool:
    """Whether a site exists in a year: from ``open_year`` on, before ``close_year``."""
    table = "RAGNAROK_SimSites"
    return number(table, index, site, "open_year", blank=year) <= year < number(table, index, site, "close_year", blank=year + 1)


class Shapes:
    """The shapes of one year with their means over the year and its months."""

    def __init__(self, tables: Tables, year: int) -> None:
        self.year = year
        hours = {str(r["snapshot"]): snapshot_hours(r, i) for i, r in enumerate(tables.get("snapshots", []), start=1)}
        rows = [(i, r) for i, r in enumerate(tables.get("RAGNAROK_SimShapes", []), start=1) if str(r["snapshot"])[:4] == f"{year:04d}"]
        self._rows = {str(r["snapshot"]): (i, r) for i, r in rows}
        self._hours = hours
        self._means: dict[tuple[str, str], float] = {}

    def _mean(self, shape: str, start: str) -> float:
        """Mean of a shape over the snapshots whose label starts with ``start`` (a year or a month)."""
        key = (shape, start)
        if key not in self._means:
            total = weight = 0.0
            for label, (i, row) in self._rows.items():
                if label.startswith(start):
                    h = self._hours.get(label)
                    if h is None:
                        raise ExchangeError(f"RAGNAROK_SimShapes, row {i}: {label} is not in snapshots")
                    total += number("RAGNAROK_SimShapes", i, row, shape) * h
                    weight += h
            if weight <= 0 or total <= 0:
                raise ExchangeError(f"RAGNAROK_SimShapes: {shape} has no use in {start}")
            self._means[key] = total / weight
        return self._means[key]

    def base(self, demand: Row, index: int, snapshot: str, monthly: MonthlyUse) -> float:
        """MW of a demand at a snapshot before anything is moved.

        A month with a decided energy keeps its shape and is scaled to that energy.
        """
        if snapshot not in self._rows:
            raise ExchangeError(f"RAGNAROK_SimShapes: no row for {snapshot}")
        i, row = self._rows[snapshot]
        shape, month = str(demand["shape"]), snapshot[:7]
        annual = number("RAGNAROK_SimDemands", index, demand, "annual_mwh")
        mean = self._mean(shape, f"{self.year:04d}")
        mw = annual / hours_in_year(self.year) * number("RAGNAROK_SimShapes", i, row, shape) / mean
        wanted = monthly.get(demand["demand"], {}).get(month)
        if wanted is None:
            return mw
        month_hours = calendar.monthrange(self.year, int(month[-2:]))[1] * 24
        return mw * wanted / (annual / hours_in_year(self.year) * self._mean(shape, month) / mean * month_hours)


def base_demand(tables: Tables, step: Row, shapes: Shapes | None = None, monthly: MonthlyUse | None = None) -> dict[str, dict[str, float]]:
    """demand -> snapshot -> MW before anything is moved. A site that is not open uses nothing."""
    year = step_year(step)
    shapes = shapes or Shapes(tables, year)
    sites = {r["site"]: (i, r) for i, r in enumerate(tables.get("RAGNAROK_SimSites", []), start=1)}
    snapshots = [label for label, _ in window(tables, step)]
    out: dict[str, dict[str, float]] = {}
    for i, d in enumerate(tables.get("RAGNAROK_SimDemands", []), start=1):
        if d["site"] not in sites:
            raise ExchangeError(f"RAGNAROK_SimDemands, row {i}: site {d['site']} is not in RAGNAROK_SimSites")
        index, site = sites[d["site"]]
        there = is_open(site, index, year)
        out[d["demand"]] = {t: shapes.base(d, i, t, monthly or {}) if there else 0.0 for t in snapshots}
    return out


def decided_demand(tables: Tables, step: Row, shapes: Shapes | None = None, monthly: MonthlyUse | None = None) -> list[Row]:
    """The ``demand`` table of a day.

    The ``demand`` decisions of the step that name a demand say its whole use: they replace its base use. A blank ``place`` is its own
    site, a blank ``time`` every snapshot of the step. A demand nobody decided on stays as it is.
    """
    base = base_demand(tables, step, shapes, monthly)
    own = {d["demand"]: d["site"] for d in tables.get("RAGNAROK_SimDemands", [])}
    snapshots = [label for label, _ in window(tables, step)]
    decided: dict[str, dict[tuple[str, str], float]] = defaultdict(dict)
    for i, r in enumerate(tables.get("decisions", []), start=1):
        if r["kind"] != "demand" or r["step"] != step["step"]:
            continue
        name = r["subject"]
        if name not in own:
            raise ExchangeError(f"decisions, row {i}: {name} is not in RAGNAROK_SimDemands")
        if r["unit"] != "MW":
            raise ExchangeError(f"decisions, row {i}: unit of a demand is {r['unit']!r}, not MW")
        site: Any = own[name] if is_blank(r.get("place")) else r["place"]
        times = snapshots if is_blank(r.get("time")) else [str(r["time"])]
        for t in times:
            if t not in base[name]:
                raise ExchangeError(f"decisions, row {i}: {t} is not in step {step['step']}")
            if (site, t) in decided[name]:
                raise ExchangeError(f"decisions, row {i}: {name} at {site}, {t} is decided twice")
            decided[name][site, t] = number("decisions", i, r, "quantity")
    out: list[Row] = []
    for name, use in base.items():
        rows = decided.get(name)
        if rows is None:
            out += [{"demand": name, "site": own[name], "snapshot": t, "mw": mw, "base_mw": mw} for t, mw in use.items()]
            continue
        places = [own[name], *dict.fromkeys(s for s, _ in rows if s != own[name])]
        out += [{"demand": name, "site": s, "snapshot": t, "mw": rows.get((s, t), 0.0), "base_mw": use[t] if s == own[name] else 0.0}
                for s in places for t in snapshots]
    return out
