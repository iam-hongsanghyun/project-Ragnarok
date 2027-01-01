r"""The price of the years ahead from costs and the market structure, by the daily dispatch itself.

Algorithm:
    A decision in year :math:`Y` on a project with a lead of :math:`L` years sells from :math:`y = Y + L`. For each such :math:`y` that a project needs:

    The fleet is what is known on the first day of :math:`Y`: plants in service, those decided that begin and finish by :math:`y` within the yearly
    limits of building, without those whose retirement by :math:`y` is decided. Nothing new is decided and nothing fails at random.

    $$ G_y = \{ g : on_g \le y < off_g \}, \qquad b_{g,t} = c_{g,t} = m_{g,t} + \kappa_{g,t} + \pi_y r_{g,t} $$
    ASCII: G[y] = plants with online year <= y < retirement year;  b[g,t] = c[g,t] = m[g,t] + kappa[g,t] + pi[y]*r[g,t]

    The stated days :math:`d \in D`, each for :math:`w_d` days, are dispatched one after the other with these offers, and priced by the rules of the
    market in force on the day:

    $$ (p_d, \lambda_d, s_d) = \mathrm{dispatch}(G_y, b, D_d, s_{d-1}) $$
    ASCII: (output, price, state) of day d = dispatch(fleet, offers, demand, state after the chosen day before)

    Finance then reads :math:`\lambda` with :math:`w_d h_t` as it reads the days of a past year. For a project with availability :math:`a_t`:

    $$ \bar\lambda_y = \frac{\sum_d w_d \sum_{t \in d} h_t a_t \lambda_t}{\sum_d w_d \sum_{t \in d} h_t a_t} $$
    ASCII: mean price[y] = sum(w*h*a*lambda) / sum(w*h*a)

    :math:`b`: offer, :math:`c`: variable cost, :math:`m`: fuel and operation, :math:`\kappa`: other charges, :math:`\lambda`: price (all currency/MWh);
    :math:`\pi_y`: carbon price of the policy in :math:`y` (currency/t), :math:`r`: emission factor (t/MWh), :math:`h_t`: hours of a snapshot (h),
    :math:`w_d`: days a day stands for (-), :math:`s`: storage levels and on/off state, :math:`D_d`: demand (MW).

What it leaves out:
    A project is judged at the price of its first year, held for its life, because the cash flow takes one price level. What is known to come or go after
    that year is not in it. Demand, weather and fuel series of a later year are those of the year of the decision, moved to its dates.
    Chosen days that do not follow each other still hand their storage levels and on/off state to the next chosen day, as the clock's days do.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field

from backend.app.exchange import Row, Tables
from backend.app.hook_registry.table import use

from ..market_clock.calendar import year_sheets
from ..market_dispatch import solve_day
from .days import chosen_days, in_year

ExchangeError = use("exchange.ExchangeError")
run_part = use("exchange.run_part")
step_year = use("exchange.step_year")
start_building = use("build_limits.start_building")
advance = use("project_finance.advance")
finish_lines = use("project_finance.finish_lines")
name_projects = use("project_finance.name_projects")
start_years = use("project_finance.start_years")

_log = logging.getLogger("pypsa.solver")
#: Tables of other days or other parts: an outlook makes its own.
_NOT_KNOWN = ("prices", "dispatch", "shortage", "demand", "step", "seen", "ledger")


@dataclass
class OutlookFound:
    """The years looked at.

    ``tables`` has ``prices``, ``dispatch`` and ``step`` in the shape in which finance gets the days of past years; ``shortage`` stands beside them.
    """

    decided: int
    tables: Tables
    shortage: list[Row] = field(default_factory=list)
    #: Year -> projects that begin to sell in it.
    years: dict[int, list[str]] = field(default_factory=dict)
    #: The start-up years that the projects need, whether they were looked at or not.
    needed: dict[int, list[str]] = field(default_factory=dict)
    #: Year -> ``state_assets`` as it is then.
    fleets: dict[int, list[Row]] = field(default_factory=dict)
    seconds: float = 0.0


def fleets(tables: Tables, first: int, last: int) -> Iterator[tuple[int, list[Row]]]:
    """``state_assets`` of each year from what is decided before ``first`` begins: the same steps as in the finance part, without new decisions."""
    assets = [dict(r) for r in tables.get("state_assets") or []]
    name_projects(tables, assets)
    for year in range(first, last + 1):
        finish_lines(tables, assets, year)
        advance(assets, year)
        start_building(tables, assets, year)
        yield year, [dict(a) for a in assets]


def look_ahead(tables: Tables, step: Row, years: Iterable[int] = ()) -> OutlookFound:
    """Dispatch the years ahead at cost.

    Args:
        tables: What the clock hands over when a year begins: the project's sheets with the series of that year, the books of the run, and the states.
            They are not changed.
        step: The yearly step. Its ``policy`` holds in every year ahead.
        years: The years to look at. Empty = the start-up years of the projects that still need a price.

    Raises:
        ExchangeError: no days are stated, or a day of a year has no solution; the text says which year, and what to state.
    """
    begun, decided = time.perf_counter(), step_year(step)
    known = {k: v for k, v in tables.items() if k not in _NOT_KNOWN}
    named = [dict(r) for r in tables.get("state_assets") or []]
    name_projects(tables, named)
    needed = start_years(tables, decided, named)
    wanted = {y: needed.get(y, []) for y in sorted(set(years))} or needed
    out = OutlookFound(decided, {"prices": [], "dispatch": [], "step": []}, years=wanted, needed=needed)
    if not wanted:
        return out
    if min(wanted) < decided:
        raise ExchangeError(f"price outlook: {min(wanted)} is before {decided}, the year of the decision")
    days = chosen_days(tables, decided)
    for year, assets in fleets(tables, decided, max(wanted)):
        if year not in wanted:
            continue
        out.fleets[year] = assets
        there = year_sheets(known, year, decided) | {"state_assets": assets, "decisions": []}
        for day, first, last, weight in in_year(days, year):
            row = {"step": f"{step['step']} {day}", "stage": "ST", "start": first, "end": last, "run": step.get("run"), "policy": step.get("policy"),
                   "seed": step.get("seed"), "weight": weight}
            try:
                given = run_part("market_dispatch", lambda t, s: solve_day(t, s, at_cost=True).tables, there | {"step": [row]}, row)
            except ExchangeError as exc:
                raise ExchangeError(f"price outlook of {year} for decisions in {decided}: {exc}") from exc
            there["state_operation"] = given["state_operation"]
            out.tables["prices"] += given["prices"]
            out.tables["dispatch"] += given["dispatch"]
            out.tables["step"].append(row)
            out.shortage += given["shortage"]
    out.seconds = time.perf_counter() - begun
    _log.info("price outlook %d: years %s, %d days, %d price rows, %.1f s", decided, list(wanted), len(out.tables["step"]), len(out.tables["prices"]), out.seconds)
    return out


def outlook(tables: Tables, step: Row) -> Tables:
    """``prices``, ``dispatch`` and ``step`` of the years a decision of ``step`` rests on, as the clock's ``History`` gives those of past years."""
    return look_ahead(tables, step).tables
