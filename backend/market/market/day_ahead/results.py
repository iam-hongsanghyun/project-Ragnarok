r"""What a day-ahead and real-time run cost, what changed between the two, and who is paid.

Algorithm:
    Settlement in two stages, for an asset with output :math:`p` (load and charging are negative) at bus :math:`b`:

    $$ R = \sum_t w_t\,\big(\hat\lambda_{b,t}\,\hat p_t + \lambda_{b,t}\,(p_t - \hat p_t)\big) $$
    ASCII: revenue = sum w*(day-ahead price * day-ahead quantity + real-time price * (real quantity - day-ahead quantity))

    An asset with several buses (a link) sums this over its buses. Reserve is paid at the day-ahead reserve price: :math:`\sum_t w_t\,\hat\pi_t\,\hat r_t`.

    Redispatch up and down: :math:`\sum_t w_t \max(0, p_t - \hat p_t)` and :math:`\sum_t w_t \max(0, \hat p_t - p_t)`
    ASCII: up = sum w*max(0, p - p^); down = sum w*max(0, p^ - p)

    Forecast error of a quantity :math:`x`: bias :math:`\overline{\hat x - x}` and mean absolute error :math:`\overline{|\hat x - x|}`, weighted by :math:`w`.

    :math:`w`: length of a row (h), :math:`\lambda`: price (currency/MWh), :math:`\pi`: reserve price (currency per MW and hour), :math:`r`: reserve
    held (MW); a hat marks day-ahead.
"""
from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from typing import Any

import numpy as np
import pandas as pd

from backend.app.hook_registry.table import use
from backend.run.engine.day_ahead import Outcome

mh = use("hook_registry.module_hooks")
emission_charges = use("emission_charges.package")
statistics_opex_by_component = use("results_engine.statistics_opex_by_component")
backstop_names = use("utils.backstop_names")
products = None
with mh.part_may_be_absent():
    products = use("reserves.products")
    OTHERS = use("reserves.OTHERS")
    PLANTS = use("reserves.PLANTS")
    _number = use("reserves._number")
    parts_of = use("reserves.parts_of")
    shortfall_price = use("reserves.shortfall_price")

_ONE_BUS = {"generators": 1.0, "storage_units": 1.0, "stores": 1.0, "loads": -1.0}
_LABELS = {"generators": "Generator", "storage_units": "Storage unit", "stores": "Store", "loads": "Load", "links": "Link", "processes": "Process"}


@contextmanager
def _planned(n: Any, out: Outcome) -> Iterator[None]:
    """The network with the day-ahead results in place of the actual ones."""
    actual = {}
    for (component, attr), frame in out.plan.items():
        dynamic = n.components[component].dynamic
        if attr in dynamic:
            actual[component, attr] = dynamic[attr]
            dynamic[attr] = frame.reindex(columns=actual[component, attr].columns).rename_axis(columns=actual[component, attr].columns.name)
    try:
        yield
    finally:
        for (component, attr), frame in actual.items():
            n.components[component].dynamic[attr] = frame


def _products(reserve_cfg: dict[str, Any]) -> list[Any]:
    """The reserve products of the run; none without the module of the reserves."""
    return products.of(reserve_cfg) if products is not None else []


def _cost(n: Any) -> tuple[float, float]:
    """``(operating cost without load shedding, load shedding)``: energy, start-ups, stand-by and carbon (currency)."""
    total = sum(statistics_opex_by_component(n).values()) + float(emission_charges.carbon_cost_by_generator(n).sum())
    shed = backstop_names(n.generators)
    weight = n.snapshot_weightings["objective"]
    price = n.get_switchable_as_dense("Generator", "marginal_cost").reindex(columns=shed)
    lost = float((n.generators_t.p.reindex(columns=shed, fill_value=0.0) * price).fillna(0.0).mul(weight, axis=0).to_numpy().sum())
    return total - lost, lost


def _reserve_cost(n: Any, reserve_cfg: dict[str, Any], short: dict[str, pd.Series], held: dict[str, pd.Series], solved: Any) -> float:
    weight, total = n.snapshot_weightings["objective"], 0.0
    for product in _products(reserve_cfg):
        for part in parts_of(product, solved):
            total += (shortfall_price(part.cfg) or 0.0) * float((short.get(part.suffix, 0.0) * weight).sum())
        total += _number(product.cfg, "reserveCost", 0.0) * float((held.get(product.attr, 0.0) * weight).sum())
    return total


def _held(frames: Any, attr: str, index: pd.Index) -> pd.Series:
    """Reserve held by everything that can hold it (MW): units, storage, and flexible demand at its links and reductions."""
    parts = [frames[key].fillna(0.0).sum(axis=1) for key in (("generators", attr), ("storage_units", attr), ("links", attr + OTHERS), ("links", attr + PLANTS), ("generators", attr + OTHERS)) if key in frames]
    return sum(parts, pd.Series(0.0, index=index))


def _flows(n: Any, component: str, name: str) -> list[tuple[str, str, float]]:
    """``(result, bus, sign that makes output positive)`` of one asset."""
    static = n.components[component].static
    if component in _ONE_BUS:
        return [("p", str(static.at[name, "bus"]), _ONE_BUS[component])]
    ports = sorted((c[3:] for c in static.columns if c.startswith("bus") and c[3:].isdigit()), key=int)
    return [(f"p{i}", bus, -1.0) for i in ports if (bus := str(static.at[name, f"bus{i}"] or "")) in n.buses.index]


def _column(frames: Any, key: Any, name: str, index: pd.Index) -> np.ndarray:
    frame = frames.get(key)
    if frame is None or name not in frame:
        return np.zeros(len(index))
    return np.nan_to_num(frame[name].to_numpy(dtype=float))


def _error(forecast: pd.Series, actual: pd.Series, weight: pd.Series) -> dict[str, float]:
    hours, diff = float(weight.sum()), forecast - actual
    return {
        "forecastMwh": float((forecast * weight).sum()), "actualMwh": float((actual * weight).sum()),
        "biasMw": float((diff * weight).sum()) / hours, "meanAbsoluteErrorMw": float((diff.abs() * weight).sum()) / hours,
        "largestErrorMw": float(diff.abs().max()),
    }


def _up_to(n: Any, rows: int) -> Any:
    """A copy of the first ``rows`` snapshots. PyPSA copies no network that holds a solver's model, and a solve that failed leaves
    one behind; it is put back, because the report of the failure reads it."""
    model, n._model = n._model, None
    try:
        part = n.copy(snapshots=n.snapshots[:rows])
    finally:
        n._model = model
    part.meta = dict(n.meta)
    return part


def build(n: Any, out: Outcome, reserve_cfg: dict[str, Any], solved: Any, others: Sequence[Callable[[Any, bool], float]] = ()) -> dict[str, Any] | None:
    """The result block ``dayAhead``; ``None`` when nothing was solved. A run that stopped is counted up to its last settled row.

    ``others``: costs that no component carries (:data:`backend.run.engine.day_ahead.STATE_COSTS`)."""
    rows = int(n.meta.get("ragnarok_rolling_committed") or 0)
    if not rows:
        return None
    index = n.snapshots
    if rows < len(index):  # the rows after the stop hold nothing, or a plan that was never operated
        n = _up_to(n, rows)
    index = n.snapshots
    plan = {key: frame.iloc[:rows] for key, frame in out.plan.items()}
    out = Outcome(**{**out.__dict__, "plan": plan, "load": out.load.iloc[:rows], "share": out.share.iloc[:rows]})
    weight = n.snapshot_weightings["generators"].astype(float)
    w = weight.to_numpy()
    actual = {(c, a): f for c in n.components.keys() for a, f in n.components[c].dynamic.items()}

    held, used = ({p.attr: _held(frames, p.attr, index) for p in _products(reserve_cfg)} for frames in (plan, actual))
    reserve = {s: f.reindex(index) for s, f in out.reserve.items()}
    with _planned(n, out):
        cost, lost = _cost(n)
        cost += sum(other(n, True) for other in others)
    cost_actual, lost_actual = _cost(n)
    cost_actual += sum(other(n, False) for other in others)
    planned_reserve = _reserve_cost(n, reserve_cfg, {s: f["shortfall"].fillna(0.0) for s, f in reserve.items()}, held, solved)
    actual_reserve = _reserve_cost(n, reserve_cfg, {s: r.shortfall(index) for s, r in solved.products()}, used, solved) if solved is not None else 0.0

    prices = {True: plan.get(("buses", "marginal_price")), False: actual.get(("buses", "marginal_price"))}
    priced = out.priced and all(p is not None and not p.empty for p in prices.values()) and (out.cfg.pricing or not (out.slow or out.fast))
    shed = set(backstop_names(n.generators))
    assets = []
    for component, label in _LABELS.items():
        if component not in n.components.keys():
            continue
        for name in n.components[component].static.index:
            before = after = first = second = paid = up = down = 0.0
            for i, (attr, bus, sign) in enumerate(_flows(n, component, name)):
                p = sign * _column(plan, (component, attr), name, index)
                q = sign * _column(actual, (component, attr), name, index)
                if i == 0:  # a link is counted at the bus it takes from
                    size, size_now = (-p, -q) if component not in _ONE_BUS or component == "loads" else (p, q)
                    before, after = float(w @ size), float(w @ size_now)
                    up, down = float(w @ np.maximum(size_now - size, 0.0)), float(w @ np.maximum(size - size_now, 0.0))
                if priced:
                    first += float((w * _column(prices, True, bus, index)) @ p)
                    second += float((w * _column(prices, False, bus, index)) @ (q - p))
            for product in _products(reserve_cfg):
                for part in parts_of(product, solved):
                    if part.suffix in reserve and part.has(component, name):
                        mw = sum(_column(plan, (component, product.attr + of), name, index) for of in ("", OTHERS, PLANTS))
                        paid += float((w * reserve[part.suffix]["paid"].fillna(0.0).to_numpy()) @ mw)
            static = n.components[component].static
            assets.append({
                "component": label, "name": str(name), "carrier": str(static.at[name, "carrier"]) if "carrier" in static else "",
                "shedding": name in shed if component == "generators" else False,
                "dayAheadMwh": before, "realTimeMwh": after, "upMwh": up, "downMwh": down,
                "dayAheadRevenue": first if priced else None, "realTimeRevenue": second if priced else None,
                "reserveRevenue": paid, "revenue": first + second + paid if priced else None,
            })

    load = n.get_switchable_as_dense("Load", "p_set")
    capacity = n.generators["p_nom"].reindex(out.share.columns)
    available = n.get_switchable_as_dense("Generator", "p_max_pu").reindex(columns=out.share.columns) * capacity
    expected = out.share * capacity
    total_load, total_forecast = load.sum(axis=1), out.load.sum(axis=1)
    lost_mw = {k: f.reindex(columns=sorted(shed), fill_value=0.0).fillna(0.0).sum(axis=1) for k, f in (
        (True, plan.get(("generators", "p"), pd.DataFrame(index=index))), (False, n.generators_t.p))}

    def mean_price(stage: bool) -> list[float | None]:
        frame = prices[stage]
        if not priced:
            return [None] * len(index)
        at = (load.T.groupby(n.loads["bus"]).sum().T).reindex(columns=frame.columns, fill_value=0.0)
        size = at.sum(axis=1).to_numpy()
        return [float(v) for v in np.where(size > 0, (frame.fillna(0.0) * at).sum(axis=1) / np.where(size > 0, size, 1.0), frame.fillna(0.0).mean(axis=1))]

    price = {stage: mean_price(stage) for stage in (True, False)}
    series = [
        {
            "snapshot": str(t), "loadForecast": float(total_forecast.iloc[i]), "load": float(total_load.iloc[i]),
            "renewableForecast": float(expected.iloc[i].sum()), "renewable": float(available.iloc[i].sum()),
            "priceDayAhead": price[True][i], "priceRealTime": price[False][i],
        }
        for i, t in enumerate(index)
    ]
    slow, fast = ([{"component": c, "name": g} for c, names in units.items() for g in names] for units in (out.slow, out.fast))
    names = {part.suffix: part.name for p in _products(reserve_cfg) for part in parts_of(p, solved)}
    totals = {"dayAhead": cost + lost + planned_reserve, "realTime": cost_actual + lost_actual + actual_reserve}
    return {
        "rows": rows, "realTimeSolves": out.solves, "priced": priced, "stopped": out.failed,
        "slowUnits": slow, "fastUnits": fast, "released": out.released,
        "missedLimits": [{"time": t, "limit": name, "amount": amount} for rows_ in out.missed.values() for t, name, amount in rows_],
        "cost": {
            **totals, "difference": totals["realTime"] - totals["dayAhead"],
            "operatingDayAhead": cost, "operatingRealTime": cost_actual, "sheddingDayAhead": lost, "sheddingRealTime": lost_actual,
            "reserveDayAhead": planned_reserve, "reserveRealTime": actual_reserve,
        },
        "shedMwh": {"dayAhead": float((lost_mw[True] * weight).sum()), "realTime": float((lost_mw[False] * weight).sum())},
        "forecast": {"load": _error(total_forecast, total_load, weight), "renewable": _error(expected.sum(axis=1), available.sum(axis=1), weight)},
        "reserve": [
            {
                "name": names.get(s, s), "requirementMw": float((f["requirement"].fillna(0.0) * weight).sum() / weight.sum()),
                "shortMwh": float((f["shortfall"].fillna(0.0) * weight).sum()),
                "averagePrice": float(f["price"].mean()) if f["price"].notna().any() else None,
            }
            for s, f in reserve.items()
        ],
        "reserveHeldPct": 100.0 * out.cfg.reserve_held,
        "assets": assets, "series": series,
    }


def notes(found: dict[str, Any], currency: str) -> list[str]:
    """The run notes of a result."""
    cost, slow, fast = found["cost"], found["slowUnits"], found["fastUnits"]
    out = [
        f"Day-ahead and real time: {found['realTimeSolves']} real-time solves over {found['rows']} rows. Cost planned day-ahead "
        f"{cost['dayAhead']:,.6g} {currency}, in real time {cost['realTime']:,.6g} {currency}. All other results of this run are those of real time."
    ]
    if not slow and not fast:
        out.append("No unit has on/off decisions (committable), so the day-ahead plan binds nothing: real time only repeats the dispatch with actual values.")
    elif not slow:
        out.append(f"None of the {len(fast)} committable unit(s) is slow, so the day-ahead plan binds no unit.")
    else:
        out.append(f"The day-ahead on/off state binds {len(slow)} slow unit(s); {len(fast)} may switch in real time.")
    if all(not f["largestErrorMw"] for f in found["forecast"].values()):
        out.append("The forecast of load, wind and solar equals the actual values. Set forecast errors, or fill the forecast sheets.")
    if found["released"]:
        out.append(
            "Warning: with the actual values no solution kept the day-ahead state of " + ", ".join(sorted({r["name"] for r in found["released"]})[:6])
            + f" ({len(found['released'])} time(s), first at {found['released'][0]['time']}). The unit was free for the rest of that day."
        )
    if missed := found["missedLimits"]:
        out.append(
            "Warning: with the actual values no solution kept these limits over their window: " + "; ".join(
                f"{m['limit']} missed by {m['amount']:,.6g} (at {m['time']})" for m in missed)
            + ". Amounts are in the unit of the limit. What a budget misses is asked for again in the windows after it. "
            "The price in such an hour holds the price of lost load for the limit, so it can be far above any offer or below 0."
        )
    if found["reserve"] and found["reserveHeldPct"] < 100:
        out.append(f"Reserve: real time holds {found['reserveHeldPct']:g} % of the requirement in the interval it settles. The day-ahead result has what was held.")
    if not found["priced"]:
        out.append("No settlement: the on/off problems were not solved again for their prices.")
    return out
