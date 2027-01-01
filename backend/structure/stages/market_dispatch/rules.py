r"""Must-run and other limits that the market does not price (``RAGNAROK_SimMustRun``), for the actual dispatch only.

Algorithm:
    In every hour in which rule :math:`k` holds, with its units :math:`G_k`:

    $$ \sum_{g \in G_k} u_{g,t} + s_{k,t} \ge v_k \ (\text{min\_units}), \quad \sum_{g \in G_k} p_{g,t} + s_{k,t} \ge v_k \ (\text{min\_mw}), \quad
       \sum_{g \in G_k} p_{g,t} - s_{k,t} \le v_k \ (\text{max\_mw}) \ \text{or}\ v_k \sum_{g \in G_k} P_g \ (\text{max\_share}) $$
    ASCII: sum u + s >= v;  sum p + s >= v;  sum p - s <= v, or <= v * sum P

    With a column ``weight`` every unit counts by its value :math:`h_g` there, such as an inertia constant or a factor of a group: :math:`h_g u_{g,t}` for
    :math:`u_{g,t}`, :math:`h_g p_{g,t}` for :math:`p_{g,t}` and :math:`h_g P_g` for :math:`P_g`. ASCII: sum h*u + s >= v;  sum h*p + s >= v;  sum h*p - s <= v

    The cost of missing it is :math:`\sum_t w_t\,\mu_k\,s_{k,t}`; without a stated :math:`\mu_k`, :math:`s = 0`. ASCII: sum_t w*mu*s, else s = 0

    :math:`u`: on (0 or 1), :math:`p`: output (MW), :math:`P`: size (MW), :math:`v`: value of the rule (units, MW or share), :math:`s`: what is missing
    (units or MW), :math:`w`: length of the row (h), :math:`\mu`: ``miss_cost`` (currency per unit and hour, or per MWh). With ``include_links`` the links from a fuel to an electric bus are picked too, and
    :math:`p` is what they give at the electric bus.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd
import xarray as xr
from fastapi import HTTPException

from backend.app.exchange import Row
from backend.app.hook_registry.table import use as from_table

from .settings import date_of, number
from .supply import Supply

group_members = from_table("selectors.group_members")
model_frames = from_table("selectors.model_frames")
ExchangeError = from_table("exchange.ExchangeError")
is_blank = from_table("exchange.is_blank")
listed_numbers = from_table("exchange.listed_numbers")
is_on = from_table("utils.is_on")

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
    #: What a unit counts, where it is not 1.
    weights: dict[str, float] = field(default_factory=dict)
    #: Those of ``units`` that are links, with their efficiency on the solved rows.
    links: dict[str, np.ndarray] = field(default_factory=dict)
    #: Column of ``weights``.
    by: str = ""

    @property
    def least(self) -> bool:
        return self.kind.startswith("min")

    @property
    def unit(self) -> str:
        unit = "units" if self.kind == "min_units" else "MW"
        return f"{unit} x {self.by}" if self.by else unit

    def counted(self, use: pd.DataFrame) -> pd.Series:
        """What the units add up to. ``use``: on or MW at the electric bus by unit."""
        return (use[self.units] * pd.Series({g: self.weights.get(g, 1.0) for g in self.units})).sum(axis=1)


def _holds(row: Row, times: pd.DatetimeIndex, where: str) -> np.ndarray:
    """The solved rows in which a rule holds. A row belongs to the hour it begins in."""
    out = np.isin(times.month, list(listed_numbers(row.get("months"), f"{where}: months", 1, 12)))
    out &= np.isin(times.hour, list(listed_numbers(row.get("hours"), f"{where}: hours", 0, 23)))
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
    names = s.plant_links()
    efficiency = s.dense("Link", "efficiency")[names]
    burners = pd.DataFrame([r for r in s.model.get("links") or [] if str(r.get("name")) in efficiency])
    if len(burners):
        burners = burners.assign(bus=burners["bus1"]).set_index(burners["name"].astype(str))
    running = {*s.generators, *names}
    committable = pd.concat([s.n.generators["committable"], s.n.links.loc[names, "committable"]]).astype(bool)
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
            with_links = not is_blank(row.get("include_links")) and is_on(row["include_links"])
            members = group_members(str(row["units"]), pd.concat([generators, burners]) if with_links and len(burners) else generators, buses)
        except HTTPException as exc:
            raise ExchangeError(f"{where}: units: {exc.detail}") from exc
        units = [g for g in members if g in running]
        if not units and not (row["kind"].startswith("max") or value == 0 or cost is not None):
            raise ExchangeError(f"{where}: no running generator{' or link' if with_links else ''} fits {row['units']!r}")
        weights = _weights(row, units, generators, burners, where)
        if row["kind"] == "min_units" and (always := [g for g in units if not committable[g]]):
            raise ExchangeError(f"{where}: {always[0]} has no on/off state. Set committable for the units of a min_units rule")
        links = {x: efficiency[x].to_numpy() for x in units if x in efficiency}
        size = sum((weights.get(g, 1.0) * (float(s.n.links.at[g, "p_nom"]) * links[g] if g in links else float(s.n.generators.at[g, "p_nom"])) for g in units), np.zeros(len(s.sns)))
        limit = value * size if row["kind"] == "max_share" else value
        out.append(Rule(name, str(row["owner"]), str(row["reason"]), row["kind"], units, np.where(holds, limit, np.nan), cost, weights, links,
                        "" if is_blank(row.get("weight")) else str(row["weight"]).strip()))
    return out


def _weights(row: Row, units: list[str], generators: pd.DataFrame, links: pd.DataFrame, where: str) -> dict[str, float]:
    """What each unit counts, from the column ``weight`` names on its own row; empty = 1 each."""
    if is_blank(row.get("weight")):
        return {}
    column, out = str(row["weight"]).strip(), {}
    for g in units:
        frame = generators if g in generators.index else links
        value = frame.at[g, column] if column in frame else None
        if is_blank(value):
            raise ExchangeError(f"{where}: weight is the column {column}, which is blank for {g}")
        out[g] = number(value, f"{where}: {column} of {g}")
    return out


def _sum(m: Any, rule: Rule, axis: pd.Index) -> Any:
    """The units of a rule as an expression: on, or MW at the electric bus, each by its weight."""
    what, total = "status" if rule.kind == "min_units" else "p", None
    for component, names in (("Generator", [g for g in rule.units if g not in rule.links]), ("Link", list(rule.links))):
        if not names:
            continue
        part = m.variables[f"{component}-{what}"].sel(name=names)
        if rule.weights or component == "Link":
            by = np.array([np.full(len(axis), rule.weights.get(g, 1.0)) * (rule.links[g] if component == "Link" and what == "p" else 1.0) for g in names]).T
            part = part * xr.DataArray(by, coords=[axis, part.coords["name"]])
        part = part.sum("name")
        total = part if total is None else total + part
    return total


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
            total = _sum(m, rule, axis)
        if miss is not None:
            total = (1.0 * miss if rule.least else -1.0 * miss) if total is None else total + miss if rule.least else total - miss
        m.add_constraints(total, ">=" if rule.least else "<=", xr.DataArray(np.nan_to_num(rule.limit), coords=[axis]), name=ROW + rule.name, mask=held)
        names.append(ROW + rule.name)
    return names


def reached(rule: Rule, use: pd.DataFrame) -> np.ndarray:
    """The rows in which a rule binds: no unit of it is free to give less (a least) or more (a most). ``use``: on or MW by unit."""
    total = rule.counted(use).to_numpy()
    tolerance = 1e-6 * np.maximum(1.0, np.abs(np.nan_to_num(rule.limit)))
    with np.errstate(invalid="ignore"):
        return total <= rule.limit + tolerance if rule.least else total >= rule.limit - tolerance
