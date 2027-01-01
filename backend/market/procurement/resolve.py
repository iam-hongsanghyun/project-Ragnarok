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

from . import terms
from .tables import (
    ENERGY_PART,
    INDEX,
    SERIES,
    SITES,
    TARIFFS,
    Line,
    Offer,
    Site,
    Tables,
    as_number,
    blank,
    read,
    rows_of,
    text,
)

parse_snapshot_labels = use("network_engine.parse_snapshot_labels")
series_index_col = use("session.series_index_col")
snapshot_labels = use("session.snapshot_labels")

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
    export: np.ndarray | None = None
    offers: list[OfferRun] = field(default_factory=list)
    lines: list[Line] = field(default_factory=list)
    #: Snapshots in which each energy line of the tariff holds.
    holds: dict[str, np.ndarray] = field(default_factory=dict)

    @property
    def energy_lines(self) -> list[Line]:
        return [x for x in self.lines if x.part == ENERGY_PART]

    def tariff_price(self, count: int) -> np.ndarray:
        """The sum of the energy lines by snapshot [currency/MWh]."""
        return sum((x.price * self.holds[x.name] for x in self.energy_lines), np.zeros(count))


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


def _run_of(site: Site, tables: Tables, series: Series, problems: list[str]) -> SiteRun:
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
    out.export = tried(lambda: series.price(site.export_price, f"{where}, export_price"))
    for offer in (o for o in tables.offers if o.site == site.name):
        label = f"offer {offer.name!r}"
        profile = tried(lambda offer=offer, label=label: series.profile(offer.profile, label))
        if offer.needs_market_price and out.market is None:
            if not site.has_market_price:
                why = f"the structure {offer.structure}" if offer.structure != "fixed" else "the settlement" if not offer.delivered else "excess_share"
                problems.append(f"{label}: {why} needs a market price, and the site {site.name!r} has none. Enter market_price, or price_run and price_bus, in {SITES}.")
            continue
        if profile is None:
            continue
        if offer.take_share and not profile.any():
            problems.append(f"{label}: take_share is {offer.take_share:g} and its profile is 0 in every snapshot of the run.")
        price = terms.energy_price(offer, out.market, count) if offer.delivered else terms.payment(offer, out.market)
        out.offers.append(OfferRun(offer, profile, price, offer.excess_share * out.market if offer.excess_share else None))
    out.lines = [x for x in tables.lines if x.site == site.name]
    for line in out.energy_lines:
        found = tried(lambda line=line: terms.holds(line, series.index))
        if found is not None:
            out.holds[line.name] = found
    if out.energy_lines and len(out.holds) == len(out.energy_lines):
        open_hours = ~np.any([out.holds[x.name] for x in out.energy_lines], axis=0)
        if open_hours.any():
            problems.append(f"{TARIFFS}, tariff {out.energy_lines[0].tariff!r}: no energy line holds at {_few(series.index, open_hours)}. Enter a line for these hours; a price of 0 is a price.")
    return out


def _refuse_empty(model: dict[str, Any], sites: list[Site], runs: list[SiteRun], tables: Tables, problems: list[str]) -> None:
    """A site needs its buses, a demand and something that may supply it."""
    known = {text(r.get("name")) for r in rows_of(model, "buses")}
    for site, run in zip(sites, runs, strict=True):
        where = f"{SITES}, site {site.name!r}"
        if gone := [b for b in site.buses if b not in known]:
            problems.append(f"{where}: {', '.join(map(repr, gone))} {'is not a bus' if len(gone) == 1 else 'are not buses'} of the model.")
            continue
        buses = set(site.buses)
        if not any(text(r.get("bus")) in buses for r in rows_of(model, "loads")):
            problems.append(f"{where}: no load stands on its buses ({', '.join(site.buses)}), so there is nothing to supply.")
        own = any(text(r.get("bus")) in buses for sheet in ("generators", "storage_units", "stores") for r in rows_of(model, sheet)) or any(
            text(v) in buses for r in rows_of(model, "links") for k, v in r.items() if k.startswith("bus"))
        bought = bool(run.energy_lines) or any(o.delivered for o in tables.offers if o.site == site.name) or any(p.text.startswith(("RAGNAROK_BuyOffers", "RAGNAROK_BuyTariffs")) for p in tables.problems)
        if not own and not bought:
            problems.append(f"{where}: nothing supplies it. Enter an offer that delivers energy, a tariff with an energy price, or own equipment on its buses.")


def on(model: dict[str, Any], index: pd.Index) -> list[SiteRun]:
    """The sites of a model on the snapshots ``index``.

    Raises:
        ValueError: everything that keeps the tables from a run, said together.
    """
    tables = read(model)
    problems = [p.text for p in tables.problems]
    if not rows_of(model, SITES):
        problems.append(f"{SITES} has no row: make a site first (Market > Procurement > Site, or the tool make_procurement_site).")
    series = Series(model, index)
    runs = [_run_of(site, tables, series, problems) for site in tables.sites]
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
