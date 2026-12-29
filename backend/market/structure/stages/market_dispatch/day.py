"""Solve one day and write its tables."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd

from backend.app.exchange import Row, Tables
from backend.app.hook_registry.table import use

from . import limits
from . import rules as must_run
from .price import smp
from .problem import HUB, Problem, Values
from .settings import Market, date_of, read
from .supply import Supply, build, prepare
from .units import Fleet, fleet, output, storage, switches
from .window import Window, of_step

check = use("exchange.check")
definitions = use("exchange.definitions")
is_blank = use("exchange.is_blank")
SUFFIX = use("utils.SUFFIX")

_log = logging.getLogger(__name__)

#: Input tables of the simulation that a day reads; their rows are checked against their definition first.
READS = (
    "RAGNAROK_SimMarket", "RAGNAROK_SimMustRun", "RAGNAROK_SimDemands", "RAGNAROK_SimSites", "RAGNAROK_SimPolicies", "RAGNAROK_SimProjects", "state_assets",
    "state_operation", "decisions", "demand",
)
#: What a dispatch is charged for: component, variable of the problem, rate.
_CHARGED = (
    ("Generator", "Generator-p", "marginal_cost"), ("Link", "Link-p", "marginal_cost"), ("Store", "Store-p", "marginal_cost"),
    ("StorageUnit", "StorageUnit-p_dispatch", "marginal_cost"), ("StorageUnit", "StorageUnit-state_of_charge", "marginal_cost_storage"),
    ("Store", "Store-e", "marginal_cost_storage"), ("StorageUnit", "StorageUnit-spill", "spill_cost"),
)
#: MW and currency are written to this many digits: below the tolerance of the solver there is only noise.
_DIGITS = 6


@dataclass
class Day:
    """A solved day: the exchanged tables, and what a person wants to see of how they came about."""

    tables: Tables
    price_rule: str
    #: Labels and hours of the snapshots of the day.
    labels: list[Any]
    hours: list[float]
    #: Currency of the day (without the look-ahead), for ``market`` and ``actual``: ``energy``, ``commitment``, ``shortage``, ``rules``, ``total``.
    costs: dict[str, dict[str, float]]
    #: Currency that the must-run rules add to the actual day; ``None`` when it was not asked for.
    rule_cost: float | None
    #: ``line -> MW from bus0 to bus1`` on the day, with ``limit``.
    flows: list[Row] = field(default_factory=list)
    #: Whether the market schedule fitted the grid and the rules as it was.
    market_fits: bool = False
    notes: list[str] = field(default_factory=list)
    #: Those of ``notes`` that a run says once: what was applied in the place of what is stated.
    applied: list[str] = field(default_factory=list)
    seconds: dict[str, float] = field(default_factory=dict)


def _clean(values: Any) -> np.ndarray:
    return np.round(np.asarray(values, dtype=float), _DIGITS) + 0.0  # no -0.0


def _costs(s: Supply, f: Fleet, problem: Problem, market: Market, values: Values, *, obliged: bool) -> dict[str, float]:
    """What a schedule costs on the day, at evaluated cost."""
    k, w = s.window.days, s.window.hours[: s.window.days]
    on, starts, stops = (switches(s, f, values, x) for x in ("status", "start_up", "shut_down"))
    energy = 0.0
    for component, variable, attr in _CHARGED:
        if variable not in values:
            continue
        used = values[variable].drop(columns=s.shedding, errors="ignore")
        rate = s.dense(component, attr).reindex(columns=used.columns)
        if component == "Generator":  # evaluated at cost, also when offers decide the dispatch
            rate = rate.assign(**{g: s.cost[g] for g in s.cost.columns.intersection(used.columns)})
        energy += float((used * rate).iloc[:k].sum(axis=1).to_numpy() @ w)
    commitment = float((starts * f.start_cost + stops * f.stop_cost).iloc[:k].to_numpy().sum() + (on * f.no_load).iloc[:k].sum(axis=1).to_numpy() @ w)
    lost = values["Generator-p"][s.shedding].iloc[:k].sum(axis=1).to_numpy() if s.shedding else np.zeros(k)
    missed = sum(
        float(values[must_run.MISS + r.name].iloc[:k, 0].to_numpy() @ w) * r.miss_cost
        for r in problem.rules if r.miss_cost is not None and must_run.MISS + r.name in values
    ) if obliged else 0.0
    out = {"energy": energy, "commitment": commitment, "shortage": float(lost @ w) * (market.shortage_value or 0.0), "rules": missed}
    return {**{key: round(v, _DIGITS) for key, v in out.items()}, "total": round(sum(out.values()), _DIGITS)}


def _rule_names(s: Supply, f: Fleet, rules: list[must_run.Rule], market: Values, actual: Values, *, compare: bool) -> dict[str, np.ndarray]:
    """For every unit the rule that keeps it on or up, or down, in the actual dispatch: the first one in the table that binds."""
    p, on = output(s, f, actual), switches(s, f, actual, "status")
    planned = output(s, f, market)
    out: dict[str, np.ndarray] = {}
    for rule in rules:
        if not rule.units:
            continue
        binds = must_run.reached(rule, on if rule.kind == "min_units" else p)
        for g in rule.units:
            moved = p[g] - planned[g]
            if rule.least:
                kept = (on[g] > 0.5) & (p[g] > 1e-5) & ((moved > 1e-5) | (not compare))
            else:
                kept = (p[g] < f.most[g] - 1e-5) & ((moved < -1e-5) | (not compare))
            here = binds & kept.to_numpy()
            if here.any():
                names = out.setdefault(g, np.full(len(p), None, dtype=object))
                names[here & (names == None)] = rule.name  # noqa: E711 — elementwise NumPy comparison on object array
    return out


def _refused(s: Supply, f: Fleet, market: Market, obliged: bool, planned: pd.DataFrame, given: pd.DataFrame, price: pd.DataFrame, flows: list[Row], held: set[tuple[str, int]]) -> tuple[pd.DataFrame, pd.DataFrame]:
    r"""MW that a unit could give and did not sell, by what refused it: the order of prices, or the grid.

    Algorithm:
        uniform, with the market price :math:`\lambda_t`, the price of the unit :math:`\pi`, its market schedule :math:`p^M` and its actual output :math:`p^A`:

        $$ r^{price} = [\pi \ge \lambda_t]\,(\bar P - p^M)^+, \qquad r^{grid} = [\text{the grid binds at } t]\,(p^M - p^A)^+ $$
        ASCII: r_price = Pmax - pM where pi >= lambda;  r_grid = pM - pA in hours in which the grid binds

        zonal, with the price :math:`\lambda_{b,t}` of its own bus:

        $$ r^{price} = [\pi \ge \max_{b'} \lambda_{b',t}]\,(\bar P - p^A)^+, \qquad r^{grid} = [\lambda_{b,t} \le \pi < \max_{b'} \lambda_{b',t}]\,(\bar P - p^A)^+ $$
        ASCII: r_price = Pmax - pA where pi >= the highest price of any bus;  r_grid = Pmax - pA where another bus would have paid pi and its own does not

        All in MW; prices in currency/MWh.

    The grid binds where a line or link is at its limit, and always when there are neither rules nor an extra reserve, because then nothing else differs between
    the two schedules. In an hour with both a full line and such a rule, what the rule displaced is counted as the grid too. What is in neither column was held by the unit's own limits (start, minimum times, ramps), a must-run rule, the reserve or a limit over a longer time.
    """
    k, tol = s.window.days, 1e-5
    offer, most = f.price.iloc[:k], f.most.iloc[:k]
    if market.price_rule == "uniform":
        by_price = offer.ge(price["smp"] - tol, axis=0)
        full = {(r["snapshot"]) for r in flows if r["limit"] > 0 and abs(r["mw"]) >= r["limit"] - 1e-4}
        binds = np.array([not obliged or t in full for t in s.window.day_labels])
        price_mw, grid_mw = (most - planned.iloc[:k]).where(by_price, 0.0), (planned - given).iloc[:k].mul(binds, axis=0)
    else:
        left, top = most - given.iloc[:k], price.max(axis=1)
        own = pd.DataFrame({g: price[f.bus[g]] for g in f.names}, index=offer.index)
        dear = offer.ge(top - tol, axis=0)
        price_mw, grid_mw = left.where(dear, 0.0), left.where(~dear & (offer >= own - tol), 0.0)
    out = tuple(x.clip(lower=0.0).fillna(0.0).where(lambda y: y > tol, 0.0) for x in (price_mw, grid_mw))
    for g, t in held:  # a rule that holds a unit down is named in its own column
        out[1].iloc[t, out[1].columns.get_loc(g)] = 0.0
        if market.price_rule == "zonal":
            out[0].iloc[t, out[0].columns.get_loc(g)] = 0.0
    return out  # type: ignore[return-value]


def _dispatch(s: Supply, f: Fleet, market: Values, actual: Values, rules: dict[str, np.ndarray], refused: tuple[pd.DataFrame, pd.DataFrame]) -> list[Row]:
    labels, k = s.window.day_labels, s.window.days
    planned, given = output(s, f, market), output(s, f, actual)
    on, starts, stops = (switches(s, f, actual, x) for x in ("status", "start_up", "shut_down"))
    being_on = starts * f.start_cost + stops * f.stop_cost + (on * f.no_load).mul(s.window.hours, axis=0)
    parts: dict[str, list[dict[str, np.ndarray]]] = {}
    for g in f.names:
        most = f.most[g].to_numpy()[:k]
        stated = s.offered.get(g, np.full(k, np.nan))
        one = {
            "market_mw": planned[g], "mw": given[g], "available_mw": f.most[g], "cost": f.cost[g], "offer_price": f.price[g],
            **({"carbon_cost": f.carbon[g], "co2": f.co2[g]} if g in f.carbon else {}),
            **({"commitment_cost": being_on[g]} if f.committable[g] else {}),
            "offer_mw": np.where(np.isnan(stated), most, stated), "refused_price_mw": refused[0][g], "refused_grid_mw": refused[1][g],
        }
        parts.setdefault(s.reductions.get(g, g), []).append({c: np.asarray(v, dtype=float)[:k] for c, v in one.items()})
    rows = {name: _joined(own) for name, own in parts.items()}
    before, after = storage(s, market), storage(s, actual)
    for name, (net, most, cost, _) in after.items():
        if net is not None:
            columns = {"market_mw": before[name][0], "mw": net, "available_mw": most, "cost": cost, "offer_price": cost, "offer_mw": most}
            rows[name] = {c: v.to_numpy()[:k] for c, v in columns.items()}
    out = []
    for name, columns in rows.items():
        clean = {c: _clean(v) for c, v in columns.items()}
        rule = rules.get(name)
        for t in range(k):
            row: Row = {"asset": name, "snapshot": labels[t], **{c: float(v[t]) for c, v in clean.items() if not np.isnan(v[t])}}
            if rule is not None and rule[t]:
                row["rule"] = rule[t]
            out.append(row)
    return out


def _joined(own: list[dict[str, np.ndarray]]) -> dict[str, np.ndarray]:
    """One demand may sell at several places: MW add up, and prices are the mean by what was accepted, so that price x MW is what was offered for it."""
    if len(own) == 1:
        return own[0]
    out = {c: np.sum([x[c] for x in own], axis=0) for c in own[0]}
    for weight in ("available_mw", "market_mw"):
        w = np.array([x[weight] for x in own])
        some = w.sum(axis=0) > 1e-6
        for c in ("cost", "offer_price"):
            mean = (w * np.array([x[c] for x in own])).sum(axis=0) / np.where(some, w.sum(axis=0), 1.0)
            out[c] = np.where(some, mean, out[c] if weight == "market_mw" else np.nan)
    return out


def _shortage(s: Supply, problem: Problem, market: Market, planned: Values, actual: Values) -> list[Row]:
    labels, k = s.window.day_labels, s.window.days
    found: list[tuple[str, str, Any, Any, str, float | None]] = [
        ("load", g.removesuffix(SUFFIX), planned["Generator-p"][g], actual["Generator-p"][g], "MW", market.shortage_value) for g in s.shedding
    ]
    both = dict(zip([x[0] for x in problem.reserve(planned, priced=False)], problem.reserve(planned, priced=False), strict=True))
    for name, value, missing, _ in problem.reserve(actual, priced=False):
        in_market = both[name][2] if market.reserve_in_market or market.price_rule == "zonal" else np.zeros(len(missing))
        found.append(("reserve", name, in_market, missing, "MW", value))
    for r in problem.rules:
        if must_run.MISS + r.name in actual:
            missed = actual[must_run.MISS + r.name].iloc[:, 0]
            found.append(("rule", r.name, missed if market.price_rule == "zonal" else missed * 0.0, missed, r.unit, r.miss_cost))
    out = []
    for what, name, a, b, unit, value in found:
        first, second = _clean(a)[:k], _clean(b)[:k]
        for t in np.flatnonzero((first > 1e-5) | (second > 1e-5)):
            row = {"what": what, "name": name, "snapshot": labels[t], "market": float(first[t]), "actual": float(second[t]), "unit": unit}
            out.append(row if value is None else {**row, "value": value})
    return out


def _state(s: Supply, tables: Tables, actual: Values) -> list[Row]:
    """What the next day starts from: on or off and for how long, the last output, the stored energy."""
    k, n = s.window.days, s.n
    hours = s.window.hours[:k]
    old = {str(r["asset"]): r for r in tables.get("state_operation") or []}
    out: list[Row] = []
    for component in ("Generator", "Link"):
        static = n.components[f"{component.lower()}s"].static
        p, status = actual.get(f"{component}-p"), actual.get(f"{component}-status")
        for x in static.index:
            if p is None or x not in p or x in s.reductions or x in s.shedding or (component == "Link" and x not in tables_links(s)):
                continue
            row: Row = {"asset": x, "mw": float(_clean(p[x].iloc[k - 1]))}
            if status is not None and x in status:
                on = status[x].to_numpy()[:k] > 0.5
                changes = np.flatnonzero(on != on[-1])
                since = float(hours[changes[-1] + 1 :].sum()) if len(changes) else float(hours.sum())
                if not len(changes):
                    since += _hours_before(static.loc[x], old.get(x), bool(on[-1]), hours[0])
                row |= {"on": int(on[-1]), "hours": round(since, _DIGITS)}
            out.append(row)
    for x, (_, _, _, level) in storage(s, actual).items():
        out.append({"asset": x, "mwh": float(_clean(level.iloc[k - 1]))})
    return out + limits.state(s.limits, tables, actual, s.window)


def tables_links(s: Supply) -> set[str]:
    """Links whose state matters: those with ramps or on/off. The grid has none."""
    links = s.n.links
    keep = links["committable"].astype(bool)
    for c in ("ramp_limit_up", "ramp_limit_down"):
        keep |= links[c].notna()
    return set(links.index[keep])


def _hours_before(unit: pd.Series, old: Row | None, on: bool, step: float) -> float:
    """Hours a unit was already in the state it kept all day."""
    if old is not None and not is_blank(old.get("on")):
        return float(old["hours"]) if bool(old["on"]) == on and not is_blank(old.get("hours")) else 0.0
    return float(unit["up_time_before" if on else "down_time_before"]) * step


def _flows(s: Supply, actual: Values, hub: list[str]) -> list[Row]:
    out = []
    k, labels = s.window.days, s.window.day_labels
    grid = set(s.grid_links()) - set(hub)
    for component, variable, size, most in (("Line", "Line-s", "s_nom", "s_max_pu"), ("Transformer", "Transformer-s", "s_nom", "s_max_pu"), ("Link", "Link-p", "p_nom", "p_max_pu")):
        if variable not in actual:
            continue
        static, share = s.n.components[f"{component.lower()}s"].static, s.dense(component, most)
        for x in actual[variable].columns:
            if component == "Link" and x not in grid:
                continue
            mw, limit = _clean(actual[variable][x])[:k], _clean(share[x] * float(static.at[x, size]))[:k]
            out += [
                {"name": x, "component": f"{component.lower()}s", "bus0": static.at[x, "bus0"], "bus1": static.at[x, "bus1"], "snapshot": labels[t], "mw": float(mw[t]), "limit": float(limit[t])}
                for t in range(k)
            ]
    return out


def _actual(problem: Problem, planned: Values, cost: float, *, rules: bool, reserve: bool) -> tuple[Values, bool]:
    """The dispatch with the grid, next to the market schedule."""
    problem.grid(True)
    problem.obligations(rules=rules, reserve=reserve)
    if (same := problem.fits(planned, cost)) is not None:
        return same, True
    found, least = problem.solve("actual")
    return problem.nearest(planned, found, least), False


def solve_day(tables: Tables, step: Row, *, compare_rules: bool = False, at_cost: bool = False) -> Day:
    """Dispatch and price one day.

    Args:
        tables: as for :func:`backend.market.structure.stages.market_dispatch.run`.
        step: the row of the table ``step``.
        compare_rules: solve the actual day once more without the must-run rules, to know what they cost.
        at_cost: under ``offer_rule = offer`` a unit without an offer offers its variable cost, instead of stopping the day. Nobody made an offer yet
            where a price is looked for ahead (:mod:`backend.market.structure.stages.market_price_outlook`).

    Returns:
        The day with its tables, costs, flows and times.
    """
    begun = time.perf_counter()
    for name in (x for x in READS if x in definitions()):  # the clock brings ``demand``
        check(name, tables.get(name) or [])
    market = read(tables.get("RAGNAROK_SimMarket") or [], date_of(step.get("start"), "step: start").normalize())
    market.chosen("offer_rule", "the plants of a day are dispatched by it")
    window: Window = of_step(tables, step, market.lookahead_hours)
    s = build(tables, step, market, window, at_cost=at_cost)
    built = time.perf_counter() - begun
    prepare(s)
    uniform = market.price_rule == "uniform"
    if uniform:
        market.chosen("price_setting", "price_rule is uniform")
    rules = must_run.read(tables.get("RAGNAROK_SimMustRun") or [], s)
    problem = Problem(s, market, rules, hub=uniform)

    rule_cost: float | None = None
    fits = False
    if uniform:
        problem.grid(False)
        problem.obligations(rules=False, reserve=market.reserve_in_market)
        planned, cost = problem.solve("market")
        balance = None
        if market.price_setting == "balance":
            nodal = problem.nodal_prices()
            if nodal is None:
                raise RuntimeError(f"{window.day[0].date()}: the solver gave no value for the balance of the market")
            balance = nodal[HUB].reindex(s.sns).to_numpy(dtype=float)
            if problem.whole:  # its on/off decisions were fixed for the price
                problem = Problem(s, market, rules, hub=True)
        f = fleet(s, planned)
        without: dict[str, float] | None = None
        if compare_rules and rules:
            problem.grid(True)
            problem.obligations(rules=False, reserve=True)
            free = problem.fits(planned, cost)
            without = _costs(s, f, problem, market, free if free is not None else problem.solve("actual")[0], obliged=False)
        actual, fits = _actual(problem, planned, cost, rules=True, reserve=True)
        if without is not None:
            rule_cost = _costs(s, f, problem, market, actual, obliged=True)["total"] - without["total"]
        lost = planned["Generator-p"][s.shedding].sum(axis=1).to_numpy() if s.shedding else np.zeros(len(s.sns))
        if balance is None:
            value, who = smp(f, output(s, f, planned), switches(s, f, planned, "status"), switches(s, f, planned, "start_up"), lost, window.hours, market)
        else:
            value, who = balance, ["shortage" if x > 1e-5 else "balance" for x in lost]
        prices: list[Row] = [
            {"name": "smp", "snapshot": t, "value": float(_clean(v)), "set_by": by} for t, v, by in zip(window.day_labels, value, who, strict=False)
        ]
        paid = pd.DataFrame({"smp": value}, index=s.sns)
        if market.reserve:
            s.notes.append("price_rule uniform gives the reserve no price of its own.")
    else:
        if compare_rules and rules:
            problem.obligations(rules=False, reserve=True)
            free, _ = problem.solve("actual")
            without = _costs(s, fleet(s, free), problem, market, free, obliged=False)
            problem.obligations(rules=True, reserve=True)
        actual, _ = problem.solve("actual")
        nodal = problem.nodal_prices()
        if nodal is None:
            raise RuntimeError(f"{window.day[0].date()}: the solver gave no price for the buses")
        commitment = {k: v for k, v in actual.items() if k.endswith(("-status", "-start_up", "-shut_down"))}
        actual = {**problem.values(), **commitment}  # the dispatch the prices belong to
        planned, f = actual, fleet(s, actual)
        if compare_rules and rules:
            rule_cost = _costs(s, f, problem, market, actual, obliged=True)["total"] - without["total"]  # type: ignore[index]
        paid = nodal[[b for b in s.n.buses.index if b in s.electric]].reindex(s.sns)
        prices = [
            {"name": "zone", "place": bus, "snapshot": t, "value": float(_clean(nodal[bus].iloc[i]))}
            for bus in s.n.buses.index if bus in s.electric for i, t in enumerate(window.day_labels)
        ]
        for name, _, _, price in problem.reserve(actual, priced=True):
            prices += [{"name": "reserve", "place": name, "snapshot": t, "value": float(_clean(price[at]))} for t, at in zip(window.day_labels, s.sns, strict=False) if at in price]
    rule_names = _rule_names(s, f, rules, planned, actual, compare=uniform)
    flows = _flows(s, actual, problem.hub)
    capped = {g for r in rules if not r.least for g in r.units}
    held = {(g, t) for g, names in rule_names.items() if g in capped for t in range(window.days) if names[t]}
    refused = _refused(
        s, f, market, bool(rules) or (bool(market.reserve) and not market.reserve_in_market), output(s, f, planned), output(s, f, actual), paid.iloc[: window.days], flows, held,
    )
    out: Tables = {
        "dispatch": _dispatch(s, f, planned, actual, rule_names, refused), "prices": prices, "shortage": _shortage(s, problem, market, planned, actual),
        "state_operation": _state(s, tables, actual),
    }
    costs = {"market": _costs(s, f, problem, market, planned, obliged=not uniform), "actual": _costs(s, f, problem, market, actual, obliged=True)}
    s.notes.extend(s.applied)
    seconds = {"build": built, **problem.times, "all": time.perf_counter() - begun}
    _log.debug("day %s: %d rows, %d units, %.2f s", window.day[0].date(), len(s.sns), len(f.names), seconds["all"])
    return Day(out, market.price_rule, window.day_labels, [float(x) for x in window.hours[: window.days]], costs, None if rule_cost is None else round(rule_cost, _DIGITS), flows, fits, s.notes, s.applied, {k: round(v, 3) for k, v in seconds.items()})
