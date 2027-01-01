r"""One capacity optimisation over one or more years. The yearly way calls it with the one year in which today's decisions come online, the whole-period way with all.

Algorithm:
    $$ \min \sum_{y} \beta_y \Big[ \sum_{p,\,v:\,v+\ell_p \le y} A_{p,v,y}\,b_{p,v} + \sum_{\ell,\,v:\,v+\ell_\ell \le y} A_\ell\,e_{\ell,v} + \sum_g F_g P_g z_{g,y}
        + \sum_{t \in y} w_t \Big( \sum_g c_{g,t}\,q_{g,t} + V u_t \Big) \Big] $$
    subject to the hourly balance and the flow equations of PyPSA in every solved hour, and

    $$ q_{p,t} \le a_{p,t} \sum_{v+\ell_p \le y(t)} b_{p,v}, \quad q_{g,t} \le a_{g,t} P_g z_{g,y(t)}, \quad |f_{\ell,t}| \le a_{\ell,t} \Big(S_{\ell,y(t)} + \sum_{v+\ell_\ell \le y(t)} e_{\ell,v}\Big) $$
    $$ \sum_v b_{p,v} \le \bar B_p, \quad \sum_{p \in k} b_{p,v} \le M_{k,v}, \quad \sum_{v+\ell_\ell \le y} e_{\ell,v} \ge \Pi_{\ell,y}, \quad z_{g,y+1} \le z_{g,y}, \quad z \in \{0,1\} $$
    $$ \sum_{p \in k,\ v \le u,\ v+\ell_p \le y} b_{p,v} \le \max\Big(0,\ \bar C_k - C_{k,y} - \sum_{g \in k} P_g z_{g,\min(y,\,u+\nu)}\Big) \quad \forall k, y, u $$

    ASCII: min sum_y beta[y] * ( sum A[p,v,y]*b[p,v] + sum A[l]*e[l,v] + sum F[g]*P[g]*z[g,y] + sum_t w[t]*(sum c*q + V*u) )
    q[p,t] <= a*sum(b decided by y - lead); q[g,t] <= a*P*z; |f| <= a*(S + sum e); sum_v b <= Bmax; sum over a limit b[.,v] <= M; sum e >= plan; z[y+1] <= z[y]
    sum of b of limit k decided by u and online by y <= max(0, Cmax[k] - C[k,y] - sum P[g]*z[g, min(y, u + notice)]) for every u and y

    b, e: MW of project p or line l decided in year v; z: whether plant g still stands (0/1; a plant closes as a whole); q, f, u: output, flow, load not served (MW);
    lead l: years from decision to operation; A: yearly cost (currency/MW/yr); F: avoidable fixed cost (currency/MW/yr); P, S: MW that stand anyway; Bmax: MW left of the
    project; M: MW that may still begin in v; Pi: MW of the stated plan not yet built; Cmax: greatest total of limit k (MW) and C: MW it counts already
    (:mod:`backend.market.market.companies.build_limits.total_limits`); nu, notice: years a closing is told ahead, so a plant takes the place of one whose closing is known when it is decided; a: available share; c: running cost with the carbon price of the policy
    (currency/MWh); V: value of load not served (currency/MWh); w: hours a row stands for (h); beta: worth of a year, (1 + r)^-(y - first) over the whole period and 1 for one year.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Any

import linopy
import numpy as np
import pandas as pd
import xarray as xr

from backend.app.exchange import Tables
from backend.app.exchange.lookups import Cells
from backend.app.hook_registry.table import use
from backend.market.market.companies.build_limits.total_limits import Held, Totals

from .assets import PLANTS, Fleet, fleet
from .costs import Cost, avoidable, line_cost, lines, project_costs
from .inputs import PLAN, SETTINGS, Settings, settings_of
from .system import CANDIDATE, build_year, electric

discount_factors = use("discounting.discount_factors")
SUFFIX = use("utils.SUFFIX")
ExchangeError = use("exchange.ExchangeError")
is_blank = use("exchange.is_blank")
rows_of = use("exchange.rows_of")
closed_in = use("retirement_app.closed_in")
AGE = use("retirement_app.AGE")
RULE_COLUMN = use("retirement_app.RULE_COLUMN")
counts = use("build_limits.counts")
waiting_in_order = use("build_limits.waiting_in_order")
is_expansion = use("build_limits.is_expansion")
line_of = use("build_limits.line_of")
LINES = use("project_finance.LINES")
PROJECTS = use("project_finance.PROJECTS")

_log = logging.getLogger("pypsa.solver")
#: ``(kind, name, year of the decision) -> MW``, kind = build, retire or expand_line. For ``retire`` the year is the one it closes in.
Choice = dict[tuple[str, str, int], float]
_SMALL = 1e-6  # MW: what the solver's own tolerance leaves is no decision


@dataclass(frozen=True)
class Task:
    """What to solve: the years, the year in which it is decided, and what is fixed already."""

    tables: Tables
    first: int
    years: list[int]
    policy: str = ""
    discount_rate: float = 0.0
    fixed: Choice = field(default_factory=dict)
    all_fixed: bool = False  # nothing is chosen: only the hours are solved
    every_hour: bool = False
    only_lines: bool = False  # plants and projects are given; a plan that is late already is due as soon as it can be
    free: frozenset[str] = frozenset()  # lines whose stated plan is not the least
    known: int | None = None  # the year whose knowledge holds for all ``years``; ``None``: one year is seen from ``first``, several each as it will be known
    caps: list[tuple[dict[str, float], float]] = field(default_factory=list)  # sum of weight * MW of the lines decided in ``first`` <= the number


@dataclass
class Answer:
    """The decisions and what the solve expects of each year."""

    choice: Choice
    builders: dict[str, str]
    costs: dict[tuple[str, int], Cost]
    years: dict[int, dict[str, Any]]
    objective: float
    notes: list[str]
    rate: float = 0.0  # discount rate of the solve


@dataclass
class _Open:
    """What may be decided, with its limits."""

    settings: Settings
    fleet: Fleet
    costs: dict[tuple[str, int], Cost]
    size: dict[str, float]
    projects: dict[str, Cells]
    lines: dict[str, Cells]
    retirable: dict[str, tuple[str, float, float]]  # asset -> component, MW, avoidable cost
    notice: int
    notes: list[str]
    totals: Totals
    held: list[Held]  # what the totals count already
    line_price: dict[tuple[str, int], float]  # (line, year of the decision) -> currency/MW/yr


def _retirable(tables: Tables, settings: Settings, f: Fleet, n: Any, task_is_lines: bool, last: int) -> tuple[dict[str, tuple[str, float, float]], int]:
    """Plants that may close. One that was built from a project does not close before its life ends, one whose life ends in the years looked at closes then, and
    a link between two places is no plant."""
    if task_is_lines or settings.word("retirement") == "none":
        return {}, 0
    notice, out, grid = settings.whole("retire_years", 0, "retirement is whole"), {}, electric(n)
    for a in f.rows:
        set_to_close = not is_blank(a.get("retire_year")) and (a.get(RULE_COLUMN) != AGE or closed_in(a["retire_year"], last))
        if a["status"] != "running" or not is_blank(a.get("project")) or set_to_close or a["component"] not in PLANTS or float(a["mw"]) <= 0:
            continue
        if a["component"] == "links" and n.links.at[str(a["asset"]), "bus0"] in grid:
            continue
        cost = avoidable(tables, str(a["component"]), str(a["asset"]))
        if cost:
            out[str(a["asset"])] = (str(a["component"]), float(a["mw"]), cost)
    return out, notice


def _open(task: Task) -> _Open:
    settings = settings_of(task.tables)
    f = fleet(task.tables, task.first, task.years[-1])
    projects = {str(p.row["project"]): p for p in rows_of(task.tables, PROJECTS)}
    size = {name: 0.0 if task.only_lines else f.left(p) for name, p in projects.items()}
    policy = task.policy if (task.only_lines and not settings.has("project_cost")) or settings.word("project_cost") == "policy" else ""
    decide = list(range(task.first, task.years[-1] + 1))
    dropped: list[str] = []
    costs = {k: v for k, v in project_costs(task.tables, decide, policy, size, dropped).items() if k[1] + projects[k[0]].whole("lead_years") <= task.years[-1]}
    long = [n for (n, v), c in costs.items() if v + projects[n].whole("lead_years") + c.life <= task.years[-1]]
    notes = [f"{long[0]} would pass its life of {costs[long[0], task.first].life} years: from then on it costs its fixed cost only, and it keeps running, as in the simulation"] if long else []
    notes += dropped + grid_links(task.tables)
    wide = lines(task.tables)
    price = {(name, v): line_cost(spec, task.tables, policy, v) for name, spec in wide.items() for v in range(task.first, task.years[-1] + 1 - spec.whole("lead_years", 1))}
    totals = Totals(task.tables)
    held = totals.queue(f.rows, waiting_in_order(f.rows, task.years[-1]), task.years[-1])[0] if totals else []
    return _Open(settings, f, costs, size, projects, wide, {}, 0, notes + totals.exceeded(held, task.first), totals, held, price)


def grid_links(tables: Tables) -> list[str]:
    """A note on the links that turn a fuel into electricity and have no owner: without one they are run, but nobody can close them."""
    if tables.get("state_assets") or tables.get("RAGNAROK_Sim_state_assets"):
        return []
    from ..market_clock.state import plant_links

    plants = plant_links(tables)
    bare = [str(c.row["name"]) for c in rows_of(tables, "links") if str(c.row.get("name")) in plants and not c.has("owner")]
    return [f"links: {', '.join(bare)} turn a fuel into electricity and have no owner: they run, and are not among the plants that can close"] if bare else []


def _plan(task: Task, o: _Open) -> dict[tuple[str, int], float]:
    """MW of each line that the stated plan still asks for by each year. A plan that can no longer be met stops, unless a debt limit held the line back before."""
    asked: dict[str, list[Cells]] = {}
    late = {str(r["line"]) for r in task.tables.get("state_grid") or [] if r["status"] == "held"}
    for c in rows_of(task.tables, PLAN):
        if str(c.row["line"]) not in o.lines:
            raise c.stop(f"{c.row['line']} is not in {LINES}")
        asked.setdefault(str(c.row["line"]), []).append(c)
    out = {}
    for name, rows in asked.items():
        spec = o.lines[name]
        sheet, stated = line_of(task.tables, name, f"{LINES}, row {spec.number}")
        lead = spec.whole("lead_years", 1)
        for y in range(task.first, task.years[-1] + 1):
            due = [c for c in rows if c.whole("year") <= y]
            need = sum(c.number_in("mw", 0) for c in due) - (o.fleet.mw(name, sheet, y, stated) - stated)
            if name in task.free or (y < task.first + lead and (task.only_lines or name in late)):
                continue
            if need > _SMALL and y < task.first + lead:
                raise due[-1].stop(f"{name} needs {need:g} MW more by {y}, and what is decided in {task.first} comes online in {task.first + lead}. "
                                   "State what is being built in RAGNAROK_Sim_state_assets, with the line in project")
            if need > spec.number_in("max_mw", 0) * (1 + 1e-9):
                raise due[-1].stop(f"the plan of {name} asks for more than max_mw {spec.row['max_mw']} of {LINES}")
            out[name, y] = max(need, 0.0)
    return out


class _Model:
    """The problem: PyPSA's hourly equations of all years on one time axis, with the decisions on top."""

    def __init__(self, task: Task) -> None:
        self.task, self.o = task, _open(task)
        o, years = self.o, task.years
        known = {name: next(c.actor for (n, _), c in o.costs.items() if n == name) for name, _ in o.costs}
        self.builders = known
        # What is decided for a year is decided on what is known when deciding; the whole-period way knows all that will ever be known.
        see = (lambda y: task.known) if task.known is not None else (lambda y: y) if len(years) > 1 or task.all_fixed else (lambda y: task.first)
        self.parts = [build_year(task.tables, o.settings, o.fleet, years, y, see(y), task.policy, known, task.every_hour) for y in years]
        o.retirable, o.notice = _retirable(task.tables, o.settings, o.fleet, self.parts[0].n, task.only_lines, years[-1])
        self.of = np.concatenate([np.full(len(p.at), i) for i, p in enumerate(self.parts)])  # solved row -> number of its year
        self.weight = np.concatenate([p.hours.weight for p in self.parts])
        self.beta = discount_factors(task.discount_rate, [y - years[0] for y in years])
        self.n = self._network()
        self.m: linopy.Model = self._equations()

    def dense(self, sheet: str, attr: str) -> np.ndarray:
        """An input on all solved rows, unit by unit in the order of the network."""
        out = []
        for p in self.parts:
            c = p.n.components[sheet]
            frame = pd.DataFrame(np.tile(c.static[attr].to_numpy(float), (len(p.n.snapshots), 1)), columns=c.static.index)
            for name in c.dynamic[attr].columns:
                frame[name] = c.dynamic[attr][name].to_numpy(float)
            out.append(frame.reindex(columns=self.names(sheet)).to_numpy()[p.at])
        return np.concatenate(out)

    def names(self, sheet: str) -> list[str]:
        return list(self.parts[0].n.components[sheet].static.index)

    def _share(self, sheet: str, column: str) -> np.ndarray:
        """Size of every plant or line by year over the size in the network; 1 for what no table moves."""
        size = self.parts[0].n.components[sheet].static[column]
        out = np.ones((len(self.parts), len(size)))
        plants = {str(a["asset"]): a for a in self.o.fleet.rows if a["component"] == sheet and not is_expansion(a)}
        moved = {str(a["project"]) for a in self.o.fleet.rows if is_expansion(a) and a["component"] == sheet} | set(plants)
        for j, name in enumerate(size.index):
            if name in moved and name not in self.o.lines and size.iloc[j] > 0:
                stated = float(size.iloc[j]) if name not in plants else None
                if name not in plants:
                    stated = line_of(self.task.tables, name, sheet)[1]
                out[:, j] = [self.o.fleet.mw(name, sheet, y, stated) / size.iloc[j] for y in self.task.years]
        return out

    def _network(self) -> Any:
        n = self.parts[0].n.copy()
        names = [list(p.n.components[c].static.index) for p in self.parts for c in ("generators", "loads")]
        if any(a != names[i % 2] for i, a in enumerate(names)):
            raise ExchangeError("the years do not have the same generators or loads")
        axis = pd.RangeIndex(len(self.of), name="snapshot")
        series: dict[tuple[str, str], pd.DataFrame] = {}
        for c in n.components:
            if c.static.empty:
                continue
            for attr in c.dynamic:
                if any(len(p.n.components[c.list_name].dynamic[attr].columns) for p in self.parts) and str(c.defaults.at[attr, "status"]).startswith("Input"):
                    varying = [x for x in c.static.index if any(x in p.n.components[c.list_name].dynamic[attr].columns for p in self.parts)]
                    values = self.dense(c.list_name, attr)
                    series[c.list_name, attr] = pd.DataFrame(values, index=axis, columns=c.static.index)[varying]
        size = max((p.n.generators["p_nom"].to_numpy() for p in self.parts), key=lambda x: x.sum())
        n.set_snapshots(axis)
        # The size of the lost-load units follows the demand of the year; the largest holds for all, and the share was worked out for each.
        shed = [g for g in n.generators.index if g.endswith(SUFFIX)]
        big = pd.Series(size, index=n.generators.index)[shed]
        for (sheet, attr), frame in series.items():
            if sheet == "generators" and attr == "p_max_pu" and shed:
                own = np.array([p.n.generators.loc[shed, "p_nom"].to_numpy() for p in self.parts])[self.of]
                frame[shed] = frame[shed].to_numpy() * own / big.to_numpy()
            n.components[sheet].dynamic[attr] = frame
        if shed:
            n.generators.loc[shed, "p_nom"] = big
        for sheet, column in PLANTS.items():
            self._scale(n, sheet, column, ("p_max_pu", "p_min_pu"), axis)
        self._scale(n, "lines", "s_nom", ("s_max_pu",), axis)
        carbon = np.concatenate([p.carbon.reindex(columns=n.generators.index, fill_value=0.0).to_numpy()[p.at] for p in self.parts])
        self.charge = carbon
        self.paid = np.concatenate([p.paid.reindex(columns=n.generators.index, fill_value=0.0).to_numpy()[p.at] for p in self.parts])
        if carbon.any():
            n.generators_t["marginal_cost"] = pd.DataFrame(self.dense("generators", "marginal_cost") + carbon, index=axis, columns=n.generators.index)
        hours = np.concatenate([p.hours.hours for p in self.parts])
        n.snapshot_weightings = pd.DataFrame({"objective": self.weight * self.beta[self.of], "stores": hours, "generators": self.weight}, index=axis)
        if self.o.settings.chosen("storage_cycle", "all") == "all":
            if len(n.storage_units):
                n.storage_units["cyclic_state_of_charge"] = True
            if len(n.stores):
                n.stores["e_cyclic"] = True
        return n

    def _scale(self, n: Any, sheet: str, column: str, attrs: tuple[str, ...], axis: pd.Index) -> None:
        if not len(n.components[sheet].static):
            return
        share = self._share(sheet, column)
        moved = np.flatnonzero((share != 1).any(axis=0))
        for attr in attrs if len(moved) else ():
            values, frame = self.dense(sheet, attr), n.components[sheet].dynamic[attr].copy()
            for j in moved:
                frame[n.components[sheet].static.index[j]] = values[:, j] * share[self.of, j]
            n.components[sheet].dynamic[attr] = frame.set_axis(axis)

    # equations

    def _equations(self) -> linopy.Model:
        n, o, years = self.n, self.o, self.task.years
        m = n.optimize.create_model(include_objective_constant=False)
        self._storage(m)
        cost: list[Any] = []
        self.b = self._decide(m, "build", [(p, v) for p, v in o.costs])
        self.e = self._decide(m, "expand", [(x, v) for x, c in o.lines.items() for v in range(self.task.first, years[-1] + 1 - c.whole("lead_years", 1))])
        lead = {p: c.whole("lead_years") for p, c in o.projects.items()}
        for p in dict.fromkeys(p for p, _ in self.b):
            mine = {v: x for (q, v), x in self.b.items() if q == p}
            m.add_constraints(sum(mine.values()) <= o.size[p], name=f"size {p}")
            self._hold(m, "Generator-p", CANDIDATE + p, "generators", "p_max_pu", {i: [mine[v] for v in mine if v + lead[p] <= y] for i, y in enumerate(years)}, {})
            for v, x in mine.items():
                worth = sum(self.beta[i] * o.costs[p, v].in_year(y - v - lead[p]) for i, y in enumerate(years) if v + lead[p] <= y)
                cost.append(worth * x)
        for p in o.projects:
            if not any(q == p for q, _ in self.b) and CANDIDATE + p in n.generators.index:
                m.add_constraints(m.variables["Generator-p"].sel(name=CANDIDATE + p) <= 0, name=f"closed {p}")
        self._limits(m)
        self._lines(m, cost)
        self._retire(m, cost)
        self._totals(m)
        if cost:
            m.objective = m.objective + sum(cost[1:], cost[0])
        return m

    def _decide(self, m: linopy.Model, kind: str, keys: list[tuple[str, int]]) -> dict[tuple[str, int], Any]:
        fixed = {"build": "build", "expand": "expand_line"}[kind]
        out = {}
        for name, v in keys:
            at = self.task.fixed.get((fixed, name, v), 0.0 if self.task.all_fixed else None)
            out[name, v] = m.add_variables(lower=0 if at is None else at, upper=np.inf if at is None else at, name=f"{kind} {name} {v}")
        return out

    def _hold(self, m: linopy.Model, variable: str, name: str, sheet: str, attr: str, more: dict[int, list[Any]], stated: dict[int, float], sign: int = 1) -> None:
        """``q <= a * (stated + sum of decisions)`` for one unit, year by year; ``sign`` = -1: ``q >= -a * (...)``."""
        share = self.dense(sheet, attr)[:, self.names(sheet).index(name)]
        for i, terms in more.items():
            rows = np.flatnonzero(self.of == i)
            q = m.variables[variable].sel(name=name).isel(snapshot=rows)
            a = xr.DataArray(share[rows], dims="snapshot", coords={"snapshot": rows})
            left = q * sign
            for x in terms:
                left = left - x * a
            m.add_constraints(left <= a * stated.get(i, 0.0), name=f"hold {variable} {name} {self.task.years[i]} {attr} {sign}")

    def _limits(self, m: linopy.Model) -> None:
        o = self.o
        for (k, v), room in o.fleet.room.items():
            own = [x for (p, w), x in self.b.items() if w == v and counts(o.fleet.limits[k], o.projects[p])]
            if own:
                m.add_constraints(sum(own) <= room, name=f"limit {k} {v}")

    def _totals(self, m: linopy.Model) -> None:
        """New plants fit in what each total leaves, in every year in which they stand. Where a plant that may close is over the limit, 0/1 says whether there is room at all."""
        o, last = self.o, self.task.years[-1]
        self.room: list[tuple[list[tuple[str, int]], list[tuple[float, Any]], float]] = []
        lead = {p: c.whole("lead_years") for p, c in o.projects.items()}
        for k, x in enumerate(o.totals.limits if not self.task.all_fixed else ()):
            mine = [(p, v) for p, v in self.b if x.counts(o.totals.of_project(o.projects[p]))]
            if not mine:
                continue
            may_close = [h for h in o.held if h.name in o.retirable and x.counts(h.spot)]
            others, since = [h for h in o.held if h not in may_close], min(v + lead[p] for p, v in mine)
            for y in sorted({*x.years(others, since), *(y for y in range(since, last + 1) if x.first <= y <= x.last)}):
                done: set[tuple[int, ...]] = set()
                for u in sorted({v for p, v in mine if v + lead[p] <= y}, reverse=True):
                    stands = [(h.mw, self._stands(h.name, y, u)) for h in may_close]
                    if (key := tuple(z if isinstance(z, int) else id(z) for _, z in stands)) in done:
                        continue  # a later year of decision with the same closings says more
                    done.add(key)
                    own = [(p, v) for p, v in mine if v <= u and v + lead[p] <= y]
                    closing = [(mw, z) for mw, z in stands if not isinstance(z, int)]
                    room = x.mw - x.used(others, y) - sum(mw * z for mw, z in stands if isinstance(z, int))
                    self.room.append((own, closing, room))
                    new, name, most = sum(self.b[b] for b in own), f"total {k} {int(y)} {u}", sum(mw for mw, _ in closing)
                    if not closing or room <= 0:
                        m.add_constraints(new <= max(room, 0.0), name=name)
                        continue
                    both = new + sum(mw * z for mw, z in closing)
                    if most <= room:
                        m.add_constraints(both <= room, name=name)
                        continue
                    free = m.add_variables(binary=True, name=f"room {name}")
                    m.add_constraints(new - room * free <= 0, name=f"{name} new")
                    m.add_constraints(both + (most - room) * free <= most, name=name)

    def _stands(self, name: str, y: float, decided: int) -> Any:
        """Whether a plant that may close stands in ``y`` as far as is known in the year of a decision: 0, 1, or the variable."""
        at = min(y, decided + self.o.notice)
        if any(kind == "retire" and g == name and v <= at for kind, g, v in self.task.fixed):
            return 0
        solved = [t for t in self.task.years if t <= at]
        return self.z[name, solved[-1]] if solved and solved[-1] >= self.task.first + self.o.notice else 1

    def _lines(self, m: linopy.Model, cost: list[Any]) -> None:
        plan, years = _plan(self.task, self.o), self.task.years
        for name, spec in self.o.lines.items():
            sheet, stated = line_of(self.task.tables, name, f"{LINES}, row {spec.number}")
            lead = spec.whole("lead_years", 1)
            mine = {v: x for (q, v), x in self.e.items() if q == name}
            more = {i: [x for v, x in mine.items() if v + lead <= y] for i, y in enumerate(years)}
            has = {i: self.o.fleet.mw(name, sheet, y, stated) for i, y in enumerate(years)}
            if sheet == "lines":
                self._hold(m, "Line-s", name, sheet, "s_max_pu", more, has)
                self._hold(m, "Line-s", name, sheet, "s_max_pu", more, has, -1)
            else:
                self._hold(m, "Link-p", name, sheet, "p_max_pu", more, has)
                least = self.dense(sheet, "p_min_pu")[:, self.names(sheet).index(name)]
                if (least > 0).any():
                    raise ExchangeError(f"links: {name} has a minimum flow (p_min_pu above 0), so it cannot be widened")
                self._link_back(m, name, more, has, least)
            for v, x in mine.items():
                cost.append(sum(self.beta[i] for i, y in enumerate(years) if v + lead <= y) * self.o.line_price[name, v] * x)
            if mine:
                added = max(self.o.fleet.mw(name, sheet, years[-1], stated) - stated, 0.0)
                m.add_constraints(sum(mine.values()) <= max(spec.number_in("max_mw", 0) - added, 0.0), name=f"line size {name}")
            for i, y in enumerate(years):
                if plan.get((name, y), 0) > 0 and not self.task.all_fixed:
                    if not more[i]:
                        raise ExchangeError(f"{PLAN}: {name} cannot be ready by {y}")
                    m.add_constraints(sum(more[i]) >= plan[name, y], name=f"plan {name} {y}")
        for k, (weight, most) in enumerate(self.task.caps):
            if own := [w * self.e[name, self.task.first] for name, w in weight.items() if w > 0 and (name, self.task.first) in self.e]:
                m.add_constraints(sum(own[1:], own[0]) <= most, name=f"money {k}")

    def _link_back(self, m: linopy.Model, name: str, more: dict[int, list[Any]], has: dict[int, float], least: np.ndarray) -> None:
        for i, terms in more.items():
            rows = np.flatnonzero(self.of == i)
            a = xr.DataArray(least[rows], dims="snapshot", coords={"snapshot": rows})
            left = m.variables["Link-p"].sel(name=name).isel(snapshot=rows) * 1
            for x in terms:
                left = left - x * a
            m.add_constraints(left >= a * has[i], name=f"hold back {name} {self.task.years[i]}")

    def _retire(self, m: linopy.Model, cost: list[Any]) -> None:
        """A plant that may close stands (1) or not (0) in each year, and does not come back."""
        years, n = self.task.years, self.n
        self.z: dict[tuple[str, int], Any] = {}
        for name, (sheet, mw, fixed) in self.o.retirable.items():
            before = None
            closed = [v for (k, x, v) in self.task.fixed if k == "retire" and x == name]
            for i, y in enumerate(years):
                stay = y < self.task.first + self.o.notice or self.task.all_fixed
                if closed and min(closed) <= y:
                    low, high = 0, 0
                else:
                    low, high = (1, 1) if stay else (0, 1)
                z = m.add_variables(lower=low, upper=high, name=f"stands {name} {y}") if low == high else m.add_variables(binary=True, name=f"stands {name} {y}")
                self.z[name, y] = z
                cost.append(float(self.beta[i]) * fixed * mw * z)
                if before is not None:
                    m.add_constraints(z - before <= 0, name=f"no return {name} {y}")
                before = z
            stands = {i: [mw * self.z[name, y]] for i, y in enumerate(years)}
            label = {"generators": "Generator-p", "links": "Link-p", "storage_units": "StorageUnit-p_dispatch"}[sheet]
            self._hold(m, label, name, sheet, "p_max_pu", stands, {})
            least = self.dense(sheet, "p_min_pu")[:, self.names(sheet).index(name)]
            if sheet == "storage_units":
                rows = np.arange(len(self.of))
                for i, y in enumerate(years):
                    at = rows[self.of == i]
                    store = m.variables["StorageUnit-p_store"].sel(name=name).isel(snapshot=at)
                    level = m.variables["StorageUnit-state_of_charge"].sel(name=name).isel(snapshot=at)
                    a = xr.DataArray(-least[at], dims="snapshot", coords={"snapshot": at})
                    m.add_constraints(store - mw * a * self.z[name, y] <= 0, name=f"hold store {name} {y}")
                    m.add_constraints(level - mw * float(n.storage_units.at[name, "max_hours"]) * self.z[name, y] <= 0, name=f"hold level {name} {y}")
            elif least.any():
                self._least(m, label, sheet, name, mw, least)

    def _least(self, m: linopy.Model, label: str, sheet: str, name: str, mw: float, least: np.ndarray) -> None:
        """A minimum output holds only while the plant stands: PyPSA's own bound for it goes."""
        fix = m.constraints[f"{label.split('-')[0]}-fix-p-lower"]
        at = list(fix.coords["name"].values).index(name)
        fix.rhs = fix.rhs.where(fix.rhs.coords["name"] != fix.coords["name"].values[at], -np.inf)
        for i, y in enumerate(self.task.years):
            rows = np.flatnonzero(self.of == i)
            a = xr.DataArray(least[rows], dims="snapshot", coords={"snapshot": rows})
            m.add_constraints(m.variables[label].sel(name=name).isel(snapshot=rows) - mw * a * self.z[name, y] >= 0, name=f"least {name} {y}")

    def _storage(self, m: linopy.Model) -> None:
        r"""PyPSA links each row to the row before it. Here the row before the first of a period is the last of the same period.

        With ``storage_cycle`` = ``as_stated`` a storage whose row is not cyclic begins at its stated level and carries its energy from year to year:

        Algorithm:
            $$ e_{s,0} = e^0_s + \Delta_{s,0}, \qquad e_{s,t} = (1-\sigma_s)^{h_t} e_{s,t-1} + \Delta_{s,t} \quad (t > 0) $$
            ASCII: e[0] = e0 + d[0];  e[t] = (1 - loss)^h * e[t-1] + d[t], also from the last row of a year to the first of the next

            :math:`e`: level (MWh), :math:`e^0`: ``state_of_charge_initial`` or ``e_initial``, :math:`\Delta`: what goes in less what comes out (MWh), :math:`\sigma`: loss per hour.
        """
        n = self.n
        start = np.cumsum([0, *(len(p.at) for p in self.parts)])
        before = np.concatenate([p.hours.before + s for p, s in zip(self.parts, start)])
        if not self.task.every_hour and self.o.settings.word("time") == "periods":
            loose = [*n.storage_units.index[~n.storage_units["cyclic_state_of_charge"].astype(bool)], *n.stores.index[~n.stores["e_cyclic"].astype(bool)]]
            if loose:
                raise ExchangeError(f"{SETTINGS}: storage_cycle is as_stated and {loose[0]} is not cyclic, but periods do not follow one on another, so no level can go "
                                    "from one to the next. Use time = all, or a cyclic storage")
        if (before == np.roll(np.arange(len(before)), 1)).all():
            return
        h = xr.DataArray(n.snapshot_weightings["stores"].to_numpy(), dims="snapshot", coords={"snapshot": n.snapshots})

        def kept(level: Any, names: Any, loss: str, static: Any, cyclic: str, first: str) -> tuple[Any, Any]:
            """The level less what is left of the one before, and the level it begins with in the first row."""
            stand = xr.DataArray(1 - static[loss].to_numpy(float), dims="name", coords={"name": names}) ** h
            past = level.isel(snapshot=before).assign_coords(snapshot=n.snapshots)
            turns = static[cyclic].to_numpy(bool)
            begin = xr.DataArray(np.zeros((len(n.snapshots), len(names))), dims=("snapshot", "name"), coords={"snapshot": n.snapshots, "name": names})
            if turns.all():
                return level - past * stand, begin
            begin[0] = np.where(turns, 0.0, static[first].to_numpy(float))
            cycle = xr.DataArray(turns.astype(float), dims="name", coords={"name": names})
            follows = xr.DataArray((np.arange(len(n.snapshots)) > 0).astype(float), dims="snapshot", coords={"snapshot": n.snapshots})
            row_before = level.isel(snapshot=np.maximum(np.arange(len(n.snapshots)) - 1, 0)).assign_coords(snapshot=n.snapshots)
            return level - past * (stand * cycle) - row_before * (stand * (1 - cycle) * follows), begin

        units = n.storage_units.index[n.storage_units["active"].astype(bool)] if len(n.storage_units) else []
        if len(units):
            self._no_series("storage_units", ("standing_loss", "efficiency_store", "efficiency_dispatch"))
            s = n.storage_units.loc[units]
            m.remove_constraints("StorageUnit-energy_balance")
            eff = {k: xr.DataArray(s[k].to_numpy(float), dims="name", coords={"name": units}) for k in ("efficiency_store", "efficiency_dispatch")}
            v = {k: m.variables[f"StorageUnit-{k}"].sel(name=units) for k in ("state_of_charge", "p_store", "p_dispatch")}
            left, begin = kept(v["state_of_charge"], units, "standing_loss", s, "cyclic_state_of_charge", "state_of_charge_initial")
            left = left - v["p_store"] * (eff["efficiency_store"] * h) + v["p_dispatch"] * (h / eff["efficiency_dispatch"])
            inflow = xr.DataArray(self.dense("storage_units", "inflow")[:, [self.names("storage_units").index(u) for u in units]], dims=("snapshot", "name"),
                                  coords={"snapshot": n.snapshots, "name": units})
            if "StorageUnit-spill" in m.variables:
                left = left + m.variables["StorageUnit-spill"] * h
            m.add_constraints(left == inflow * h + begin, name="storage unit balance by period")
        stores = n.stores.index[n.stores["active"].astype(bool)] if len(n.stores) else []
        if len(stores):
            self._no_series("stores", ("standing_loss",))
            m.remove_constraints("Store-energy_balance")
            left, begin = kept(m.variables["Store-e"].sel(name=stores), stores, "standing_loss", n.stores.loc[stores], "e_cyclic", "e_initial")
            left = left + m.variables["Store-p"].sel(name=stores) * h
            m.add_constraints(left == begin, name="store balance by period")

    def _no_series(self, sheet: str, attrs: tuple[str, ...]) -> None:
        for attr in attrs:
            if len(self.n.components[sheet].dynamic[attr].columns):
                raise ExchangeError(f"{sheet}-{attr}: a loss or efficiency that changes by the hour is not possible with more than one period")

    # results

    def solve(self) -> Answer:
        s, options = self.o.settings, {"output_flag": False, "mip_rel_gap": 0.0}
        if s.has("mip_gap"):
            options["mip_rel_gap"] = s.number("mip_gap", 0, 1)
        status, condition = self.m.solve(solver_name="highs", progress=False, **options)
        if status != "ok":
            years = f"{self.task.years[0]}" + (f" to {self.task.years[-1]}" if len(self.task.years) > 1 else "")
            why = "the demand and the plan cannot be met with these plants, projects and limits. State shortage_value in RAGNAROK_SimMarket to let load go unserved at a price"
            raise ExchangeError(f"baseline {years}: {why if 'infeasible' in condition else f'the solver stopped with {condition}'}")

        def at(x: Any) -> float:
            return float(x.solution)

        choice: Choice = {("build", p, v): at(x) for (p, v), x in self.b.items()} | {("expand_line", x, v): at(e) for (x, v), e in self.e.items()}
        for name, (_, mw, _) in self.o.retirable.items():
            if gone := [y for y in self.task.years if at(self.z[name, y]) < 0.5]:
                choice["retire", name, gone[0]] = mw
        choice = _tidy({k: q for k, q in choice.items() if q > _SMALL}, self.o,
                       [(own, room - sum(mw * round(at(z)) for mw, z in closing)) for own, closing, room in self.room])
        notes = list(dict.fromkeys([*self.o.notes, *(x for p in self.parts for x in p.notes)]))
        out = Answer(choice, self.builders, self.o.costs, self._years(at), float(self.m.objective.value), notes, self.task.discount_rate)
        _log.info("market baseline %s: %d rows, %d decisions, objective %.6g", self.task.years, len(self.of), len(choice), out.objective)
        return out

    def _values(self, variable: str, names: list[str]) -> np.ndarray:
        if variable not in self.m.variables or not names:
            return np.zeros((len(self.of), len(names)))
        return self.m.variables[variable].solution.sel(name=names).transpose("snapshot", "name").to_numpy()

    def _years(self, at: Callable[[Any], float]) -> dict[int, dict[str, Any]]:
        """What the solve expects by year: generation, emissions, what running and standing costs, and load not served."""
        n, o = self.n, self.o
        grid = electric(n)
        gens = list(n.generators.index)
        q = self._values("Generator-p", gens)
        rate = np.concatenate([p.rate.reindex(columns=gens, fill_value=0.0).to_numpy()[p.at] for p in self.parts])
        running = q * self.dense("generators", "marginal_cost")
        shed = np.array([g.endswith(SUFFIX) for g in gens])
        sells = np.array([b in grid for b in n.generators["bus"]]) & ~shed
        other = np.zeros(len(self.of))
        for sheet, variable in (("links", "Link-p"), ("storage_units", "StorageUnit-p_dispatch"), ("stores", "Store-p")):
            names = self.names(sheet)
            if names:
                other += (self._values(variable, names) * self.dense(sheet, "marginal_cost")).sum(axis=1)
        out = {}
        for i, y in enumerate(self.task.years):
            w = np.where(self.of == i, self.weight, 0.0)
            made: dict[str, float] = {}
            for j in np.flatnonzero(sells):
                made[str(n.generators["carrier"].iloc[j])] = made.get(str(n.generators["carrier"].iloc[j]), 0.0) + float(w @ q[:, j])
            for j, x in enumerate(self.names("links")):
                row = n.links.loc[x]
                if row["bus0"] not in grid and row["bus1"] in grid:
                    made[str(row["carrier"])] = made.get(str(row["carrier"]), 0.0) + float(w @ (self._values("Link-p", [x])[:, 0] * self.dense("links", "efficiency")[:, j]))
            built = sum(at(x) * o.costs[p, v].in_year(y - v - o.projects[p].whole("lead_years")) for (p, v), x in self.b.items() if v + o.projects[p].whole("lead_years") <= y)
            wider = sum(at(x) * o.line_price[p, v] for (p, v), x in self.e.items() if v + o.lines[p].whole("lead_years", 1) <= y)
            kept = sum(at(self.z[g, y]) * mw * f for g, (_, mw, f) in o.retirable.items())
            out[y] = {
                "generation_mwh": {k: v for k, v in made.items() if abs(v) > _SMALL}, "emissions_t": float(w @ (q * rate).sum(axis=1)),
                "running_cost": float(w @ (running[:, ~shed].sum(axis=1) + other)), "new_plants_cost": built, "new_lines_cost": wider, "kept_plants_cost": kept,
                "shortage_mwh": float(w @ q[:, shed].sum(axis=1)), "shortage_cost": float(w @ running[:, shed].sum(axis=1)),
                "carbon_payments": float(w @ (q * self.paid).sum(axis=1)),
                "peak_mw": self.parts[i].peak, "peak_solved_mw": self.parts[i].peak_solved,
            }
        return out


def _tidy(choice: Choice, o: _Open, totals: list[tuple[list[tuple[str, int]], float]]) -> Choice:
    """Take the solver's tolerance off the sums, so that the queue and ``max_mw`` never see more than their limit."""
    out = {k: round(v, 6) for k, v in choice.items() if k[0] != "retire"}

    def fit(keys: list[tuple[str, str, int]], most: float) -> None:
        over = sum(out[k] for k in keys) - most
        for k in sorted(keys, key=lambda k: -out[k]):
            if over > 0:
                cut = min(over, out[k])
                out[k] -= cut
                over -= cut

    for p, size in o.size.items():
        fit([k for k in out if k[0] == "build" and k[1] == p], size)
    for (k, v), room in o.fleet.room.items():
        fit([x for x in out if x[0] == "build" and x[2] == v and counts(o.fleet.limits[k], o.projects[x[1]])], room)
    for own, room in totals:
        fit([k for b in own if (k := ("build", *b)) in out], max(room, 0.0))
    return {k: v for k, v in out.items() if v > _SMALL} | {k: v for k, v in choice.items() if k[0] == "retire"}


def solve(task: Task) -> Answer:
    """Solve one task. ``ExchangeError`` names the value that is missing or why there is no answer."""
    if not task.years or task.years[0] < task.first:
        raise ExchangeError(f"{SETTINGS}: no year to solve from {task.first}")
    return _Model(task).solve()


def check_hours(task: Task, answer: Answer) -> dict[int, dict[str, Any]]:
    """The decisions of ``answer`` run through all hours of the same years: ``{year: {expected, all_hours, difference}}``.

    The difference is what the stated periods get wrong. It is 0 when all hours were solved.
    """
    full = solve(replace(task, fixed=dict(answer.choice), all_fixed=True, every_hour=True))
    out = {}
    for y, e in answer.years.items():
        a = full.years[y]
        flat = [k for k, v in e.items() if not isinstance(v, dict)]
        made = sorted({*e["generation_mwh"], *a["generation_mwh"]})
        out[y] = {"expected": e, "all_hours": a, "difference": {k: a[k] - e[k] for k in flat}
                  | {"generation_mwh": {c: a["generation_mwh"].get(c, 0.0) - e["generation_mwh"].get(c, 0.0) for c in made}}}
    return out
