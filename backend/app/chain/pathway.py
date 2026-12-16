"""A chain over several investment periods: what is checked before it runs, and what LT, or the model itself without an LT stage, hands to each period.

The rules are in :mod:`backend.pypsa.chain.periods`; :mod:`.runner` solves the periods, side by side when the Queue allows it.
"""
from __future__ import annotations

import math
from typing import Any

import pandas as pd
from fastapi import HTTPException

from backend.app import annual_budgets, carbon_pricing
from backend.app.constraints import investment_periods, period_budgets
from backend.app.emissions.accounting import carrier_emission_factors
from backend.app.timeseries import is_series_sheet_name
from backend.pypsa.chain import paths, periods
from backend.pypsa.network import build_components
from backend.pypsa.network.snapshots import parse_snapshot_labels
from backend.pypsa.utils.coerce import number

from . import plans
from . import settings as chain_settings

#: Global constraints on what is used over the time they cover. PyPSA multiplies the use by the period's years.
_USE = ("primary_energy", "operational_limit")

#: What the result says of a chain without an LT stage.
BY_YEARS = "There is no LT stage, so limits over all periods were divided by years, and the capacities are those of the model."


def _bad(detail: str) -> HTTPException:
    return HTTPException(status_code=400, detail=f"Chain over investment periods: {detail}")


def check(model: dict[str, Any], scenario: dict[str, Any], options: dict[str, Any], *, loop: bool) -> None:
    """A 400 when the periods of this run cannot be taken apart. ``loop``: the chain builds to a reliability target."""
    found = periods.of(options)
    if not found:
        raise _bad("the pathway is on, but it states no period.")
    if loop:
        raise _bad("building to a reliability target (adequacyLoop) works on one year only, because one LT run serves every period. Switch the "
                   "target off, or the pathway.")
    names = [p.period for p in found]
    investment_periods.check_custom(scenario, names)
    investment_periods.check_output_limits(model, names)
    investment_periods.budget_periods(model, names)
    for p in found:
        rows = periods.snapshots_of(model, p.period)
        if len(rows) < 2:
            raise _bad(f"period {p.period} needs at least two snapshots.")
        if p.years <= 0:
            raise _bad(f"period {p.period} needs years above 0.")
        paths.read_paths(model, settings=chain_settings.to_settings(chain_settings.for_run(model, options)), period=p.period)  # unreadable: a 400 before LT


def step_hours(model: dict[str, Any], options: dict[str, Any]) -> float:
    """Usual time between two snapshots (h), from the first period."""
    labels = [str(r.get("snapshot")) for r in periods.snapshots_of(model, periods.of(options)[0].period)]
    times = pd.DatetimeIndex(parse_snapshot_labels(labels))
    return float(pd.Series(times[1:] - times[:-1]).median() / pd.Timedelta(hours=1))


def hand_off(ctx: Any, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Per period of a solved LT run: ``{period, weight, years, investment, fixedCost, gone, limits, energy, budgets, custom}``, for
    the single-year model.

    ``investment``: cost of the sized assets active in it, fixed cost included (currency per year modelled); ``fixedCost``: the part of it that the cost table of
    a pathway run does not show. ``limits`` / ``energy``: every limit of this year; ``budgets`` / ``custom``:
    :func:`backend.app.constraints.investment_periods.divide`. Each of ``rows`` also gets ``periods``, those in which the asset exists.
    """
    from backend.pypsa.results.expansion import build_expansion_results

    n, found = ctx.network, periods.of(ctx.options)
    years = {p.period: p.years for p in found}
    gone = {p: periods.inactive(n, p) for p in years}
    absent = {p: {(s, name) for s, name in g} for p, g in gone.items()}
    for r in rows:
        r["periods"] = [p for p in years if (r["component"], r["name"]) not in absent[p]]
    capex = build_expansion_results(n)
    fixed = {p: sum(r["value"] * _fixed_cost(n, r) for r in rows if p in r["periods"]) for p in years}
    limits, energy = _limits(n, years), _energy(n, years, absent)
    more = investment_periods.divide(n, ctx.model or {}, ctx.scenario or {}, years, absent, ctx.emissions_factors)
    return [{
        "period": p.period, "weight": p.weight, "years": p.years, "fixedCost": fixed[p.period],
        "investment": fixed[p.period] + sum(float((r.get("capex_by_period") or {}).get(str(p.period)) or 0.0) for r in capex),
        "gone": gone[p.period], "limits": limits[p.period], "energy": energy[p.period], **more[p.period],
    } for p in found]


def by_years(model: dict[str, Any], options: dict[str, Any], scenario: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """The same as :func:`hand_off` for a chain without an LT stage. Nothing is solved: the capacities are those of the model, so there is no
    investment, and a limit over all periods is divided by the years alone. ``model``: with its period column."""
    n, _ = build_components(model, options)
    if (options.get("annualBudgets") or {}).get("enabled") is not False:
        try:
            annual_budgets.apply_to_network(n, model, [], check_spacing=False)
        except ValueError as exc:
            raise _bad(str(exc)) from exc
    found = periods.of(options)
    years = {p.period: p.years for p in found}
    gone = {p: periods.inactive(n, p) for p in years}
    absent = {p: {(s, name) for s, name in g} for p, g in gone.items()}
    limits, energy = _limits(n, years, solved=False), _energy(n, years, absent, solved=False)
    more = investment_periods.divide(
        n, investment_periods.state_periods(model, list(years)), scenario or {}, years, absent, carrier_emission_factors(n), solved=False)
    return [{
        "period": p.period, "weight": p.weight, "years": p.years, "fixedCost": 0.0, "investment": 0.0,
        "gone": gone[p.period], "limits": limits[p.period], "energy": energy[p.period], **more[p.period],
    } for p in found]


def _fixed_cost(n: Any, row: dict[str, Any]) -> float:
    static = n.components[row["component"]].static
    return number(static.at[row["name"], "fom_cost"]) if "fom_cost" in static.columns else 0.0


def _limits(n: Any, years: dict[int, float], *, solved: bool = True) -> dict[int, dict[str, float]]:
    """Global constraint -> limit of one year, per period. The constants are those LT was solved with (annual budgets included).
    Not ``solved``: there is no use to go by, so the years alone divide a limit."""
    out: dict[int, dict[str, float]] = {p: {} for p in years}
    for name, row in n.global_constraints.iterrows():
        kind, attr = str(row.get("type")), str(row.get("carrier_attribute") or "")
        if kind not in _USE:
            continue
        limit, sense, own = float(row["constant"]), str(row["sense"]), number(row.get("investment_period"), None)
        if not math.isfinite(limit):
            continue
        if own is not None:
            parts = {int(own): limit} if int(own) in years else {}
        elif not solved:
            parts = periods.split(limit, dict.fromkeys(years, 0.0), years, sense)
        else:
            carriers = n.generators["carrier"].astype(str)
            names = n.generators.index[carriers == attr].tolist() if kind == "operational_limit" else n.generators.index.tolist()
            emissions = kind == "primary_energy" and attr == "co2_emissions"
            budget = period_budgets.Budget(str(name), "emissions" if emissions else "energy", names if emissions or kind == "operational_limit" else [], sense, limit)
            use = periods.use_by_period(n, period_budgets.budget_factors(n, budget))
            parts = periods.split(limit, {p: use.get(p, 0.0) * y for p, y in years.items()}, years, sense)
        for p, part in parts.items():
            out[p][str(name)] = part / years[p]
    return out


def _energy(n: Any, years: dict[int, float], absent: dict[int, set[tuple[str, str]]], *, solved: bool = True) -> dict[int, dict[str, dict[str, float]]]:
    """``e_sum_max`` / ``e_sum_min`` of each generator in one year. PyPSA adds up one year of every period, without ``years``, so
    not ``solved`` gives each year the same part."""
    out: dict[int, dict[str, dict[str, float]]] = {p: {} for p in years}
    for attr, sense in (("e_sum_max", "<="), ("e_sum_min", ">=")):
        values = n.generators[attr] if attr in n.generators.columns else pd.Series(dtype=float)
        for name, limit in values[values.map(math.isfinite)].items():
            active = [p for p in years if ("generators", str(name)) not in absent[p]]
            use = periods.use_by_period(n, pd.Series({name: 1.0})) if solved else {}
            for p, part in periods.split(float(limit), {p: use.get(p, 0.0) for p in active}, dict.fromkeys(active, 1.0), sense).items():
                out[p].setdefault(str(name), {})[attr] = part
    return out


def plans_left_out(model: dict[str, Any], found: list[int]) -> list[str]:
    """The project's own plans that no period of the pathway follows, as text. ``found``: its periods."""
    names = dict.fromkeys((paths.period_of(r), plans.key(r)[1]) for r in model.get(paths.SHEET) or [] if any(plans.key(r)))
    return [f"{name} ({'no period' if year is None else f'period {year}'})" for year, name in names if year not in found]


def single_year(model: dict[str, Any], options: dict[str, Any], given: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """``(model, options)`` of one period as a run of one year. ``given``: its part of :func:`hand_off` or :func:`by_years`.

    The limits are already those of the year, so the sheet that would compute them again is left out. Of the project's own plans it gets those
    that state the period (:func:`plans_left_out` names the rest). A carbon price that changes by year is the one LT used for the period.
    """
    year = int(given["period"])
    one = periods.single_year(
        {k: v for k, v in model.items() if k not in (paths.SHEET, annual_budgets.SHEET)}, year, gone=given["gone"], limits=given["limits"], energy=given["energy"],
        is_series=is_series_sheet_name,
    )
    if model.get(period_budgets.SHEET):
        one[period_budgets.SHEET] = investment_periods.budgets_of_year(model, [p.period for p in periods.of(options)], year, given["budgets"])
    if own := paths.rows_of_period(model, year):
        one[paths.SHEET] = own
    count = len(one["snapshots"])
    out = {**options, "pathwayConfig": {"enabled": False}, "snapshotStart": 0, "snapshotEnd": count, "snapshotCount": count}
    if (custom := given.get("custom")) and (custom["notes"] or custom["scenario"] is not None):
        out[investment_periods.OPTION_KEY] = custom
    price = carbon_pricing.config_from_run({}, options)
    if price.is_scheduled:
        at = pd.MultiIndex.from_tuples([(year, 0)], names=["period", "timestep"])
        out["carbonPriceSchedule"] = [{"year": year, "price": float(carbon_pricing.price_series(price, at).iloc[0])}]
    return one, out
