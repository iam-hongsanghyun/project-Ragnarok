"""Forecasts on the log of demand (:mod:`backend.app.log`): a forecast is computed from the original demand and the original year.

One forecast is one entry per demand sheet, and one more for the loads without a series, whose demand is one number in the ``loads`` sheet: it grows by the
same factor. What the drivers add has a shape in time, so it goes to the loads with a series. The first entry has what it did to the snapshots: they were moved by ``years``, and a trend fit keeps only the first
year of the history. Taking the entry out moves them back and puts the other years in again (:meth:`Book.insert`).

Algorithm:
    $$ d'_{c,t} = f \\, d_{c,t} \\qquad \\text{drivers: } d'_{c,t} = g \\, d_{c,t} + s_c \\, a_t $$
    ASCII: growth: new = factor * demand; drivers: new = macro_factor * demand + share * added, rounded to 6 decimals.

    d: demand of load c at snapshot t (MW) before the forecast; f: factor of the growth or of the trend (1); g, s_c, a_t: :mod:`.drivers`.
"""
from __future__ import annotations

from typing import Any

import numpy as np

from backend.app.hook_registry.table import use
from backend.app.log.book import Book, Entry, Row

from . import drivers, growth

mh = use("hook_registry.module_hooks")
kinds = use("log_app.kinds")
store = use("log_app.store")
number = use("log_app.number")
tidy = use("log_app.tidy")
model_store = use("session.model_store")
timeseries = use("session.timeseries")
flex = None
with mh.part_may_be_absent():
    flex = use("flexible.flex")

FUNCTION, KIND, SOURCE = "demand", "forecast", "Demand forecast"
DRIVERS = "drivers"


#: Shapes of an entry written before they had to be stated: it holds none, and going back in the log has to work out the numbers it wrote.
_BEFORE: dict[str, Any] = {
    "heat_profile": tuple(1.0 if 6 <= h <= 9 or 17 <= h <= 22 else 0.4 for h in range(24)), "heat_peak_month": 1,
    "ev_profile": tuple(1.0 if h >= 22 or h < 6 else 0.5 if 10 <= h <= 16 else 0.15 for h in range(24)),
}


def _effect(values: np.ndarray, amount: float, p: dict[str, Any]) -> np.ndarray:
    if p["method"] != DRIVERS:
        return values * amount
    if "stamps" not in p:  # a load with one number: it takes no part of what is added
        return np.round(values * p["factor"], 6)
    return np.round(np.nan_to_num(values, nan=0.0) * p["factor"] + amount * drivers.added_mw(
        p["stamps"], p["heat_mwh"], p["ev_mwh"], p["step_hours"], **{**_BEFORE, **drivers.shapes(p)}), 6)


def _words(p: dict[str, Any]) -> str:
    more = [f"{p[key]:,.4g} MWh {name}" for key, name in (("heat_mwh", "heat"), ("ev_mwh", "EV charging")) if p.get(key)]
    return f"forecast {p['from']} to {p['to']}, " + " + ".join([f"x {p['factor']:.6g}", *more])


def active(book: Book) -> list[Entry]:
    """The forecasts that act, the oldest first: the entry of each that has the years."""
    return [e for _id, e in sorted(book.entries.items()) if e.kind == KIND and "with" not in e.parameters]


# ── the snapshots ────────────────────────────────────────────────────────────

def _year(book: Book) -> int | None:
    labels = timeseries.snapshot_labels({"snapshots": book.rows("snapshots") or []})
    return timeseries.year_of(labels[0]) if labels else None


def _moved(label: Any, years: int) -> str:
    return timeseries.shift_snapshot_year(str(label), years)


def _move(book: Book, years: int, leap: dict[int, str]) -> None:
    """Move every snapshot, and the windows of the flexible demand, by ``years``. ``leap``: the label of a place that has to be a 29 February."""
    if not years:
        return
    count = len(book.rows("snapshots") or [])

    def moved(rows: list[Row], index: str) -> list[Row]:
        given = leap if len(rows) == count else {}
        return [{**r, index: given.get(i) or _moved(r.get(index), years)} for i, r in enumerate(rows)]

    for sheet, rows in book.model().items():
        if rows and model_store.is_series_sheet(sheet, rows):
            book.put(sheet, moved(rows, timeseries.series_index_col(list(rows[0]))))
        elif rows and sheet == "snapshots":
            book.put(sheet, moved(rows, "snapshot"))
        elif rows and flex is not None and sheet == flex.SHEET:
            book.put(sheet, [{k: _moved(v, years) if k in ("start", "end") and not flex.blank(v) else v for k, v in r.items()} for r in rows])
    book.whole = True


def _leap(parameters: dict[str, Any], key: str = "leap") -> dict[int, str]:
    """The snapshots on a 29 February that a move lost, by place, as they were in the original year."""
    return {int(i): s for i, s in (parameters.get(key) or {}).items()}


def _lost(book: Book, years: int, moved: int) -> dict[int, str]:
    """The snapshots that do not come back when they are moved by ``years`` and back. ``moved``: years they are away from the original."""
    labels = timeseries.snapshot_labels({"snapshots": book.rows("snapshots") or []})
    return {i: _moved(s, -moved) for i, s in enumerate(labels) if s[5:10] == "02-29" and _moved(_moved(s, years), -years) != _moved(s, 0)}


def _undo(book: Book, entry: Entry) -> None:
    p = entry.parameters
    if "with" in p:
        return
    others = active(book)
    rest = sum(e.parameters["years"] for e in others)
    if p["base"] is None or _year(book) != p["base"] + rest + p["years"]:
        return  # the snapshots were set to other dates since: they stay
    leap = _leap(p)
    _move(book, -p["years"], {i: _moved(s, rest) for i, s in leap.items()})
    first = _leap(p, "leap_before")
    places = book.insert(entry.id, lambda at, label: _moved(first[at], rest) if at in first else _moved(label, rest - p["moved"]))
    leap = {**{places.get(i, i): s for i, s in leap.items()}, **(first if places else {})}
    if others and leap:
        book.parameter(others[0].id, leap=leap)


def _redo(book: Book, entry: Entry, kept: dict[str, Any]) -> None:
    """What a forecast did to the snapshots, again: the same ones are taken away, also from a series written since, and the others moved."""
    p = entry.parameters
    if "with" in p:
        return
    cropped: list[Row] = []
    if times := set(kept["away"].get("snapshots", [])):
        count = len(book.rows("snapshots") or [])
        for sheet, rows in book.model().items():
            if (sheet == "snapshots" or timeseries.is_series_sheet_name(sheet)) and len(rows) == count:
                cropped += book.crop(sheet, [i for i in range(count) if i not in times])
    _move(book, p["years"], {})
    book.keep(entry.id, cropped)


kinds.register(KIND, _effect, _words, undo=_undo, redo=_redo)


# ── a forecast ───────────────────────────────────────────────────────────────

def start(book: Book, from_year: int, mode: str) -> int:
    """``replace``: take out the forecasts that act, so the next one starts from the original demand and year.

    Returns:
        The year to start from: the original one also where the year reached by the forecast was given.
    """
    before = active(book)
    if mode != "replace" or not before:
        return from_year
    first, last = before[0].parameters, before[-1].parameters
    book.remove(FUNCTION, [e.id for e in before])
    return first["from"] if from_year in (first["from"], last["to"]) else from_year


def _keep_year(book: Book, year: int) -> tuple[list[Row], dict[str, Any]]:
    """Keep only the snapshots of one year, in the sheets that have some of it. Returns the others, and what the entry has to know of them."""
    out: list[Row] = []
    known: dict[str, Any] = {}
    for sheet, rows in book.model().items():
        if not rows or not (sheet == "snapshots" or timeseries.is_series_sheet_name(sheet)):
            continue
        index = "snapshot" if sheet == "snapshots" else timeseries.series_index_col(list(rows[0]))
        kept = [i for i, r in enumerate(rows) if timeseries.year_of(r.get(index)) == year]
        if not kept or len(kept) == len(rows):
            continue
        out += book.crop(sheet, kept)
        if sheet == "snapshots" and (leap := {i: s for e in active(book) for i, s in _leap(e.parameters).items()}):
            known["leap_before"] = leap
            for n, e in enumerate(active(book)):
                book.parameter(e.id, leap={kept.index(i): s for i, s in leap.items() if i in kept} if not n else {})
    return out, known


def _write(book: Book, cells: dict[tuple[str, str], dict[str, float]], parameters: dict[str, Any], cropped: list[Row]) -> list[int]:
    """Move the snapshots and write the entries: ``cells`` has the amount of each load by sheet and column."""
    years, base = parameters["to"] - parameters["from"], _year(book)
    moved = sum(e.parameters["years"] for e in active(book))
    head = {**parameters, "years": years, "moved": moved, "base": None if base is None else base - moved}
    if leap := _lost(book, years, moved):
        head["leap"] = leap
    _move(book, years, {})
    ids: list[int] = []
    for (sheet, column), amounts in cells.items():
        entry, _changed = book.apply(FUNCTION, KIND, sheet, column, amounts, parameters=head if not ids else {**parameters, "with": ids[0]}, target="loads", source=SOURCE,
                                     mode="add", always=True, **store.now())
        ids += [] if entry is None else [entry]
    book.keep(ids[0], cropped)
    return ids


def _loads(book: Book, sheet: str) -> list[str]:
    return [n for n in book.names(sheet) if n != "period"]


def _steady(book: Book, sheets: list[str], amount: float) -> dict[tuple[str, str], dict[str, float]]:
    """The loads without a column in the demand series ``sheets`` that have one number instead: ``(sheet, column) -> {load: amount}``."""
    out: dict[tuple[str, str], dict[str, float]] = {}
    for sheet in sheets:
        component, _, column = sheet.partition("-")
        rows, series = book.rows(component) or [], book.names(sheet)
        found = {n: amount for n, i in book.names(component).items() if str(rows[i].get("name")) not in series and np.isfinite(number(rows[i].get(column)))}
        if column and found:
            out[component, column] = found
    return out


def _check_sheets(book: Book, sheets: list[str]) -> None:
    """Refuse a sheet to grow that the model has neither as a series nor as a column. ``loads-p_set`` is the default and may be absent."""
    wrong = [s for s in sheets if s != "loads-p_set" and not (timeseries.is_series_sheet_name(s) and (book.rows(s) or _steady(book, [s], 0.0)))]
    if wrong:
        raise ValueError(f"Demand forecast: the model has no demand in {', '.join(map(repr, wrong))} (growSheets). Name sheets such as loads-p_set.")


def _check_year(book: Book, from_year: int) -> None:
    """Refuse a first year that is not the year of the snapshots: they are moved by the difference, and would end in another year than asked for."""
    year = _year(book)
    if year is not None and year != from_year:
        raise ValueError(f"Demand forecast: the snapshots are of {year}, not of {from_year} (fromYear). Enter {year}, or move the snapshots first (Model > Time, retarget).")


def grow(book: Book, *, from_year: int, to_year: int, growth_pct: float | None, method: str, sheets: list[str], mode: str,
         arima_order: list[int] | None = None) -> dict[str, Any]:
    """The demand of another year by a rate or by the trend of its history. Raises ``ValueError`` where a trend cannot be fitted."""
    _check_sheets(book, sheets)
    from_year = start(book, from_year, mode)
    present = {s: rows for s in sheets if (rows := book.rows(s)) and timeseries.is_series_sheet_name(s)}
    parameters: dict[str, Any] = {"from": from_year, "to": to_year, "method": method, "growth_pct": growth_pct}
    note, cropped = "", []
    if method in growth.STAT_METHODS:
        if not present:
            raise ValueError(f"No demand series to fit ({', '.join(sorted(sheets))} not in the model).")
        factor, note = growth.estimate_growth_factor(present, from_year, to_year, method, arima_order)
        cropped, known = _keep_year(book, from_year)
        parameters = {**parameters, "growth_pct": None, **known}
    else:
        if growth_pct is None:
            raise ValueError("Demand forecast: the demand growth in % per year (growthPct) is not given. Enter it in Demand > Forecast (over MCP: forecast_demand, growth_pct).")
        factor = growth.growth_factor(growth_pct, to_year - from_year, method)
    _check_year(book, from_year)
    parameters["factor"] = tidy(factor)
    grown = {**{(s, ""): dict.fromkeys(_loads(book, s), factor) for s in present}, **_steady(book, sheets, factor)}
    ids = _write(book, grown or {("loads-p_set", ""): {}}, parameters, cropped)
    return {"fromYear": from_year, "toYear": _year(book) or to_year, "growthFactor": round(factor, 4), "grown": [s for s, _column in grown if factor != 1.0], "method": method, "note": note, "ids": ids}


def drive(book: Book, *, from_year: int, to_year: int, plan: dict[str, Any], sheets: list[str], mode: str, step_hours: float, electric: Any) -> dict[str, Any]:
    """The demand of another year by its drivers. ``plan``: the drivers as :func:`.drivers.driver_demand_forecast` takes them; ``electric``: ``rows -> columns``."""
    _check_sheets(book, sheets)
    from_year = start(book, from_year, mode)
    _check_year(book, from_year)
    present = {s: rows for s in sheets if (rows := book.rows(s)) and timeseries.is_series_sheet_name(s)}
    steady = _steady(book, sheets, 0.0)
    drivers.check_inputs(plan["gdp_growth_pct"], plan["gdp_elasticity"], plan["heat_added_gwh"], plan["ev_added_gwh"], drivers.shapes(plan))
    if plan["heat_added_gwh"] or plan["ev_added_gwh"]:
        for sheet in present:
            drivers.check_stamps(book.stamps(sheet))
    if not present and (not steady or plan["heat_added_gwh"] or plan["ev_added_gwh"]):
        raise ValueError(f"No demand series to forecast ({', '.join(sorted(sheets))} not in the model).")
    amounts: dict[tuple[str, str], dict[str, float]] = {}
    macro = drivers.macro_factor(to_year - from_year, plan["pop_growth_pct"], plan["gdp_growth_pct"], plan["gdp_elasticity"])
    steps = len(book.rows("snapshots") or [])
    meta: dict[str, Any] = {"macroFactor": macro, "heatAddedMwh": 0.0, "evAddedMwh": 0.0, "windowShareOfYear": steps * step_hours / drivers.HOURS_PER_YEAR, "columns": 0}
    for sheet, rows in present.items():
        loads = _loads(book, sheet)
        window = len(rows) * step_hours / drivers.HOURS_PER_YEAR
        amounts[sheet, ""] = drivers.energy_shares(rows, loads, electric(rows))
        meta = {
            "macroFactor": macro,
            "heatAddedMwh": plan["heat_added_gwh"] * 1000.0 * window, "evAddedMwh": plan["ev_added_gwh"] * 1000.0 * window, "windowShareOfYear": window, "columns": len(loads),
        }
    parameters = {"from": from_year, "to": to_year, "method": DRIVERS, **plan, "factor": meta["macroFactor"], "heat_mwh": meta["heatAddedMwh"], "ev_mwh": meta["evAddedMwh"],
                  "step_hours": step_hours}
    if present and not book.rows("snapshots"):
        book.put("snapshots", [{"snapshot": s} for s in book.stamps(next(iter(present)))])
    ids = _write(book, {**amounts, **steady}, parameters, [])
    digits = {"macroFactor": 6, "heatAddedMwh": 3, "evAddedMwh": 3, "windowShareOfYear": 6}
    return {"snapshots": len(book.rows(next(iter(present), "snapshots")) or []), "grown": [*present, *(s for s, _column in steady)], **{k: round(v, digits[k]) if k in digits else v for k, v in meta.items()},
            "fromYear": from_year, "toYear": _year(book) or to_year, "ids": ids}
