"""Auction clearing: accept the offers and demand bids that give the largest welfare, then find the prices.

One call of :func:`clear` clears the hours of one auction together (for example one day). It knows nothing about PyPSA or sheets:
:mod:`.auction` builds its inputs and settles its result.

Algorithm:
    $$ \\max \\; \\sum_{t} w_t \\Big( \\sum_d v_d\\, d_{d,t} + V \\sum_z (L_{z,t} - s_{z,t}) - \\sum_k b_{k,t}\\, q_{k,t}
       - \\sum_b p_b Q_b\\, r_b \\Big) - \\sum_{g,t} (S_g\\, y_{g,t} + D_g\\, x_{g,t} + w_t N_g\\, u_{g,t}) $$
    ASCII: max sum_t w (wtp*d + VOLL*(L - s) - bid*q - blockprice*Q*r) - start-up - shut-down - stand-by cost
    subject to, per zone and hour: accepted supply + imports + shed = firm load + accepted elastic demand + exports.
    Symbols and units: docs/ALGORITHM.md, "Auction clearing".

Accepting a block and running a unit are yes/no decisions, so the first problem has no prices. The decisions are fixed, and the prices are taken
from the set of all prices that agree with the accepted quantities (complementary slackness), in this order: smallest loss of accepted blocks,
then closest to the dearest accepted offer of the zone, and the lower price on a tie. That is the price of the merit-order stack when there
are no blocks and no zones.

Another product (reserves) needs its own columns next to ``unit_output`` (one output column per unit and hour, on request) and its own balance
rows; ``_Problem`` and the price step do not depend on what the rows mean.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

import highspy
import numpy as np
import scipy.sparse as sp

_log = logging.getLogger("pypsa.solver")
_INF = highspy.kHighsInf
_TOL = 1e-6  # relative tolerance for "at its limit"


class AuctionError(ValueError):
    """The auction cannot be cleared; the text says why."""


@dataclass
class Block:
    """An offer over several hours at one price (currency/MWh) and quantity (MW), accepted for at least ``min_accept`` of it or not at all."""

    name: str
    unit: int
    hours: np.ndarray  # positions of its snapshots
    price: float
    quantity: float
    min_accept: float = 1.0
    parent: int | None = None  # position of the block it depends on
    group: str = ""  # at most one block of a group is accepted


@dataclass
class Edge:
    """A connection: ``flow`` MW leave ``start`` and ``flow * share`` arrive at each end. ``reactance``: it follows the voltage angles."""

    name: str
    start: int
    ends: list[tuple[int, np.ndarray]]  # (zone, efficiency per snapshot)
    low: np.ndarray
    high: np.ndarray
    cost: np.ndarray | None = None
    reactance: float | None = None


@dataclass
class Commitment:
    """Start-up cost, minimum output and minimum times of one unit (currency per start / stop, currency/h, MW, snapshots)."""

    unit: int
    minimum: np.ndarray
    start_cost: float = 0.0
    stop_cost: float = 0.0
    standby_cost: float = 0.0
    min_up: int = 0
    min_down: int = 0
    on: bool = True  # before the first snapshot, and for how many snapshots
    since: int = 1


@dataclass
class Ramp:
    """Most a unit may change between two snapshots (MW; nan = no limit). ``before``: its output before the first snapshot, None = unknown."""

    unit: int
    up: np.ndarray
    down: np.ndarray
    start: float = np.nan
    stop: float = np.nan
    before: float | None = None


@dataclass
class Storage:
    """A storage unit cleared at zero offer price; ``level`` is the energy (MWh) left for the first snapshot."""

    name: str
    zone: int
    charge: np.ndarray  # most, MW
    discharge: np.ndarray
    energy: float  # MWh
    eta_store: float
    eta_dispatch: float
    standing_loss: float
    inflow: np.ndarray
    cost: np.ndarray
    level: float = 0.0
    cyclic: bool = False


@dataclass
class Auction:
    """The offers and limits of the hours cleared together. T snapshots, Z zones, G units."""

    weights: np.ndarray  # (T,) hours a snapshot stands for
    energy_hours: np.ndarray  # (T,) hours between storage levels
    load: np.ndarray  # (T, Z) firm demand, MW
    voll: float
    unit_zone: np.ndarray  # (G,)
    available: np.ndarray  # (T, G) MW
    offer_unit: np.ndarray  # (K,) one entry per step and snapshot
    offer_hour: np.ndarray
    offer_price: np.ndarray  # currency/MWh
    offer_mw: np.ndarray
    demand_zone: np.ndarray  # (D,) elastic demand steps
    demand_hour: np.ndarray
    demand_price: np.ndarray
    demand_mw: np.ndarray
    blocks: list[Block] = field(default_factory=list)
    edges: list[Edge] = field(default_factory=list)
    commitments: list[Commitment] = field(default_factory=list)
    ramps: list[Ramp] = field(default_factory=list)
    storages: list[Storage] = field(default_factory=list)
    must_run: np.ndarray | None = None  # (T, G) MW, units without commitment


@dataclass
class Cleared:
    price: np.ndarray  # (T, Z) currency/MWh
    offer: np.ndarray  # (K,) MW accepted
    demand: np.ndarray  # (D,) MW accepted
    shed: np.ndarray  # (T, Z) MW
    block: np.ndarray  # (B,) accepted share
    flow: np.ndarray  # (T, E) MW leaving the start
    charge: np.ndarray  # (T, S) MW
    discharge: np.ndarray
    level: np.ndarray  # MWh
    status: np.ndarray  # (T, len(commitments)) 0 / 1
    welfare: float  # currency; firm load valued at VOLL
    gap: float  # largest relative gap of the yes/no problems
    solves: int = 1  # yes/no problems solved
    dropped: list[int] = field(default_factory=list)  # blocks rejected because they would lose


class _Problem:
    """min c x, lo <= x <= hi, row_lo <= A x <= row_hi, collected piece by piece."""

    def __init__(self) -> None:
        self.cost: list[np.ndarray] = []
        self.lo: list[np.ndarray] = []
        self.hi: list[np.ndarray] = []
        self.whole: list[np.ndarray] = []
        self.row_lo: list[np.ndarray] = []
        self.row_hi: list[np.ndarray] = []
        self.entries: list[tuple[np.ndarray, np.ndarray, np.ndarray]] = []
        self.n = self.m = 0

    def cols(self, n: int, cost: Any = 0.0, lo: Any = 0.0, hi: Any = _INF, whole: bool = False) -> np.ndarray:
        for store, value in ((self.cost, cost), (self.lo, lo), (self.hi, hi)):
            store.append(np.broadcast_to(np.asarray(value, dtype=float), (n,)))
        self.whole.append(np.full(n, whole))
        self.n += n
        return np.arange(self.n - n, self.n)

    def rows(self, n: int, lo: Any = -_INF, hi: Any = _INF) -> np.ndarray:
        for store, value in ((self.row_lo, lo), (self.row_hi, hi)):
            store.append(np.broadcast_to(np.asarray(value, dtype=float), (n,)))
        self.m += n
        return np.arange(self.m - n, self.m)

    def add(self, row: Any, col: Any, value: Any = 1.0) -> None:
        r, c, v = np.broadcast_arrays(np.asarray(row), np.asarray(col), np.asarray(value, dtype=float))
        self.entries.append((r.ravel(), c.ravel(), v.ravel()))

    def matrix(self) -> sp.csc_matrix:
        if not self.entries:
            return sp.csc_matrix((self.m, self.n))
        r, c, v = (np.concatenate(x) for x in zip(*self.entries, strict=True))
        out = sp.csc_matrix((v, (r, c)), shape=(self.m, self.n))
        out.sum_duplicates()
        return out

    def arrays(self) -> tuple[np.ndarray, ...]:
        def join(parts: list[np.ndarray], kind: type) -> np.ndarray:
            return np.concatenate(parts).astype(kind) if parts else np.zeros(0, kind)

        return (join(self.cost, float), join(self.lo, float), join(self.hi, float), join(self.whole, bool),
                join(self.row_lo, float), join(self.row_hi, float))


def _solve(cost: np.ndarray, lo: np.ndarray, hi: np.ndarray, a: sp.csc_matrix, row_lo: np.ndarray, row_hi: np.ndarray,
           whole: np.ndarray | None = None, gap: float = 0.0) -> tuple[str, np.ndarray, np.ndarray, float]:
    """``(status, x, row duals, relative gap)``."""
    lp = highspy.HighsLp()
    lp.num_col_, lp.num_row_ = len(cost), len(row_lo)
    lp.col_cost_, lp.col_lower_, lp.col_upper_ = cost, lo, hi
    lp.row_lower_, lp.row_upper_ = row_lo, row_hi
    lp.a_matrix_.format_ = highspy.MatrixFormat.kColwise
    lp.a_matrix_.start_, lp.a_matrix_.index_, lp.a_matrix_.value_ = a.indptr, a.indices, a.data
    integers = whole is not None and bool(whole.any())
    if integers:
        lp.integrality_ = [highspy.HighsVarType.kInteger if w else highspy.HighsVarType.kContinuous for w in whole]
    h = highspy.Highs()
    h.setOptionValue("output_flag", False)
    if integers:
        h.setOptionValue("mip_rel_gap", gap)
    h.passModel(lp)
    h.run()
    status = h.getModelStatus()
    if status in (highspy.HighsModelStatus.kUnboundedOrInfeasible, highspy.HighsModelStatus.kUnknown):
        h.setOptionValue("presolve", "off")
        h.run()
        status = h.getModelStatus()
    if status != highspy.HighsModelStatus.kOptimal:
        return h.modelStatusToString(status), np.zeros(0), np.zeros(0), 0.0
    found = h.getSolution()
    left = float(h.getInfo().mip_gap) if integers else 0.0
    return "optimal", np.asarray(found.col_value), np.asarray(found.row_dual), left if np.isfinite(left) else 0.0


@dataclass
class _Columns:
    """Where each part of the auction sits in the problem."""

    balance: np.ndarray  # (T, Z) rows
    offer: np.ndarray
    demand: np.ndarray
    shed: np.ndarray  # (T, Z)
    take: np.ndarray  # (B,) yes/no
    share: np.ndarray  # (B,) accepted share (the same column for all-or-nothing blocks)
    flow: np.ndarray  # (T, E)
    charge: np.ndarray
    discharge: np.ndarray
    level: np.ndarray
    status: np.ndarray


def _build(a: Auction) -> tuple[_Problem, _Columns]:
    p = _Problem()
    T, Z = a.load.shape
    w = a.weights
    balance = p.rows(T * Z, a.load.ravel(), a.load.ravel()).reshape(T, Z)

    offer = p.cols(len(a.offer_mw), w[a.offer_hour] * a.offer_price, 0.0, a.offer_mw)
    p.add(balance[a.offer_hour, a.unit_zone[a.offer_unit]], offer)
    demand = p.cols(len(a.demand_mw), -w[a.demand_hour] * a.demand_price, 0.0, a.demand_mw)
    p.add(balance[a.demand_hour, a.demand_zone], demand, -1.0)
    shed = p.cols(T * Z, np.repeat(w * a.voll, Z), 0.0, np.clip(a.load, 0.0, None).ravel()).reshape(T, Z)
    p.add(balance, shed)
    surplus = np.clip(-a.load, 0.0, None)  # fixed supply above the demand of a zone (storage on a rule, a negative load) may be left unused
    if surplus.any():
        p.add(balance, p.cols(T * Z, 0.0, 0.0, surplus.ravel()).reshape(T, Z), -1.0)

    # Blocks.
    take, share = np.zeros(len(a.blocks), int), np.zeros(len(a.blocks), int)
    for i, b in enumerate(a.blocks):
        hours = b.hours
        cost = float((w[hours] * b.price * b.quantity).sum())
        possible = bool((a.available[hours, b.unit] >= b.quantity * b.min_accept - _TOL).all())
        whole = b.min_accept >= 1.0
        take[i] = p.cols(1, cost if whole else 0.0, 0.0, 1.0 if possible else 0.0, whole=True)[0]
        share[i] = take[i]
        if not whole:
            share[i] = p.cols(1, cost, 0.0, 1.0)[0]
            r = p.rows(2, [-_INF, 0.0], [0.0, _INF])
            p.add(r, [share[i]] * 2)
            p.add(r, [take[i]] * 2, [-1.0, -b.min_accept])
        p.add(balance[hours, a.unit_zone[b.unit]], share[i], b.quantity)
    groups: dict[str, list[int]] = {}
    for i, b in enumerate(a.blocks):
        if b.parent is not None:
            p.add(p.rows(1, hi=0.0)[0], [share[i], share[b.parent]], [1.0, -1.0])
        if b.group:
            groups.setdefault(b.group, []).append(i)
    for members in groups.values():
        p.add(p.rows(1, hi=1.0)[0], take[members])

    status = np.zeros((T, len(a.commitments)), int)
    _units(p, a, offer, share, status)
    flow = _network(p, a, balance)
    charge, discharge, level = _storage(p, a, balance)
    return p, _Columns(balance, offer, demand, shed, take, share, flow, charge, discharge, level, status)


def _units(p: _Problem, a: Auction, offer: np.ndarray, share: np.ndarray, status: np.ndarray) -> None:
    """Capacity, commitment and ramps. A unit that needs one of them gets a column for its output per snapshot."""
    T, G = a.available.shape
    offered, steps = np.zeros((T, G)), np.zeros((T, G), int)
    np.add.at(offered, (a.offer_hour, a.offer_unit), a.offer_mw)
    np.add.at(steps, (a.offer_hour, a.offer_unit), 1)
    for b in a.blocks:
        offered[b.hours, b.unit] += b.quantity
        steps[b.hours, b.unit] += 1
    low = np.zeros((T, G)) if a.must_run is None else a.must_run
    needed = (offered > a.available + 1e-9) | (low > 0.0)
    for x in [*a.commitments, *a.ramps]:
        needed[:, x.unit] = True
    where = np.argwhere(needed)
    unit_output = np.full((T, G), -1)
    if len(where):
        t, g = where.T
        unit_output[t, g] = p.cols(len(where), 0.0, low[t, g], np.maximum(a.available[t, g], 0.0))
        row = np.full((T, G), -1)
        row[t, g] = p.rows(len(where), 0.0, 0.0)
        p.add(row[t, g], unit_output[t, g], -1.0)
        mine = needed[a.offer_hour, a.offer_unit]
        p.add(row[a.offer_hour[mine], a.offer_unit[mine]], offer[mine])
        for i, b in enumerate(a.blocks):
            r = row[b.hours, b.unit]
            p.add(r[r >= 0], share[i], b.quantity)

    running: dict[int, tuple[np.ndarray, float]] = {}
    for j, c in enumerate(a.commitments):
        g, before = c.unit, float(c.on)
        hold = max(0, (c.min_up if c.on else c.min_down) - c.since)
        lo, hi = np.zeros(T), np.ones(T)
        (lo if c.on else hi)[: min(hold, T)] = before
        u = p.cols(T, a.weights * c.standby_cost, lo, hi, whole=True)
        start, stop = p.cols(T, c.start_cost, 0.0, 1.0), p.cols(T, c.stop_cost, 0.0, 1.0)
        status[:, j] = u
        change = p.rows(T, [before] + [0.0] * (T - 1), [before] + [0.0] * (T - 1))
        p.add(change, u)
        p.add(change[1:], u[:-1], -1.0)
        p.add(change, start, -1.0)
        p.add(change, stop)
        for need, moved, sign, limit in ((c.min_up, start, -1.0, 0.0), (c.min_down, stop, 1.0, 1.0)):
            if need > 1:
                r = p.rows(T, hi=limit)
                p.add(r, u, sign)
                for back in range(min(need, T)):
                    p.add(r[back:], moved[: T - back])
        out = unit_output[:, g]
        r = p.rows(T, hi=0.0)
        p.add(r, out)
        p.add(r, u, -np.maximum(a.available[:, g], 0.0))
        r = p.rows(T, lo=0.0)
        p.add(r, out)
        p.add(r, u, -c.minimum)
        running[g] = (u, before)

    for m in a.ramps:
        out, committed = unit_output[:, m.unit], running.get(m.unit)
        full = np.maximum(a.available[:, m.unit].max(initial=0.0), 0.0)
        first = 0 if m.before is not None else 1
        for limit, at_switch, sign in ((m.up, m.start, 1.0), (m.down, m.stop, -1.0)):
            if np.isnan(limit).all() and (np.isnan(at_switch) or committed is None):
                continue
            step = np.where(np.isnan(limit), full, limit)
            switch = full if np.isnan(at_switch) else at_switch
            for t in range(first, T):
                bound = sign * (m.before or 0.0) if t == 0 else 0.0
                cols, values = [out[t]], [sign]
                if t:
                    cols.append(out[t - 1])
                    values.append(-sign)
                if committed is None:
                    bound += step[t]
                else:
                    # up: step*u[t-1] + switch*(u[t]-u[t-1]);  down: step*u[t] + switch*(u[t-1]-u[t])
                    u, before = committed
                    now, then = (switch, step[t] - switch) if sign > 0 else (step[t] - switch, switch)
                    cols.append(u[t])
                    values.append(-now)
                    if t:
                        cols.append(u[t - 1])
                        values.append(-then)
                    else:
                        bound += then * before
                p.add(p.rows(1, hi=bound)[0], cols, values)


def _network(p: _Problem, a: Auction, balance: np.ndarray) -> np.ndarray:
    T, Z = a.load.shape
    flow = np.zeros((T, len(a.edges)), int)
    reactances = [e.reactance for e in a.edges if e.reactance]
    scale = float(np.mean(reactances)) if reactances else 1.0  # keeps the numbers of the angle rows near 1
    angle = p.cols(T * Z, 0.0, -_INF, _INF).reshape(T, Z) if reactances else None
    for i, e in enumerate(a.edges):
        flow[:, i] = p.cols(T, 0.0 if e.cost is None else a.weights * e.cost, e.low, e.high)
        p.add(balance[:, e.start], flow[:, i], -1.0)
        for zone, efficiency in e.ends:
            p.add(balance[:, zone], flow[:, i], efficiency)
        if e.reactance is not None and angle is not None:
            r = p.rows(T, 0.0, 0.0)
            p.add(r, flow[:, i], e.reactance / scale)
            p.add(r, angle[:, e.start], -1.0)
            p.add(r, angle[:, e.ends[0][0]], 1.0)
    return flow


def _storage(p: _Problem, a: Auction, balance: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    T = len(a.weights)
    charge, discharge, level = (np.zeros((T, len(a.storages)), int) for _ in range(3))
    for i, s in enumerate(a.storages):
        h = a.energy_hours
        charge[:, i] = p.cols(T, 0.0, 0.0, s.charge)
        discharge[:, i] = p.cols(T, a.weights * s.cost, 0.0, s.discharge)
        level[:, i] = p.cols(T, 0.0, 0.0, s.energy)
        p.add(balance[:, s.zone], charge[:, i], -1.0)
        p.add(balance[:, s.zone], discharge[:, i])
        keep = (1.0 - s.standing_loss) ** h
        gain = h * s.inflow
        gain[0] += 0.0 if s.cyclic else s.level
        r = p.rows(T, gain, gain)
        p.add(r, level[:, i])
        p.add(r[1:], level[:-1, i], -keep[1:])
        if s.cyclic:
            p.add(r[0], level[-1, i], -keep[0])
        p.add(r, charge[:, i], -s.eta_store * h)
        p.add(r, discharge[:, i], h / s.eta_dispatch)
        if (s.inflow > 0).any():
            p.add(r, p.cols(T, 0.0, 0.0, np.maximum(s.inflow, 0.0)), h)
    return charge, discharge, level


def families(parents: list[int | None]) -> list[list[int]]:
    """Per block: itself and every block that depends on it, directly or through another."""
    out: list[list[int]] = [[] for _ in parents]
    for i in range(len(parents)):
        up: int | None = i
        while up is not None:
            out[up].append(i)
            up = parents[up]
    return out


def block_surplus(a: Auction, price: np.ndarray, share: np.ndarray) -> np.ndarray:
    """What each block earns above its offer at the prices (currency): sum_t w * r * Q * (price - offer)."""
    return np.array([float((a.weights[b.hours] * share[i] * b.quantity * (price[b.hours, a.unit_zone[b.unit]] - b.price)).sum())
                     for i, b in enumerate(a.blocks)])


def _loss_tolerance(a: Auction, b: Block) -> float:
    return 1e-6 * max(1.0, float((a.weights[b.hours] * b.quantity).sum()) * max(1.0, abs(b.price)))


def losing_blocks(a: Auction, price: np.ndarray, share: np.ndarray) -> dict[int, float]:
    """Accepted blocks that lose at the prices -> their loss. The surplus of accepted dependent blocks counts for the block they depend on."""
    surplus = block_surplus(a, price, share)
    out = {}
    for i, family in enumerate(families([b.parent for b in a.blocks])):
        if share[i] > _TOL and (loss := -float(surplus[family].sum())) > _loss_tolerance(a, a.blocks[i]):
            out[i] = loss
    return out


def _prices(a: Auction, cols: _Columns, x: np.ndarray, duals: np.ndarray, problem: tuple[np.ndarray, ...], matrix: sp.csc_matrix) -> np.ndarray:
    """Choose prices among all that agree with the accepted quantities ``x`` (see the module text). (T, Z) currency/MWh."""
    cost, lo, hi, _, row_lo, row_hi = problem
    T, Z = a.load.shape

    def interval(value: np.ndarray, low: np.ndarray, high: np.ndarray, target: Any) -> tuple[np.ndarray, np.ndarray]:
        """Where the dual quantity may be: up to ``target`` at the lower limit, from it at the upper one, equal in between, free at both."""
        near = _TOL * np.maximum(1.0, np.abs(value))
        return np.where(value <= low + near, -_INF, target), np.where(value >= high - near, _INF, target)

    # Columns: A'y <= c at the lower limit, >= c at the upper limit. Rows: y >= 0 at the lower limit, <= 0 at the upper one.
    col_lower, col_upper = interval(x, lo, hi, cost)
    at_low, at_high = interval(np.asarray(matrix @ x).ravel(), row_lo, row_hi, 0.0)
    y_lo, y_hi = -at_high, -at_low

    # Highest accepted offer per zone and snapshot; a block only where nothing else was accepted, the cheapest offer where nothing was.
    ref = np.full((T, Z), -np.inf)
    accepted = x[cols.offer] > _TOL
    np.maximum.at(ref, (a.offer_hour[accepted], a.unit_zone[a.offer_unit[accepted]]), a.offer_price[accepted])
    shed = x[cols.shed] > _TOL * np.maximum(1.0, a.load)
    ref[shed] = a.voll
    only_blocks = np.full((T, Z), -np.inf)
    for i, b in enumerate(a.blocks):
        if x[cols.share[i]] > _TOL:
            z = a.unit_zone[b.unit]
            only_blocks[b.hours, z] = np.maximum(only_blocks[b.hours, z], b.price)
    ref = np.where(np.isfinite(ref), ref, only_blocks)
    strong = np.isfinite(ref)
    cheapest = np.full((T, Z), np.inf)
    np.minimum.at(cheapest, (a.offer_hour, a.unit_zone[a.offer_unit]), a.offer_price)
    ref = np.where(strong, ref, np.where(np.isfinite(cheapest), cheapest, 0.0))
    pull = np.where(strong, 1.0, 0.01 / Z)

    q = _Problem()
    y = q.cols(len(row_lo), 0.0, y_lo, y_hi)
    rows = q.rows(len(cost), col_lower, col_upper)
    back = matrix.T.tocoo()
    q.add(rows[back.row], y[back.col], back.data)
    # y of a balance row = w * price. ref - under + over = price
    under, over = q.cols(T * Z), q.cols(T * Z)
    goal = (a.weights[:, None] * ref).ravel()
    r = q.rows(T * Z, goal, goal)
    q.add(r, y[cols.balance.ravel()])
    q.add(r, under)
    q.add(r, over, -1.0)
    loss_cols = []
    for i, family in enumerate(families([b.parent for b in a.blocks])):
        if x[cols.share[i]] <= _TOL:
            continue
        loss_cols.append(q.cols(1)[0])
        need = sum(float((a.weights[a.blocks[k].hours]).sum()) * a.blocks[k].quantity * a.blocks[k].price * x[cols.share[k]] for k in family)
        row = q.rows(1, lo=need)[0]
        q.add(row, loss_cols[-1])
        for k in family:
            b = a.blocks[k]
            q.add(row, y[cols.balance[b.hours, a.unit_zone[b.unit]]], b.quantity * x[cols.share[k]])
    m = q.matrix()
    c, lower, upper, _, rl, ru = q.arrays()
    if loss_cols:
        c[loss_cols] = 1.0
        status, found, _, _ = _solve(c, lower, upper, m, rl, ru)
        if status == "optimal":
            least = found[loss_cols]
            total = float(least.sum())
            row = sp.csc_matrix((np.ones(len(loss_cols)), (np.zeros(len(loss_cols), int), loss_cols)), shape=(1, q.n))
            m, rl, ru = sp.vstack([m, row]).tocsc(), np.append(rl, -_INF), np.append(ru, total + 1e-7 * max(1.0, total))
        c[loss_cols] = 0.0
    c[under], c[over] = pull.ravel(), 1.01 * pull.ravel()
    status, found, _, _ = _solve(c, lower, upper, m, rl, ru)
    if status != "optimal":  # rounding left the set of prices empty: the solver's own duals are one valid set
        _log.warning("auction prices: %s, using the duals of the fixed problem", status)
        found = duals
    return found[cols.balance] / a.weights[:, None]


def clear(a: Auction, *, gap: float = 0.0, on_loss: str = "mark") -> Cleared:
    """Clear one auction.

    Args:
        a: offers and limits.
        gap: relative gap at which the yes/no problem may stop.
        on_loss: what to do when an accepted block loses at every price that agrees with the result: ``mark`` keeps it, ``drop`` rejects the
            block with the largest loss and clears again, ``exact`` excludes this combination of blocks and takes the next best one.

    Raises:
        AuctionError: nothing can satisfy the limits (units that must run produce more than can be used).
    """
    p, cols = _build(a)
    cost, lo, hi, whole, row_lo, row_hi = p.arrays()
    matrix = p.matrix()
    dropped: list[int] = []
    solves, worst_gap = 0, 0.0
    while True:
        status, fixed, duals, left = _solve(cost, lo, hi, matrix, row_lo, row_hi, whole, gap)
        solves, worst_gap = solves + 1, max(worst_gap, left)
        if status != "optimal":
            raise AuctionError("The auction cannot be cleared: units that must run (minimum output, minimum up time, ramps) produce more than the demand and "
                               f"the connections can take, or they need more than they offer ({status}).")
        lo1, hi1 = lo.copy(), hi.copy()
        lo1[whole] = hi1[whole] = np.round(fixed[whole])
        if whole.any():
            again, fixed, duals, _ = _solve(cost, lo1, hi1, matrix, row_lo, row_hi)
            if again != "optimal":
                raise AuctionError(f"The auction prices could not be computed: the problem with fixed decisions is {again}.")
        price = _prices(a, cols, fixed, duals, (cost, lo1, hi1, whole, row_lo, row_hi), matrix)
        share = fixed[cols.share] if len(a.blocks) else np.zeros(0)
        losing = losing_blocks(a, price, share) if on_loss != "mark" else {}
        if not losing:
            break
        if on_loss == "drop":
            worst = max(losing, key=lambda i: losing[i])
            hi[cols.take[worst]] = 0.0
            dropped.append(worst)
        else:
            taken = np.round(fixed[cols.take])
            row = sp.csc_matrix((1.0 - 2.0 * taken, (np.zeros(len(taken), int), cols.take)), shape=(1, len(cost)))
            matrix = sp.vstack([matrix, row]).tocsc()
            row_lo, row_hi = np.append(row_lo, 1.0 - taken.sum()), np.append(row_hi, _INF)
    T = len(a.weights)
    welfare = float((a.weights[:, None] * np.clip(a.load, 0.0, None)).sum()) * a.voll - float(cost @ fixed)
    return Cleared(
        price=price, offer=fixed[cols.offer], demand=fixed[cols.demand], shed=fixed[cols.shed], block=share,
        flow=fixed[cols.flow] if a.edges else np.zeros((T, 0)),
        charge=fixed[cols.charge] if a.storages else np.zeros((T, 0)),
        discharge=fixed[cols.discharge] if a.storages else np.zeros((T, 0)),
        level=fixed[cols.level] if a.storages else np.zeros((T, 0)),
        status=np.round(fixed[cols.status]) if a.commitments else np.zeros((T, 0)),
        welfare=welfare, gap=worst_gap, solves=solves, dropped=dropped,
    )
