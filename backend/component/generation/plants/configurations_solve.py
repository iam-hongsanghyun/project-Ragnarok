r"""The rows that make a plant run in one of its configurations (:mod:`.configurations`) at a time, added to PyPSA's problem.

The plant is one committable Link: fuel :math:`p_t` (MW_th) enters at ``bus0``, electricity leaves at ``bus1``. PyPSA would deliver ``efficiency * p``; here
the output is a variable of its own, :math:`G_t`, and takes that place in the balance of ``bus1``.

Algorithm (snapshots :math:`t`, configurations :math:`k`, stated transitions :math:`ab`, :math:`o` = off):
    Binary :math:`z_{k,t}` (in configuration k), :math:`y_{ab,t}` (transition begins); :math:`u_t` is PyPSA's status. :math:`T, M, D` are the time of a
    transition, the minimum time in and away from a configuration, in whole snapshots. A transition is under way in
    :math:`W_{ab,t} = \sum_{s=t-T+1}^{t} y_{ab,s}`.

    **One state, moved only by transitions**

    $$ z_{k,t} = z_{k,t-1} - \sum_b y_{kb,t} + \sum_a y_{ak,t-T_{ak}}, \qquad \sum_k z_{k,t} + \sum_{ab} W_{ab,t} = u_t $$
    $$ \sum_b y_{kb,t} \le z_{k,t-1}, \quad \sum_b y_{ob,t} \le 1 - u_{t-1}, \quad \sum_a y_{ao,t-T_{ao}} \le 1 - u_t $$
    ASCII: z[k,t] = z[k,t-1] - sum_b y[kb,t] + sum_a y[ak,t-T];  sum_k z + sum W = u;  sum_b y[kb,t] <= z[k,t-1]

    **Minimum times**

    $$ \sum_{s=t-M_k+1}^{t} \sum_a y_{ak,s-T_{ak}} \le z_{k,t}, \qquad \sum_{s=t-D_k+1}^{t} \sum_b y_{kb,s} \le 1 - z_{k,t} $$
    ASCII: arrivals in the last M snapshots <= z[k,t];  departures in the last D snapshots <= 1 - z[k,t]     (M, D at least 1)

    **Output**. :math:`a_t`: availability (``p_max_pu``); :math:`m_t`: what an outage leaves of the minimum output; :math:`Q_{ab}`: output during a transition

    $$ m_t \underline P_k z_{k,t} \le P_{k,t} \le \overline P_k z_{k,t}, \qquad G_t = \sum_k P_{k,t} + m_t \sum_{ab} Q_{ab} W_{ab,t} \le a_t \overline P u_t $$
    ASCII: m*Pmin[k]*z <= P[k] <= Pmax[k]*z;  G = sum P + m*sum Q*W <= a*Pcap*u      (basis "configuration": P[k] <= a*Pmax[k]*z)

    **Fuel** (the heat-rate line of each configuration, and the fuel :math:`E_{ab}` of a transition, MWh_th, over its snapshots of :math:`h_t` hours)

    $$ p_t = \sum_k \big(m_t F^0_k z_{k,t} + b_k P_{k,t}\big) + \sum_{ab} \Big(m_t f_{ab} Q_{ab} + \frac{E_{ab}}{\max(T_{ab},1)\,h_t}\Big) W_{ab,t} $$
    ASCII: p = sum(m*F0*z + b*P) + sum((m*f*Q + E/(max(T,1)*h))*W)           (T = 0: W is y itself)

    **Ramp** on the output, so also over a switch; :math:`R` in MW per snapshot: that of the configuration the plant is in at t, during a transition that of
    the one it left. A start and a shutdown are free, as in PyPSA.

    $$ G_t - G_{t-1} \le \sum_k R_k z_{k,t} + \sum_{ab} R_a W_{ab,t} + \overline P\,(\text{start at } t), \qquad \text{and the same downward} $$
    ASCII: |G[t] - G[t-1]| <= sum R[k]*z[k,t] + sum R[a]*W[ab,t] + Pcap*(start, or shutdown, at t)

    **Cost** beside PyPSA's ``marginal_cost * p``: :math:`C_{ab}` per transition, once and not weighted (as PyPSA's start-up cost), and the variable O&M
    :math:`v_k` per MWh of electricity instead of that per MWh of fuel (:math:`w_t`: objective weighting)

    $$ \sum_t \sum_{ab} C_{ab}\, y_{ab,t} + \sum_t w_t \Big(\sum_k v_k P_{k,t} + \sum_{ab} v_{ab} m_t Q_{ab} W_{ab,t} - c_t p_t\Big) $$
    ASCII: sum C*y + sum w*(sum v*P + sum v*m*Q*W - mc*p)

    :math:`c_t` is the ``marginal_cost`` of the Link without a fuel price: the fuel-costs module writes that price on the Link when no supplier on the fuel
    bus carries it, and it stays there, on the fuel burnt. A configuration without a stated variable O&M has the plant's, :math:`c_t / \\eta`.

Before the run the plant has been in the stated configuration for as long as any minimum time; without one the first state is free. A later window reads the
stored series of the windows before it. Units: G, P, Q in MW_el; p, F0 in MW_th; b, f in MW_th/MW_el; E in MWh_th; h in h; v in currency/MWh.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd
import xarray as xr

from backend.app.hook_registry.table import use

from .configurations import OFF

PLANTS = use("reserves.PLANTS")

#: Stored series, ``links_t[...]``: a number is the position of a configuration or of a transition in its table, from 1.
OUTPUT, ON, POWER, SWITCH = "config_mw", "config_on_", "config_mw_", "config_switch_"
#: PyPSA's rows for a committable Link that speak of its fuel within ``p_nom``; this module writes the plant's own.
_REPLACED = ("p-lower", "p-upper", "p-before", "p-current", "partly-start-up", "partly-shut-down")
_EPS = 1e-9


@dataclass(frozen=True)
class Plan:
    """One plant: its Link, the electricity bus and the checked configurations (:func:`.configurations.resolve`)."""

    plant: str
    link: str
    bus: str
    found: dict[str, Any]
    #: State at the start handed over by a run that this one goes on from; ``None``: the stated one.
    given: str | None = None

    @property
    def modes(self) -> list[dict[str, Any]]:
        return self.found["modes"]

    @property
    def moves(self) -> list[dict[str, Any]]:
        return self.found["transitions"]

    @property
    def capacity(self) -> float:
        return float(self.found["capacityMw"])

    @property
    def start(self) -> str | None:
        return self.given or self.found["start"]


def resolve_plans(model: dict[str, Any], given: dict[str, str] | None = None) -> list[Plan]:
    """The plants of the model that need rows of their own (``ValueError`` when something else changed how their Link works)."""
    registry_plants = use("composites.registry_plants")

    rows = {str(r.get("name")): r for r in model.get("links") or []}
    plans = []
    for reg in registry_plants(model):
        found = reg.get("configurations")
        if not found or found["plain"]:
            continue
        name = str(reg["main"]["name"])
        if name not in rows:
            continue
        for sheet in ("links-efficiency-pw", "links-marginal_cost-pw"):
            if any(str(r.get("name")) == name for r in model.get(sheet) or []):
                raise ValueError(f"Plant {reg['plantId']}: its Link has a piecewise curve ({sheet}) and configurations. The configurations state the efficiency; remove the curve.")
        plans.append(Plan(str(reg["plantId"]), name, str(reg["bus"]), found, (given or {}).get(str(reg["plantId"]))))
    return plans


def _check(n: Any, plan: Plan) -> None:
    row = n.links.loc[plan.link]
    size, stated = float(row["p_nom"]) * float(row["efficiency"]), plan.capacity
    if bool(row["p_nom_extendable"]) or not np.isclose(size, stated, rtol=1e-6) or not np.isclose(float(row["p_nom"]), plan.found["fuelNominalMw"], rtol=1e-6):
        raise ValueError(f"Plant {plan.plant}: the size or efficiency of its Link was changed (now {size:g} MW), but its configurations are stated for {stated:g} MW. "
                         "Change the configurations in Plants instead.")


# ── the state in numbers: shared by the history of a window, the cost and the results ──────────────────────────


def steps(hours: float, step_h: float) -> int:
    """Hours as whole snapshots, rounded up (the rule of the time-units module)."""
    return int(np.ceil(hours / step_h - _EPS))


def lags(first: int, count: int, before: np.ndarray, size: int) -> np.ndarray:
    """Per snapshot, the sum of a series over the lags ``first .. first+count-1`` that lie before the window (``before[0]``: the snapshot right before it)."""
    out = np.zeros(size)
    for lag in range(first, first + count):
        for t in range(min(lag, size)):
            if (i := lag - t - 1) < len(before):
                out[t] += before[i]
    return out


def under_way(y: np.ndarray, count: int) -> np.ndarray:
    """1 while a transition that began within the last ``count`` snapshots is under way (``count`` 0: in the snapshot it happens)."""
    done = np.concatenate([[0.0], np.cumsum(y)])
    at = np.arange(1, len(y) + 1)
    return done[at] - done[np.maximum(at - max(count, 1), 0)]


def left_of_minimum(n: Any, link: str) -> np.ndarray:
    """Share of the minimum output that an outage leaves, per snapshot: the ``p_min_pu`` series over the static value."""
    low = float(n.links.at[link, "p_min_pu"])
    return n.get_switchable_as_dense("Link", "p_min_pu")[link].to_numpy(dtype=float) / low if low > 0 else np.ones(len(n.snapshots))


def _without_fuel(n: Any, link: str, fuel_price: pd.Series | None) -> np.ndarray:
    """``marginal_cost`` of the Link (currency per MWh of fuel) less the fuel price that is in it."""
    mc = n.get_switchable_as_dense("Link", "marginal_cost")[link]
    return (mc if fuel_price is None else mc - fuel_price.reindex(mc.index).fillna(0.0)).to_numpy(dtype=float)


@dataclass
class Series:
    """The solved series of a plant over some snapshots."""

    output: np.ndarray
    on: list[np.ndarray]
    power: list[np.ndarray]
    switch: list[np.ndarray]


def read(frames: Any, plan: Plan, rows: slice) -> Series:
    """The stored series of ``plan`` in ``rows`` (zeros where a run has none). ``frames``: ``links_t`` or a mapping like it."""

    def one(attr: str) -> np.ndarray:
        frame = frames[attr] if attr in frames else None  # noqa: SIM401  (a stored run fills in a frame on access, which .get does not do)
        if frame is None or plan.link not in frame:
            return np.zeros(len(range(*rows.indices(size))))
        return frame[plan.link].to_numpy(dtype=float)[rows]

    size = len(frames["p0"])
    return Series(one(OUTPUT), [one(f"{ON}{i}") for i in range(1, len(plan.modes) + 1)], [one(f"{POWER}{i}") for i in range(1, len(plan.modes) + 1)],
                  [one(f"{SWITCH}{i}") for i in range(1, len(plan.moves) + 1)])


# ── one plant in one window ───────────────────────────────────────────────────────────────────────────────────


class _Plant:
    """The rows of one plant for one solve. Expressions run over the snapshots of the window."""

    def __init__(self, n: Any, plan: Plan, idx: pd.Index, step_h: float, variables: dict[str, Any], fuel_price: pd.Series | None = None) -> None:
        self.n, self.m, self.plan, self.idx, self.step = n, n.model, plan, idx, step_h
        self.size, self.whole = len(idx), not bool(getattr(n, "_linearized_uc", False))
        self.at = n.snapshots.get_indexer(idx)
        self.vars = variables
        self.first = self.arr(np.arange(self.size) == 0)
        self.T = [steps(m["hours"], step_h) for m in plan.moves]
        self.M = [max(steps(m["minUpHours"], step_h), 1) for m in plan.modes]
        self.D = [max(steps(m["minDownHours"], step_h), 1) for m in plan.modes]
        self.p = self.m["Link-p"].sel(name=plan.link, drop=True)
        self.u = self.m["Link-status"].sel(name=plan.link, drop=True)
        self.g = variables[OUTPUT].sel(name=plan.link, drop=True)
        self.z = [variables[f"{ON}{i}"].sel(name=plan.link, drop=True) for i in range(1, len(plan.modes) + 1)]
        self.P = [variables[f"{POWER}{i}"].sel(name=plan.link, drop=True) for i in range(1, len(plan.modes) + 1)]
        self.y = [variables[f"{SWITCH}{i}"].sel(name=plan.link, drop=True) for i in range(1, len(plan.moves) + 1)]
        self._history()

        def dense(attr: str) -> np.ndarray:
            return n.get_switchable_as_dense("Link", attr)[plan.link].to_numpy(dtype=float)

        self.a_all = dense("p_max_pu")
        self.m_all = left_of_minimum(n, plan.link)
        self.a, self.keep = self.a_all[self.at], self.m_all[self.at]
        self.mc = _without_fuel(n, plan.link, fuel_price)[self.at]
        self.eff = float(n.links.at[plan.link, "efficiency"])
        self.hours = n.snapshot_weightings["generators"].to_numpy(dtype=float)[self.at]
        self.weight = n.snapshot_weightings["objective"].to_numpy(dtype=float)[self.at]
        self.on_rows()

    # ── small helpers ──

    def arr(self, values: Any) -> xr.DataArray:
        return xr.DataArray(np.broadcast_to(np.asarray(values, dtype=float), self.size).copy(), coords={"snapshot": self.idx}, dims=["snapshot"])

    def row(self, lhs: Any, sign: str, rhs: Any, what: str, where: np.ndarray | None = None) -> None:
        mask = None if where is None else xr.DataArray(where, coords={"snapshot": self.idx}, dims=["snapshot"])
        self.m.add_constraints(lhs, sign, self.arr(rhs), name=f"configurations-{self.plan.plant}-{what}", mask=mask)

    @staticmethod
    def total(parts: list[Any]) -> Any:
        """Sum of expressions; ``None`` when there is none."""
        from linopy import merge

        return None if not parts else merge(parts) if len(parts) > 1 else parts[0]

    def mode_of(self, name: str) -> int:
        return next(i for i, m in enumerate(self.plan.modes) if m["name"] == name)

    # ── what was before the window ──

    def _history(self) -> None:
        n, plan, start = self.n, self.plan, int(self.at[0])
        longest = max([1, *self.T]) + max([1, *self.M, *self.D]) + 1
        self.free = start == 0 and plan.start is None
        if start:
            before = read(n.links_t, plan, slice(max(0, start - longest), start))
            self.y_before = [s[::-1] for s in before.switch]
            self.z_before = [float(s[-1]) for s in before.on]
            self.g_before: float | None = float(before.output[-1])
        else:
            self.y_before = [np.zeros(0) for _ in plan.moves]
            self.z_before = [float(m["name"] == plan.start) for m in plan.modes]
            self.g_before = 0.0 if plan.start == OFF else None
        self.off_before = 1.0 - sum(self.z_before) - sum(float(y[: max(T, 0)].sum()) for y, T in zip(self.y_before, self.T))
        if self.free:
            names = pd.Index([OFF, *(m["name"] for m in plan.modes)], name="state")
            first = self.m.add_variables(lower=0, upper=1, coords=[names], name=f"configurations_{plan.plant}_before")
            self.m.add_constraints(first.sum() == 1, name=f"configurations-{plan.plant}-before")
            self.first_state = [first.sel(state=x, drop=True) for x in names]

    def past(self, i: int, first: int, count: int) -> tuple[Any, np.ndarray]:
        """Beginnings of transition ``i`` over the lags ``first .. first+count-1``: ``(expression, part before the window)``."""
        y = self.y[i].to_linexpr()
        parts = [y.shift(snapshot=k).fillna(0) if k else y for k in range(first, first + count) if k < self.size]
        return self.total(parts), lags(first, count, self.y_before[i], self.size)

    def sum_past(self, which: list[tuple[int, int, int]]) -> tuple[Any, np.ndarray]:
        found = [self.past(*w) for w in which]
        return self.total([e for e, _ in found if e is not None]), sum((c for _, c in found), np.zeros(self.size))

    def moving(self, i: int, factor: Any = 1.0) -> tuple[Any, np.ndarray]:
        """Transition ``i`` under way times ``factor`` (one value per snapshot). One without a time counts in the snapshot it happens."""
        expr, known = self.past(i, 0, max(self.T[i], 1))
        f = np.broadcast_to(np.asarray(factor, dtype=float), self.size)
        return expr * self.arr(f), known * f

    def earlier(self, var: Any, state: int, before: float) -> tuple[Any, np.ndarray]:
        """A state one snapshot earlier. ``state``: position in the free first state (0 is off)."""
        expr = var.to_linexpr().shift(snapshot=1).fillna(0)
        if self.free:
            return expr + self.first_state[state] * self.first, np.zeros(self.size)
        return expr, before * self.first.to_numpy()

    # ── rows ──

    def on_rows(self) -> None:
        """The state: where the plant is, and how it may move."""
        modes, moves = self.plan.modes, self.plan.moves
        ends = [(m["from"], m["to"]) for m in moves]
        way = [i for i, T in enumerate(self.T) if T > 0]
        found = [self.moving(i) for i in way]
        self.row(self.total([1.0 * z for z in self.z] + [e for e, _ in found] + [-1.0 * self.u]), "=", -sum((c for _, c in found), np.zeros(self.size)), "one_state")
        for k, mode in enumerate(modes):
            name, z = mode["name"], self.z[k]
            into, out = [i for i, e in enumerate(ends) if e[1] == name], [i for i, e in enumerate(ends) if e[0] == name]
            prev, prev_known = self.earlier(z, k + 1, self.z_before[k])
            arrive, arrive_known = self.sum_past([(i, self.T[i], 1) for i in into])
            leave = self.total([1.0 * self.y[i] for i in out])
            parts = [1.0 * z, -1.0 * prev] + ([-1.0 * arrive] if arrive is not None else []) + ([leave] if leave is not None else [])
            self.row(self.total(parts), "=", prev_known + arrive_known, f"flow_{k + 1}")
            if leave is not None:
                self.row(leave - prev, "<=", prev_known, f"leave_{k + 1}")
                gone, known = self.sum_past([(i, 0, self.D[k]) for i in out])
                self.row(gone + 1.0 * z, "<=", 1.0 - known, f"away_{k + 1}")
            if into:
                came, known = self.sum_past([(i, self.T[i], self.M[k]) for i in into])
                if came is not None or known.any():
                    self.row((-1.0 * z) if came is None else came - z, "<=", -known, f"stay_{k + 1}")
        starts, stops = [i for i, e in enumerate(ends) if e[0] == OFF], [i for i, e in enumerate(ends) if e[1] == OFF]
        if starts:
            going = self.total([1.0 * self.y[i] for i in starts])
            prev = self.u.to_linexpr().shift(snapshot=1).fillna(0)             # off at t-1 is 1 - u[t-1]; at t = 0 the state before
            rest = 1.0 - self.first.to_numpy()
            if self.free:
                self.row(going + prev - self.first_state[0] * self.first, "<=", rest, "leave_off")
            else:
                self.row(going + prev, "<=", rest + self.off_before * self.first.to_numpy(), "leave_off")
        if stops:
            came, known = self.sum_past([(i, self.T[i], 1) for i in stops])
            self.row(1.0 * self.u if came is None else came + 1.0 * self.u, "<=", 1.0 - known, "stay_off")

    def move_fuel(self, i: int) -> np.ndarray:
        """Fuel of transition ``i`` while it is under way (MW_th): for its output, and its own spread over its snapshots."""
        m = self.plan.moves[i]
        return self.keep * m["outputFuelMw"] + m["fuelMwhTh"] / (max(self.T[i], 1) * self.hours)

    def build(self) -> Any:
        """Output, fuel, ramps and the balance of the bus; returns what goes into the objective."""
        plan, cap = self.plan, self.plan.capacity
        out, fuel, cost = [-1.0 * self.g], [-1.0 * self.p], []
        out_known, fuel_known = np.zeros(self.size), np.zeros(self.size)
        top = np.minimum(self.a, 1.0) if plan.found["basis"] == "plant" else self.a
        vom = self.mc / self.eff
        for k, mode in enumerate(plan.modes):
            z, P = self.z[k], self.P[k]
            high = mode["maxMw"] * (self.a if plan.found["basis"] == "configuration" else np.ones(self.size))
            self.row(1.0 * P - z * self.arr(high), "<=", 0.0, f"most_{k + 1}")
            self.row(1.0 * P - z * self.arr(np.minimum(mode["minMw"] * self.keep, high)), ">=", 0.0, f"least_{k + 1}")
            out.append(1.0 * P)
            fuel += [P * mode["incrementalHeatRate"], z * self.arr(mode["noLoadFuelMw"] * self.keep)]
            cost.append(P * self.arr(self.weight * (vom if mode["vom"] is None else mode["vom"])))
        for i, m in enumerate(plan.moves):
            if m["outputMw"]:
                expr, known = self.moving(i, self.keep * m["outputMw"])
                out, out_known = [*out, expr], out_known + known
                of = plan.modes[self.mode_of(m["from"] if m["from"] != OFF else m["to"])]
                cost.append(self.moving(i, self.keep * m["outputMw"] * self.weight * (vom if of["vom"] is None else of["vom"]))[0])
            if m["outputMw"] or m["fuelMwhTh"]:
                expr, known = self.moving(i, self.move_fuel(i))
                fuel, fuel_known = [*fuel, expr], fuel_known + known
            if m["cost"]:
                cost.append(m["cost"] * self.y[i])
        cost.append(self.p * self.arr(-self.weight * self.mc))
        self.row(self.total(out), "=", -out_known, "output")
        self.row(self.total(fuel), "=", -fuel_known, "fuel")
        self.limit = [1.0 * self.g, self.u * self.arr(-top * cap)]
        repair = "Link-maintenance_status"
        if repair in self.m.variables and plan.link in self.m[repair].indexes["name"]:
            share = float(self.n.links.at[plan.link, "maintenance_pu"])
            self.limit.append(self.m[repair].sel(name=plan.link, drop=True) * self.arr(top * cap * share))
        self.row(self.total(self.limit), "<=", 0.0, "available")
        self.ramps()
        return self.total([c.sum() for c in cost])

    def ramps(self) -> None:
        plan, cap = self.plan, self.plan.capacity
        rate = [cap if m["rampMwPerMin"] is None else min(m["rampMwPerMin"] * 60.0 * self.step, cap) for m in plan.modes]
        if min(rate) >= cap:
            return
        now, then = 1.0 * self.g, self.g.to_linexpr().shift(snapshot=1).fillna(0)
        before = (self.g_before or 0.0) * self.first.to_numpy()
        there = np.ones(self.size, dtype=bool)
        there[0] = self.g_before is not None
        a0, m0 = (np.concatenate([[x[self.at[0] - 1] if self.at[0] else x[0]], x[self.at]])[:-1] for x in (self.a_all, self.m_all))
        base = [z * -r for z, r in zip(self.z, rate)]
        known = np.zeros(self.size)
        for i, m in enumerate(plan.moves):
            if m["from"] != OFF and self.T[i]:
                expr, c = self.moving(i, rate[self.mode_of(m["from"])])
                base, known = [*base, -1.0 * expr], known + c
        for up in (True, False):
            free, more = [], known.copy()
            for i, m in enumerate(plan.moves):
                if (m["from"] if up else m["to"]) != OFF:
                    continue
                for lag in {0, self.T[i]}:                              # into the output of the transition, and out of it
                    expr, c = self.past(i, lag, 1)
                    more = more + cap * c
                    if expr is not None:
                        free.append(expr * -cap)
            diff = [now, -1.0 * then] if up else [-1.0 * now, then]
            where = there & ((self.keep <= m0 + _EPS) if up else (self.a >= a0 - _EPS))
            if where.any():
                self.row(self.total([*diff, *base, *free]), "<=", more + (before if up else -before), "ramp_up" if up else "ramp_down", where)

    def hold(self, plan_frames: dict[tuple[str, str], pd.DataFrame]) -> None:
        """Real time: keep the day-ahead configurations wherever the day-ahead stage of this solve holds the plant's on/off state.

        A plant that has already left its plan is not held, because the plan does not say how it gets back.
        """
        name = "day_ahead_state_links"
        if name not in self.m.constraints:
            return
        index = self.m.constraints[name].indexes
        if self.plan.link not in index[next(d for d in index if d != "snapshot")]:
            return
        keep = self.idx.isin(index["snapshot"])
        frames = {attr: f for (component, attr), f in plan_frames.items() if component == "links"}
        if f"{ON}1" not in frames:
            return
        if self.at[0]:
            last = slice(self.at[0] - 1, self.at[0])
            was, planned = read(self.n.links_t, self.plan, last).on, read(frames, self.plan, last).on
            if any(abs(float(a[0]) - float(np.nan_to_num(b[0]))) > 0.5 for a, b in zip(was, planned)):
                return
        planned = read(frames, self.plan, slice(self.at[0], self.at[-1] + 1))
        for what, some, values in (("on", self.z, planned.on), ("switch", self.y, planned.switch)):
            for i, (var, value) in enumerate(zip(some, values), start=1):
                self.row(1.0 * var, "=", np.round(np.nan_to_num(value)) if self.whole else np.nan_to_num(value), f"day_ahead_{what}_{i}", keep)

    # ── reserve ──

    def reserve(self, up: list[tuple[Any, Any]], down: list[tuple[Any, Any]]) -> None:
        """Reserve the plant can hold: ``(product, variable)`` by direction, within the configuration it is in and with none during a transition."""
        for name, given in (("up", up), ("down", down)):
            if not given:
                continue
            held = self.total([1.0 * v for _, v in given])
            power = self.total([1.0 * P for P in self.P])
            if name == "up":
                high = [z * -m["maxMw"] for z, m in zip(self.z, self.plan.modes)]
                self.row(self.total([power, held, *high]), "<=", 0.0, "reserve_up")
                self.row(self.total([*self.limit, held]), "<=", 0.0, "reserve_up_available")
            else:
                low = [z * self.arr(-m["minMw"] * self.keep) for z, m in zip(self.z, self.plan.modes)]
                self.row(self.total([power, -1.0 * held, *low]), ">=", 0.0, "reserve_down")
            for minutes in sorted({p.minutes for p, _ in given if p.minutes is not None}):
                quick = self.total([1.0 * v for p, v in given if p.minutes is not None and p.minutes <= minutes])
                ramp = [z * -(m["maxMw"] if m["rampMwPerMin"] is None else m["rampMwPerMin"] * minutes) for z, m in zip(self.z, self.plan.modes)]
                self.row(self.total([quick, *ramp]), "<=", 0.0, f"reserve_{name}_within_{minutes:g}_min")


# ── all plants of a window ────────────────────────────────────────────────────────────────────────────────────


def _deliver_output(m: Any, plans: list[Plan], out: Any) -> None:
    """Put the output in the place of ``efficiency * p`` in the balance of the electricity bus."""
    from linopy import LinearExpression

    for name in [c for c in m.constraints if str(c).endswith("nodal_balance")]:
        con = m.constraints[name]
        labels, factors = con.vars.copy(), con.coeffs.copy()
        done = False
        for plan in plans:
            if plan.bus not in con.indexes["name"]:
                continue
            here = {"name": plan.bus}
            fuel, power = (v.sel(name=plan.link, drop=True).labels.reindex(snapshot=con.indexes["snapshot"]) for v in (m["Link-p"], out))
            hit = labels.sel(here) == fuel
            if not bool(hit.any()):
                continue
            labels.loc[here] = xr.where(hit, power, labels.sel(here)).transpose(*labels.sel(here).dims)
            factors.loc[here] = xr.where(hit, 1.0, factors.sel(here)).transpose(*factors.sel(here).dims)
            done = True
        if done:
            con.update(lhs=LinearExpression(xr.Dataset({"coeffs": factors, "vars": labels}), m))


def _give_way(m: Any, plans: list[Plan], most: dict[str, float]) -> None:
    """Take PyPSA's own limits on the fuel of these Links out of play: a small configuration, an outage or a transition burns otherwise than ``p_nom`` says."""
    for what in _REPLACED:
        name = f"Link-com-{what}"
        if name not in m.constraints:
            continue
        con = m.constraints[name]
        names = con.indexes["name"]
        free = xr.DataArray([4.0 * most.get(str(x), 0.0) for x in names], coords={"name": names}, dims=["name"])
        con.update(rhs=con.rhs + (-free if what == "p-lower" else free))


def apply_constraints(n: Any, plans: list[Plan], snapshots: Any, notes: list[str], planned: dict[tuple[str, str], pd.DataFrame] | None = None,
                      fuel_prices: dict[str, pd.Series] | None = None) -> dict[str, _Plant]:
    """Add the configurations of ``plans`` to ``n.model`` (inside ``extra_functionality``, once per solve). Returns what was built, by Link.

    ``planned``: the day-ahead results so far in the real-time stage of a run, ``None`` otherwise. ``fuel_prices``: by Link, the fuel price in its
    ``marginal_cost`` (:func:`backend.market.market.fuel.plan.price_on_link`).

    Raises:
        ValueError: the Link no longer has the size its configurations are stated for.
    """
    time_units = use("network_engine.time_units")

    m = n.model
    first_window = len(snapshots) > 0 and snapshots[0] == n.snapshots[0]
    known = set(m["Link-status"].indexes["name"]) if "Link-status" in m.variables else set()
    active = [p for p in plans if p.link in known]
    if first_window:
        for plan in plans:
            if plan not in active:
                notes.append(f"Plant {plan.plant}: this run has no on/off decisions for it, so its configurations are not used. It runs between 0 and "
                             f"{plan.capacity:g} MW at the efficiency of its rated point ({plan.capacity / plan.found['fuelNominalMw']:.4g}).")
    if not active:
        return {}
    for plan in active:
        _check(n, plan)
    idx = m["Link-status"].indexes["snapshot"]
    step, _ = time_units.step_hours(n)
    whole = not bool(getattr(n, "_linearized_uc", False))

    def variable(attr: str, some: list[Plan], binary: bool) -> Any:
        coords = [idx, pd.Index([p.link for p in some], name="name")]
        if binary and whole:
            return m.add_variables(binary=True, coords=coords, name=f"Link-{attr}")
        return m.add_variables(lower=0, **({"upper": 1} if binary else {}), coords=coords, name=f"Link-{attr}")

    made = {OUTPUT: variable(OUTPUT, active, False)}
    for i in range(1, max(len(p.modes) for p in active) + 1):
        some = [p for p in active if len(p.modes) >= i]
        made[f"{ON}{i}"], made[f"{POWER}{i}"] = variable(f"{ON}{i}", some, True), variable(f"{POWER}{i}", some, False)
    for i in range(1, max(len(p.moves) for p in active) + 1):
        made[f"{SWITCH}{i}"] = variable(f"{SWITCH}{i}", [p for p in active if len(p.moves) >= i], True)
    built = {p.link: _Plant(n, p, idx, step, made, (fuel_prices or {}).get(p.link)) for p in active}
    most = {}
    for link, plant in built.items():
        cost = plant.build()
        m.objective.expression = m.objective.expression + cost
        most[link] = plant.plan.found["fuelNominalMw"] * max(1.0, float(plant.a.max())) + sum(float(plant.move_fuel(i).max()) for i in range(len(plant.y)))
        if planned is not None:
            plant.hold(planned)
        if first_window:
            notes.extend(_notes(plant, whole))
    _give_way(m, active, most)
    _deliver_output(m, active, made[OUTPUT])
    return built


def provide_reserve(n: Any, snapshots: Any, asked: list[Any], notes: list[str], *, built: dict[str, _Plant]) -> dict[int, list[Any]]:
    """Reserve of the plants that may hold it, for the reserves module (:data:`backend.market.market.reserves.products.STATE_PROVIDERS`).

    ``asked``: the reserve products of the run. A plant is synchronised in every configuration, so it holds spinning products and others alike.
    """
    plants = [p for p in built.values() if p.plan.found["reserve"]]
    if not plants:
        return {}
    coords = [plants[0].idx, pd.Index([p.plan.link for p in plants], name="name")]
    held = {p.index: n.model.add_variables(lower=0, coords=coords, name=f"Link-{p.attr}{PLANTS}") for p in asked}
    for plant in plants:
        given = [(p, held[p.index].sel(name=plant.plan.link, drop=True)) for p in asked]
        plant.reserve([x for x in given if x[0].up], [x for x in given if not x[0].up])
    notes.append(f"Operating reserve may be held by {', '.join(p.plan.plant for p in plants)}, within the range of the configuration each is in.")
    return {i: [v] for i, v in held.items()}


def _notes(plant: _Plant, whole: bool) -> list[str]:
    plan, step = plant.plan, plant.step
    start = f"it is in {plan.start} before the start" if plan.start else "where it is before the start is free"
    out = [f"Plant {plan.plant}: {len(plan.modes)} configurations and {len(plan.moves)} transitions, at most one configuration at a time; {start}."
           + ("" if whole else " The on/off decisions of this run are relaxed, so shares of configurations can be on together: costs are a lower bound.")]
    rounded = [f"{what} {h:g} h -> {steps(h, step) * step:g} h" for what, h in (
        *((f"time of {m['from']} -> {m['to']}", m["hours"]) for m in plan.moves), *((f"minimum time in {m['name']}", m["minUpHours"]) for m in plan.modes),
        *((f"minimum time away from {m['name']}", m["minDownHours"]) for m in plan.modes)) if h and abs(h / step - round(h / step)) > 1e-6]
    if rounded:
        out.append(f"Plant {plan.plant}: rounded up to whole snapshots of {step:g} h: {', '.join(rounded)}.")
    by = {m["name"]: m for m in plan.modes}
    reach = {name: np.inf if m["rampMwPerMin"] is None else m["rampMwPerMin"] * 60.0 * step for name, m in by.items()}
    never = []
    for m in plan.moves:
        if OFF in (m["from"], m["to"]):
            continue
        a, b, timed = by[m["from"]], by[m["to"]], steps(m["hours"], step) > 0
        gap = max(b["minMw"] - (m["outputMw"] if timed else a["maxMw"]), (m["outputMw"] if timed else a["minMw"]) - b["maxMw"])
        if gap > reach[b["name"]] + _EPS or (timed and a["minMw"] - m["outputMw"] > reach[a["name"]] + _EPS):
            never.append(f"{m['from']} -> {m['to']}")
    if never:
        out.append(f"Plant {plan.plant}: {', '.join(never)} cannot happen in snapshots of {step:g} h, because the output would have to change by more than the ramp allows. "
                   "Raise the ramp, state an output during the transition between the two, or give it a time.")
    return out


# ── after the solve ───────────────────────────────────────────────────────────────────────────────────────────


def restore_output(n: Any, plans: list[Plan], rows: slice = slice(None)) -> None:
    """Write the output into ``links_t.p1``, where PyPSA put ``efficiency * p0``, and correct the balance of the bus. Doing it again changes nothing.

    PyPSA's ``start_up`` is only bounded from below, and here a start costs nothing there, so the solver may set it at will. It gets the starts that happened.
    """
    links, buses = n.components.links.dynamic, n.components.buses.dynamic
    if OUTPUT not in links:
        return
    for plan in plans:
        if plan.link not in links[OUTPUT] or plan.link not in links["p1"]:
            continue
        at = links["p1"].columns.get_loc(plan.link)
        now, old = -links[OUTPUT][plan.link].to_numpy(dtype=float)[rows], links["p1"].iloc[rows, at].to_numpy(dtype=float)
        links["p1"].iloc[rows, at] = now
        starts = [f"{SWITCH}{i}" for i, m in enumerate(plan.moves, start=1) if m["from"] == OFF]
        if plan.link in links["start_up"]:
            at = links["start_up"].columns.get_loc(plan.link)
            links["start_up"].iloc[rows, at] = sum(links[a][plan.link].to_numpy(dtype=float)[rows] for a in starts if plan.link in links.get(a, ()))
        if plan.bus in buses["p"]:
            at = buses["p"].columns.get_loc(plan.bus)
            buses["p"].iloc[rows, at] = buses["p"].iloc[rows, at].to_numpy(dtype=float) - (now - old)


def costs(n: Any, plans: list[Plan], fuel_prices: dict[str, pd.Series] | None = None) -> dict[str, float]:
    """What the solved run paid beside ``marginal_cost * p0`` (currency): ``{"transitions": .., "vom": ..}``; see the cost equation of the module."""
    time_units = use("network_engine.time_units")

    links = n.links_t
    out = {"transitions": 0.0, "vom": 0.0}
    if OUTPUT not in links:
        return out
    step, _ = time_units.step_hours(n)
    weight = n.snapshot_weightings["objective"].to_numpy(dtype=float)
    for plan in plans:
        if plan.link not in links[OUTPUT]:
            continue
        s = read(links, plan, slice(None))
        mc = _without_fuel(n, plan.link, (fuel_prices or {}).get(plan.link))
        vom = mc / float(n.links.at[plan.link, "efficiency"])
        price = {m["name"]: vom if m["vom"] is None else np.full(len(vom), m["vom"]) for m in plan.modes}
        paid = sum(price[m["name"]] * P for m, P in zip(plan.modes, s.power))
        keep = left_of_minimum(n, plan.link)
        for m, y in zip(plan.moves, s.switch):
            if m["outputMw"]:
                paid = paid + price[m["from"] if m["from"] != OFF else m["to"]] * keep * m["outputMw"] * under_way(y, steps(m["hours"], step))
        out["vom"] += float((weight * (paid - mc * links["p0"][plan.link].to_numpy(dtype=float))).sum())
        out["transitions"] += float(sum(m["cost"] * y.sum() for m, y in zip(plan.moves, s.switch)))
    return out


def state_at(n: Any, plans: list[Plan], start: int) -> dict[str, str]:
    """Where each plant is at snapshot ``start``: its configuration, or the one that a transition under way leads to. For a run that goes on from there."""
    if not start or OUTPUT not in n.links_t:
        return {}
    out = {}
    for plan in plans:
        s = read(n.links_t, plan, slice(0, start))
        on = [m["name"] for m, z in zip(plan.modes, s.on) if z[-1] > 0.5]
        if on:
            out[plan.plant] = on[0]
        elif float(n.links_t["status"][plan.link].iloc[start - 1]) < 0.5:
            out[plan.plant] = OFF
        else:
            last = max(range(len(plan.moves)), key=lambda i: int(np.max(np.nonzero(s.switch[i] > 0.5)[0], initial=-1)))
            out[plan.plant] = plan.moves[last]["to"]
    return out
