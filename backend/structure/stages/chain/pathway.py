"""A chain over several investment periods: what is checked before it runs, what LT, or the model itself without an LT stage, hands to each period, and what
one period hands to the next (settings ``carryLimits`` and ``carryStorage``).

The rules are in :mod:`backend.run.engine.plan_periods`; :mod:`.runner` solves the periods, side by side when the Queue allows it.
"""
from __future__ import annotations

import math
from typing import Any

import pandas as pd
from fastapi import HTTPException

from backend.app.hook_registry.table import use as from_table
from backend.run.engine import plan_paths as paths
from backend.structure.stages.chain import settings as chain_settings
from backend.structure.stages.chain import water_cuts

from . import plans

periods = from_table("engine.plan_periods")
mh = from_table("hook_registry.module_hooks")
annual_budgets = from_table("annual_budgets.package")
emission_charges = from_table("emission_charges.package")
pollutants = from_table("emission_charges.pollutants")
contracts = None
with mh.part_may_be_absent():
    contracts = from_table("fuel.contracts")
investment_periods = from_table("limits.investment_periods")
period_budgets = from_table("limits.period_budgets")
carrier_emission_factors = from_table("emission_charges.accounting_carrier_emission_factors")
is_series_sheet_name = from_table("session.is_series_sheet_name")
ms = from_table("outages_app.maintenance_schedule")
build_components = from_table("network_engine.build_components")
parse_snapshot_labels = from_table("network_engine.parse_snapshot_labels")
_energy_stores = from_table("engine._energy_stores")
number = from_table("utils.number")

#: Global constraints on what is used over the time they cover. PyPSA multiplies the use by the period's years.
_USE = ("primary_energy", "operational_limit")

#: Result key of an ST run: what it leaves for the next period (:func:`use_and_levels`).
HAND_OVER = "chainHandOver"
#: What the result says of a chain without an LT stage.
BY_YEARS = "There is no LT stage, so limits over all periods were divided by years, and the capacities are those of the model."


def _bad(detail: str) -> HTTPException:
    return HTTPException(status_code=400, detail=f"Chain over investment periods: {detail}")


def check(model: dict[str, Any], scenario: dict[str, Any], options: dict[str, Any]) -> None:
    """A 400 when the periods of this run cannot be taken apart."""
    found = periods.of(options)
    if not found:
        raise _bad("the pathway is on, but it states no period.")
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

    ``investment``: cost of the sized assets active in it, fixed cost included (currency per year modelled); ``fixedCost``: the fixed cost in it, which the cost
    table of a pathway run stored earlier does not show. ``limits`` / ``energy``: every limit of this year; ``budgets`` / ``custom``:
    :func:`backend.market.policy.limits.investment_periods.divide`. Each of ``rows`` also gets ``periods``, those in which the asset exists.
    """
    expansion_results_and_cost = from_table("results_engine.expansion_results_and_cost")

    n, found = ctx.network, periods.of(ctx.options)
    years = {p.period: p.years for p in found}
    gone = {p: periods.inactive(n, p) for p in years}
    absent = {p: {(s, name) for s, name in g} for p, g in gone.items()}
    for r in rows:
        r["periods"] = [p for p in years if (r["component"], r["name"]) not in absent[p]]
    capex = expansion_results_and_cost(n)[1].capex_by_period
    fixed = {p: sum(r["value"] * _fixed_cost(n, r) for r in rows if p in r["periods"]) for p in years}
    by_use = (ctx.options.get("chainStage") or {}).get("splitLimits") != "years"
    limits, energy = _limits(n, years, solved=by_use), _energy(n, years, absent, solved=by_use)
    if text := not_divided(n):
        ctx.notes.append(text)
    more = investment_periods.divide(n, ctx.model or {}, ctx.scenario or {}, years, absent, ctx.emissions_factors)
    return [{
        "period": p.period, "weight": p.weight, "years": p.years, "fixedCost": fixed[p.period],
        "investment": fixed[p.period] + capex.get(p.period, 0.0),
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


def not_divided(n: Any) -> str | None:
    """Which global constraints each year keeps with the number that is stated for all periods, as text."""
    from .capacities import _INVESTMENT_ONLY  # it imports this module

    kept = []
    for name, row in n.global_constraints.iterrows():
        if number(row.get("investment_period"), None) is not None or str(row.get("type")) in _INVESTMENT_ONLY:
            continue
        if str(row.get("type")) not in _USE:
            kept.append(f"{name} (type {row.get('type')})")
        elif not math.isfinite(float(row["constant"])):
            kept.append(f"{name} (no finite limit)")
    return f"Limits over all periods that are not divided, so every year keeps the number that is stated: {', '.join(kept)}." if kept else None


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


def carries(settings: paths.Settings) -> bool:
    """Whether a period hands something to the next, so that the periods must be solved in order."""
    return "on" in (settings.carry_limits, settings.carry_storage)


def use_and_levels(ctx: Any) -> dict[str, Any]:
    """Post-solve hook of the ST run of a period that may hand something over: ``{limits: [{source, name, used}], storage: [{sheet, name, level, unit}]}``.

    ``used``: what the year used of each ``<=`` limit (MWh or tCO2). ``level``: the energy in each storage after the last snapshot (MWh)."""
    chain, n = ctx.options.get("chainRun") or {}, ctx.network
    if n is None or not (isinstance(chain, dict) and chain.get("period") and carries(chain_settings.of_run(ctx.options))):
        return {}
    hours = n.snapshot_weightings["generators"]
    limits = []
    for b in (ctx.state.get(period_budgets.STATE_BUDGETS) or {}).values():
        if b.source in ("global_constraints", "generators") and b.sense == "<=":
            factors = period_budgets.budget_factors(n, b)
            used = float((n.generators_t.p.reindex(columns=factors.index).fillna(0.0) * factors).sum(axis=1) @ hours)
            limits.append({"source": b.source, "name": b.name if b.source == "global_constraints" else b.generators[0], "used": used,
                           "unit": b.unit})
    energy = set(_energy_stores(n).index)
    storage = [
        {"sheet": sheet, "name": str(name), "level": float(level), "unit": "MWh" if sheet == "storage_units" or name in energy else "units of the store"}
        for sheet, levels in (("storage_units", n.storage_units_t.state_of_charge), ("stores", n.stores_t.e)) if len(levels)
        for name, level in levels.iloc[-1].items() if bool(n.components[sheet].static.at[name, "active"])
    ]
    return {HAND_OVER: {"limits": limits, "storage": storage}}


def pass_on(model: dict[str, Any], given: list[dict[str, Any]], i: int, result: dict[str, Any], settings: paths.Settings) -> None:
    """Change the later entries of ``given`` (:func:`hand_off`) by what the ST ``result`` of period ``i`` leaves.

    The next period gets ``received``: ``{period, limits: [{name, amount, unit}], storage: [{name, level, unit}]}`` with ``amount`` for all later years
    together, and ``None`` in the place of a list whose setting is off.
    """
    year, later = given[i], given[i + 1:]
    left = result.get(HAND_OVER)
    if left is None:
        raise RuntimeError(f"ST {year['period']}: the solver backend of this run does not report what the next period needs. Switch carryLimits and carryStorage off")
    received: dict[str, Any] = {"period": year["period"], "limits": None, "storage": None}
    if settings.carry_limits == "on":
        one_period = {str(r.get("name")) for r in model.get("global_constraints") or [] if number(r.get("investment_period"), None) is not None}
        received["limits"] = []
        for row in left["limits"]:
            name, unit = row["name"], row["source"] == "generators"
            # e_sum_max adds up one year of every period, without its years
            places = {g["period"]: g["energy"].get(name, {}) if unit else g["limits"] for g in (year, *later)}
            key = "e_sum_max" if unit else name
            parts = {p: place[key] for p, place in places.items() if key in place}
            if year["period"] not in parts or len(parts) < 2 or (not unit and name in one_period):
                continue
            rest, new = periods.carry(year["period"], row["used"], parts, {g["period"]: 1.0 if unit else g["years"] for g in given})
            for p, part in new.items():
                places[p][key] = part
            received["limits"].append({"name": f"{name}-e_sum_max" if unit else name, "amount": rest, "unit": row["unit"]})
    if settings.carry_storage == "on" and later:
        absent = {(s, name) for s, name in later[0]["gone"]}
        rows = [s for s in left["storage"] if (s["sheet"], s["name"]) not in absent]
        later[0]["start"] = {sheet: {s["name"]: s["level"] for s in rows if s["sheet"] == sheet} for sheet in {s["sheet"] for s in rows}}
        received["storage"] = [{k: s[k] for k in ("name", "level", "unit")} for s in rows]
    if later:
        later[0]["received"] = received


def hand_over_note(settings: paths.Settings, received: dict[str, Any] | None) -> str:
    """The run note of one period: what it got from the one before."""
    on = [key for key, value in (("carryLimits", settings.carry_limits), ("carryStorage", settings.carry_storage)) if value == "on"]
    text = f"Chain: the investment periods were solved one after the other, whatever the parallel-runs setting says, because {' and '.join(on)} {'are' if len(on) > 1 else 'is'} on."
    if received is None:
        return text + " This is the first one, so it got nothing from a period before it."
    if received["limits"] is not None:
        moved = [f"{r['name']} {r['amount']:+.6g} {r['unit']}" for r in received["limits"]]
        text += f" Left by {received['period']} for all later years together: {', '.join(moved) or 'no limit over all periods'}."
    if received["storage"] is not None:
        levels = [f"{r['name']} {round(r['level'], 6) + 0.0:.6g} {r['unit']}" for r in received["storage"]]
        text += f" Storage levels at the end of {received['period']}, where this period starts: {', '.join(levels) or 'no storage exists in both'}."
    return text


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
        {k: v for k, v in model.items() if k not in (paths.SHEET, water_cuts.SHEET, annual_budgets.SHEET)}, year, gone=given["gone"], limits=given["limits"], energy=given["energy"],
        is_series=is_series_sheet_name, start=given.get("start"),
    )
    if model.get(period_budgets.SHEET):
        one[period_budgets.SHEET] = investment_periods.budgets_of_year(model, [p.period for p in periods.of(options)], year, given["budgets"])
    if own := paths.rows_of_period(model, year):
        one[paths.SHEET] = own
    if cuts := water_cuts.rows_of_period(model, year):
        one[water_cuts.SHEET] = cuts
    if model.get(pollutants.SHEET):
        one[pollutants.SHEET] = pollutants.of_year(model, year)
        one.update(pollutants.without(one, {name for sheet, name in given["gone"] if sheet == "generators"}))
    if contracts is not None and model.get(contracts.SHEET):
        try:
            one[contracts.SHEET] = contracts.of_year(model, year)
        except ValueError as exc:
            raise _bad(str(exc)) from exc
    if any(r.get("period") is not None for r in one.get(ms.SHEET) or []):
        one[ms.SHEET] = [{k: v for k, v in r.items() if k != "period"} for r in one[ms.SHEET] if number(r.get("period"), year) == year]
    count = len(one["snapshots"])
    out = {**options, "pathwayConfig": {"enabled": False}, "snapshotStart": 0, "snapshotEnd": count, "snapshotCount": count}
    if (custom := given.get("custom")) and (custom["notes"] or custom["scenario"] is not None):
        out[investment_periods.OPTION_KEY] = custom
    price = emission_charges.config_from_run({}, options)
    if price.is_scheduled:
        at = pd.MultiIndex.from_tuples([(year, 0)], names=["period", "timestep"])
        out["carbonPriceSchedule"] = [{"year": year, "price": float(emission_charges.price_series(price, at).iloc[0])}]
    return one, out
