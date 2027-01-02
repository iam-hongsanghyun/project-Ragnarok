r"""Yearly limits on pollutants as period budgets (:mod:`backend.market.policy.limits.period_budgets`), and their shadow prices.

A limit becomes the same budget a CO2 limit becomes in a rolling run, so single runs, rolling windows and the chain stages (MT plan, ST windows that
follow it, the single years of a pathway) treat both alike.

Algorithm:
    $$ \sum_{t \in Y} w_t \sum_g a_g\,p_{g,t} \le L_Y \frac{\sum_{t \in Y} w_t}{8760}, \qquad \lambda_Y = -\frac{\mu_Y}{\omega_Y} $$
    ASCII: sum over t in Y of w[t] * sum_g a[g] * p[g,t]  <=  L * sum(w in Y) / 8760;   lambda = -mu / omega

    Y: a calendar year of the run, or one modelled year of an investment period; w: ``generators`` snapshot weight (h); a: emission
    (t per MWh of electricity); p: dispatch (MW); L: the limit in force (t per year); mu: dual of the row; omega: objective weight of the
    investment period (1 outside pathways); lambda: shadow price (currency per t), what one more tonne would save.

Every calendar year keeps its own limit; nothing moves from one to the next.
"""
from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd

from backend.app.hook_registry.table import use as from_table

mh = from_table("hook_registry.module_hooks")
period_budgets = None
with mh.part_may_be_absent():
    period_budgets = from_table("limits.period_budgets")
annual_to_run = from_table("utils.annual_to_run")
use_on = from_table("utils.use_on")
pollutants = from_table("emission_charges.pollutants")

SOURCE = pollutants.SHEET


def budget_name(pollutant: str, year: int | None) -> str:
    return f"{pollutant} limit" if year is None else f"{pollutant} limit {year}"


def _years(network: Any) -> np.ndarray | None:
    """Year of each snapshot (the investment period in a pathway), ``None`` when the labels are not dates."""
    snaps = network.snapshots
    if isinstance(snaps, pd.MultiIndex):
        return np.asarray(snaps.get_level_values(0), dtype=int)
    return np.asarray(snaps.year) if isinstance(snaps, pd.DatetimeIndex) else None


def budgets(network: Any) -> list[period_budgets.Budget]:
    """One budget per limited pollutant and year of the run. Raises ``ValueError`` when a limit cannot be kept exactly."""
    plan = pollutants.plan_of(network)
    limited = [p for p in (plan or {}).get("pollutants", []) if p["limits"]]
    if not limited:
        return []
    if period_budgets is None:
        raise ValueError(f"{SOURCE}: the limit of {limited[0]['name']} needs the module of the limits (market/policy/limits), which is not here. Remove the limit, or add the module")
    years = _years(network)
    hours = network.snapshot_weightings["generators"].to_numpy(dtype=float)
    pathway = isinstance(network.snapshots, pd.MultiIndex)
    out = []
    for p in limited:
        rates = pollutants.static_rates(network, p["name"])
        emitting = [g for g in rates.index if rates[g] != 0]
        series = network.generators_t.efficiency
        moving = [g for g in emitting if g in p["fuel"] and g in series.columns and series[g].nunique() > 1]
        if moving:
            raise ValueError(
                f"{SOURCE}: the limit of {p['name']} counts {', '.join(moving[:4])}{' ...' if len(moving) > 4 else ''} with a factor per MWh of fuel and an "
                "efficiency that changes over time. State the factor per MWh of electricity, or one efficiency"
            )
        for year in [None] if years is None else sorted(set(years.tolist())):
            limit = pollutants.in_force(p["limits"], 0 if year is None else year)
            if limit is None or not emitting:
                continue
            inside = np.ones(len(hours), dtype=bool) if year is None else years == year
            dated = year is not None and not pathway
            name, value = budget_name(p["name"], year), annual_to_run(limit, float(hours[inside].sum()))
            out.append(period_budgets.Budget(
                name=name, measure="emissions", generators=emitting, sense="<=", value=value, source=SOURCE, pollutant=p["name"],
                start=pd.Timestamp(year=year, month=1, day=1) if dated else None, end=pd.Timestamp(year=year + 1, month=1, day=1) if dated else None,
                investment_periods=(year,) if pathway else (),
                label=f"{name} (<= {value:g} t = {limit:g} t per year x {float(hours[inside].sum()):g} h / 8760)",
            ))
    return out


class LimitPrices:
    """Shadow price of every emission budget, window by window. ``n.model`` holds the last window only, so :meth:`collect` runs when the next
    one is built and once at the end."""

    def __init__(self, names: dict[str, period_budgets.Budget]) -> None:
        self._names = [k for k, b in names.items() if b.measure == "emissions"]
        self._open: tuple[Any, Any] | None = None
        self._found: dict[str, list[dict[str, Any]]] = {}
        self._duals = False

    @property
    def has_duals(self) -> bool:
        """Whether a window was solved as a linear problem, so that its duals are prices."""
        self.collect()
        return self._duals

    def watch(self, model: Any, snapshots: Any) -> None:
        if self._open is not None and self._open[1].equals(snapshots):
            self._open = None  # the same hours solved again (two-stage, iterative expansion): the last solve counts
        self.collect()
        self._open = (model, snapshots)

    def collect(self) -> None:
        if self._open is None:
            return
        (model, snapshots), self._open = self._open, None
        if len(model.binaries) or len(model.integers):  # no dual exists; HiGHS hands back zeros, which are not prices
            return
        self._duals = True
        for name in self._names:
            dual = 0.0
            for row in (name, f"{name}-path"):  # the second is the plan of a chain
                if row in model.constraints:
                    try:
                        dual += float(model.constraints[row].dual)
                    except Exception:  # noqa: BLE001 - a window without a solution has no dual
                        dual = math.nan
            if name in model.constraints and math.isfinite(dual):
                iso_text = from_table("utils.iso_text")

                start = iso_text(snapshots[0])  # real time replaces its day-ahead solve, which starts at the same hour
                kept = [w for w in self._found.get(name, []) if w["start"] != start]
                self._found[name] = [*kept, {"start": start, "end": iso_text(snapshots[-1]), "dual": dual}]

    def of(self, name: str) -> list[dict[str, Any]]:
        self.collect()
        return self._found.get(name, [])


def used(network: Any, budget: period_budgets.Budget) -> float:
    """What the solved run used of the budget (t), counted as the budget does."""
    if isinstance(network.snapshots, pd.MultiIndex):
        weights = period_budgets.weights_over_periods(network, budget)
    else:
        inside = period_budgets.in_period(period_budgets._times(network.snapshots), budget)
        weights = network.snapshot_weightings["generators"].to_numpy(dtype=float) * inside
    return use_on(network.generators_t.p.reindex(index=network.snapshots), period_budgets.budget_factors(network, budget), weights, weights != 0)


def rows(network: Any, state: dict[str, Any], prices: LimitPrices | None, pollutant: str | None) -> list[dict[str, Any]]:
    """The limits of one pollutant (``None``: CO2 limits tracked as budgets) with use, state and shadow price."""
    names = {b.name: k for k, b in (state.get(period_budgets.STATE_BUDGETS) or {}).items()}
    out = []
    for b in (period_budgets.from_meta(d) for d in network.meta.get(period_budgets.META_KEY) or []):
        if b.measure != "emissions" or b.pollutant != pollutant:
            continue
        if b.investment_periods and not set(b.investment_periods) & set(network.snapshots.get_level_values(0)):
            continue
        weight = float(network.investment_period_weightings["objective"][b.investment_periods[0]]) if len(b.investment_periods) == 1 else 1.0
        windows = prices.of(names[b.name]) if prices is not None and b.name in names else []
        out.append(row(b.name, b.investment_periods[0] if len(b.investment_periods) == 1 else (b.start.year if b.start is not None else None),
                       b.value, used(network, b), [{"start": w["start"], "end": w["end"], "price": -w["dual"] / weight} for w in windows]))
    return out


def row(name: str, year: int | None, value: float, use: float, windows: list[dict[str, Any]]) -> dict[str, Any]:
    """One limit of the results. ``shadowPrice`` is ``None`` when the run has no dual, or several (``windows`` then has them)."""
    price = windows[0]["price"] + 0.0 if len(windows) == 1 else None
    return {
        "name": name, "year": year, "limit": value, "used": use, "binding": use >= value - abs(value) * 1e-6 - 1e-9,
        "shadowPrice": price, "windows": windows if len(windows) > 1 else [],
    }
