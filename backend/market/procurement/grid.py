r"""The link with the model of the grid: a run of the whole model in which a site stands as what it draws, and a run of the site at the price of that run.

Each run takes the other by the name of a stored run, so each can be solved, stored and looked at alone; Flow hands the names on (:mod:`.loop`).

Algorithm:
    $$ \pi^k = P(L^k), \qquad A^k = D(\pi^k) - O^k, \qquad L^{k+1} = L^k + \theta\,(A^k - L^k), \qquad L^1 = \text{present load} $$
    $$ d(a, b) = \frac{\max_t |a_t - b_t|}{\max_t \max(|a_t|, |b_t|)}, \qquad c^k = \max_{\text{sites}} \max\big(d(A^k, L^k),\; d(\pi^k, \pi^{k-1})\big) $$
    ASCII: price[k] = P(load[k]);  answer[k] = draw(price[k]) - outside[k];  load[k+1] = load[k] + theta*(answer[k] - load[k]);  load[1] = present load
           d(a, b) = max over t of |a - b| / max over t of max(|a|, |b|), 0 when both are 0;  c[k] = max over the sites of max(d(answer[k], load[k]), d(price[k], price[k-1]))

    k: pass; t: snapshot; L: load that stands for the site in the grid run [MW]; pi: price at its bus, the dual value of the balance of the bus [currency/MWh]; D: power through the meter
    of the site: from the tariff and from delivered offers, less what it sells and gives to programs [MW]; O: energy of offers that the grid model does not know [MW]; A: the answer of the
    site; theta: damping, above 0 and at most 1 [-]; d: change [-], from 0 to 2; c: what the loop is stopped by, from the second pass on.

c compares the answer with the load *of the same pass*, not with the last answer. So a small theta cannot make a loop look settled: c is 0 only where the site answers the price with the very draw
that made it.

Each side takes the last answer of the other as given. An end point is a plan that is best at a price which this plan itself leads to. It is no proof that the buyer uses its power over the
price (it never counts on lowering it), nor that there is only one such point.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from backend.app.hook_registry.table import use

from .flows import EXPORT, OFFER, PROGRAM, TARIFF
from .resolve import PERIOD, axis, came_along, components, ends_of, few, match, run_axis
from .site import PRICES_OF_RUN, at_snapshots, drop, place
from .tables import INDEX, OFFERS, POWER, SITES, Offer, Site, as_number, blank, read, rows_of, text
from .years import Axis

run_store = use("history.run_store")
run_currency = use("utils.currency")
series_index_col = use("session.series_index_col")
snapshot_labels = use("session.snapshot_labels")
RUN_TO_COME = use("session.RUN_TO_COME")

#: Option of a run of the whole model in which the sites stand as what they draw.
OPTION = "procurementGridConfig"
#: Result block of such a run.
RESULT = "procurementGrid"
#: The load that stands for a site has the name of the site behind this.
LOAD = "Site draw: "
STATED, KNOWN, UNSAID = "stated", "profile", "not stated"


def name_of_price(bus: str, run: str) -> str:
    """The series that holds the price of a stored run."""
    return f"price of {bus} in {run}"


def change(a: np.ndarray, b: np.ndarray) -> float:
    """d: the largest difference over the largest size [-]."""
    size = max(np.abs(a).max(initial=0.0), np.abs(b).max(initial=0.0))
    return float(np.abs(a - b).max(initial=0.0) / size) if size > 0 else 0.0


# ── a series of a stored run ─────────────────────────────────────────────────

@dataclass
class Stored:
    """A sheet of result series of a stored run."""

    run: str
    rows: list[dict[str, Any]]

    def __post_init__(self) -> None:
        self.key = series_index_col(list(self.rows[0])) if self.rows else INDEX
        self.times = axis([str(r.get(self.key)) for r in self.rows]) if self.rows else pd.Index([])
        self.periods = [as_number(r.get(PERIOD)) for r in self.rows]

    def values(self, names: list[str]) -> np.ndarray:
        """The sum of these columns; one that is not there counts 0, as the store leaves out what is 0 throughout."""
        return np.array([sum(float(r.get(n) or 0.0) for n in names) for r in self.rows])

    def on(self, other: Stored | Axis) -> np.ndarray:
        """The row of each snapshot of ``other``, -1 where there is none."""
        times, of = (other.times, np.array(other.periods)) if isinstance(other, Stored) else (other.times, other.index.get_level_values(0) if other.several else None)
        return match(self.times, self.periods, times, None if of is None or None in list(of) else of)


def stored(run: str, sheet: str) -> Stored:
    found = run_store.run_series_sheets(run, lambda s: s == sheet)
    if found is None:
        raise ValueError(f"there is no stored run {run!r}.")
    return Stored(run, found.get(sheet) or [])


def block(run: str, key: str, options: dict[str, Any] | None, what: str) -> dict[str, Any]:
    """A result block of a stored run in the currency of this one. Raises ``ValueError`` naming the run."""
    found = run_store.get_run_analytics(run) if run_store.run_exists(run) else None
    if found is None:
        raise ValueError(f"there is no stored run {run!r}.")
    held = (found.get("result") or {}).get(key)
    if not held:
        raise ValueError(f"the run {run!r} {what}.")
    theirs, ours = run_currency.of_run(found.get("options")), run_currency.of_run(options)
    if theirs != ours:
        raise ValueError(f"the run {run!r} is in {theirs}, and this project is in {ours}. Solve it again in the currency of the project.")
    return held


def _same_hours(rows: Stored, model: dict[str, Any], options: dict[str, Any] | None, what: str) -> None:
    time, _ = run_axis(model, options)
    if (lost := rows.on(time) < 0).any():
        raise ValueError(f"the run {rows.run!r} has no {what} at {few(time, lost)} ({int(lost.sum())} of {len(time.index)} snapshots of this run). "
                         "Both runs need the same hours and the same years: solve it again with the window and the periods of this run.")


# ── where a site stands in the grid ──────────────────────────────────────────

def _in_use(row: dict[str, Any]) -> bool:
    return text(row.get("active")).lower() not in ("false", "no", "0", "0.0")


def places(model: dict[str, Any], sites: list[Site]) -> tuple[dict[str, str], dict[str, set[str]], dict[str, set[str]]]:
    """``(site -> its bus in the grid, sheet -> names of its own that a grid run leaves out, site -> its power buses)``.

    The bus is that of the meter. A site whose buses no connection joins to the grid (one made from a few inputs) stands at its ``price_bus``.
    Lines, transformers and links between two power buses of a site stay where power of the grid can pass them: where the grid is joined elsewhere than at the meter.

    Raises:
        ValueError: a bus is not there, or nothing says where the site draws.
    """
    carriers = {text(r.get("name")): text(r.get("carrier")) or "AC" for r in rows_of(model, "buses")}
    parts = [(sheet, text(r.get("name")), set(ends_of(r)), _in_use(r)) for sheet in components(model) for r in rows_of(model, sheet)]
    at: dict[str, str] = {}
    power: dict[str, set[str]] = {}
    gone: dict[str, set[str]] = {"buses": set()}
    for site in sites:
        where = f"{SITES}, site {site.name!r}"
        if lost := [b for b in site.named if b not in carriers]:
            raise ValueError(f"{where}: {', '.join(map(repr, lost))} {'is not a bus' if len(lost) == 1 else 'are not buses'} of the model.")
        own = {b for b in site.buses if carriers[b] == carriers[site.meter]}
        whole = {*site.named, *came_along(model, sites, [site])}
        joins = {b for _, _, ends, on in parts if on and ends - whole for b in ends & whole}
        power[site.name] = own
        through = bool(joins & own - {site.meter})
        if joins & own:
            at[site.name] = site.meter
        elif not site.price_bus:
            raise ValueError(f"{where}: no line, transformer or link joins its bus {site.meter!r} to the rest of the model, so the run does not know where in the grid it draws. Enter price_bus, the bus of the grid model.")
        elif site.price_bus not in carriers or site.price_bus in whole:
            raise ValueError(f"{where}: price_bus {site.price_bus!r} is {'one of its own buses' if site.price_bus in whole else 'not a bus of the model'}. Enter the bus of the grid model at which it draws.")
        else:
            at[site.name] = site.price_bus
        gone["buses"] |= whole - joins - (own if through else {site.meter} if joins & own else set())
        for sheet, name, ends, _ in parts:
            if ends and ends <= whole and not (through and len(ends) > 1 and ends <= own):
                gone.setdefault(sheet, set()).add(name)
    return at, gone, power


def present_load(model: dict[str, Any], buses: set[str]) -> np.ndarray:
    """The loads on these buses as the model states them [MW by snapshot of the model]."""
    series = rows_of(model, "loads-p_set")
    key = series_index_col(list(series[0])) if series else INDEX
    place_, out = at_snapshots(model, series, key), np.zeros(len(snapshot_labels(model)))
    for row in rows_of(model, "loads"):
        if text(row.get("bus")) not in buses or not _in_use(row):
            continue
        name, flat = text(row.get("name")), as_number(row.get("p_set")) or 0.0
        cells = [as_number(series[i].get(name)) if i >= 0 else None for i in place_]
        out -= (as_number(row.get("sign")) or -1.0) * np.array([flat if c is None else c for c in cells])
    return out


# ── the run of the grid ──────────────────────────────────────────────────────

def _sites(model: dict[str, Any]) -> list[Site]:
    tables = read(model)
    if wrong := [p.text for p in tables.problems if p.text.startswith(SITES)]:
        raise ValueError(" ".join(wrong))
    if not tables.sites:
        raise ValueError(f"{SITES} has no row: make a site first (Market > Procurement > Site, or the tool make_procurement_site).")
    return tables.sites


def damping_of(cfg: dict[str, Any]) -> float:
    """theta; 1 where it is blank."""
    if blank(cfg.get("damping")):
        return 1.0
    found = as_number(cfg["damping"])
    if found is None or not 0 < found <= 1:
        raise ValueError(f"{OPTION}.damping is {cfg['damping']!r}; it must be above 0 and at most 1. Blank = no damping.")
    return found


def stand_in(model: dict[str, Any], options: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """The model with each site as one load at its bus, and what was done, for the options of the run. The rows that are handed in do not change.

    Raises:
        ValueError: a run, a bus or an hour that does not fit, by its name.
    """
    cfg, sites = options.get(OPTION) or {}, _sites(model)
    theta, at, notes = damping_of(cfg), {}, []
    at, gone, power = places(model, sites)
    answer = text(cfg.get("siteRun"))
    before = text(cfg.get("beforeRun"))
    found = None
    if answer and answer != RUN_TO_COME:
        market = (block(answer, "procurement", options, "did not solve a site") or {}).get("market")
        if not market:
            raise ValueError(f"the run {answer!r} was not solved at the price of a grid run (procurementConfig.gridRun), so it does not say what its site draws from this grid.")
        found, draws = {s["site"]: s for s in market["sites"]}, stored(answer, "generators-p")
        _same_hours(draws, model, options, "draw of the site")
        if theta < 1 and not before:
            raise ValueError(f"{OPTION}.damping is {theta:g}, which needs the grid run before this one: {OPTION}.beforeRun.")
    names = {text(r.get("name")) for r in rows_of(model, "loads")}
    out, lost = drop(model, gone)
    for site in sites:
        name = f"{LOAD}{site.name}"
        if name in names:
            raise ValueError(f"The model has a load {name!r}, and the run needs this name for what the site draws. Rename the load.")
        out = {**out, "loads": [*rows_of(out, "loads"), {"name": name, "bus": at[site.name], "carrier": next((text(r.get("carrier")) for r in rows_of(model, "buses") if text(r.get("name")) == at[site.name]), "")}]}
        if found is None:
            out["loads-p_set"] = place(out, None, name, present_load(model, power[site.name]), "loads-p_set")
            continue
        if site.name not in found:
            raise ValueError(f"the run {answer!r} has no site {site.name!r}. Its sites: {', '.join(found)}.")
        here = found[site.name]
        load = draws.values(here["through"]) - draws.values(here["outside"])
        if theta < 1:
            last = stored(before, "loads-p")
            where = last.on(draws)
            if (where < 0).any() or not last.rows or not any(name in r for r in last.rows):
                raise ValueError(f"the run {before!r} has no load {name!r} in the hours of the run {answer!r}, so the draw cannot be damped.")
            held = last.values([name])[where]
            load = held + theta * (load - held)
        out["loads-p_set"] = place(out, draws, name, load, "loads-p_set")
    counted = ", ".join(f"{s.name} at {at[s.name]}" for s in sites)
    source = "its present load" if found is None else f"what it drew in the run {answer}" + (f", a share of {theta:g} of the way from the load of the run {before}" if theta < 1 else "")
    notes.append(f"Procurement: the whole model is solved with each site as one load ({counted}): {source}. Its own loads, equipment and storage are left out, so they count once, in the run of the site.")
    if any(text(r.get("type")) for r in rows_of(model, "global_constraints")):
        notes.append("Procurement: the limits of the whole model do not see the equipment of a site, which is not in this run.")
    if lost:
        notes.append(f"Procurement: left out with the equipment of the sites: {'; '.join(lost)}.")
    return out, {"sites": [{"site": s.name, "bus": at[s.name], "load": f"{LOAD}{s.name}"} for s in sites], "start": found is None, "notes": notes}


def results(ctx: Any) -> dict[str, Any] | None:
    """The result block of a grid run: load and price of each site, and how far the price moved from the grid run before it."""
    cfg = (ctx.options or {}).get(OPTION) or {}
    record = cfg.get("applied")
    if not record:
        return None
    n = ctx.network
    time = Axis.of_network(n)
    hours = n.snapshot_weightings["generators"].to_numpy(dtype=float)
    before = text(cfg.get("beforeRun"))
    last = stored(before, PRICES_OF_RUN) if before else None
    sites = []
    for site in record["sites"]:
        price = n.buses_t.marginal_price[site["bus"]].to_numpy(dtype=float) if site["bus"] in n.buses_t.marginal_price.columns else np.full(len(hours), np.nan)
        load = n.loads_t.p[site["load"]].to_numpy(dtype=float)
        row = {**site, "loadMwh": float(hours @ load), "peakMw": float(load.max(initial=0.0)), "meanPrice": float(hours @ price / hours.sum()), "lowestPrice": float(price.min()), "highestPrice": float(price.max()),
               "priceChange": None, "priceMoved": None}
        if last is not None:
            where = last.on(time)
            if (where >= 0).all() and last.rows and site["bus"] in last.rows[0]:
                old = last.values([site["bus"]])[where]
                row |= {"priceChange": change(price, old), "priceMoved": float(np.abs(price - old).max())}
        sites.append(row)
    model = getattr(n, "model", None)
    whole = bool(model is not None and (len(model.binaries) or len(model.integers)))
    return {"sites": sites, "start": record["start"], "siteRun": text(cfg.get("siteRun")), "beforeRun": before, "damping": damping_of(cfg), "wholeNumbers": whole, "notes": record["notes"]}


# ── the run of the site ──────────────────────────────────────────────────────

def in_grid(offer: Offer, generators: set[str]) -> tuple[bool, str]:
    """Whether the energy of an offer is in the grid model already, and what says so. Where nothing does, it counts as if it were, and the result names the offer."""
    if offer.in_grid is not None:
        return offer.in_grid, STATED
    return True, KNOWN if offer.profile in generators else UNSAID


def priced(model: dict[str, Any], options: dict[str, Any], run: str) -> tuple[dict[str, Any], dict[str, Any], list[str]]:
    """``(the model with the price of a grid run as the market price of each site, what the run has to know of that run, notes)``.

    Raises:
        ValueError: the run, a site, a price or an hour that is not there, by its name.
    """
    sites, tables = _sites(model), read(model)
    own = places(model, sites)[1].get("generators", set())
    generators = {text(r.get("name")) for r in rows_of(model, "generators")} - own
    record: dict[str, Any] = {"offers": {o.name: list(in_grid(o, generators)) for o in tables.offers if o.delivered and o.energy == POWER}}
    rows = rows_of(model, SITES)

    def at(row: dict[str, Any], price: Any) -> dict[str, Any]:
        return {**{k: v for k, v in row.items() if k not in ("price_run", "price_bus")}, "market_price": price}

    if run == RUN_TO_COME:
        return {**model, SITES: [at(r, 0.0) for r in rows]}, {**record, "sites": {}}, []
    found = block(run, RESULT, options, f"is no run of the grid with the sites in it ({OPTION}.enabled)")
    if found["wholeNumbers"]:
        raise ValueError(f"the run {run!r} has whole numbers (unit commitment), and such a problem has no prices. Solve it with Force LP.")
    prices = stored(run, PRICES_OF_RUN)
    _same_hours(prices, model, options, "price")
    of = {s["site"]: s for s in found["sites"]}
    notes = []
    for site in sites:
        if site.name not in of:
            raise ValueError(f"the run {run!r} has no site {site.name!r}. Its sites: {', '.join(of)}.")
        bus = of[site.name]["bus"]
        if not any(bus in r for r in prices.rows):
            raise ValueError(f"the run {run!r} has no price at {bus!r}.")
        name = name_of_price(bus, run)
        model = {**model, "RAGNAROK_BuySeries": place(model, prices, name, prices.values([bus]), "RAGNAROK_BuySeries")}
        rows = [at(r, name) if text(r.get("site")) == site.name else r for r in rows]
        notes.append(f"Procurement: the market price of the site {site.name} is the price of the bus {bus} in the grid run {run}" + (", in the place of the market price of its table." if site.has_market_price else "."))
    return {**model, SITES: rows}, {**record, "sites": {name: {k: s[k] for k in ("bus", "load", "priceChange", "priceMoved")} for name, s in of.items()}}, notes


def market(run: Any, grid_run: str, record: dict[str, Any]) -> dict[str, Any]:
    """The part ``market`` of the result of a site run at the price of a grid run: what the site answers, against the load it had in that run."""
    hours = run.hours
    loads = stored(grid_run, "loads-p")
    here = loads.on(run.axis)
    sites, unsaid = [], []
    for s in run.sites:
        of = record["sites"][s.site.name]
        offers = [x for x in s.offers if x.offer.delivered and x.offer.energy == POWER]
        outside = [OFFER + x.label for x in offers if not record["offers"][x.offer.name][0]]
        through = [OFFER + x.label for x in offers] + [TARIFF + t.name for t in s.tariffs if t.sells and t.energy == POWER] + [PROGRAM + x.label for x in s.programs]
        through += [EXPORT + s.site.name] if s.export is not None else []
        draw = sum((run.power(g) for g in through), np.zeros(len(hours)))
        energy = sum((run.power(g) for g in outside), np.zeros(len(hours)))
        answer, load = draw - energy, loads.values([of["load"]])[here]
        rows = []
        for name in dict.fromkeys(x.offer.name for x in offers):
            known, why = record["offers"][name]
            mwh = float(hours @ sum(run.power(OFFER + x.label) for x in offers if x.offer.name == name))
            rows.append({"offer": name, "inGrid": known, "said": why, "energyMwh": mwh})
            unsaid += [name] if why == UNSAID else []
        gap, moved = change(answer, load), of["priceChange"]
        price = s.market if s.market is not None else np.zeros(len(hours))
        sites.append({
            "site": s.site.name, "bus": of["bus"], "through": through, "outside": outside, "offers": rows, "meanPrice": float(hours @ price / hours.sum()),
            "drawMwh": float(hours @ draw), "outsideMwh": float(hours @ energy), "answerMwh": float(hours @ answer), "loadMwh": float(hours @ load),
            "drawChange": gap, "drawMoved": float(np.abs(answer - load).max(initial=0.0)), "priceChange": moved, "priceMoved": of["priceMoved"],
            "change": None if moved is None else max(gap, moved), "followsPrice": any(x.offer.needs_market_price for x in s.offers),
        })
    changes = [s["change"] for s in sites]
    notes = []
    if unsaid:
        notes.append(f"Nothing says whether the energy of {', '.join(unsaid)} is in the grid model already. It was taken to be: the grid makes all that the site draws. If it comes from outside, enter no in in_grid of {OFFERS}.")
    if out := [o["offer"] for s in sites for o in s["offers"] if not o["inGrid"]]:
        notes.append(f"The energy of {', '.join(out)} comes from outside the grid model (in_grid = no): it meets a part of the draw at the bus of the site, and the grid makes the rest.")
    if still := [s["site"] for s in sites if not s["followsPrice"]]:
        notes.append(f"No offer of {', '.join(still)} follows the market price, so its plan is the same at every price of the grid.")
    return {"gridRun": grid_run, "sites": sites, "change": None if None in changes else max(changes), "notes": notes}
