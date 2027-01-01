"""The site as a network of its own: taken out of a model, or made from a few inputs.

Taking it out keeps the buses of the sites and what stands on them. A bus of another carrier (a battery, heat, gas) whose connections all lead to these buses
comes along. Connections to the rest of the grid are left out: what comes from the grid is bought through offers and the tariff. Prices of a stored run and
the profile of a generator that stays behind are written into ``RAGNAROK_BuySeries`` first, so the stored run holds all that it was solved with.
"""
from __future__ import annotations

from typing import Any

import numpy as np

from backend.app.hook_registry.table import use

from .resolve import Series, axis
from .tables import INDEX, OFFERS, SERIES, SITES, TARIFFS, Site, as_number, blank, names_in, read, rows_of, text

run_store = use("history.run_store")
snapshot_labels = use("session.snapshot_labels")
series_index_col = use("session.series_index_col")
is_series_sheet_name = use("session.is_series_sheet_name")

PRICES_OF_RUN = "buses-marginal_price"
#: Sheets that hold no component of the network.
_NO_COMPONENT = ("buses", "carriers", "snapshots", "global_constraints", "shapes", "investment_periods")
#: Columns in which a sheet of a module names a component.
_NAMING = ("name", "bus", "bus0", "bus1", "unit", "asset", "component_name", "generator", "link", "line", "load", "storage_unit")
_KEPT_SHEETS = (SITES, OFFERS, TARIFFS, SERIES, "RAGNAROK_AppState", "RAGNAROK_Schema", "RAGNAROK_Log")


def set_series(model: dict[str, Any], name: str, values: list[float], sheet: str = SERIES) -> list[dict[str, Any]]:
    """The rows of a series sheet with the column ``name``: one value for each snapshot of the model, in its order. The other columns keep their values."""
    labels = snapshot_labels(model)
    rows = [r for r in model.get(sheet) or [] if isinstance(r, dict)]
    key = series_index_col(list(rows[0])) if rows else INDEX
    at = axis([str(r.get(key)) for r in rows]).get_indexer(axis(labels)) if rows else [-1] * len(labels)
    return [{INDEX: label, **({k: v for k, v in rows[i].items() if k != key} if i >= 0 else {}), name: value} for label, i, value in zip(labels, at, values, strict=True)]


# ── prices of a stored run ───────────────────────────────────────────────────

def price_of_run(model: dict[str, Any], run: str, bus: str) -> list[float]:
    """The price of ``bus`` in the stored run ``run`` at each snapshot of the model. Raises ``ValueError`` naming what is missing."""
    sheets = run_store.run_series_sheets(run, lambda sheet: sheet == PRICES_OF_RUN)
    if sheets is None:
        raise ValueError(f"price_run: there is no stored run {run!r}.")
    rows = sheets.get(PRICES_OF_RUN) or []
    if not rows:
        raise ValueError(f"price_run: the run {run!r} has no prices by bus.")
    key = INDEX if INDEX in rows[0] else next(iter(rows[0]))
    if bus not in rows[0]:
        buses = [c for c in rows[0] if c != key]
        raise ValueError(f"price_bus: the run {run!r} has no price at {bus!r}. Buses: {', '.join(buses[:8])}{' ...' if len(buses) > 8 else ''}.")
    labels = snapshot_labels(model)
    at = axis([str(r[key]) for r in rows]).get_indexer(axis(labels))
    if (at < 0).any():
        raise ValueError(f"price_run: the run {run!r} has no price at {labels[int(np.flatnonzero(at < 0)[0])]} ({int((at < 0).sum())} of {len(labels)} snapshots of the model). "
                         "Take a run over the same snapshots.")
    return [float(rows[i][bus]) for i in at]


def _freeze(model: dict[str, Any], sites: list[Site], gone: set[str]) -> tuple[dict[str, Any], list[str]]:
    """Prices of stored runs and profiles of generators that stay behind, as series of the run."""
    notes: list[str] = []
    for site in (s for s in sites if s.price_run):
        name = f"price of {site.price_bus} in {site.price_run}"
        values = price_of_run(model, site.price_run, site.price_bus)
        model = {**model, SERIES: set_series(model, name, values), SITES: [
            {**r, "market_price": name, "price_run": None, "price_bus": None} if text(r.get("site")) == site.name else r for r in rows_of(model, SITES)]}
        notes.append(f"Procurement: the market price of the site {site.name} is the price of the bus {site.price_bus} in the run {site.price_run}.")
    for name in dict.fromkeys(text(r.get("profile")) for r in rows_of(model, OFFERS)):
        labels = snapshot_labels(model)
        if name in gone and labels:
            series = Series(model, axis(labels))
            if name in series.names:
                raise ValueError(f"profile {name!r} is the name of a generator and of a series. Rename one of them.")
            model = {**model, SERIES: set_series(model, name, series.generator(name, f"profile {name!r}").tolist())}
    return model, notes


# ── the site out of a model ──────────────────────────────────────────────────

def _ends(row: dict[str, Any]) -> list[str]:
    """The buses a component stands on."""
    return [text(v) for k, v in row.items() if (k == "bus" or (k.startswith("bus") and k[3:].isdigit())) and not blank(v)]


def _carrier(row: dict[str, Any]) -> str:
    return text(row.get("carrier")) or "AC"


def _buses(model: dict[str, Any], sites: list[Site]) -> tuple[set[str], list[str]]:
    """``(all buses of the sites, those that came along)``."""
    keep = {b for s in sites for b in s.buses}
    carriers = {text(r.get("name")): _carrier(r) for r in rows_of(model, "buses")}
    power = {carriers[s.meter] for s in sites if s.meter in carriers}
    beside: dict[str, set[str]] = {}
    for sheet in _components(model):
        for row in rows_of(model, sheet):
            ends = _ends(row)
            for end in ends if len(ends) > 1 else ():
                beside.setdefault(end, set()).update(set(ends) - {end})
    came: list[str] = []
    while new := [b for b, others in beside.items() if b not in keep and carriers.get(b) not in {None, *power} and others <= keep | {b}]:
        keep |= set(new)
        came += new
    return keep, came


def _components(model: dict[str, Any]) -> list[str]:
    return [s for s, rows in model.items() if isinstance(rows, list) and not s.startswith("RAGNAROK_") and s not in _NO_COMPONENT and not is_series_sheet_name(s) and "-" not in s]


def _named(names: list[str]) -> str:
    return f"{', '.join(names[:5])}{f' and {len(names) - 5} more' if len(names) > 5 else ''}"


def take_out(model: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """The sites of a model as a model of their own.

    Returns:
        ``(model, notes)``. A model that holds the sites only comes back with its rows unchanged.

    Raises:
        ValueError: a bus, a stored run or a price is not there.
    """
    sites = read(model).sites
    known = [text(r.get("name")) for r in rows_of(model, "buses")]
    if not sites or any(b not in known for s in sites for b in s.buses):
        return model, []  # the reading of the tables says what is wrong
    keep, came = _buses(model, sites)
    parts = {s: [(r, _ends(r)) for r in rows_of(model, s)] for s in _components(model)}
    dropped = {s: {text(r.get("name")) for r, ends in rows if ends and not set(ends) <= keep} for s, rows in parts.items()}
    cut = len(keep) < len(known) or any(dropped.values())
    model, notes = _freeze(model, sites, dropped.get("generators", set()))
    if not cut:
        return model, notes
    crossing = [text(r.get("name")) for rows in parts.values() for r, ends in rows if len(ends) > 1 and set(ends) & keep and not set(ends) <= keep]
    gone = {"buses": set(known) - keep, **dropped}
    out: dict[str, Any] = {}
    lost: list[str] = []
    left = {text(r.get("name")) for s, rows in parts.items() for r, _ in rows if text(r.get("name")) not in gone[s]} | keep | {text(r.get("name")) for r in rows_of(model, "carriers")}
    names = set().union(*gone.values()) - left
    for sheet, rows in model.items():
        part = sheet.split("-", 1)[0]
        if not isinstance(rows, list) or sheet.startswith(_KEPT_SHEETS):
            out[sheet] = rows
        elif sheet == "global_constraints":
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
    notes.append(f"Procurement: the run solves the site alone, {len(keep)} of {len(known)} buses ({_named([b for b in known if b in keep])}).")
    if came:
        notes.append(f"Procurement: these buses lead to the site only, so they came along: {_named(came)}.")
    if crossing:
        notes.append(f"Procurement: connections to the grid are left out, for what comes from it is bought: {_named(crossing)}.")
    if lost:
        notes.append(f"Procurement: left out with the rest of the model: {'; '.join(lost)}.")
    return out, notes


# ── a site from a few inputs ─────────────────────────────────────────────────

def step_hours(model: dict[str, Any]) -> np.ndarray:
    """Hours each snapshot of the model stands for."""
    rows = rows_of(model, "snapshots")
    found = [next((v for c in ("generators", "objective") if (v := as_number(r.get(c))) is not None), None) for r in rows]
    if all(v is not None for v in found):
        return np.array(found, dtype=float)
    return np.full(len(rows), use("session.step_hours_of")(model))


def _load(model: dict[str, Any], *, mw: float | None, series: list[float] | None, yearly_mwh: float | None, shape: str, hours_in_year: float) -> float | list[float]:
    """The load of a new site: one number [MW] or one for each snapshot.

    Algorithm:
        $$ d_t = E\\,\\frac{\\sum_s w_s}{8760}\\,\\frac{g_t}{\\sum_s w_s g_s} $$
        ASCII: d = E * (sum(w)/8760) * g / sum(w*g)

        d: load [MW]; E: energy of a year [MWh]; g: shape; w: hours of a snapshot [h].
    """
    labels = snapshot_labels(model)
    given = [n for n, v in (("load_mw", mw), ("load_series", series), ("yearly_mwh", yearly_mwh)) if v is not None]
    if len(given) != 1:
        raise ValueError(f"Give the load of the site once: load_mw, load_series or yearly_mwh{f' (given: {chr(44).join(given)})' if given else ''}.")
    if mw is not None:
        return float(mw)
    if series is not None:
        if len(series) != len(labels):
            raise ValueError(f"load_series has {len(series)} values, and the model has {len(labels)} snapshots. Give one value [MW] for each.")
        return [float(v) for v in series]
    factors, hours = Series(model, axis(labels)).profile(shape, "load_shape"), step_hours(model)
    energy = float(hours @ factors)
    if energy <= 0:
        raise ValueError("load_shape is 0 in every snapshot, so the yearly energy cannot be spread over it.")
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
