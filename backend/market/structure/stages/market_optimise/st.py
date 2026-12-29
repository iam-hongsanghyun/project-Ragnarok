r"""ST optimised: the period operated at least cost, window after window, and settled day by day like a simulated market.

Every window is the problem of a simulated day with the grid, the rules and the reserve in it (:mod:`backend.market.structure.stages.market_dispatch.problem`), dispatched by cost. The
windows and the hand-over of storage are those of a rolling run (:mod:`backend.run.engine.rolling`), so windows of one day give what a day with prices per bus and cost offers gives.

Algorithm:
    Price of a bus and, with ``price_rule`` = ``uniform``, the one price of the market:

    $$ \lambda_{b,t} = \frac{\partial C}{\partial d_{b,t}}, \qquad \lambda_t = \frac{\sum_b d_{b,t}\,\lambda_{b,t}}{\sum_b d_{b,t}} $$
    ASCII: lambda[b,t] = dC/dd[b,t];  lambda[t] = sum_b d*lambda[b] / sum_b d (the plain mean where nothing is used)

    :math:`C`: cost of the window (currency), :math:`d`: load (MWh), prices in currency/MWh. :math:`\lambda_t` is what one more MWh costs when all loads grow in
    proportion; without a full line it is the price of every bus.

There are no offers and there is no second dispatch without the grid. Their columns (``market_mw``, ``offer_price``, ``offer_mw``, ``refused_*``, and ``market`` of
``shortage``) are absent, which is not the same as 0.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import replace
from typing import Any

import numpy as np
import pandas as pd

from backend.app.exchange import Row, Tables
from backend.app.hook_registry.table import use
from backend.market.structure.stages.chain import settings as chain_settings
from backend.market.structure.stages.market_dispatch import day
from backend.market.structure.stages.market_dispatch import rules as must_run
from backend.market.structure.stages.market_dispatch import settings as day_rules
from backend.market.structure.stages.market_dispatch.problem import Problem, Values
from backend.market.structure.stages.market_dispatch.supply import Supply, build, prepare
from backend.market.structure.stages.market_dispatch.units import fleet, output
from backend.market.structure.stages.market_dispatch.window import Window, of_step

from . import notes, policy
from .sheets import chain_values

market_ledger = use("market_ledger.package")
ExchangeError = use("exchange.ExchangeError")
check = use("exchange.check")
definitions = use("exchange.definitions")
carry_state = use("engine.carry_state")
fixed_windows = use("engine.fixed_windows")
month_windows = use("engine.month_windows")

#: Columns that need an offer or a schedule without the grid.
_ABSENT = {"dispatch": ("market_mw", "offer_price", "offer_mw", "refused_price_mw", "refused_grid_mw"), "shortage": ("market",)}
_SWITCHES = ("-status", "-start_up", "-shut_down")


def st(tables: Tables, step: Row, window_hours: float | None, lookahead_hours: float, settings: Mapping[str, Any] | None = None) -> Tables:
    """Operate the period of the step at least cost.

    Args:
        tables: the project's sheets, the states, the demand and the decisions that stand (outages, use, sold reductions). Offers are not read.
        step: any stretch of time under one set of market rules.
        window_hours: hours that one window decides (h); ``None`` = a calendar month, ``math.inf`` = the whole step.
        lookahead_hours: hours that a window also solves and does not keep (h), beyond the end of the step for the last ones.
        settings: settings of the chain by name for following a plan of MT, over those of the project.

    Returns:
        ``dispatch``, ``prices`` (``zone`` for each bus, ``smp`` with ``price_rule`` = ``uniform``, ``reserve``), ``shortage``, ``state_operation`` and notes in ``state_memory``.

    Raises:
        ExchangeError: a value is missing or wrong, or a window has no solution.
    """
    for name in (x for x in day.READS if x in definitions()):
        check(name, tables.get(name) or [])
    window = of_step(tables, step, lookahead_hours)
    market = market_of(tables, window.day)
    values = chain_values(tables, settings)
    plain = {**tables, "decisions": [d for d in tables.get("decisions") or [] if d["kind"] != "offer"]}
    s = build(plain, step, market, window, period=True)
    s.ctx.options[chain_settings.OPTION_KEY] = values
    prepare(s)
    n, base = s.n, window.first - window.taken.start
    out: Tables = {"dispatch": [], "prices": [], "shortage": []}
    solved: list[Values] = []
    began = {c: n.components[c].static[["up_time_before", "down_time_before"]].copy() for c in ("generators", "links")}
    for i, (start, commit, end) in enumerate(_windows(window, window_hours, lookahead_hours)):
        if i:
            carry_state(n, base + start)
        n.meta["ragnarok_rolling_step"] = commit - start
        part = _view(s, start, commit, end)
        rules = must_run.read(tables.get("RAGNAROK_SimMustRun") or [], part)
        problem = Problem(part, market, rules, hub=False)
        found, _ = problem.solve("least-cost")
        nodal = problem.nodal_prices()
        if nodal is None:
            raise RuntimeError(f"{part.window.day[0]}: the solver gave no price for the buses")
        found = {**problem.values(), **{k: v for k, v in found.items() if k.endswith(_SWITCHES)}}  # the dispatch the prices belong to, on and off as decided
        if not i and base:
            _before(n, base)
        n.meta["ragnarok_rolling_committed"] = base + commit
        _collect(out, part, problem, market, found, nodal)
        solved.append({k: v if end == len(s.sns) and commit == window.days else v.iloc[: commit - start] for k, v in found.items()})
    whole = {k: pd.concat([v[k] for v in solved if k in v]).reindex(s.sns) for k in dict.fromkeys(k for v in solved for k in v)}
    for c, columns in began.items():
        n.components[c].static[list(columns)] = columns
    out["state_operation"] = day._state(s, tables, whole)
    texts = [*policy.notes(tables, step, "ST"), *s.notes[s.told:], "Least-cost operation: no offers were read, and there is no schedule without the grid to compare with."]
    for name, rows in out.items():
        check(name, rows)
    return {**out, "state_memory": notes.rows("ST", step, texts)}


def market_of(tables: Tables, times: Iterable[pd.Timestamp]) -> day_rules.Market:
    """The rules of a period, which must be the same on every day of it."""
    rows = tables.get("RAGNAROK_SimMarket") or []
    days = list(dict.fromkeys(t.normalize() for t in times))
    market = day_rules.read(rows, days[0])
    for at in days[1:]:
        if day_rules.read(rows, at) != market:
            raise ExchangeError(f"RAGNAROK_SimMarket: a rule changes on {at.date()}, within a step that an optimised ST solves as one. Let a step begin on that day")
    if market.payment_rule == "as_offered":
        raise ExchangeError("RAGNAROK_SimMarket (payment_rule): as_offered pays offers, and an optimised ST has none. Use market_price, or simulate ST")
    return replace(market, offer_rule="cost")


def _windows(window: Window, window_hours: float | None, lookahead_hours: float) -> list[tuple[int, int, int]]:
    """The windows of the chain on the rows of the step: first row, end of what is kept, end of what is solved."""
    if window_hours == math.inf:
        return [(0, window.days, len(window.times))]
    length = window.hours
    if lookahead_hours < 0 or (window_hours is not None and window_hours <= 0):
        raise ExchangeError("ST: the window must be longer than 0 h, and the look-ahead 0 h or more")
    ahead, rest = divmod(lookahead_hours, float(length[0]))
    ahead += rest > 1e-9
    if window_hours is None:
        found = month_windows(window.times, int(ahead))
    else:
        rows = window_hours / float(length[0])
        if abs(rows - round(rows)) > 1e-9 or np.ptp(length) > 1e-9:
            raise ExchangeError(f"ST: windows of {window_hours:g} h need snapshots of one length that fits into it; they are {length.min():g} to {length.max():g} h long")
        found = fixed_windows(len(window.times), round(rows) + int(ahead), int(ahead))
    return [(a, min(b, window.days), c) for a, b, c in found if a < window.days]


def _view(s: Supply, start: int, commit: int, end: int) -> Supply:
    """The same network seen from one window."""
    w, sns = s.window, s.sns[start:end]
    return replace(
        s, window=Window(w.labels, w.all_times, w.all_hours, w.first + start, w.first + commit, w.first + end), sns=sns,
        cost=s.cost.loc[sns], carbon=s.carbon.loc[sns], co2=s.co2.loc[sns], on_cost={k: v.loc[sns] for k, v in s.on_cost.items()},
    )


def _before(n: Any, base: int) -> None:
    """Give the rows before the period the state the units started in, and count them off the time before: later windows look back at both."""
    for component in ("generators", "links"):
        c = n.components[component]
        status = c.dynamic["status"]
        on = (c.static["up_time_before"] > 0) & ~(c.static["down_time_before"] > 0)
        for x in status.columns:
            status.iloc[:base, status.columns.get_loc(x)] = float(on[x])
        for column, holds in (("up_time_before", on), ("down_time_before", ~on)):
            c.static[column] = (c.static[column] - base * holds).clip(lower=0)


def _collect(out: Tables, s: Supply, problem: Problem, market: day_rules.Market, values: Values, nodal: pd.DataFrame) -> None:
    """Add the rows of one window to the results."""
    k, labels = s.window.days, s.window.day_labels
    f = fleet(s, values)
    none = pd.DataFrame(0.0, index=output(s, f, values).index, columns=f.names)
    names = day._rule_names(s, f, problem.rules, values, values, compare=False)
    for name, rows in (("dispatch", day._dispatch(s, f, values, values, names, (none, none))), ("shortage", day._shortage(s, problem, market, values, values))):
        out[name] += [{c: v for c, v in r.items() if c not in _ABSENT[name]} for r in rows]
    buses = [b for b in s.n.buses.index if b in s.electric]
    price = nodal.reindex(s.sns)[buses].iloc[:k]
    if market.price_rule == "uniform":
        load = s.n.get_switchable_as_dense("Load", "p_set").loc[s.sns].T.groupby(s.n.loads["bus"]).sum().T.reindex(columns=buses, fill_value=0.0).iloc[:k]
        one = _one_price(price, load, market)
        out["prices"] += [{"name": "smp", "snapshot": t, "value": float(v)} for t, v in zip(labels, day._clean(one), strict=True)]
    out["prices"] += [{"name": "zone", "place": b, "snapshot": t, "value": float(v)} for b in buses for t, v in zip(labels, day._clean(price[b]), strict=True)]
    for name, _, _, paid in problem.reserve(values, priced=True):
        out["prices"] += [{"name": "reserve", "place": name, "snapshot": t, "value": float(day._clean(paid[at]))} for t, at in zip(labels, s.sns, strict=False) if at in paid]


def _one_price(price: pd.DataFrame, load: pd.DataFrame, market: day_rules.Market) -> np.ndarray:
    r"""The one price of a ``uniform`` market from the prices of the buses, by ``optimised_price``.

    Algorithm:
        $$ \lambda_t = \frac{\sum_b L_{b,t}\lambda_{b,t}}{\sum_b L_{b,t}} \ (\text{load\_mean}), \quad \frac{1}{|B|}\sum_b \lambda_{b,t} \ (\text{plain\_mean}), \quad
           \max_b \lambda_{b,t} \ (\text{highest}), \quad \lambda_{b^*,t} \ (\text{bus}) $$
        ASCII: sum(L*price)/sum(L);  mean(price);  max(price);  price of the bus ``optimised_price_bus``

        :math:`\lambda_{b,t}`: price of a bus (currency/MWh), :math:`L`: its load (MW), :math:`B`: electric buses. An hour without load has the plain mean under ``load_mean``.
    """
    if market.optimised_price is None and price.shape[1] == 1:
        return price.iloc[:, 0].to_numpy()
    rule = market.chosen("optimised_price", "an optimised ST has a price for each bus and price_rule is uniform")
    if rule == "highest":
        return price.max(axis=1).to_numpy()
    if rule == "bus":
        if market.optimised_price_bus not in price:
            raise ExchangeError(f"RAGNAROK_SimMarket (optimised_price_bus): {market.optimised_price_bus or 'blank'} is no electric bus of the market")
        return price[market.optimised_price_bus].to_numpy()
    plain, total = price.mean(axis=1).to_numpy(), load.sum(axis=1).to_numpy()
    if rule == "plain_mean":
        return plain
    return np.where(total > 0, (load * price).sum(axis=1).to_numpy() / np.where(total > 0, total, 1.0), plain)


def settle(tables: Tables, step: Row) -> Tables:
    """The ledger of a period that was solved as one: every day of it is settled for itself, one after the other, as a simulated day is.

    A payment belongs to its day, so the books have the same rows and dates whoever ran ST. Limits of contracts and accounts go on from day to day.

    Args:
        tables: as for :func:`backend.market.market.companies.market_ledger.run`, with the results of :func:`st` for the whole step. ``demand`` may cover the step or be left out.
        step: the step of :func:`st`. Its ``weight`` holds for every day of it.
    """
    window = of_step(tables, step, 0.0)
    labels = pd.Series(window.day_labels).groupby(window.day.normalize()).agg(list)
    of_label = {t: d for d, own in labels.items() for t in own}
    cut: dict[str, dict[Any, list[Row]]] = {}
    for name in ("dispatch", "prices", "shortage", "demand"):
        if not tables.get(name):
            continue
        parts = cut.setdefault(name, {d: [] for d in labels.index})
        times = {str(r["snapshot"]) for r in tables[name]}
        if stray := times - set(of_label):
            raise ExchangeError(f"{name}: {min(stray)} is not in step {step['step']}")
        for r in tables[name]:
            parts[of_label[str(r["snapshot"])]].append(r)
    now, states, ledger = dict(tables), Tables(), []
    for at, own in labels.items():
        one = {**step, "start": own[0], "end": own[-1]}
        given = {k: v[at] for k, v in cut.items()}
        if tables.get("decisions"):  # a decision about an hour belongs to its day
            given["decisions"] = [d for d in tables["decisions"] if of_label.get(str(d.get("time")), at) == at]
        found = market_ledger.run({**now, **given}, one)
        ledger += found["ledger"]
        states |= {k: v for k, v in found.items() if k != "ledger"}
        now |= states
    return {"ledger": ledger, **states}
