"""The rows of the tables on the snapshots of a run: every price and profile as one value for each snapshot, and everything that is missing for a run.

One reading for the check, the dry run and the build, so what the check accepts is what a run solves.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd

from backend.app.hook_registry.table import use

from . import months, terms
from .flows import side_buses
from .programs import ProgramRun, on_snapshots
from .tables import (
    DEMAND_PART,
    ENERGY_PART,
    GAS,
    INDEX,
    OF_METER,
    OF_TARIFF,
    PROGRAMS,
    SERIES,
    SITES,
    TARGETS,
    TARIFFS,
    Offer,
    Program,
    Site,
    Tables,
    Target,
    as_number,
    blank,
    read,
    rows_of,
    text,
)
from .tariff import TariffRun

parse_snapshot_labels = use("network_engine.parse_snapshot_labels")
series_index_col = use("session.series_index_col")
snapshot_labels = use("session.snapshot_labels")
carrier_renewable_class = use("utils.carrier_renewable_class")
is_series_sheet_name = use("session.is_series_sheet_name")
imported_weightings = use("network_engine.imported_weightings")

FLAT = ""


@dataclass
class OfferRun:
    """An offer on the snapshots of a run.

    Attributes:
        profile: output for each MW [-].
        price: delivered: price of the energy; settled: payment of the buyer for each MWh [currency/MWh].
        resale: delivered: what output that the site does not use brings [currency/MWh]; ``None`` = it cannot be sold.
    """

    offer: Offer
    profile: np.ndarray
    price: np.ndarray
    resale: np.ndarray | None = None


@dataclass
class SiteRun:
    """A site on the snapshots of a run."""

    site: Site
    market: np.ndarray | None = None
    gas_market: np.ndarray | None = None
    export: np.ndarray | None = None
    offers: list[OfferRun] = field(default_factory=list)
    #: The tariffs it can be under; with more than one, exactly one is taken.
    tariffs: list[TariffRun] = field(default_factory=list)
    targets: list[Target] = field(default_factory=list)
    programs: list[ProgramRun] = field(default_factory=list)
    #: (sheet, name) of an own generator or link -> whether its row, else its carrier, says it is renewable; ``None`` = neither says.
    renewable: dict[tuple[str, str], bool | None] = field(default_factory=dict)
    #: Carrier -> ``co2_emissions`` as the model states it [tCO2/MWh]; a blank one is not here.
    co2: dict[str, float] = field(default_factory=dict)

    def sold(self, energy: str) -> list[TariffRun]:
        """The tariffs for one energy."""
        return [t for t in self.tariffs if t.energy == energy]


# ── what stands where ────────────────────────────────────────────────────────

#: Sheets that hold no component of the network.
_NO_COMPONENT = ("buses", "carriers", "snapshots", "global_constraints", "shapes", "investment_periods")


def ends_of(row: dict[str, Any]) -> list[str]:
    """The buses a component stands on."""
    return [text(v) for k, v in row.items() if (k == "bus" or (k.startswith("bus") and k[3:].isdigit())) and not blank(v)]


def components(model: dict[str, Any]) -> list[str]:
    """The sheets of components."""
    return [s for s, rows in model.items() if isinstance(rows, list) and not s.startswith("RAGNAROK_") and s not in _NO_COMPONENT and not is_series_sheet_name(s) and "-" not in s]


def came_along(model: dict[str, Any], sites: list[Site], of: list[Site] | None = None) -> list[str]:
    """The buses of another carrier that lead only to the sites ``of`` (all when left out)."""
    carriers = {text(r.get("name")): text(r.get("carrier")) or "AC" for r in rows_of(model, "buses")}
    meters = {carriers[s.meter] for s in sites if s.meter in carriers}
    return side_buses({b for s in (sites if of is None else of) for b in s.named}, carriers, meters, (ends_of(row) for sheet in components(model) for row in rows_of(model, sheet)))


def axis(labels: list[str]) -> pd.Index:
    """Snapshot labels as the network has them: dates, or the texts where they are none."""
    try:
        return parse_snapshot_labels(labels)
    except (ValueError, TypeError):
        return pd.Index(labels, dtype=object)


def _few(index: pd.Index, where: np.ndarray) -> str:
    at = [str(index[i]) for i in np.flatnonzero(where)]
    return f"{', '.join(at[:3])}{f' and {len(at) - 3} more' if len(at) > 3 else ''}"


class Series:
    """The columns of ``RAGNAROK_BuySeries`` and the generator profiles of the model, on the snapshots ``index``."""

    def __init__(self, model: dict[str, Any], index: pd.Index) -> None:
        self.model, self.index = model, index
        rows = [r for r in rows_of(model, SERIES) if not blank(r.get(INDEX))]
        self.names = list(dict.fromkeys(k for r in rows for k in r if k != INDEX))
        self._at = self._positions([str(r[INDEX]) for r in rows])
        self._rows = rows
        self.generators = {text(r.get("name")): r for r in rows_of(model, "generators")}

    def _positions(self, labels: list[str]) -> np.ndarray:
        return axis(labels).get_indexer(self.index) if labels else np.full(len(self.index), -1)

    def _column(self, rows: list[dict[str, Any]], at: np.ndarray, name: str, where: str) -> np.ndarray:
        cells = [None if i < 0 else rows[i].get(name) for i in at]
        wrong = [c for c in cells if not blank(c) and as_number(c) is None]
        if wrong:
            raise ValueError(f"{where}: {wrong[0]!r} is not a number.")
        out = np.array([np.nan if blank(c) else float(c) for c in cells])
        if np.isnan(out).any():
            raise ValueError(f"{where}: no value at {_few(self.index, np.isnan(out))}.")
        return out

    def named(self, name: str, where: str) -> np.ndarray:
        """A series by its name. Raises ``ValueError`` when it is not there or has a gap in the run."""
        if name not in self.names:
            raise ValueError(f"{where}: there is no series {name!r} in {SERIES}. Series: {', '.join(self.names) or 'none'}.")
        return self._column(self._rows, self._at, name, f"{where}, series {name!r}")

    def price(self, cell: float | str | None, where: str) -> np.ndarray | None:
        return None if cell is None else self.named(cell, where) if isinstance(cell, str) else np.full(len(self.index), float(cell))

    def generator(self, name: str, where: str) -> np.ndarray:
        """``p_max_pu`` of a generator of the model."""
        rows = rows_of(self.model, "generators-p_max_pu")
        key = series_index_col(list(rows[0])) if rows else INDEX
        if any(name in r for r in rows):
            return self._column(rows, self._positions([str(r.get(key)) for r in rows]), name, f"{where}, p_max_pu of the generator {name!r}")
        stated = self.generators[name].get("p_max_pu")
        found = 1.0 if blank(stated) else as_number(stated)
        if found is None:
            raise ValueError(f"{where}: p_max_pu of the generator {name!r} is {stated!r}, which is not a number.")
        return np.full(len(self.index), found)

    def profile(self, cell: str, where: str) -> np.ndarray:
        """Output for each MW: blank = 1, a generator, a series, or 24 factors by hour of the day."""
        if cell == FLAT:
            return np.ones(len(self.index))
        in_series, in_model = cell in self.names, cell in self.generators
        if in_series and in_model:
            raise ValueError(f"{where}: profile {cell!r} is the name of a generator and of a series. Rename one of them.")
        if in_series or in_model:
            out = self.named(cell, where) if in_series else self.generator(cell, where)
        else:
            out = self._factors(cell, where)
        if (out < 0).any():
            raise ValueError(f"{where}: profile {cell!r} is below 0 at {_few(self.index, out < 0)}.")
        return out

    def _factors(self, cell: str, where: str) -> np.ndarray:
        parts = [p.strip() for p in cell.strip("[]").split(",")]
        factors = [as_number(p) for p in parts]
        if len(parts) < 2 or any(f is None for f in factors):
            raise ValueError(f"{where}: profile {cell!r} is no generator of the model, no series of {SERIES} and no list of 24 factors.")
        if len(factors) != 24:
            raise ValueError(f"{where}: profile has {len(factors)} factors; it needs 24, one for each hour of the day.")
        if not isinstance(self.index, pd.DatetimeIndex):
            raise ValueError(f"{where}: 24 factors by hour of the day need snapshots with a date and time.")
        return np.array(factors, dtype=float)[self.index.hour]


def renewable_own(model: dict[str, Any]) -> dict[tuple[str, str], bool | None]:
    """Whether each generator and link of the model is renewable: the column ``renewable`` of its row (yes or no), else that of its carrier; never its name."""
    carriers = {text(r.get("name")): carrier_renewable_class(r) for r in rows_of(model, "carriers")}
    return {(sheet, text(r.get("name"))): carriers.get(text(r.get("carrier"))) if (said := carrier_renewable_class(r)) is None else said for sheet in ("generators", "links") for r in rows_of(model, sheet)}


def _able(model: dict[str, Any], site: Site, program: Program) -> list[str]:
    """What keeps the equipment of a site from a program."""
    def gives(sheet: str, row: dict[str, Any]) -> bool:
        return text(row.get("bus")) in site.buses if sheet != "links" else text(row.get("bus0")) not in site.buses and any(b in site.buses for b in ends_of(row))

    there = [text(r.get("name")) for sheet in ("generators", "storage_units", "links") for r in rows_of(model, sheet) if gives(sheet, r)]
    where = f"{PROGRAMS}, program {program.name!r}"
    if not there:
        return [f"{where}: no own equipment makes or stores power at the site {site.name!r}, so nothing can be promised. Add it in Market > Procurement > DER."]
    gone = [e for e in program.equipment if e not in there]
    return [f"{where}: equipment names {', '.join(map(repr, gone))}, which does not make or give back power at the site {site.name!r}. There is: {', '.join(there)}."] if gone else []


def _run_of(site: Site, tables: Tables, series: Series, hours: np.ndarray, thinned: str, problems: list[str]) -> SiteRun:
    out, count = SiteRun(site), len(series.index)

    def tried(read: Callable[[], Any]) -> Any:
        try:
            return read()
        except ValueError as exc:
            problems.append(str(exc))
            return None

    where = f"{SITES}, site {site.name!r}"
    if site.price_run:
        problems.append(f"{where}: the price of the run {site.price_run!r} was not read.")
    out.market = tried(lambda: series.price(site.market_price, f"{where}, market_price"))
    out.gas_market = tried(lambda: series.price(site.gas_market_price, f"{where}, gas_market_price"))
    out.export = tried(lambda: series.price(site.export_price, f"{where}, export_price"))
    for offer in (o for o in tables.offers if o.site == site.name):
        label = f"offer {offer.name!r}"
        profile = tried(lambda offer=offer, label=label: series.profile(offer.profile, label))
        gas, market = offer.energy == GAS, out.gas_market if offer.energy == GAS else out.market
        if offer.needs_market_price and market is None:
            if not site.has_price(offer.energy):
                why = f"the structure {offer.structure}" if offer.structure != "fixed" else "the settlement" if offer.settled else "excess_share"
                problems.append(f"{label}: {why} needs a market price{' of gas' if gas else ''}, and the site {site.name!r} has none. Enter {'gas_market_price' if gas else 'market_price, or price_run and price_bus,'} in {SITES}.")
            continue
        if profile is None:
            continue
        if offer.take_share and not profile.any():
            problems.append(f"{label}: take_share is {offer.take_share:g} and its profile is 0 in every snapshot of the run.")
        price = terms.energy_price(offer, market, count) if not offer.settled else terms.payment(offer, market)
        out.offers.append(OfferRun(offer, profile, price, offer.excess_share * market if offer.excess_share else None))
    for target in (t for t in tables.targets if t.site == site.name):
        years = sorted(set(series.index.year)) if isinstance(series.index, pd.DatetimeIndex) else []
        if target.year is not None and years != [target.year]:
            problems.append(f"{TARGETS}, target {target.name!r}: year is {target.year}, and the run is in {', '.join(map(str, years)) or 'no year (its snapshots have no dates)'}; "
                            "a target for another year needs several years, which is not available yet. Clear year, or enter that of the run.")
        out.targets.append(target)
    for program in (p for p in tables.programs if p.site == site.name):
        made = tried(lambda program=program: on_snapshots(program, series.named(program.calls, f"{PROGRAMS}, program {program.name!r}, calls") if program.calls else None, series.index, hours))
        out.programs += [made] if made else []
        problems += _able(series.model, site, program)
    if out.targets or site.gas_bus:
        out.renewable = renewable_own(series.model)
    out.co2 = {text(r.get("name")): value for r in rows_of(series.model, "carriers") if (value := as_number(r.get("co2_emissions"))) is not None}
    lines = [x for x in tables.lines if x.site == site.name]
    for name in dict.fromkeys(x.tariff for x in lines):
        tariff = TariffRun(name, [x for x in lines if x.tariff == name])
        out.tariffs.append(tariff)
        problems += _tariff(tariff, site, series.index, hours, thinned)
    return out


def _tariff(tariff: TariffRun, site: Site, index: pd.Index, hours: np.ndarray, thinned: str) -> list[str]:
    """Put the lines of a tariff on the snapshots. Returns what keeps them from a run."""
    where, energy, demand = f"{TARIFFS}, tariff {tariff.name!r}", tariff.part(ENERGY_PART), tariff.part(DEMAND_PART)
    try:
        tariff.holds = {x.name: terms.holds(x, index) for x in (*energy, *demand)}
        if demand or any(x.tier for x in energy):
            tariff.months = months.months_of(index, hours)
    except ValueError as exc:
        return [f"{where}: {exc}"]
    out = []
    if energy and (open_hours := ~np.any([tariff.holds[x.name] for x in energy], axis=0)).any():
        out.append(f"{where}: no energy line holds at {_few(index, open_hours)}. Enter a line for these hours; a price of 0 is a price.")
    if not energy and any(x.demand_of == OF_TARIFF for x in demand):
        out.append(f"{where}: it has a demand charge and no energy line, so nothing is bought under it. Enter an energy line (a price of 0 is a price), or demand_of = {OF_METER} to charge the power of the offers.")
    why = "" if not demand else thinned or ("the hours of the model were averaged or thinned out (resampled of the site)" if site.resampled else months.broken(index, hours))
    if why:
        out.append(f"{where}, line {demand[0].name!r}: a demand charge needs every hour of the run, for averaged, sampled or left-out hours hide the highest power: {why}. "
                   "Run the hours as they were measured, or remove the demand line.")
    out += [f"{where}, line {x.name!r}: its levies take more than the whole line." for x in tariff.lines if tariff.factor(x) < 0]
    return out


def _refuse_empty(model: dict[str, Any], sites: list[Site], runs: list[SiteRun], tables: Tables, problems: list[str]) -> None:
    """A site needs its buses, a demand and something that may supply it."""
    known = {text(r.get("name")): text(r.get("carrier")) or "AC" for r in rows_of(model, "buses")}
    for site, run in zip(sites, runs, strict=True):
        where = f"{SITES}, site {site.name!r}"
        if gone := [b for b in site.named if b not in known]:
            problems.append(f"{where}: {', '.join(map(repr, gone))} {'is not a bus' if len(gone) == 1 else 'are not buses'} of the model.")
            continue
        buses = {*site.named, *came_along(model, sites, [site])}
        if site.gas_bus and known[site.gas_bus] == known[site.meter]:
            problems.append(f"{where}: gas_bus {site.gas_bus!r} has the carrier {known[site.meter]!r}, the one of the meter. Give the bus the carrier of the gas.")
        if not any(text(r.get("bus")) in buses for r in rows_of(model, "loads")):
            problems.append(f"{where}: no load stands on its buses ({', '.join(sorted(buses))}), so there is nothing to supply.")
        own = any(text(r.get("bus")) in buses for sheet in ("generators", "storage_units", "stores") for r in rows_of(model, sheet)) or any(
            text(v) in buses for r in rows_of(model, "links") for k, v in r.items() if k.startswith("bus"))
        bought = any(t.sells for t in run.tariffs) or any(o.delivered for o in tables.offers if o.site == site.name) or any(p.text.startswith(("RAGNAROK_BuyOffers", "RAGNAROK_BuyTariffs")) for p in tables.problems)
        gas = [text(r.get("bus")) for sheet in ("generators", "stores") for r in rows_of(model, sheet)]
        if site.gas_bus and site.gas_bus not in gas and not any(x.energy == GAS for x in [*tables.offers, *tables.lines] if x.site == site.name) and not tables.problems:
            problems.append(f"{where}: nothing supplies its gas bus {site.gas_bus!r}. Enter an offer or a tariff with energy = gas.")
        if not own and not bought:
            problems.append(f"{where}: nothing supplies it. Enter an offer that delivers energy, a tariff with an energy price, or own equipment on its buses.")


def on(model: dict[str, Any], index: pd.Index, hours: np.ndarray, thinned: str = "") -> list[SiteRun]:
    """The sites of a model on the snapshots ``index``.

    Args:
        hours: of each snapshot, in the cost.
        thinned: why the snapshots are not the hours of the model (a sampled run); blank = they are.

    Raises:
        ValueError: everything that keeps the tables from a run, said together.
    """
    tables = read(model)
    problems = [p.text for p in tables.problems]
    if not rows_of(model, SITES):
        problems.append(f"{SITES} has no row: make a site first (Market > Procurement > Site, or the tool make_procurement_site).")
    series = Series(model, index)
    runs = [_run_of(site, tables, series, hours, thinned, problems) for site in tables.sites]
    _refuse_empty(model, tables.sites, runs, tables, problems)
    if problems:
        raise ValueError(" ".join(dict.fromkeys(problems)))
    return runs


def window(model: dict[str, Any], options: dict[str, Any] | None = None) -> pd.Index:
    """The snapshots a run of these options models (``snapshotStart``, ``snapshotCount`` or ``snapshotEnd``)."""
    options, labels = options or {}, snapshot_labels(model)
    start = max(0, int(as_number(options.get("snapshotStart")) or 0))
    end, count = as_number(options.get("snapshotEnd")), as_number(options.get("snapshotCount"))
    stop = start + max(1, int(count)) if count is not None else int(end) if end is not None else len(labels)
    return axis(labels[start:stop] or labels[:1])


def for_run(model: dict[str, Any], options: dict[str, Any] | None = None) -> list[SiteRun]:
    """:func:`on` the snapshots that a run of these options models, before its network is built. Raises ``ValueError``."""
    index = window(model, options)
    weights = imported_weightings(model, index)
    hours = weights["objective"].to_numpy(dtype=float) if weights is not None and "objective" in weights else np.ones(len(index))
    sampled = ((options or {}).get("samplingConfig") or {}).get("enabled")
    return on(model, index, hours, "the run solves sampled blocks (samplingConfig)" if sampled else "")
