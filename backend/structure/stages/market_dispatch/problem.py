r"""One written problem per day, solved for the market and for the actual dispatch.

PyPSA writes the problem with the grid in it. For the market schedule every electric bus is also joined to a hub without limits and losses, and the
must-run rules and the reserve are off. For the actual dispatch the hub is shut and the rules are on.

Algorithm:
    With :math:`x` the dispatch, :math:`X` what the units can do, :math:`N` what the grid can carry and :math:`R` the rules and the reserve:

    $$ x^M = \arg\min_{x \in X} C(x), \qquad x^A = \arg\min_{x \in X \cap N \cap R} C(x) $$
    ASCII: market: min C(x) over X;  actual: min C(x) over X, N and R

    Both can have many solutions, and a difference between two of them is no constraint. So among all actual solutions of least cost the one closest to
    the market is taken:

    $$ \min \sum_{g,t} w_t\,|x^A_{g,t} - x^M_{g,t}| \quad \text{s.t.} \quad C(x^A) \le C^{A*} $$
    ASCII: min sum w*|xA - xM| subject to C(xA) <= C*, on/off as solved

    When :math:`x^M` fits the grid and the rules at the same cost it is itself the actual dispatch: nothing in a larger set is cheaper.

    With ``market_schedule_limits`` = ``links`` there is one hub for each area that lines and transformers join, so :math:`X` also has the limits and losses of
    the links between areas:

    $$ p_{l,t} \in [\underline p_l, \overline p_l], \qquad \text{arrives} = \eta_l\,p_{l,t} \qquad (l \text{ between two areas}) $$
    ASCII: pmin[l] <= p[l,t] <= pmax[l], and eta[l]*p[l,t] arrives

    :math:`C`: cost of the day and its look-ahead (currency), :math:`w`: length of a row (h), :math:`x`: MW and on/off.
"""

from __future__ import annotations

import logging
import time
from typing import Any

import numpy as np
import pandas as pd
import xarray as xr
from fastapi import HTTPException

from backend.app.hook_registry.table import use

from . import rules as must_run
from .settings import Market
from .supply import Supply

ExchangeError = use("exchange.ExchangeError")
period_budgets = use("limits.period_budgets")
reserve_hooks = use("reserves.hooks")
reserves = use("reserves.reserves")
solve_for_prices = use("engine.solve_for_prices")

_log = logging.getLogger(__name__)

HUB = "RAGNAROK market hub"
#: What the units do; the grid, lost load and what is missed follow from it.
_UNITS = ("Generator-p", "StorageUnit-p_dispatch", "StorageUnit-p_store", "Store-p", "Link-p")
#: Room around a fixed output (MW), below any tolerance that matters and above the solver's own 1e-7.
_ROOM = 1e-6

Values = dict[str, pd.DataFrame]


def _areas(n: Any, buses: list[str]) -> dict[str, str]:
    """The hub of each electric bus: one for all the buses that running lines and transformers join, whatever they can carry."""
    lead = {b: b for b in buses}

    def top(b: str) -> str:
        while lead[b] != b:
            b = lead[b]
        return b

    for static in (n.lines, n.transformers):
        for a, b, runs in zip(static["bus0"].astype(str), static["bus1"].astype(str), static["active"].astype(bool), strict=True):
            if runs and a in lead and b in lead:
                lead[max(top(a), top(b))] = min(top(a), top(b))
    return {b: f"{HUB} of {top(b)}" for b in buses}


class Problem:
    """The problem of a day in ``s.n.model``."""

    def __init__(self, s: Supply, market: Market, rules: list[must_run.Rule], *, hub: bool) -> None:
        self.s, self.market, self.rules = s, market, rules
        self.times: dict[str, float] = {}
        self.hub: list[str] = []
        n = s.n
        if hub:
            buses = sorted(s.electric)
            self.hub = [f"{HUB} {b}" for b in buses]
            if self.hub[0] not in n.links.index:  # a second problem of the same day has it already
                place = _areas(n, buses) if market.market_schedule_limits == "links" else dict.fromkeys(buses, HUB)
                n.add("Bus", list(dict.fromkeys(place.values())))
                n.add("Link", self.hub, bus0=buses, bus1=[place[b] for b in buses], p_nom=0.0, p_min_pu=-1.0, p_max_pu=1.0)
        begun = time.perf_counter()
        n.optimize.create_model(s.sns, include_objective_constant=False)
        try:
            s.extra(n, s.sns)
        except HTTPException as exc:
            raise ExchangeError(str(exc.detail)) from exc
        self.m = n.model
        weights = n.snapshot_weightings["objective"].loc[s.sns].to_numpy(dtype=float)
        self.hours = weights
        self.rows = must_run.add(n, s.sns, rules, weights)
        self.reserve_rows = [c for c in self.m.constraints if c.startswith("reserve_requirement")]
        self._limits = {c: self.m.constraints[c].rhs.copy() for c in (*self.rows, *self.reserve_rows)}
        self._links = {c: self.m.constraints[c].rhs.copy() for c in ("Link-fix-p-lower", "Link-fix-p-upper")} if hub else {}
        self.times["write"] = time.perf_counter() - begun

    # ── switches ─────────────────────────────────────────────────────────────

    def grid(self, on: bool) -> None:
        """With the grid the hub is shut; without it every bus reaches every other one."""
        for name, rhs in self._links.items():
            free = -np.inf if name.endswith("lower") else np.inf
            self.m.constraints[name].update(rhs=rhs if on else rhs.where(~rhs["name"].isin(self.hub), free))

    def _switch(self, names: list[str], on: bool) -> None:
        for name in names:
            sign = str(self.m.constraints[name].sign.values.flat[0])
            self.m.constraints[name].update(rhs=self._limits[name] if on else xr.full_like(self._limits[name], -np.inf if ">" in sign else np.inf))

    def obligations(self, *, rules: bool, reserve: bool) -> None:
        self._switch(self.rows, rules)
        self._switch(self.reserve_rows, reserve)

    # ── solving ──────────────────────────────────────────────────────────────

    def solver_options(self) -> dict[str, Any]:
        """HiGHS. The gap is the user's; without one it is the solver's own."""
        return {"output_flag": False, **({} if self.market.mip_gap is None else {"mip_rel_gap": self.market.mip_gap})}

    def _solve(self, what: str) -> bool:
        begun = time.perf_counter()
        # by default linopy deletes a row without a limit for good, and a switched-off row must come back
        status, condition = self.m.solve(solver_name="highs", io_api="direct", sanitize_infinities=False, **self.solver_options())
        self.times[what] = self.times.get(what, 0.0) + time.perf_counter() - begun
        _log.debug("%s of %s: %s, %s", what, self.s.window.day[0].date(), status, condition)
        return status == "ok"

    def solve(self, what: str) -> tuple[Values, float]:
        """Solve as the switches stand. A day without a solution stops the simulation and says what may be the cause."""
        if not self._solve(what):
            raise ExchangeError(f"{self.s.window.day[0].date()}: the {what} schedule has no solution. {self._why(what)}")
        return self.values(), float(self.m.objective.value)

    def _why(self, what: str) -> str:
        hard = [r.name for r in self.rules if r.miss_cost is None]
        said = []
        if self.market.shortage_value is None:
            said.append("No load may be lost: state shortage_value in RAGNAROK_SimMarket to see where it is short.")
        if what != "market" and hard:
            said.append(f"These rules must hold: {', '.join(hard)}. State their miss_cost to see where they do not.")
        if self.market.reserve and (what != "market" or self.market.reserve_in_market):
            said.append(reserves.infeasible_hint(self.market.reserve) or "")
        if least := [str(d["name"]) for d in self.s.n.meta.get(period_budgets.META_KEY) or [] if d["sense"] != "<="]:
            said.append(f"These limits ask for a least use, which a plant that is out or too small cannot give: {', '.join(least)}.")
        said.append("Units may be unable to follow the state of the day before (state_operation): minimum times, ramps, or an outage or offer below the last output.")
        return " ".join(x for x in said if x)

    def values(self) -> Values:
        """The solution by variable: solved rows by name. One value per row is a frame with one column."""
        out = {}
        for name, variable in self.m.variables.items():
            if name in ("Bus-v_ang", "Transformer-phase_shift") or "snapshot" not in variable.dims:
                continue
            array = variable.solution.transpose("snapshot", ...)
            if array.ndim > 2:
                continue
            columns = [str(x) for x in array.coords[array.dims[1]].values] if array.ndim == 2 else [""]
            out[name] = pd.DataFrame(np.nan_to_num(array.values.reshape(len(array), -1)), index=self.s.sns, columns=columns)
        return out

    # ── the actual dispatch next to the market schedule ──────────────────────

    def _fixed_names(self, variable: str) -> list[str]:
        """The units of a variable whose output a schedule decides. Lost load may move between buses; grid links follow."""
        names = [str(x) for x in self.m.variables[variable].coords["name"].values]
        if variable == "Generator-p":
            return [x for x in names if x not in set(self.s.shedding)]
        if variable == "Link-p":
            grid = {*self.s.grid_links(), *self.hub}
            return [x for x in names if x not in grid]
        return names

    def _pin(self, values: Values, variables: list[str], room: float) -> dict[str, tuple[Any, Any]]:
        """Hold variables at ``values``; returns their old bounds."""
        old = {}
        for name in variables:
            v = self.m.variables[name]
            old[name] = (v.lower.copy(), v.upper.copy())
            whole = name in self.m.binaries or name in self.m.integers
            names = [str(x) for x in v.coords["name"].values] if whole else self._fixed_names(name)
            here = v.lower["name"].isin(names)
            given = values[name]
            at = xr.DataArray(np.round(given.to_numpy()) if whole else given.to_numpy(), coords={"snapshot": v.coords["snapshot"], "name": list(given.columns)},
                              dims=("snapshot", "name")).reindex(name=v.coords["name"].values).transpose(*v.lower.dims)
            slack = 0.0 if whole else room
            v.update(lower=v.lower.where(~here, at - slack), upper=v.upper.where(~here, at + slack))
        return old

    def _release(self, old: dict[str, tuple[Any, Any]]) -> None:
        for name, (lower, upper) in old.items():
            self.m.variables[name].update(lower=lower, upper=upper)

    @property
    def whole(self) -> bool:
        """Whether it has on/off decisions."""
        return bool(self._whole())

    def _whole(self) -> list[str]:
        return [*self.m.binaries, *self.m.integers]

    def fits(self, market: Values, cost: float) -> Values | None:
        """The actual dispatch when it is the market schedule itself, with the flows it gives; ``None`` when it does not fit at the same cost."""
        old = self._pin(market, [v for v in (*_UNITS, *self._whole()) if v in self.m.variables], _ROOM)
        good = self._solve("check") and float(self.m.objective.value) <= cost + 1e-6 * max(1.0, abs(cost))
        found = self.values() if good else None
        self._release(old)
        if found is None:
            return None
        for name in (*_UNITS, *self._whole()):  # the same numbers, not numbers within a tolerance
            if name in found:
                names = self._fixed_names(name) if name in _UNITS else list(found[name].columns)
                found[name][names] = market[name][names]
        for name in ("StorageUnit-state_of_charge", "StorageUnit-spill", "Store-e"):
            if name in found:
                found[name] = market[name]
        return found

    def nearest(self, market: Values, actual: Values, cost: float) -> Values:
        """Among the actual schedules of least cost with the same units on, the one closest to the market. The problem is spent afterwards."""
        m = self.m
        whole = self._whole()
        if whole:
            self._pin(actual, whole, 0.0)
            for name in whole:
                m.variables[name].relax()
        m.add_constraints(m.objective.expression <= cost * (1 + np.sign(cost) * 1e-12), name="market_least_cost")
        away = 0.0
        for name in _UNITS:
            if name not in m.variables or not (names := self._fixed_names(name)):
                continue
            p = m.variables[name].sel(name=names)
            at = xr.DataArray(market[name][names].to_numpy(), coords={"snapshot": p.coords["snapshot"], "name": p.coords["name"]}, dims=("snapshot", "name"))
            d = m.add_variables(lower=0, coords=p.labels.coords, name=f"market_distance-{name}")
            m.add_constraints(d - p >= -at, name=f"market_distance-{name}-up")
            m.add_constraints(d + p >= at, name=f"market_distance-{name}-down")
            away = away + (d * xr.DataArray(self.hours, coords=[self.s.sns.rename("snapshot")])).sum()
        m.add_objective(away, overwrite=True)
        good = self._solve("nearest")
        if not good:  # the least cost itself is a rounded number
            m.constraints["market_least_cost"].update(rhs=cost + 1e-9 * max(1.0, abs(cost)))
            good = self._solve("nearest")
        if not good:
            _log.warning("%s: the actual schedule closest to the market was not found; the first one of least cost is used", self.s.window.day[0].date())
            return actual
        found = self.values()
        for name in whole:
            found[name] = actual[name]
        return found

    def nodal_prices(self) -> pd.DataFrame | None:
        """Price of every bus with the on/off decisions fixed (currency/MWh); ``None`` when the solver gives none."""
        begun = time.perf_counter()
        n = self.s.n
        if self._whole():
            good = solve_for_prices(n, {"solver_name": "highs", "io_api": "direct", "solver_options": self.solver_options()})
        else:
            n.optimize.assign_solution()
            n.optimize.assign_duals(True)
            n.optimize.post_processing()
            good = True
        self.times["prices"] = time.perf_counter() - begun
        return n.buses_t.marginal_price.loc[self.s.sns] if good else None

    def reserve(self, values: Values, *, priced: bool) -> list[tuple[str, float | None, np.ndarray, pd.Series]]:
        """``(name, value of a missing MW, missing MW, price)`` of every reserve product. ``priced``: the last solve was the one for prices."""
        solved = self.s.ctx.state.get(reserve_hooks.STATE_SOLVED)
        if solved is None:
            return []
        out = []
        given = [self.market.reserve, *(self.market.reserve.get("products") or [])]
        for i, (suffix, product) in enumerate(solved.products()):
            missing = values.get(reserves.SHORTFALL + suffix)
            out.append((
                str(given[i].get("name") or "reserve"), reserves.shortfall_price(given[i]),
                np.zeros(len(self.s.sns)) if missing is None else missing.iloc[:, 0].to_numpy(),
                product.prices(self.s.n) if priced else pd.Series(dtype=float),
            ))
        return out
