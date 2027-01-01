"""What a project can expect to sell in its first year, by the outlook the user chose (``RAGNAROK_SimOutlooks``).

The ``prices`` and ``dispatch`` it reads are those of the years before the decision, as simulated or, where a year was not, as the user stated them. A
project for which one of its years has neither takes the prices a price outlook worked out for the start-up year itself
(:mod:`backend.market.structure.stages.market_price_outlook`), and then only that year is looked at. No simulated day can be at or after the decision, so rows of the
start-up year are always such an outlook.
"""

from __future__ import annotations

from collections.abc import Callable, Collection
from dataclasses import dataclass
from functools import cached_property
from typing import Any

from backend.app.exchange import ExchangeError, Row, Tables
from backend.app.exchange.lookups import Cells
from backend.app.hook_registry.table import use
from backend.market.market.companies.build_limits import (
    building,  # the module, not its names: it may be half loaded here
)

from .inputs import (
    GRID,
    HOURS,
    MARKET,
    OUTLOOK_DAYS,
    OUTLOOK_VALUES,
    OUTLOOKS,
    PROJECTS,
    Case,
    actors_of,
    find,
    narrowest,
    same_terms,
)

is_blank = use("exchange.is_blank")
days_in = use("exchange.days_in")
rows_of = use("exchange.rows_of")
choices = use("exchange.choices")


class NoPrice(ExchangeError):
    """A year an outlook looks at was not simulated, is not stated, and nobody worked out a price for it."""


@dataclass(frozen=True)
class Expected:
    """Yearly sale of one MW and its price before contracts."""

    price: float  # money of the start-up day (currency/MWh)
    energy: float  # MWh per MW that are paid for
    sold_share: float  # of the available energy
    curtailed_share: float  # of what would be sold
    compensated: bool  # curtailed energy still earns its margin
    from_building: float  # price change by plants that are being built (currency/MWh)
    years: tuple[int, ...]

    @property
    def delivered(self) -> float:
        """Share of the paid energy that is let out. Curtailed energy that earns its margin earns no certificates."""
        return 1 - self.curtailed_share if self.compensated else 1.0


#: The other way to have a price, for a method that does not ask for a stated one.
_OR_DAYS = f"; state it there, or state days in {OUTLOOK_DAYS}, and the price of the start-up year is worked out from the costs of the plants"


def year_of(snapshot: Any) -> int:
    """The year of a snapshot or a date."""
    try:
        return int(str(snapshot)[:4])
    except ValueError:
        raise ExchangeError(f"{snapshot!r} does not begin with a year") from None


def _moment(snapshot: Any) -> str:
    """A snapshot to the minute in one spelling, with or without ``T`` and seconds."""
    return str(snapshot).replace(" ", "T")[:16]


def market_rule(tables: Tables, name: str, date: str) -> str:
    """The value of a market rule on ``date``: the latest row that has begun."""
    rows = [c for c in rows_of(tables, MARKET) if c.row["name"] == name and (not c.has("from_date") or str(c.row["from_date"]) <= date)]
    if not rows:
        raise ExchangeError(f"{MARKET}: no row with name {name!r} on {date}")
    return max(rows, key=lambda c: str(c.row["from_date"]) if c.has("from_date") else "").text("value", choices(name))


class History:
    """Reads past prices and dispatch out of the result tables, each year once."""

    def __init__(self, tables: Tables) -> None:
        self.tables = tables
        #: Output and use hour by hour, by the year sites are open in (:func:`.coverage.typical`).
        self.typical: dict[int, Any] = {}
        #: Projects that signed a ppa in the decision under way and do not stand yet: name -> actor, MW, first year. Their contracts use up what their buyers use.
        self.coming: dict[str, tuple[str, float, int]] = {}
        self._series: dict[str, Callable[[str], float]] = {}
        self._means: dict[str, float] = {}
        self._found: dict[Any, Any] = {}

    def once(self, key: tuple[Any, ...], work: Callable[[], Any]) -> Any:
        """The answer of ``work``, found once for a key that names everything it depends on besides these tables."""
        if key not in self._found:
            self._found[key] = work()
        return self._found[key]

    @cached_property
    def _prices(self) -> dict[tuple[str, str, int], dict[str, float]]:
        """Prices by name, place and year."""
        out: dict[tuple[str, str, int], dict[str, float]] = {}
        for r in self.tables.get("prices") or []:
            place = "" if is_blank(r.get("place")) else str(r["place"])
            out.setdefault((str(r["name"]), place, year_of(r["snapshot"])), {})[str(r["snapshot"])] = float(r["value"])
        return out

    @cached_property
    def _losses(self) -> dict[tuple[str, int], tuple[float, float]]:
        """MWh sold in the market and MWh of it that the grid did not let out, by plant and year."""
        out: dict[tuple[str, int], tuple[float, float]] = {}
        for r in self.tables.get("dispatch") or []:
            key, w = (str(r["asset"]), year_of(r["snapshot"])), self.weight(str(r["snapshot"]))
            sold, lost = out.get(key, (0.0, 0.0))
            real = float(r["mw"])
            market = real if is_blank(r.get("market_mw")) else float(r["market_mw"])  # an optimised ST has no schedule without the grid
            out[key] = (sold + w * market, lost + w * max(market - real, 0.0))
        return out

    @cached_property
    def plants(self) -> dict[str, tuple[str, str]]:
        """Bus and carrier of every generator, built projects included."""
        out = {str(g["name"]): (str(g.get("bus")), str(g.get("carrier"))) for g in self.tables.get("generators") or []}
        projects = {str(c.row["project"]): (str(c.row["bus"]), str(c.row["carrier"])) for c in rows_of(self.tables, PROJECTS)}
        for a in self.tables.get("state_assets") or []:
            if not is_blank(a.get("project")) and str(a["project"]) in projects:
                out[str(a["asset"])] = projects[str(a["project"])]
            elif is_blank(a.get("project")) and str(a["asset"]) in projects:  # built from the project of the same name
                out.setdefault(str(a["asset"]), projects[str(a["asset"])])
        return out

    def place(self, asset: Row) -> tuple[str, str]:
        """Bus and carrier of a row of ``state_assets``."""
        found = self.plants.get(str(asset["asset"]))
        if found is None:
            raise ExchangeError(f"state_assets: {asset['asset']} is in neither generators nor {PROJECTS}, so its carrier is not known")
        return found

    @staticmethod
    def _lookup(rows: list[Row], column: str, table: str) -> Callable[[str], float]:
        """Value of a time series by snapshot. Another year uses the same day and hour of the series."""
        exact = {_moment(r["snapshot"]): r.get(column) for r in rows if "snapshot" in r}
        by_day = {k[5:]: v for k, v in exact.items()}

        def at(snapshot: str) -> float:
            moment = _moment(snapshot)
            value = exact.get(moment, by_day.get(moment[5:]))
            if is_blank(value):
                raise ExchangeError(f"{table}, {snapshot}: {column} is blank or the snapshot is missing")
            return float(value)  # type: ignore[arg-type]
        return at

    @cached_property
    def weight(self) -> Callable[[str], float]:
        """Hours of energy a snapshot stands for: column ``generators`` of ``snapshots``, 1 where it is blank or there is no table, as in PyPSA.

        A day that stands for several counts that often: past rows of ``step`` with a ``weight`` say so.
        """
        rows = self.tables.get("snapshots") or []
        hours = self._lookup([{**r, "generators": 1.0 if is_blank(r.get("generators")) else r["generators"]} for r in rows], "generators", "snapshots") if rows else None
        days = {d: float(r["weight"]) for r in self.tables.get("step") or [] if r["stage"] == "ST" and not is_blank(r.get("weight")) for d in days_in(r)}
        return lambda snapshot: (hours(snapshot) if hours else 1.0) * days.get(str(snapshot)[:10], 1.0)

    def prices(self, rule: str, bus: str, year: int) -> dict[str, float]:
        """The price a plant at ``bus`` received, by snapshot of ``year``."""
        if rule not in ("uniform", "zonal"):
            raise ExchangeError(f"RAGNAROK_SimMarket: price_rule is {rule!r}, and the prices a plant received are known for uniform and zonal")
        name, place = ("smp", "") if rule == "uniform" else ("zone", bus)
        return self._prices.get((name, place, year), {})

    def prices_of_any_rule(self, bus: str, year: int) -> dict[str, float]:
        """The price at ``bus`` in a year in which the price rule may have changed: both kinds are read, and a day has one of them."""
        return self.prices("uniform", bus, year) | self.prices("zonal", bus, year)

    def ran(self, asset: str, year: int) -> bool:
        """Whether the plant is in the dispatch of ``year``."""
        return (asset, year) in self._losses

    def availability(self, project: Cells) -> Callable[[str], float]:
        """Share of the capacity that can run, by snapshot."""
        if project.has("availability") == project.has("availability_like"):
            raise project.stop("give availability or availability_like, one of them")
        if project.has("availability"):
            fixed = project.number_in("availability", 0, 1)
            return lambda _snapshot: fixed
        like = str(project.row["availability_like"])
        series = self.tables.get("generators-p_max_pu") or []
        if like in self._series:
            return self._series[like]
        if any(like in r for r in series):
            self._series[like] = self._lookup(series, like, "generators-p_max_pu")
            return self._series[like]
        plant = find(self.tables, "generators", "name", like, f"{PROJECTS}, row {project.number}")
        fixed = plant.number_in("p_max_pu", 0)
        return lambda _snapshot: fixed

    def yearly_availability(self, project: Cells) -> float:
        """Mean share of the capacity that can run over the profile."""
        at = self.availability(project)
        if project.has("availability"):
            return at("")
        like = str(project.row["availability_like"])
        if like in self._means:
            return self._means[like]
        times = [str(r["snapshot"]) for r in self.tables.get("generators-p_max_pu") or [] if like in r]
        if not times:
            return at("")
        hours = {s: self.weight(s) for s in times}
        self._means[like] = sum(hours[s] * at(s) for s in times) / sum(hours.values())
        return self._means[like]

    def curtailed(self, bus: str, carrier: str | None, year: int, row: Cells) -> float:
        """Share of the energy sold in the market that the grid did not let out, of the plants at a bus."""
        plants = {n for n, (b, c) in self.plants.items() if b == bus and carrier in (None, c)}
        found = [v for (n, y), v in self._losses.items() if n in plants and y == year]
        if not found:
            raise row.stop(f"curtailment is {row.row['curtailment']}, but no {carrier or 'plant'} at {bus} has dispatch in {year}")
        sold, lost = sum(v[0] for v in found), sum(v[1] for v in found)
        return lost / sold if sold else 0.0


#: How a price is looked for: ``price`` of ``RAGNAROK_SimOutlooks``.
METHODS = ("last_year", "mean_years", "stated")


def _years(case: Case, row: Cells, method: str) -> tuple[int, ...]:
    """The years whose prices an outlook looks at."""
    if method == "stated":
        return (case.start,)
    return tuple(case.year - k for k in range(1, 1 + (1 if method == "last_year" else row.whole("years", 1, "price is mean_years"))))


def _stated(tables: Tables, project: Cells, year: int) -> Cells | None:
    """The row of ``RAGNAROK_SimOutlookValues`` that holds for a project in ``year``."""
    fit = [c for c in rows_of(tables, OUTLOOK_VALUES) if c.whole("year") == year]
    return narrowest(fit, [{str(project.row["project"])}, {str(project.row["bus"])}, {str(project.row["carrier"])}, {"all"}])


def start_years(tables: Tables, year: int, assets: list[Row], known: Collection[int] | None = None) -> dict[int, list[str]]:
    """The start-up years whose prices decisions in ``year`` rest on, each with the projects that sell in them.

    A project that is complete and has nothing waiting to begin needs no price, nor does one whose price is stated. ``assets`` is ``state_assets``
    with the project of each row named (:func:`~backend.market.market.companies.project_finance.assets.name_projects`). ``known``, where it is given, holds the years that were simulated, and a project
    is left out when each year its method looks back at is one of them or has a stated price.
    """
    out: dict[int, list[str]] = {}
    for p in rows_of(tables, PROJECTS):
        name = str(p.row["project"])
        mine = [a for a in assets if a.get("project") == name and a["status"] != "retired"]
        if building.mw_left(p, assets) <= 0 and not any(a["status"] == "waiting" for a in mine):
            continue
        for actor, kind in actors_of(tables, p):
            case = Case(tables, p, actor, kind, year)
            row = narrowest(rows_of(tables, OUTLOOKS), case.places())
            method = "stated" if row is None else row.text("price", METHODS)
            if row is None or method == "stated":
                continue
            if known is not None and all(y in known or _stated(tables, p, y) is not None for y in _years(case, row, method)):
                continue
            if name not in out.setdefault(case.start, []):
                out[case.start].append(name)
    return dict(sorted(out.items()))


def lacking(tables: Tables, year: int, there: dict[str, float], known: Collection[int] = (), only: Collection[str] | None = None, *,
            outlook: bool = False) -> list[str]:
    """What the outlooks need for decisions in ``year`` and the user did not state (:func:`unstated`), as sentences."""
    return list(dict.fromkeys(f"{OUTLOOK_VALUES}: no row for {name} in {y}, which {OUTLOOKS}, row {row}, needs for decisions in {year}"
                              + ("" if method == "stated" else _OR_DAYS) for name, y, row, method in unstated(tables, year, there, known, only, outlook=outlook)))


def unstated(tables: Tables, year: int, there: dict[str, float], known: Collection[int] = (), only: Collection[str] | None = None, *,
             outlook: bool = False) -> list[tuple[str, int, int, str]]:
    """The prices the outlooks look at for decisions in ``year`` that no row of ``RAGNAROK_SimOutlookValues`` states.

    Args:
        tables: The project's sheets.
        year: Year of the decisions.
        there: MW each project has already: one that is complete needs no price.
        known: Years whose prices ST has worked out. They serve every method but ``stated``.
        only: Names of the projects to look at; blank = all.
        outlook: The prices come from a price outlook, so only a method that asks for stated values needs them.

    Returns:
        Project, year, row number in ``RAGNAROK_SimOutlooks`` and its method.
    """
    out: list[tuple[str, int, int, str]] = []
    for p in rows_of(tables, PROJECTS):
        name = str(p.row["project"])
        if (name not in only) if only is not None else p.number_in("max_mw", 0) <= there.get(name, 0.0):
            continue
        for actor, kind in actors_of(tables, p):
            case = Case(tables, p, actor, kind, year)
            row = narrowest(rows_of(tables, OUTLOOKS), case.places())
            if row is None:
                continue
            method = row.text("price", METHODS)
            for y in () if outlook and method != "stated" else _years(case, row, method):
                if method != "stated" and y in known:
                    continue
                if _stated(tables, p, y) is None:
                    out.append((case.name, y, row.number, method))
    return out


def without_outlook(tables: Tables, year: int, there: dict[str, float]) -> list[str]:
    """The projects that can still be built and for which no row of ``RAGNAROK_SimOutlooks`` says what to expect."""
    rows = rows_of(tables, OUTLOOKS)
    return [str(p.row["project"]) for p in rows_of(tables, PROJECTS) if p.number_in("max_mw", 0) > there.get(str(p.row["project"]), 0.0)
            and any(narrowest(rows, Case(tables, p, actor, kind, year).places()) is None for actor, kind in actors_of(tables, p))]


def _in_outlook(asset: Row, history: History, case: Case) -> bool:
    """Whether a price outlook for the start-up year already knew the plant: it runs in it, or it was decided before this year and comes later."""
    return history.ran(str(asset["asset"]), case.start) or is_blank(asset.get("decided_year")) or float(asset["decided_year"]) < case.year


def look(case: Case, history: History, variable_cost: float, money: tuple[str, float, int | None], date: str,
         certificates: float = 0.0, carbon: Callable[[int], float] | None = None) -> Expected | None:
    """The outlook of one project, or ``None`` when ``RAGNAROK_SimOutlooks`` has no row for it.

    ``certificates`` is earned beside the price (currency/MWh in money of the start-up day), so the project sells at a price that much lower.
    ``carbon`` is what the offered cost holds for it in a year (currency/MWh, in the money of ``variable_cost``), where that changes from year to year.
    """
    row = narrowest(rows_of(case.tables, OUTLOOKS), case.places())
    if row is None:
        return None
    terms, inflation, money_year = money
    method = row.text("price", METHODS)
    bus, carrier = str(case.project.row["bus"]), str(case.project.row["carrier"])
    looked = _years(case, row, method)
    served = all(history.prices_of_any_rule(bus, y) or _stated(case.tables, case.project, y) is not None for y in looked)
    ahead = method != "stated" and not served and bool(history.prices_of_any_rule(bus, case.start))
    if ahead:
        date = f"{case.start:04d}-01-01"  # the rules of the market the prices are from
    rule = market_rule(case.tables, "price_rule", date)
    in_merit = row.text("sells", ("available", "in_merit")) == "in_merit"
    curtail = row.text("curtailment", ("ignored", "bus", "bus_carrier"))
    counted = row.text("building", ("ignored", "counted")) == "counted"
    years = (case.start,) if ahead else looked
    available = history.availability(case.project)

    def money_of(year: int) -> int:
        """The year on whose first day the prices of ``year`` count as money.

        A past year is counted at its last day, a stated year of start-up at its first. An outlook is made of the costs known on the day of the
        decision, so its prices are money of that day, whichever year it is for.
        """
        return year if method == "stated" else case.year if ahead else year + 1

    def one(year: int) -> tuple[float, float, float]:
        """Price, share sold and share curtailed of a year: as simulated or worked out ahead, else as stated."""
        prices = {} if method == "stated" else history.prices_of_any_rule(bus, year) if ahead else history.prices(rule, bus, year)
        if not prices:
            c = _stated(case.tables, case.project, year)
            if c is None:
                raise NoPrice(f"{OUTLOOK_VALUES}: no row for {case.name} in {year}, which {OUTLOOKS}, row {row.number}, needs"
                                    + ("" if method == "stated" else "; that year was not simulated either" + _OR_DAYS))
            same_terms(row, terms)
            return (c.number_in("price"), c.number_in("sold_share", 0, 1, "sells is in_merit") if in_merit else 1.0,
                    0.0 if curtail == "ignored" else c.number_in("curtailed_share", 0, 1, f"curtailment is {curtail}"))
        cost = (variable_cost + carbon(year) if carbon and in_merit else variable_cost) * (1 + inflation) ** (money_of(year) - money_year if money_year is not None else 0)
        if certificates:
            cost -= certificates * (1 + inflation) ** (money_of(year) - case.start)
        could = sold = paid = 0.0
        for snapshot, price in prices.items():
            energy = history.weight(snapshot) * available(snapshot)
            could += energy
            if not in_merit or price >= cost:
                sold += energy
                paid += energy * price
        if could <= 0:
            raise case.project.stop(f"it had no available energy in {year}")
        lost = 0.0 if curtail == "ignored" else history.curtailed(bus, None if curtail == "bus" else carrier, year, row)
        return (paid / sold if sold else max(prices.values()), sold / could, lost)

    found = [one(y) for y in years]
    grow = [(1 + inflation) ** (case.start - money_of(y)) for y in years]
    n = len(years)
    price = sum(f[0] * g for f, g in zip(found, grow)) / n
    sold_share, curtailed = sum(f[1] for f in found) / n, sum(f[2] for f in found) / n
    drop = 0.0
    if counted:
        coming = sum(
            float(a["mw"]) for a in case.tables.get("state_assets") or [] if a["status"] in ("waiting", "building")
            and a["component"] not in GRID and history.place(a)[1] == carrier and (rule == "uniform" or history.place(a)[0] == bus)
            and (is_blank(a.get("online_year")) or float(a["online_year"]) <= case.start)
            and not (ahead and _in_outlook(a, history, case))
        )
        drop = -coming * row.number_in("building_effect", 0, why="building is counted")
    compensated = curtailed > 0 and market_rule(case.tables, "constrained_off", date) == "lost_margin"
    energy = HOURS * history.yearly_availability(case.project) * sold_share * (1 if compensated else 1 - curtailed)
    return Expected(price + drop, energy, sold_share, curtailed, compensated, drop, years)
