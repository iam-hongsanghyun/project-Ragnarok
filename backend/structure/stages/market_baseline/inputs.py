"""The settings of the baselines (``RAGNAROK_SimBaseline``) and the sheets of one year. Nothing is chosen for the user: a blank value stops."""

from __future__ import annotations

import calendar
from dataclasses import dataclass

from backend.app.exchange import Tables
from backend.app.exchange.lookups import Cells
from backend.app.hook_registry.table import use

ASSET_SHEETS = use("exchange.ASSET_SHEETS")
ExchangeError = use("exchange.ExchangeError")
check = use("exchange.check")
is_blank = use("exchange.is_blank")
rows_of = use("exchange.rows_of")
entry = use("exchange.entry")
limits = use("exchange.limits")
LINES = use("project_finance.LINES")

SETTINGS, PERIODS = "RAGNAROK_SimBaseline", "RAGNAROK_SimBaselinePeriods"
PLAN, PATH = "RAGNAROK_SimLinePlan", "RAGNAROK_SimDemandPath"
DEMANDS, SITES, SHAPES = "RAGNAROK_SimDemands", "RAGNAROK_SimSites", "RAGNAROK_SimShapes"
#: The ``demand`` table of a stored run, for the same hourly demand in every way (``demand`` = ``run``).
FIXED = "RAGNAROK_Sim_demand"
#: Who the memory rows of a baseline belong to. It is no actor.
OWNER = "baseline"

#: name -> what it may be. ``None`` is a number.
NAMES: dict[str, tuple[str, ...] | None] = {
    "time": ("all", "periods"), "peak_days": None, "series_year": None, "demand": ("uses", "run"), "retirement": ("whole", "none"), "retire_years": None,
    "project_cost": ("policy", "no_policy"), "discount_rate": None, "last_year": None, "mip_gap": None, "curtailed_carriers": (),
    "peak_dates": (), "peak_less_carriers": (), "storage_cycle": ("all", "as_stated"), "fuel_of_links": ("cheapest", "dearest", "mean"), "foresight_years": None,
    "system_cost_parts": (),
}


@dataclass(frozen=True)
class Settings:
    """Rows of ``RAGNAROK_SimBaseline`` by name. A value is asked for only where it is used."""

    rows: dict[str, Cells]

    def _row(self, name: str, why: str) -> Cells:
        if name not in self.rows:
            raise ExchangeError(f"{SETTINGS}: no row with name {name!r}{why and f' ({why})'}")
        return self.rows[name]

    def has(self, name: str) -> bool:
        return name in self.rows

    def word(self, name: str, why: str = "") -> str:
        return self._row(name, why).text("value", NAMES[name] or ())

    def chosen(self, name: str, otherwise: str) -> str:
        """A word that may be left out."""
        return self.word(name) if self.has(name) else otherwise

    def names(self, name: str) -> list[str]:
        """A list with commas between; empty when it is not stated."""
        return [x.strip() for x in self.word(name).split(",") if x.strip()] if self.has(name) else []

    def number(self, name: str, low: float | None = None, high: float | None = None, why: str = "") -> float:
        return self._row(name, why).number_in("value", low, high)

    def whole(self, name: str, low: int = 0, why: str = "") -> int:
        c = self._row(name, why)
        value = c.number_in("value", low)
        if value != int(value):
            raise c.stop(f"value of {name} is {value:g}; it must be a whole number")
        return int(value)


def settings_of(tables: Tables) -> Settings:
    """The stated settings; an unknown name is refused."""
    for name in (SETTINGS, PERIODS, LINES, PLAN, PATH, DEMANDS, SITES):
        check(name, tables.get(name) or [])
    rows = {}
    for c in rows_of(tables, SETTINGS):
        name = c.text("name")
        if name not in NAMES:
            raise c.stop(f"{name!r} is no setting; there are {', '.join(NAMES)}")
        rows[name] = c
    settings = Settings(rows)
    there = _carriers(tables)
    for name in ("curtailed_carriers", "peak_less_carriers"):
        if lost := [c for c in settings.names(name) if c not in there]:
            raise rows[name].stop(f"{name} names {lost[0]!r}, which no plant, project or carrier of the model has; it has {', '.join(sorted(there)) or 'none'}")
    return settings


def _carriers(tables: Tables) -> set[str]:
    """Every carrier the model names."""
    rows = [(r, "carrier") for sheet in (*ASSET_SHEETS, "RAGNAROK_SimProjects") for r in tables.get(sheet) or []]
    rows += [(r, "name") for r in tables.get("carriers") or []]
    return {str(r[key]) for r, key in rows if not is_blank(r.get(key))}


def in_force(tables: Tables, name: str, year: int) -> Cells | None:
    """The row of a market rule on the first day of ``year``: the latest that has begun."""
    entry(name)  # a name no user is shown must not be read
    day = f"{year:04d}-01-01"
    rows = [c for c in rows_of(tables, "RAGNAROK_SimMarket") if c.row["name"] == name and (not c.has("from_date") or str(c.row["from_date"])[:10] <= day)]
    return max(rows, key=lambda c: str(c.row["from_date"]) if c.has("from_date") else "", default=None)


def shortage_value(tables: Tables, year: int) -> float | None:
    """Currency/MWh of load that is not served; ``None``: all load must be served, as in the daily dispatch."""
    c = in_force(tables, "shortage_value", year)
    return None if c is None else c.number_in("value", limits("shortage_value")["least"])


def hours_in_year(year: int) -> float:
    return 8784.0 if calendar.isleap(year) else 8760.0


def series_names(tables: Tables) -> list[str]:
    """Sheets with a row per snapshot, results of a run not among them."""
    return [k for k, rows in tables.items() if rows and "snapshot" in rows[0] and k not in ("dispatch", "prices", "demand", "shortage", FIXED)]


def year_of_series(tables: Tables, settings: Settings, year: int) -> Tables:
    """The series of one simulated year. They are its own, or those of ``series_year`` with the dates moved."""
    source = settings.whole("series_year", 1) if settings.has("series_year") else year
    leap, out = calendar.isleap(year), {}
    for name in series_names(tables):
        rows = [r for r in tables[name] if str(r["snapshot"])[:4] == f"{source:04d}"]
        if source != year:
            rows = [{**r, "snapshot": f"{year:04d}{str(r['snapshot'])[4:]}"} for r in rows if leap or str(r["snapshot"])[5:10] != "02-29"]
        out[name] = rows
    if not out.get("snapshots"):
        raise ExchangeError(f"snapshots: no row in {source}" + ("" if settings.has("series_year") else f". State the rows of {year}, or series_year in {SETTINGS}"))
    return out
