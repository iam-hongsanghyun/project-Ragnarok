r"""The demand every way must serve: the same yearly use by use, and the same shapes.

Algorithm:
    $$ P_{d,t} = \frac{E_{d,y}}{H_y}\,\frac{s_{d,t}}{\bar s_d}, \qquad L_{b,t} = \sum_{d \in b} P_{d,t} + \text{loads}_{b,t} $$
    ASCII: P[d,t] = E[d,y] / H[y] * s[d,t] / mean(s[d]);  L[b,t] = sum over demands at bus b, plus the rows of the sheet loads

    E: yearly use (MWh/yr), H: hours of the year (h), s: shape (-), its mean weighted by the hours of the rows, P, L: MW.

``RAGNAROK_SimDemandPath`` states the use of later years. A decision of year v uses the latest row known in v; the use that happens is the latest row known in its own
year. With ``demand`` = ``run`` the hourly MW of a stored run (``RAGNAROK_Sim_demand``) replace all of it.
"""

from __future__ import annotations

import calendar

import numpy as np

from backend.app.exchange import Row, Tables
from backend.app.exchange.lookups import Cells
from backend.app.hook_registry.table import use as from_table

from .hours import lengths
from .inputs import (
    DEMANDS,
    FIXED,
    PATH,
    SHAPES,
    SITES,
    Settings,
    hours_in_year,
    year_of_series,
)

ExchangeError = from_table("exchange.ExchangeError")
rows_of = from_table("exchange.rows_of")
find = from_table("project_finance.find")


_as_bool = from_table("network_engine._as_bool")


def yearly_use(tables: Tables, demand: Cells, year: int, known: int) -> float:
    """MWh of a demand in ``year`` as far as it is known in ``known``."""
    name = str(demand.row["demand"])
    rows = [c for c in rows_of(tables, PATH) if str(c.row["demand"]) == name]
    if not rows:
        return demand.number_in("annual_mwh", 0)
    fit = [c for c in rows if c.whole("year") == year and c.optional("known_from", -1) <= known]
    if not fit:
        raise ExchangeError(f"{PATH}: {name} has rows, but none for {year} that is known in {known}")
    return max(fit, key=lambda c: c.optional("known_from", -1)).number_in("annual_mwh", 0)


def is_open(site: Cells, year: int) -> bool:
    return site.optional("open_year", year) <= year < site.optional("close_year", year + 1)


def loads(tables: Tables, settings: Settings, year: int, known: int, series: Tables) -> dict[str, np.ndarray]:
    """bus -> MW on every row of the year."""
    labels, h = [str(r["snapshot"]) for r in series["snapshots"]], lengths(series)
    out: dict[str, np.ndarray] = {}

    def put(bus: str, mw: np.ndarray) -> None:
        out[bus] = out.get(bus, 0) + mw

    demands = rows_of(tables, DEMANDS)
    if settings.word("demand") == "run":
        rows = tables.get(FIXED) or []
        if not rows:
            raise ExchangeError(f"{FIXED}: no rows, and demand is run. Put the demand table of the run there whose hourly demand all ways use")
        at = {t: i for i, t in enumerate(labels)}
        known_rows = np.zeros(len(labels), dtype=bool)
        by_site: dict[str, np.ndarray] = {}
        for r in rows:
            i = at.get(str(r["snapshot"]))
            if i is not None:
                known_rows[i] = True
                by_site.setdefault(str(r["site"]), np.zeros(len(labels)))[i] += float(r["mw"])
        for site, mw in by_site.items():
            put(str(find(tables, SITES, "site", site, FIXED).row["bus"]), np.where(known_rows, mw, np.nan))
        if not by_site:
            raise ExchangeError(f"{FIXED}: no row in {year}")
    else:
        shapes = {str(r["snapshot"]): r for r in series.get(SHAPES) or []}
        read: dict[str, np.ndarray] = {}
        for d in demands:
            site = find(tables, SITES, "site", d.row["site"], f"{DEMANDS}, row {d.number}")
            use = yearly_use(tables, d, year, known)
            if not is_open(site, year):
                put(str(site.row["bus"]), np.zeros(len(labels)))  # every year has the same places
                continue
            shape = d.text("shape")
            if shape not in read:
                values = np.array([Cells(f"{SHAPES} ({t})", i, shapes.get(t, {})).number_in(shape, 0) for i, t in enumerate(labels, start=1)])
                mean = float((values * h).sum() / h.sum())
                if mean <= 0:
                    raise ExchangeError(f"{SHAPES}: the column {shape} is 0 in all of {year}")
                read[shape] = values / mean / hours_in_year(year)
            put(str(site.row["bus"]), use * read[shape])
    own = {str(r["snapshot"]): r for r in series.get("loads-p_set") or []}
    for c in rows_of(tables, "loads"):
        name = str(c.row.get("name") or "")
        if name and _as_bool(c.row.get("active"), True):
            varies = bool(own) and name in next(iter(own.values()))
            put(c.text("bus"), np.array([Cells(f"loads-p_set ({t})", i, own.get(t, {})).number_in(name) for i, t in enumerate(labels, start=1)]) if varies
                else np.full(len(labels), c.optional("p_set", 0.0)))
    if not out:
        raise ExchangeError(f"{DEMANDS}: no demand in {year}")
    return out


def _owner(tables: Tables, d: Cells) -> str:
    return str(find(tables, SITES, "site", d.row["site"], f"{DEMANDS}, row {d.number}").row["actor"])


def _of_run(tables: Tables, settings: Settings, year: int, d: Cells) -> dict[str, tuple[float, float]]:
    """Month -> (yearly use, monthly use) in MWh that the stored run gave a demand before it was moved, for the months it has rows of."""
    name, series = str(d.row["demand"]), year_of_series(tables, settings, year)
    labels, h, shape = [str(r["snapshot"]) for r in series["snapshots"]], lengths(series), d.text("shape")
    rows = {str(r["snapshot"]): i for i, r in enumerate(series.get(SHAPES) or [])}
    values = np.array([Cells(SHAPES, rows[t] + 1, series[SHAPES][rows[t]]).number_in(shape, 0) if t in rows else 0.0 for t in labels])
    base = np.full(len(labels), np.nan)
    at = {t: i for i, t in enumerate(labels)}
    for r in tables.get(FIXED) or []:
        i = at.get(str(r["snapshot"]))
        if i is not None and str(r["demand"]) == name and str(r["site"]) == str(d.row["site"]):
            base[i] = float(r["base_mw"])
    mean, out = float(values @ h / h.sum()), {}
    for month in dict.fromkeys(t[:7] for t in labels):
        inside = np.array([t[:7] == month for t in labels])
        there = inside & ~np.isnan(base)
        if values[there] @ h[there] > 0:
            use = float(base[there] @ h[there]) / float(values[there] @ h[there]) * mean * hours_in_year(year)
            hours = calendar.monthrange(year, int(month[-2:]))[1] * 24
            out[month] = (use, use / hours_in_year(year) * float(values[inside] @ h[inside] / h[inside].sum()) / mean * hours)
    return out


def yearly_decisions(tables: Tables, settings: Settings, step: Row, year: int) -> list[Row]:
    """``annual_demand`` decisions, so that the days of the run use what the baselines were solved for: the stated path, or the use of the stored run."""
    fixed, out = settings.word("demand") == "run", []
    for d in rows_of(tables, DEMANDS):
        if fixed:
            use, why = next((y for y, _ in _of_run(tables, settings, year, d).values()), None), "as in the run whose demand all ways use"
        else:
            path = any(str(c.row["demand"]) == str(d.row["demand"]) for c in rows_of(tables, PATH))
            use, why = yearly_use(tables, d, year, year) if path else None, f"stated for {year} in {PATH}"
        if use is not None and abs(use - d.number_in("annual_mwh", 0)) > 1e-9 * max(use, 1.0):
            out.append({"step": step["step"], "actor": _owner(tables, d), "kind": "annual_demand", "subject": d.row["demand"], "time": str(year),
                        "quantity": use, "unit": "MWh/year", "reason": why})
    return out


def monthly_decisions(tables: Tables, settings: Settings, step: Row) -> list[Row]:
    """``monthly_demand`` decisions for the months of a step in which the stored run used another part of the year's energy."""
    first, last, out = str(step["start"])[:7], str(step["end"])[:7], []
    for d, month, found in [(c, m, f) for c in rows_of(tables, DEMANDS) for m, f in _of_run(tables, settings, int(first[:4]), c).items() if first <= m <= last]:
        if abs(found[0] - d.number_in("annual_mwh", 0)) > 1e-7 * max(found[0], 1.0):
            out.append({"step": step["step"], "actor": _owner(tables, d), "kind": "monthly_demand", "subject": d.row["demand"], "time": month,
                        "quantity": found[1], "unit": "MWh", "reason": "as in the run whose demand all ways use"})
    return out


def hourly_decisions(tables: Tables, step: Row) -> list[Row]:
    """``demand`` decisions of a day that repeat the hourly demand of the stored run."""
    out: list[Row] = []
    first, last = str(step["start"]), str(step["end"])
    for r in tables.get(FIXED) or []:
        if first <= str(r["snapshot"]) <= last:
            d = find(tables, DEMANDS, "demand", r["demand"], FIXED)
            out.append({"step": step["step"], "actor": _owner(tables, d), "kind": "demand", "subject": r["demand"], "place": r["site"], "time": r["snapshot"],
                        "quantity": r["mw"], "unit": "MW", "reason": "the same hourly demand in every way"})
    if not out:
        raise ExchangeError(f"{FIXED}: no row between {first} and {last}")
    return out
