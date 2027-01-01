r"""Programs that pay own equipment to be ready and to deliver when it is called (demand response, reserve, a virtual power plant).

How a call is represented: the calls are an input. The series ``calls`` says for each hour which share of the promised power is called, and the run knows it from the start.
Without a series no call is in the plan: the power is only kept ready, so nothing is delivered, and the energy for one call is held but not used.

Algorithm:
    $$ \max\; A_k x_k + \sum_t w_t \big(\beta_k v_{k,t} - \gamma_k u_{k,t}\big), \qquad v_{k,t} + u_{k,t} = a_{k,t} x_k $$
    $$ \sum_i r_{i,k,t} \ge (1 - a_{k,t})\, x_k \;\; (t \in H_k), \qquad \sum_i v_{i,k,t} = v_{k,t}, \qquad \sum_k v_{i,k,t} \le p_{i,t}, \qquad p_{i,t} + \sum_k r_{i,k,t} \le \overline{p}_{i,t} P_i $$
    $$ \sum_k L_k\, r_{i,k,t} / \eta_i \le e_{i,t} $$
    ASCII: income = A*x + sum w*(b*v - g*u);  v + u = a*x;  sum_i r >= (1 - a)*x in the hours it can be called;  sum_k v_i <= p_i;  p_i + sum_k r_i <= pmax*P_i;
           sum_k L*r_i/eta <= e_i

    x: power promised to program k [MW]; a: share of it that is called [-]; v: power delivered, u: power that was called and is missing [MW] (0 where no penalty is entered);
    r: power of equipment i that is kept ready [MW]; p: its output, P: its size [MW]; e: energy in its store at the end of the hour [MWh]; L: call_hours [h]; eta: efficiency of
    discharge; A: payment for 1 MW over the run [currency/MW]; b, g: delivered_price, penalty [currency/MWh]; H: the hours in which the program can be called.

    Several years: a program pays in each modelled year for the power promised in it, and the promise may differ from year to year.

    One MW is sold once in an hour. What is ready is not running, so it does not lower the power drawn in that hour. What is delivered leaves the site to the program: the tariff,
    the demand charge and a target see the site as if the equipment had not run for it. The sum over the programs k keeps two of them from the same MW.
    After a call the program does not call for rest_hours, and after most_calls calls no more; in these hours nothing has to be ready, while the payment for readiness goes on.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from . import terms
from .flows import PROGRAM, Problem, Term, total
from .tables import PER_HOUR, PER_MONTH, PROGRAMS, Program
from .years import Axis, Year

PREFIX = "procurement_program"


@dataclass
class ProgramRun:
    """A program in one modelled year, on the snapshots of the run, and after the solve what it got.

    Attributes:
        label: its name in the network.
        window: the snapshots in which it can be called.
        ready: those in which promised power must be ready.
        calls: share of the promised power that is called [-].
        payment: for 1 MW over the year [currency/MW].
    """

    program: Program
    window: np.ndarray
    ready: np.ndarray
    calls: np.ndarray
    payment: float
    label: str
    year: Year
    count: int = 0
    delivered: np.ndarray | None = None
    missed: np.ndarray | None = None
    by_equipment: list[dict[str, Any]] = field(default_factory=list)


def blocks(calls: np.ndarray) -> list[tuple[int, int]]:
    """``(first, last)`` snapshot of each call: hours next to each other are one."""
    on = np.flatnonzero(calls > 0)
    groups = np.split(on, np.flatnonzero(np.diff(on) > 1) + 1) if len(on) else []
    return [(int(g[0]), int(g[-1])) for g in groups]


def on_snapshots(program: Program, calls: np.ndarray | None, on: Axis) -> list[ProgramRun]:
    """A program in each year of the run. Raises ``ValueError`` naming what does not fit."""
    return [_in_year(program, calls, on, y) for y in on.years]


def _in_year(program: Program, calls: np.ndarray | None, on: Axis, year: Year) -> ProgramRun:
    index, hours = on.times[year.at], on.hours[year.at]
    calls = None if calls is None else calls[year.at]
    where = f"{PROGRAMS}, program {program.name!r}"
    window = terms.holds(program, index)
    called = np.zeros(len(index)) if calls is None else calls
    if (wrong := (called < 0) | (called > 1)).any():
        raise ValueError(f"{where}: calls is {called[int(np.argmax(wrong))]:g} at {index[int(np.argmax(wrong))]}; it is the share of the promised power, 0 to 1.")
    if (outside := (called > 0) & ~window).any():
        raise ValueError(f"{where}: it is called at {index[int(np.argmax(outside))]}, which is not in its months, days and hours.")
    found, start, ready = blocks(called), np.concatenate([[0.0], np.cumsum(hours)]), window.copy()
    if program.most_calls is not None and len(found) > program.most_calls:
        raise ValueError(f"{where}: the series {program.calls!r} calls {len(found)} times, and most_calls is {program.most_calls:g}.")
    if program.most_calls == 0:
        ready[:] = False
    for i, (first, last) in enumerate(found):
        long = float(hours[first:last + 1].sum())
        if long > program.call_hours * (1 + 1e-9):
            raise ValueError(f"{where}: the call at {index[first]} lasts {long:g} h, and call_hours is {program.call_hours:g}.")
        free = (start[:-1] >= start[last + 1]) & (start[:-1] < start[last + 1] + program.rest_hours - 1e-9)
        if (again := free & (called > 0)).any():
            raise ValueError(f"{where}: it is called at {index[int(np.argmax(again))]}, within rest_hours ({program.rest_hours:g}) of the call at {index[first]}.")
        ready &= ~free
        if i + 1 == program.most_calls:
            ready[last + 1:] = False
    if program.available_per == PER_HOUR:
        amount = float(hours[window].sum())
    elif program.available_per == PER_MONTH:
        try:
            amount = sum(m.share for m in on.months() if m.year == year.place and m.number in program.months)
        except ValueError:
            raise ValueError(f"{where}: available_per is month, and needs snapshots with a date and time.") from None
    else:
        amount = year.share

    def whole(values: np.ndarray) -> np.ndarray:
        out = np.zeros(len(on.index), dtype=values.dtype)
        out[year.at] = values
        return out

    return ProgramRun(program, whole(window), whole(ready & (called < 1)), whole(called), program.available_price * amount, f"{program.name}, {year.number}" if on.several else program.name, year, len(found))


@dataclass
class Provider:
    """Own equipment that can be promised. ``out``: its power for each MW of its variable; ``most``: power for each MW of its size; ``stores``: what holds its energy."""

    component: str
    name: str
    output: Term
    most: np.ndarray
    out: np.ndarray
    size: float | None  # None = the run chooses it
    stores: list[Term] = field(default_factory=list)
    reserve: str = ""  # bus whose stores it shares with other links; blank = its own


def providers(run: Any, site: Any) -> list[Provider]:
    """The equipment of a site that makes or gives back power: generators, storage units, and links from another carrier (a battery, a CHP)."""
    n, found = run.n, []
    tables = {"Generator": n.generators, "StorageUnit": n.storage_units, "Link": n.links}
    merged: dict[tuple[str, str], np.ndarray] = {}
    for term in run.own_output(site):
        key = (term.variable, term.name)
        merged[key] = merged.get(key, 0.0) + np.broadcast_to(np.asarray(term.factor, dtype=float), (len(n.snapshots),))
    for (variable, name), out in merged.items():
        component = variable.split("-")[0]
        row = tables[component].loc[name]
        most = np.maximum(out * n.get_switchable_as_dense(component, "p_max_pu")[name].to_numpy(dtype=float), 0.0) * run.stands(component, name)
        unit = Provider(component, name, Term(variable, name, out), most, out, None if row["p_nom_extendable"] else float(row["p_nom"]))
        if component == "StorageUnit":
            unit.stores, unit.out = [Term("StorageUnit-state_of_charge", name)], n.get_switchable_as_dense("StorageUnit", "efficiency_dispatch")[name].to_numpy(dtype=float)
        elif component == "Link":
            bus = row["bus0"]
            unit.stores, unit.reserve = [Term("Store-e", s) for s in n.stores.index[n.stores["bus"] == bus]], bus
        found.append(unit)
    return found


class Programs:
    """The programs of a run."""

    def __init__(self, run: Any) -> None:
        self.run = run
        self.all = [(s, p) for s in run.sites for p in s.programs]

    def add(self, site: Any, x: ProgramRun) -> None:
        """A generator that takes the power that is delivered; its size is the power promised."""
        p = x.program
        most = {} if p.max_mw is None else {"p_nom_max": p.max_mw}
        once = {"build_year": x.year.number, "lifetime": np.inf if x.year.after is None else x.year.after - x.year.number} if self.run.axis.several else {}
        self.run.add_generator(PROGRAM, x.label, site, "power", **once, p_min_pu=-x.calls, p_max_pu=0.0, marginal_cost=p.delivered_price, capital_cost=-x.payment,
                               **(most if x.window.any() else {"p_nom_max": 0.0}))

    def contribute(self, problem: Problem) -> list[Any]:
        m, extra = problem.m, []
        for s, site in enumerate(s for s in self.run.sites if s.programs):
            units = providers(self.run, site)
            ready: dict[str, list[Any]] = {u.name: [] for u in units}
            given: dict[str, list[Any]] = {u.name: [] for u in units}
            held: dict[str, list[tuple[Provider, Any]]] = {}
            for k, x in enumerate(site.programs):
                tag, able = f"{PREFIX}_{s}_{k}", [u for u in units if not x.program.equipment or u.name in x.program.equipment]
                p, promised = problem.of("Generator-p", PROGRAM + x.label), problem.of("Generator-p_nom", PROGRAM + x.label)
                kept, out, size = [], [], []
                for i, u in enumerate(able):
                    r = m.add_variables(lower=0.0, upper=problem.over(np.where(x.ready, np.inf, 0.0)), name=f"{tag}_ready_{i}")
                    v = m.add_variables(lower=0.0, upper=problem.over(np.where(x.calls > 0, np.inf, 0.0)), name=f"{tag}_given_{i}")
                    kept.append(r)
                    out.append(v)
                    ready[u.name].append(r)
                    given[u.name].append(v)
                    if u.stores:
                        held.setdefault(u.reserve or u.name, []).append((u, r * problem.over(x.program.call_hours / np.where(u.out > 0, u.out, 1.0))))
                    top = float(u.most[x.year.at].max(initial=0.0))
                    size.append(top * (problem.of(f"{u.component}-p_nom", u.name) if u.size is None else u.size))
                m.add_constraints(sum(kept[1:], 1.0 * kept[0]) - problem.over(np.where(x.ready, 1.0 - x.calls, 0.0)) * promised >= 0, name=f"{tag}_ready")
                m.add_constraints(sum(out[1:], 1.0 * out[0]) + p == 0, name=f"{tag}_given")
                fixed = sum(v for v in size if isinstance(v, float))
                m.add_constraints(sum((-1.0 * v for v in size if not isinstance(v, float)), 1.0 * promised) <= fixed, name=f"{tag}_size")
                missed = promised * problem.over(x.calls) + p
                if x.program.penalty is None:
                    m.add_constraints(missed == 0, name=f"{tag}_called")
                else:
                    extra.append(x.program.penalty * total(problem, missed, self.run.money))
            for i, u in enumerate(units):
                if not ready[u.name]:
                    continue
                output = problem.sum([u.output])
                m.add_constraints(sum(given[u.name], -1.0 * output) <= 0, name=f"{PREFIX}_{s}_once_{i}")
                used = sum(ready[u.name], 1.0 * output)
                if u.size is None:
                    m.add_constraints(used - problem.over(u.most) * problem.of(f"{u.component}-p_nom", u.name) <= 0, name=f"{PREFIX}_{s}_free_{i}")
                else:
                    m.add_constraints(used <= problem.over(u.most * u.size), name=f"{PREFIX}_{s}_free_{i}")
            for i, parts in enumerate(held.values()):
                stored = {t: None for u, _ in parts for t in [(x.variable, x.name) for x in u.stores]}
                m.add_constraints(sum((e for _, e in parts), -1.0 * problem.sum([Term(v, name) for v, name in stored])) <= 0, name=f"{PREFIX}_{s}_energy_{i}")
        return extra

    def sold(self, site: Any) -> list[Term]:
        """Power that leaves to the programs; the variables are below 0."""
        return [Term("Generator-p", PROGRAM + x.label) for x in site.programs]

    # ── the solution ─────────────────────────────────────────────────────────

    def collect(self, problem: Problem) -> None:
        m, hours = problem.m, self.run.hours
        for s, site in enumerate(s for s in self.run.sites if s.programs):
            units = providers(self.run, site)
            for k, x in enumerate(site.programs):
                able = [u for u in units if not x.program.equipment or u.name in x.program.equipment]
                x.delivered = np.maximum(-self.run.power(PROGRAM + x.label), 0.0)
                missed = x.calls * self.promised(x) - x.delivered
                x.missed = np.where(missed > 1e-6 * max(self.promised(x), 1.0), missed, 0.0)
                x.by_equipment = []
                for i, u in enumerate(able):
                    kept, out = (np.nan_to_num(np.asarray(m.variables[f"{PREFIX}_{s}_{k}_{what}_{i}"].solution, dtype=float)) for what in ("ready", "given"))
                    if max(kept.max(initial=0.0), out.max(initial=0.0)) > 1e-6:
                        x.by_equipment.append({"name": u.name, "readyMw": float(kept[x.ready].mean()) if x.ready.any() else 0.0, "deliveredMwh": float(hours @ out)})

    def promised(self, x: ProgramRun) -> float:
        return max(float(self.run.n.generators.at[PROGRAM + x.label, "p_nom_opt"]), 0.0)

    def penalty(self, x: ProgramRun) -> float:
        return (x.program.penalty or 0.0) * float(self.run.cost_hours @ x.missed) if x.missed is not None else 0.0

    def result(self, x: ProgramRun) -> dict[str, Any]:
        """The block of one program; payments are positive when the site gets them."""
        p, mw = x.program, self.promised(x)
        hours, cost_hours = self.run.hours, self.run.cost_hours
        ready, delivered, penalty = x.payment * mw, p.delivered_price * float(cost_hours @ x.delivered), self.penalty(x)
        how = (f"The calls are the series {p.calls}: {x.count} in the {'year' if self.run.axis.several else 'run'}, known from the start." if p.calls else
               "No calls are entered, so the power is only kept ready: nothing is delivered, and the energy of a call is held and not used.")
        if not x.window.any():
            how = "It can be called in no modelled hour of the year, so nothing is promised."
        return {
            "program": p.name, "year": x.year.number, "mw": mw, "availablePayment": ready, "deliveredMwh": float(hours @ x.delivered), "deliveredPayment": delivered, "missedMwh": float(hours @ x.missed), "penalty": penalty,
            "income": ready + delivered - penalty, "calls": x.count, "callableHours": float(hours[x.window].sum()), "readyHours": float(hours[x.ready].sum()), "equipment": x.by_equipment, "how": how,
        }

