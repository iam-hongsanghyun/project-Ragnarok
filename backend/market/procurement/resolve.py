"""The rows of the tables on the snapshots of a run: every price and profile as one value for each snapshot, and everything that is missing for a run.

One reading for the check, the dry run and the build, so what the check accepts is what a run solves.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Any

import numpy as np
import pandas as pd

from backend.app.hook_registry.table import use

from . import terms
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
from .tariff import TariffRun, TariffYear
from .years import Axis, Year

parse_snapshot_labels = use("network_engine.parse_snapshot_labels")
series_index_col = use("session.series_index_col")
snapshot_labels = use("session.snapshot_labels")
carrier_renewable_class = use("utils.carrier_renewable_class")
is_series_sheet_name = use("session.is_series_sheet_name")
imported_weightings = use("network_engine.imported_weightings")
snapshots_index = use("network_engine._snapshots_index")
parse_pathway_config = use("engine.parse_pathway_config")

FLAT = ""
PERIOD = "period"


@dataclass
class OfferRun:
    """An offer on the snapshots of a run, begun in one year. An offer that can begin in several years is there once for each.

    Attributes:
        label: its name in the network.
        years: the modelled years in which it is in force.
        start: the year in which it begins; ``None`` = the run has no dates.
        profile: output for each MW [-]; 0 while it is not in force.
        price: delivered: price of the energy; settled: payment of the buyer for each MWh [currency/MWh].
        resale: delivered: what output that the site does not use brings [currency/MWh]; ``None`` = it cannot be sold.
    """

    offer: Offer
    profile: np.ndarray
    price: np.ndarray
    resale: np.ndarray | None = None
    label: str = ""
    years: list[Year] = field(default_factory=list)
    start: int | None = None

    @property
    def end(self) -> float | None:
        """The last year of its term; ``None`` = it has no end."""
        return None if self.start is None or self.offer.term_years is None else self.start + self.offer.term_years - 1

    def factor(self, year: Year) -> float:
        """What indexation makes of 1 of its prices in a year."""
        return index_factor(self.offer, self.start, year)


@dataclass(frozen=True)
class Absent:
    """An offer that is in force in no year of the run, and why."""

    offer: Offer
    reason: str


def index_factor(offer: Offer, start: int | None, year: Year) -> float:
    base = offer.price_year if offer.price_year is not None else start
    return 1.0 if not offer.indexation or base is None or year.number is None else (1.0 + offer.indexation) ** (year.number - base)


@dataclass
class SiteRun:
    """A site on the snapshots of a run."""

    site: Site
    market: np.ndarray | None = None
    gas_market: np.ndarray | None = None
    export: np.ndarray | None = None
    offers: list[OfferRun] = field(default_factory=list)
    absent: list[Absent] = field(default_factory=list)
    #: The tariffs it can be under; with more than one, exactly one is taken.
    tariffs: list[TariffRun] = field(default_factory=list)
    targets: list[tuple[Target, Year]] = field(default_factory=list)
    #: Targets for a year that the run does not model.
    other_targets: list[Target] = field(default_factory=list)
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


def match(rows: pd.Index, periods: list[float | None], times: pd.Index, of: Any | None) -> np.ndarray:
    """The row of each snapshot, -1 where there is none.

    Args:
        rows, periods: time and investment period of each row; rows without a period count for every one.
        times, of: time and investment period of each snapshot; ``None`` = the run has no periods.
    """
    if of is not None and any(p is not None for p in periods):
        keys = pd.Index([(p, t) for p, t in zip(periods, rows, strict=True)], tupleize_cols=False)
        wanted = [(float(p), t) for p, t in zip(of, times, strict=True)]
    elif of is not None and not rows.is_unique:  # a time that is there once for each period, in their order
        keys = pd.Index(list(zip(rows, pd.Series(range(len(rows))).groupby(np.asarray(rows)).cumcount(), strict=True)), tupleize_cols=False)
        wanted = list(zip(times, pd.Series(range(len(times))).groupby(np.asarray(times)).cumcount(), strict=True))
    else:
        keys, wanted = rows, times
    place: dict[Any, int] = {}
    for i, key in enumerate(keys):
        place.setdefault(key, i)
    return np.array([place.get(key, -1) for key in wanted], dtype=int)


def few(on: Axis, where: np.ndarray) -> str:
    at = [on.label(int(i)) for i in np.flatnonzero(where)]
    return f"{', '.join(at[:3])}{f' and {len(at) - 3} more' if len(at) > 3 else ''}"


class Series:
    """The columns of ``RAGNAROK_BuySeries`` and the generator profiles of the model, on the snapshots ``index``."""

    def __init__(self, model: dict[str, Any], on: Axis) -> None:
        self.model, self.axis, self.index = model, on, on.times
        rows = [r for r in rows_of(model, SERIES) if not blank(r.get(INDEX))]
        self.names = list(dict.fromkeys(k for r in rows for k in r if k not in (INDEX, PERIOD)))
        self._at = self._positions(rows, INDEX)
        self._rows = rows
        self.generators = {text(r.get("name")): r for r in rows_of(model, "generators")}

    def _positions(self, rows: list[dict[str, Any]], key: str) -> np.ndarray:
        """The row of each snapshot. In a run of several years a row counts for its ``period``, or for every year where it states none."""
        if not rows:
            return np.full(len(self.index), -1)
        of = self.axis.index.get_level_values(0).astype(int) if self.axis.several else None
        return match(axis([str(r.get(key)) for r in rows]), [as_number(r.get(PERIOD)) for r in rows], self.index, of)

    def _column(self, rows: list[dict[str, Any]], at: np.ndarray, name: str, where: str) -> np.ndarray:
        cells = [None if i < 0 else rows[i].get(name) for i in at]
        wrong = [c for c in cells if not blank(c) and as_number(c) is None]
        if wrong:
            raise ValueError(f"{where}: {wrong[0]!r} is not a number.")
        out = np.array([np.nan if blank(c) else float(c) for c in cells])
        if np.isnan(out).any():
            raise ValueError(f"{where}: no value at {self._few(np.isnan(out))}.")
        return out

    def _few(self, where: np.ndarray) -> str:
        return few(self.axis, where)

    def named(self, name: str, where: str) -> np.ndarray:
        """A series by its name. Raises ``ValueError`` when it is not there or has a gap in the run."""
        if name not in self.names:
            raise ValueError(f"{where}: there is no series {name!r} in {SERIES}. Series: {', '.join(self.names) or 'none'}.")
        if not self.axis.several and self.index.is_unique and not axis([str(r[INDEX]) for r in self._rows if not blank(r.get(name))]).is_unique:
            raise ValueError(f"{where}, series {name!r}: it has a value for each investment period, and this run has no periods. Switch on multi-year planning, or take values of one year.")
        return self._column(self._rows, self._at, name, f"{where}, series {name!r}")

    def price(self, cell: float | str | None, where: str) -> np.ndarray | None:
        return None if cell is None else self.named(cell, where) if isinstance(cell, str) else np.full(len(self.index), float(cell))

    def generator(self, name: str, where: str) -> np.ndarray:
        """``p_max_pu`` of a generator of the model."""
        rows = rows_of(self.model, "generators-p_max_pu")
        key = series_index_col(list(rows[0])) if rows else INDEX
        if any(name in r for r in rows):
            return self._column(rows, self._positions(rows, key), name, f"{where}, p_max_pu of the generator {name!r}")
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
            raise ValueError(f"{where}: profile {cell!r} is below 0 at {self._few(out < 0)}.")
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


def _starts(offer: Offer, on: Axis) -> tuple[list[int | None], str]:
    """The years in which an offer can begin in this run, and why there is none."""
    first = on.years[0].number
    if first is None:
        if offer.dated:
            raise ValueError(f"offer {offer.name!r}: start_from, start_to, term_years, indexation and price_year need investment periods, or snapshots with a date.")
        return [None], ""
    begin = first if offer.start_from is None else offer.start_from
    if offer.signed or offer.certificate:
        return [begin], ""
    end = begin if offer.start_to is None else offer.start_to
    found: list[int | None] = [y for y in on.numbers if begin <= y <= end]
    when = f"in {begin}" if begin == end else f"from {begin} to {end}"
    return found, "" if found else f"It can begin {when}, and the run models {on.said()}."


def _begun(offer: Offer, on: Axis, market: np.ndarray | None, profile: np.ndarray) -> tuple[list[OfferRun], str]:
    """An offer for each year in which it can begin, with the years in which it is in force and its prices in them; and why there is none."""
    starts, why = _starts(offer, on)
    out = []
    for start in starts:
        years = [y for y in on.years if start is None or (start <= y.number and (offer.term_years is None or y.number < start + offer.term_years))]
        if not years:
            ended = offer.term_years is not None and start < on.numbers[0]
            why = f"It {'began' if ended else 'begins'} in {start}{f' and ended after {offer.term_years:g} years' if ended else ''}, and the run models {on.said()}."
            continue
        here, price = sum(y.at for y in years), np.zeros(len(on.index))
        for y in years:
            priced, paid = offer.at_prices_of(index_factor(offer, start, y)), None if market is None else market[y.at]
            price[y.at] = terms.price_of(priced, paid, int(y.at.sum()))
        out.append(OfferRun(offer, profile * here, price, offer.excess_share * market if offer.excess_share else None, offer.name, years, start))
    if len(out) > 1:
        out = [replace(x, label=f"{offer.name}, {x.start}") for x in out]
    return out, why


def _run_of(site: Site, tables: Tables, series: Series, thinned: str, problems: list[str]) -> SiteRun:
    out, on = SiteRun(site), series.axis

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
        begun, why = tried(lambda offer=offer, market=market, profile=profile: _begun(offer, on, market, profile)) or ([], "")
        out.offers += begun
        out.absent += [] if begun else [Absent(offer, why)]
    for target in (t for t in tables.targets if t.site == site.name):
        if target.year is not None and not on.numbers:
            problems.append(f"{TARGETS}, target {target.name!r}: year is {target.year}, and the snapshots of the run have no dates. Clear year, or enter dates.")
        here = [y for y in on.years if target.year in (None, y.number)]
        out.targets += [(target, y) for y in here]
        out.other_targets += [] if here else [target]
    for program in (p for p in tables.programs if p.site == site.name):
        out.programs += tried(lambda program=program: on_snapshots(program, series.named(program.calls, f"{PROGRAMS}, program {program.name!r}, calls") if program.calls else None, on)) or []
        problems += _able(series.model, site, program)
    if out.targets or site.gas_bus:
        out.renewable = renewable_own(series.model)
    out.co2 = {text(r.get("name")): value for r in rows_of(series.model, "carriers") if (value := as_number(r.get("co2_emissions"))) is not None}
    lines = [x for x in tables.lines if x.site == site.name]
    for name in dict.fromkeys(x.tariff for x in lines):
        tariff = TariffRun(name, [x for x in lines if x.tariff == name])
        out.tariffs.append(tariff)
        problems += _tariff(tariff, site, on, thinned)
    return out


def _tariff(tariff: TariffRun, site: Site, on: Axis, thinned: str) -> list[str]:
    """Put the lines of a tariff on the snapshots of each year. Returns what keeps them from a run."""
    where = f"{TARIFFS}, tariff {tariff.name!r}"
    if not on.numbers and (dated := [x.name for x in tariff.lines if x.dated]):
        return [f"{where}, line {dated[0]!r}: from_year, to_year, change and price_year need investment periods, or snapshots with a date."]
    energy, demand = ([x for x in tariff.lines if x.part == part] for part in (ENERGY_PART, DEMAND_PART))
    try:
        holds = {x.name: terms.holds(x, on.times) for x in (*energy, *demand)}
        found = on.months() if demand or any(x.tier for x in energy) else []
    except ValueError as exc:
        return [f"{where}: {exc}"]
    tariff.years = [TariffYear(tariff.name, tariff.energy, y, [x.in_year(y.number) for x in tariff.lines if x.holds_in(y.number)], holds, found) for y in on.years]
    out = []
    empty = [y for y in tariff.years if energy and not y.sells]
    if empty:
        out.append(f"{where}: no energy line holds in {', '.join(str(y.year.number) for y in empty)}, and the run models {on.said()}. Enter a line for {'this year' if len(empty) == 1 else 'these years'} "
                   "(from_year, to_year); a price of 0 is a price.")
    open_hours = sum(((~np.any([holds[x.name] for x in y.part(ENERGY_PART)], axis=0)) & y.year.at for y in tariff.years if y.sells), np.zeros(len(on.index), dtype=bool))
    if open_hours.any():
        out.append(f"{where}: no energy line holds at {few(on, open_hours)}. Enter a line for these hours; a price of 0 is a price.")
    demand = [x for x in demand if any(x.holds_in(y.number) for y in on.years)]
    if not energy and any(x.demand_of == OF_TARIFF for x in demand):
        out.append(f"{where}: it has a demand charge and no energy line, so nothing is bought under it. Enter an energy line (a price of 0 is a price), or demand_of = {OF_METER} to charge the power of the offers.")
    why = "" if not demand else thinned or ("the hours of the model were averaged or thinned out (resampled of the site)" if site.resampled else on.broken())
    if why:
        out.append(f"{where}, line {demand[0].name!r}: a demand charge needs every hour of the run, for averaged, sampled or left-out hours hide the highest power: {why}. "
                   "Run the hours as they were measured, or remove the demand line.")
    out += [f"{where}, line {x.name!r}: its levies take more than the whole line{f' in {y.year.number}' if on.several else ''}." for y in tariff.years for x in y.lines if y.factor(x) < 0]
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


def on(model: dict[str, Any], time: Axis, thinned: str = "") -> list[SiteRun]:
    """The sites of a model on the snapshots of a run.

    Args:
        thinned: why the snapshots are not the hours of the model (a sampled run); blank = they are.

    Raises:
        ValueError: everything that keeps the tables from a run, said together.
    """
    tables = read(model)
    problems = [p.text for p in tables.problems]
    if not rows_of(model, SITES):
        problems.append(f"{SITES} has no row: make a site first (Market > Procurement > Site, or the tool make_procurement_site).")
    if why := time.too_long():
        problems.append(f"Procurement: {why}, so its bills by year cannot be told apart. Give each modelled year an investment period of its own.")
    series = Series(model, time)
    runs = [_run_of(site, tables, series, thinned, problems) for site in tables.sites]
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


def run_axis(model: dict[str, Any], options: dict[str, Any] | None = None) -> tuple[Axis, str]:
    """The snapshots that a run of these options models, before its network is built, and why they are not the hours of the model (blank = they are)."""
    pathway = parse_pathway_config((options or {}).get("pathwayConfig"))
    if several := pathway.enabled and bool(pathway.periods):
        index = snapshots_index(model, pathway)
        if not isinstance(index, pd.MultiIndex):  # every period has the same snapshots
            index = pd.MultiIndex.from_product([[p.period for p in pathway.periods], index], names=["period", "timestep"])
    else:
        index = window(model, options)
    weights = imported_weightings(model, index)
    hours = weights["objective"].to_numpy(dtype=float) if weights is not None and "objective" in weights else np.ones(len(index))
    sampled = not several and ((options or {}).get("samplingConfig") or {}).get("enabled")
    time = Axis(index, hours, {p.period: (p.objective_weight, p.years_weight) for p in pathway.periods})
    return time, "the run solves sampled blocks (samplingConfig)" if sampled else ""


def for_run(model: dict[str, Any], options: dict[str, Any] | None = None) -> list[SiteRun]:
    """:func:`on` the snapshots of :func:`run_axis`. Raises ``ValueError``."""
    return on(model, *run_axis(model, options))
