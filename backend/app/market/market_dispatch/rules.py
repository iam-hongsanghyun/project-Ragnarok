r"""Must-run and other limits that the market does not price (``RAGNAROK_SimMustRun``), for the actual dispatch only.

Algorithm:
    In every hour in which rule :math:`k` holds, with its units :math:`G_k`:

    $$ \sum_{g \in G_k} u_{g,t} + s_{k,t} \ge v_k \ (\text{min\_units}), \quad \sum_{g \in G_k} p_{g,t} + s_{k,t} \ge v_k \ (\text{min\_mw}), \quad
       \sum_{g \in G_k} p_{g,t} - s_{k,t} \le v_k \ (\text{max\_mw}) \ \text{or}\ v_k \sum_{g \in G_k} P_g \ (\text{max\_share}) $$
    ASCII: sum u + s >= v;  sum p + s >= v;  sum p - s <= v, or <= v * sum P

    The cost of missing it is :math:`\sum_t w_t\,\mu_k\,s_{k,t}`; without a stated :math:`\mu_k`, :math:`s = 0`. ASCII: sum_t w*mu*s, else s = 0

    :math:`u`: on (0 or 1), :math:`p`: output (MW), :math:`P`: size (MW), :math:`v`: value of the rule (units, MW or share), :math:`s`: what is missing
    (units or MW), :math:`w`: length of the row (h), :math:`\mu`: ``miss_cost`` (currency per unit and hour, or per MWh).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd
import xarray as xr
from fastapi import HTTPException

from backend.app.market.exchange import ExchangeError, Row, is_blank
from backend.app.modules.constraints.carrier_output_cap import (
    group_members,
    model_frames,
)

from .settings import date_of, number
from .supply import Supply

SHEET = "RAGNAROK_SimMustRun"
KINDS = ("min_units", "min_mw", "max_mw", "max_share")
ROW, MISS = "market_rule-", "market_rule_miss-"


@dataclass
class Rule:
    """A rule on the solved rows. ``limit`` is in units or MW, and NaN where the rule does not hold."""

    name: str
    owner: str
    reason: str
    kind: str
    units: list[str]
    limit: np.ndarray
    miss_cost: float | None

    @property
    def least(self) -> bool:
        return self.kind.startswith("min")

    @property
    def unit(self) -> str:
        return "units" if self.kind == "min_units" else "MW"


def _numbers(value: Any, where: str, low: int, high: int) -> set[int]:
    """``12,1-3`` as numbers; blank = all of them."""
    if is_blank(value):
        return set(range(low, high + 1))
    out: set[int] = set()
    text = str(int(value)) if isinstance(value, float) and value.is_integer() else str(value)
    for part in text.split(","):
        first, dash, last = part.strip().partition("-")
        try:
            a, b = int(first), int(last if dash else first)
        except ValueError:
            raise ExchangeError(f"{where}: {value!r} is not a list like 12,1-3") from None
        if not (low <= a <= high and low <= b <= high):
            raise ExchangeError(f"{where}: {value!r} is not within {low}-{high}")
        out |= set(range(a, b + 1)) if a <= b else {*range(a, high + 1), *range(low, b + 1)}
    return out


def _holds(row: Row, times: pd.DatetimeIndex, where: str) -> np.ndarray:
    """The solved rows in which a rule holds. A row belongs to the hour it begins in."""
    out = np.isin(times.month, list(_numbers(row.get("months"), f"{where}: months", 1, 12)))
    out &= np.isin(times.hour, list(_numbers(row.get("hours"), f"{where}: hours", 0, 23)))
    if not is_blank(row.get("from_date")):
        out &= times >= date_of(row["from_date"], f"{where}: from_date")
    if not is_blank(row.get("to_date")):
        out &= times.normalize() <= date_of(row["to_date"], f"{where}: to_date")
    return out


def read(rows: list[Row], s: Supply) -> list[Rule]:
    """The rules that hold in some solved row."""
    out: list[Rule] = []
    if not rows:
        return out
    generators, buses = model_frames(s.model, s.n)
    running = set(s.generators)
    committable = s.n.generators["committable"].astype(bool)
    for i, row in enumerate(rows, start=1):
        name = str(row["rule"])
        where = f"{SHEET}, row {i} ({name})"
        if row["kind"] not in KINDS:
            raise ExchangeError(f"{where}: kind is {row['kind']!r}, not one of {', '.join(KINDS)}")
        value = number(row["value"], f"{where}: value", least=0, most=1 if row["kind"] == "max_share" else None)
        cost = None if is_blank(row.get("miss_cost")) else number(row["miss_cost"], f"{where}: miss_cost", least=0)
        holds = _holds(row, s.window.times, where)
        if not holds.any():
            continue
        try:
            members = group_members(str(row["units"]), generators, buses)
        except HTTPException as exc:
            raise ExchangeError(f"{where}: units: {exc.detail}") from exc
        units = [g for g in members if g in running]
        if not units and not (row["kind"].startswith("max") or value == 0 or cost is not None):
            raise ExchangeError(f"{where}: no running generator fits {row['units']!r}")
        if row["kind"] == "min_units" and (always := [g for g in units if not committable[g]]):
            raise ExchangeError(f"{where}: {always[0]} has no on/off state. Set committable for the units of a min_units rule")
        limit = value * float(s.n.generators.loc[units, "p_nom"].sum()) if row["kind"] == "max_share" else value
        out.append(Rule(name, str(row["owner"]), str(row["reason"]), row["kind"], units, np.where(holds, limit, np.nan), cost))
    return out


def add(n: Any, sns: pd.Index, rules: list[Rule], hours: np.ndarray) -> list[str]:
    """Write the rows into ``n.model``. Returns their names, so that they can be switched off."""
    m = n.model
    axis = sns.rename("snapshot")
    names = []
    for rule in rules:
        held = xr.DataArray(~np.isnan(rule.limit), coords=[axis])
        if not rule.units and rule.miss_cost is None:
            continue
        miss = None
        if rule.miss_cost is not None:
            miss = m.add_variables(lower=0, coords=[axis], name=MISS + rule.name)
            m.objective.expression = m.objective.expression + (miss * xr.DataArray(rule.miss_cost * hours, coords=[axis])).sum()
        total = None
        if rule.units:
            total = m.variables["Generator-status" if rule.kind == "min_units" else "Generator-p"].sel(name=rule.units).sum("name")
        if miss is not None:
            total = (1.0 * miss if rule.least else -1.0 * miss) if total is None else total + miss if rule.least else total - miss
        m.add_constraints(total, ">=" if rule.least else "<=", xr.DataArray(np.nan_to_num(rule.limit), coords=[axis]), name=ROW + rule.name, mask=held)
        names.append(ROW + rule.name)
    return names


def reached(rule: Rule, use: pd.DataFrame) -> np.ndarray:
    """The rows in which a rule binds: no unit of it is free to give less (a least) or more (a most). ``use``: on or MW by unit."""
    total = use[rule.units].sum(axis=1).to_numpy()
    tolerance = 1e-6 * np.maximum(1.0, np.abs(np.nan_to_num(rule.limit)))
    with np.errstate(invalid="ignore"):
        return total <= rule.limit + tolerance if rule.least else total >= rule.limit - tolerance
