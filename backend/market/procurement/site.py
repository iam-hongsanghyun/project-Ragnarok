"""The site as a network of its own: taken out of a model, or made from a few inputs.

Taking it out keeps the buses of the sites and what stands on them. A bus of another carrier (a battery, heat, gas) whose connections all lead to these buses
comes along. Connections to the rest of the grid are left out: what comes from the grid is bought through offers and the tariff. Prices of a stored run and
the profile of a generator that stays behind are written into ``RAGNAROK_BuySeries`` first, so the stored run holds all that it was solved with.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from backend.app.hook_registry.table import use

from .resolve import PERIOD, Series, axis, came_along, components, ends_of, match
from .tables import (
    GAS,
    INDEX,
    OFFERS,
    PROGRAMS,
    SERIES,
    SITES,
    TARGETS,
    TARIFFS,
    Site,
    as_number,
    blank,
    names_in,
    read,
    rows_of,
    text,
)
from .years import Axis

run_store = use("history.run_store")
snapshot_labels = use("session.snapshot_labels")
series_index_col = use("session.series_index_col")

PRICES_OF_RUN = "buses-marginal_price"
#: Columns in which a sheet of a module names a component.
_NAMING = ("name", "bus", "bus0", "bus1", "unit", "asset", "component_name", "generator", "link", "line", "load", "storage_unit")
_KEPT_SHEETS = (SITES, OFFERS, TARIFFS, TARGETS, PROGRAMS, SERIES, "RAGNAROK_AppState", "RAGNAROK_Schema", "RAGNAROK_Log")


def time_of(model: dict[str, Any]) -> Axis:
    """All snapshots of a model, by period where each of them states one."""
    labels, rows = snapshot_labels(model), [r for r in model.get("snapshots") or [] if isinstance(r, dict)]
    of, times = [as_number(r.get(PERIOD)) for r in rows], axis(labels)
    return Axis(pd.MultiIndex.from_arrays([[int(p) for p in of], times], names=[PERIOD, "timestep"]) if of and None not in of else times, np.ones(len(labels)))


def at_snapshots(model: dict[str, Any], rows: list[dict[str, Any]], key: str) -> np.ndarray:
    """The row of each snapshot of the model, -1 where there is none."""
    time = time_of(model)
    return match(axis([str(r.get(key)) for r in rows]), [as_number(r.get(PERIOD)) for r in rows], time.times, time.index.get_level_values(0) if time.several else None) if rows else np.full(len(time.index), -1)


def set_series(model: dict[str, Any], name: str, values: list[float], sheet: str = SERIES) -> list[dict[str, Any]]:
    """The rows of a series sheet with the column ``name``: one value for each snapshot of the model, in its order. The other columns keep their values.

    Where a time is there once for each investment period, the rows also state the ``period``.
    """
    labels, time = snapshot_labels(model), time_of(model)
    rows = [r for r in model.get(sheet) or [] if isinstance(r, dict)]
    key = series_index_col(list(rows[0])) if rows else INDEX
    at = at_snapshots(model, rows, key)
    of = [{PERIOD: int(p)} for p in time.index.get_level_values(0)] if time.several and not time.times.is_unique else [{}] * len(labels)
    return [{INDEX: label, **({k: v for k, v in rows[i].items() if k not in (key, PERIOD)} if i >= 0 else {}), **period, name: value} for label, i, period, value in zip(labels, at, of, values, strict=True)]


def place(model: dict[str, Any], rows: Any, name: str, values: np.ndarray, sheet: str = SERIES) -> list[dict[str, Any]]:
    """The rows of a series sheet with a column of values that stand on the snapshots of a stored run.

    A snapshot of the model that the run did not solve stays blank. A run of several periods over one set of snapshots gives rows for each ``period``, and
    the other columns of the sheet are repeated in them.

    Args:
        rows: the snapshots of the values (``times``, ``periods``); ``None`` = those of the model.
    """
    time = time_of(model)
    if rows is None:
        return set_series(model, name, list(values), sheet)
    if time.several or None in rows.periods:
        at = match(rows.times, rows.periods, time.times, time.index.get_level_values(0) if time.several else None)
        return set_series(model, name, [None if i < 0 else float(values[i]) for i in at], sheet)
    held = [r for r in model.get(sheet) or [] if isinstance(r, dict)]
    key = series_index_col(list(held[0])) if held else INDEX
    at = match(axis([str(r.get(key)) for r in held]), [as_number(r.get(PERIOD)) for r in held], rows.times, np.array(rows.periods)) if held else np.full(len(values), -1)
    label = dict(zip(time.times, snapshot_labels(model), strict=True))
    return [{INDEX: label.get(t, str(t)), **({k: v for k, v in held[i].items() if k not in (key, PERIOD)} if i >= 0 else {}), PERIOD: int(p), name: float(v)}
            for t, p, i, v in zip(rows.times, rows.periods, at, values, strict=True)]


# ── prices of a stored run ───────────────────────────────────────────────────

@dataclass
class Times:
    """The snapshots that values of a stored run stand on."""

    times: pd.Index
    periods: list[float | None]


def price_of_run(run: str, bus: str) -> tuple[Times, np.ndarray]:
    """The price of ``bus`` in the stored run ``run`` and the snapshots it stands on. Raises ``ValueError`` naming what is missing."""
    sheets = run_store.run_series_sheets(run, lambda sheet: sheet == PRICES_OF_RUN)
    if sheets is None:
        raise ValueError(f"price_run: there is no stored run {run!r}.")
    rows = sheets.get(PRICES_OF_RUN) or []
    if not rows:
        raise ValueError(f"price_run: the run {run!r} has no prices by bus.")
    key = INDEX if INDEX in rows[0] else next(iter(rows[0]))
    if bus not in rows[0]:
        buses = [c for c in rows[0] if c not in (key, PERIOD)]
        raise ValueError(f"price_bus: the run {run!r} has no price at {bus!r}. Buses: {', '.join(buses[:8])}{' ...' if len(buses) > 8 else ''}.")
    return Times(axis([str(r.get(key)) for r in rows]), [as_number(r.get(PERIOD)) for r in rows]), np.array([float(r[bus]) for r in rows])


def _freeze(model: dict[str, Any], sites: list[Site], gone: set[str]) -> tuple[dict[str, Any], list[str]]:
    """Prices of stored runs and profiles of generators that stay behind, as series of the run."""
    notes: list[str] = []
    for site in (s for s in sites if s.price_run):
        name = f"price of {site.price_bus} in {site.price_run}"
        rows, values = price_of_run(site.price_run, site.price_bus)  # an hour of the run without a price is named when the series is read
        model = {**model, SERIES: place(model, rows, name, values), SITES: [
            {**r, "market_price": name, "price_run": None, "price_bus": None} if text(r.get("site")) == site.name else r for r in rows_of(model, SITES)]}
        notes.append(f"Procurement: the market price of the site {site.name} is the price of the bus {site.price_bus} in the run {site.price_run}.")
    for name in dict.fromkeys(text(r.get("profile")) for r in rows_of(model, OFFERS)):
        labels = snapshot_labels(model)
        if name in gone and labels:
            series = Series(model, time_of(model))
            if name in series.names:
                raise ValueError(f"profile {name!r} is the name of a generator and of a series. Rename one of them.")
            model = {**model, SERIES: set_series(model, name, series.generator(name, f"profile {name!r}").tolist())}
    return model, notes


# ── the site out of a model ──────────────────────────────────────────────────

def _named(names: list[str]) -> str:
    return f"{', '.join(names[:5])}{f' and {len(names) - 5} more' if len(names) > 5 else ''}"


def drop(model: dict[str, Any], gone: dict[str, set[str]], limits: bool = False) -> tuple[dict[str, Any], list[str]]:
    """``(the model without these components, what else went with them)``: also their series, and the rows of other sheets that name them.

    Args:
        gone: sheet -> names.
        limits: leave out the limits of the whole model too.
    """
    out: dict[str, Any] = {}
    lost: list[str] = []
    left = {text(r.get("name")) for s in components(model) for r in rows_of(model, s) if text(r.get("name")) not in gone.get(s, ())}
    left |= {text(r.get("name")) for r in rows_of(model, "buses") if text(r.get("name")) not in gone["buses"]} | {text(r.get("name")) for r in rows_of(model, "carriers")}
    names = set().union(*gone.values()) - left
    for sheet, rows in model.items():
        part = sheet.split("-", 1)[0]
        if not isinstance(rows, list) or sheet.startswith(_KEPT_SHEETS):
            out[sheet] = rows
        elif limits and sheet == "global_constraints":
            out[sheet] = []
            lost += [f"the limits of the whole model ({_named([text(r.get('name')) for r in rows])})"] if rows else []
        elif sheet in gone:
            out[sheet] = [r for r in rows if text(r.get("name")) not in gone[sheet]]
        elif part in gone and "-" in sheet:
            out[sheet] = [{k: v for k, v in r.items() if k not in gone[part]} for r in rows if not (sheet.endswith("-pw") and text(r.get("name")) in gone[part])]
        elif sheet.startswith("RAGNAROK_"):
            out[sheet] = [r for r in rows if not (isinstance(r, dict) and any(text(r.get(c)) in names for c in _NAMING))]
            lost += [f"{len(rows) - len(out[sheet])} row(s) of {sheet}"] if len(out[sheet]) < len(rows) else []
        else:
            out[sheet] = rows
    return out, lost


def take_out(model: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """The sites of a model as a model of their own.

    Returns:
        ``(model, notes)``. A model that holds the sites only comes back with its rows unchanged.

    Raises:
        ValueError: a bus, a stored run or a price is not there.
    """
    sites = read(model).sites
    known = [text(r.get("name")) for r in rows_of(model, "buses")]
    if not sites or any(b not in known for s in sites for b in s.named):
        return model, []  # the reading of the tables says what is wrong
    came = came_along(model, sites)
    keep = {b for s in sites for b in s.named} | set(came)
    parts = {s: [(r, ends_of(r)) for r in rows_of(model, s)] for s in components(model)}
    dropped = {s: {text(r.get("name")) for r, ends in rows if ends and not set(ends) <= keep} for s, rows in parts.items()}
    cut = len(keep) < len(known) or any(dropped.values())
    model, notes = _freeze(model, sites, dropped.get("generators", set()))
    if not cut:
        return model, notes
    out, lost = drop(model, {"buses": set(known) - keep, **dropped}, limits=True)
    crossing = [text(r.get("name")) for rows in parts.values() for r, ends in rows if len(ends) > 1 and set(ends) & keep and not set(ends) <= keep]
    notes.append(f"Procurement: the run solves the site alone, {len(keep)} of {len(known)} buses ({_named([b for b in known if b in keep])}).")
    if came:
        notes.append(f"Procurement: these buses lead to the site only, so they came along: {_named(came)}.")
    if crossing:
        notes.append(f"Procurement: connections to the grid are left out, for what comes from it is bought: {_named(crossing)}.")
    if lost:
        notes.append(f"Procurement: left out with the rest of the model: {'; '.join(lost)}.")
    return out, notes


def own_rows(model: dict[str, Any]) -> dict[str, set[str]]:
    """What belongs to the sites in the sheets of the model: their buses and what stands on them, by sheet."""
    sites = read(model).sites
    buses = {b for s in sites for b in s.named} | set(came_along(model, sites))
    return {"buses": buses, **{sheet: {text(r.get("name")) for r in rows_of(model, sheet) if set(ends_of(r)) & buses} for sheet in components(model)}}


# ── a site from a few inputs ─────────────────────────────────────────────────

def step_hours(model: dict[str, Any]) -> np.ndarray:
    """Hours each snapshot of the model stands for."""
    rows = rows_of(model, "snapshots")
    found = [next((v for c in ("generators", "objective") if (v := as_number(r.get(c))) is not None), None) for r in rows]
    if all(v is not None for v in found):
        return np.array(found, dtype=float)
    return np.full(len(rows), use("session.step_hours_of")(model))


def _load(model: dict[str, Any], *, mw: float | None, series: list[float] | None, yearly_mwh: float | None, shape: str, hours_in_year: float,
          names: tuple[str, str, str, str] = ("load_mw", "load_series", "yearly_mwh", "load_shape")) -> float | list[float]:
    """The load of a new site: one number [MW] or one for each snapshot.

    Algorithm:
        $$ d_t = E\\,\\frac{\\sum_s w_s}{8760}\\,\\frac{g_t}{\\sum_s w_s g_s} $$
        ASCII: d = E * (sum(w)/8760) * g / sum(w*g)

        d: load [MW]; E: energy of a year [MWh]; g: shape; w: hours of a snapshot [h].
    """
    labels = snapshot_labels(model)
    given = [n for n, v in zip(names, (mw, series, yearly_mwh), strict=False) if v is not None]
    if len(given) != 1:
        raise ValueError(f"Give the load of the site once: {names[0]}, {names[1]} or {names[2]}{f' (given: {chr(44).join(given)})' if given else ''}.")
    if mw is not None:
        return float(mw)
    if series is not None:
        if len(series) != len(labels):
            raise ValueError(f"{names[1]} has {len(series)} values, and the model has {len(labels)} snapshots. Give one value [MW] for each.")
        return [float(v) for v in series]
    factors, hours = Series(model, time_of(model)).profile(shape, names[3]), step_hours(model)
    energy = float(hours @ factors)
    if energy <= 0:
        raise ValueError(f"{names[3]} is 0 in every snapshot, so the yearly energy cannot be spread over it.")
    return (float(yearly_mwh or 0.0) * float(hours.sum()) / hours_in_year * factors / energy).tolist()


def make(model: dict[str, Any], *, site: str, buses: str = "", load_mw: float | None = None, load_series: list[float] | None = None, yearly_mwh: float | None = None,
         load_shape: str = "", hours_in_year: float = 8760.0, **cells: Any) -> tuple[dict[str, list[dict[str, Any]]], dict[str, list[dict[str, Any]]]]:
    """The rows of a new site: its bus and load as ordinary rows, and its row of ``RAGNAROK_BuySites``.

    Args:
        buses: buses of the model that are the site; blank = a new bus with the name of the site.
        load_mw / load_series / yearly_mwh: its load. Needed with a new bus; with ``buses`` a load is added to what stands there.
        load_shape: of ``yearly_mwh``: a generator, a series or 24 factors; blank = even.
        cells: the other columns of the row (``market_price``, ``export_price``, ``price_run``, ``price_bus``).

    Returns:
        ``(static sheets, series sheets)`` to write, each whole.
    """
    site = text(site)
    if not site:
        raise ValueError("Give the site a name.")
    if site in [text(r.get("site")) for r in rows_of(model, SITES)]:
        raise ValueError(f"There is a site {site!r} already. Change its row, or take another name.")
    known = [text(r.get("name")) for r in rows_of(model, "buses")]
    static: dict[str, list[dict[str, Any]]] = {}
    moving: dict[str, list[dict[str, Any]]] = {}
    chosen = names_in(buses, known)
    if gone := [b for b in chosen if b not in known]:
        raise ValueError(f"{', '.join(map(repr, gone))} {'is not a bus' if len(gone) == 1 else 'are not buses'} of the model.")
    if not snapshot_labels(model):
        raise ValueError("The model has no snapshots, so there is no time the site is solved for. Set them in Model > Time first.")
    if not chosen:
        if site in known:
            raise ValueError(f"There is a bus {site!r} already. Take it with buses, or give the site another name.")
        static["buses"] = [*(model.get("buses") or []), {"name": site, "carrier": "AC"}]
    if not chosen or any(v is not None for v in (load_mw, load_series, yearly_mwh)):
        load = _load(model, mw=load_mw, series=load_series, yearly_mwh=yearly_mwh, shape=text(load_shape), hours_in_year=hours_in_year)
        name = f"{site} load"
        if name in [text(r.get("name")) for r in rows_of(model, "loads")]:
            raise ValueError(f"There is a load {name!r} already.")
        static["loads"] = [*(model.get("loads") or []), {"name": name, "bus": chosen[0] if chosen else site, **({"p_set": load} if isinstance(load, float) else {})}]
        if isinstance(load, list):
            moving["loads-p_set"] = set_series(model, name, load, "loads-p_set")
    static[SITES] = [*rows_of(model, SITES), {"site": site, "buses": ", ".join(chosen or (site,)), **{k: v for k, v in cells.items() if not blank(v)}}]
    return static, moving


# ── heat and gas of a site ───────────────────────────────────────────────────

HEAT = "heat"


def add_heat(model: dict[str, Any], *, site: str, use: str = HEAT, mw: float | None = None, series: list[float] | None = None, yearly_mwh: float | None = None, shape: str = "",
             boiler_efficiency: float | None = None, boiler_mw: float | None = None, hours_in_year: float = 8760.0) -> tuple[dict[str, list[dict[str, Any]]], dict[str, list[dict[str, Any]]]]:
    """The rows that give a site its heat demand and its present boiler: a heat bus with a load, a gas bus and a link between them.

    Algorithm:
        $$ h_t = \\eta\\,g_t, \\qquad \\bar p = \\bar h / \\eta $$
        ASCII: h = eta*g;  p_nom = boiler_mw/eta

        h: heat [MW]; g: gas that is used today [MW]; eta: efficiency of the boiler [-]; p_nom: most gas the boiler takes [MW].

    Args:
        use: what is stated: ``heat`` (the heat demand) or ``gas`` (the gas the boiler uses today, which needs ``boiler_efficiency``).
        mw / series / yearly_mwh: it, once; ``shape`` spreads the yearly energy.
        boiler_efficiency: heat for each MWh of gas; blank = there is no boiler.
        boiler_mw: most heat of the boiler [MW]; blank = the highest heat demand of the model, which it serves today.

    Returns:
        ``(static sheets, series sheets)`` to write, each whole.
    """
    sites = rows_of(model, SITES)
    row = next((r for r in sites if text(r.get("site")) == text(site)), None)
    if row is None:
        raise ValueError(f"There is no site {site!r}. Sites: {', '.join(text(r.get('site')) for r in sites) or 'none; make one first'}.")
    if use not in (HEAT, GAS):
        raise ValueError(f"use is {use!r}; it must be {HEAT} (the heat demand is stated) or {GAS} (the gas the boiler uses is stated).")
    if boiler_efficiency is None and (use == GAS or boiler_mw is not None):
        raise ValueError("boiler_efficiency is missing: heat for each MWh of gas.")
    for name, value in (("boiler_efficiency", boiler_efficiency), ("boiler_mw", boiler_mw)):
        if value is not None and not value > 0:
            raise ValueError(f"{name} is {value:g}; it must be above 0.")
    name, known = text(site), {text(r.get("name")) for r in rows_of(model, "buses")}
    heat, load_name, boiler = f"{name} heat", f"{name} heat load", f"{name} boiler"
    for sheet, taken in (("buses", heat), ("loads", load_name), *((("links", boiler),) if boiler_efficiency else ())):
        if taken in {text(r.get("name")) for r in rows_of(model, sheet)}:
            raise ValueError(f"There is {taken!r} in {sheet} already. Change it in Model > Editor.")
    demand = _load(model, mw=mw, series=series, yearly_mwh=yearly_mwh, shape=text(shape), hours_in_year=hours_in_year, names=("mw", "series", "yearly_mwh", "shape"))
    if use == GAS:
        demand = [v * boiler_efficiency for v in demand] if isinstance(demand, list) else demand * boiler_efficiency
    carriers = {text(r.get("name")) for r in rows_of(model, "carriers")}
    buses, added, gas = [{"name": heat, "carrier": HEAT}], [HEAT], text(row.get("gas_bus"))
    static: dict[str, list[dict[str, Any]]] = {"loads": [*(model.get("loads") or []), {"name": load_name, "bus": heat, "carrier": HEAT, **({} if isinstance(demand, list) else {"p_set": demand})}]}
    if boiler_efficiency:
        gas = gas or f"{name} gas"
        if gas not in known:
            buses.append({"name": gas, "carrier": GAS})
            added.append(GAS)
        most = boiler_mw if boiler_mw is not None else max(demand) if isinstance(demand, list) else demand
        static["links"] = [*(model.get("links") or []), {"name": boiler, "bus0": gas, "bus1": heat, "carrier": "gas boiler", "efficiency": boiler_efficiency, "p_nom": most / boiler_efficiency}]
        added.append("gas boiler")
        static[SITES] = [{**r, "gas_bus": gas} if r is row else r for r in sites]
    static["buses"] = [*(model.get("buses") or []), *buses]
    static["carriers"] = [*(model.get("carriers") or []), *({"name": c} for c in added if c not in carriers)]
    return static, {"loads-p_set": set_series(model, load_name, demand, "loads-p_set")} if isinstance(demand, list) else {}
