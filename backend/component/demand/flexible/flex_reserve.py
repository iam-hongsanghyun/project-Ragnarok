r"""Operating reserve from flexible demand: what each resource can draw less (up) or more (down) on call, and still do its work.

The reserves module asks for it by product (:data:`backend.market.market.reserves.products.STATE_PROVIDERS`); a product counts flexible demand only
with ``includeFlexDemand``. The rows here bind the reserve to the schedule of the same solve, so no result can promise power that the work needs.

Algorithm:
    One call at a time: product :math:`k` is called at the start of snapshot :math:`t`, lasts :math:`h_k` hours, and covers the snapshots
    :math:`t \dots t+m_k`. All products of one direction may be called together. :math:`R_{k,t}` is what the draw :math:`g` of one load or of one
    ``serve`` resource gives, :math:`S_{k,t}` the part that is energy moved in time, :math:`X_{n,k,t}` the part from the reduction :math:`n`:

    $$ R_{k,t} = \sum_i r_{k,i,t} / f_i = S_{k,t} + \sum_n X_{n,k,t} $$
    ASCII: R[k,t] = sum_i r[k,i,t]/f[i] = S[k,t] + sum_n X[n,k,t]

    **Power**, for every snapshot :math:`s = t+j` that a call covers, at every site and for the draw as a whole:

    $$ \sum_{k \in U:\, j \le m_k} R_{k,t} \le g_s - \underline p_s, \qquad \sum_{k \in D:\, j \le m_k} R_{k,t} \le \overline p_s - g_s $$
    ASCII: up: sum R[k,t] <= g[s] - pmin[s];  down: sum R[k,t] <= pmax[s] - g[s]

    **Energy** (``shift``, ``serve``). :math:`A_s` is the most energy that can be missing after snapshot :math:`s` and still be caught up in time,
    :math:`B_s` the most that can be ahead and still be used up; :math:`\underline e, \overline e` bound the level :math:`e`:

    $$ A_s \le e_s - \underline e_s, \quad A_s \le A_{s+1} + w_{s+1} c^{+}_{s+1}, \quad c^{+}_s \le \overline p_s - g_s, \quad A = 0 \text{ at a deadline or closing} $$
    $$ B_s \le \overline e_s - e_s, \quad B_s \le B_{s+1} + w_{s+1} c^{-}_{s+1}, \quad c^{-}_s \le g_s - \underline p_s $$
    $$ \sum_k \min(h_k, H_{t,j})\, S_{k,t} \le e_{t+j} - \underline e_{t+j}, \qquad \sum_k h_k S_{k,t} \le A_{t+m} $$
    ASCII: A[s] <= e[s] - elo[s];  A[s] <= A[s+1] + w[s+1]*cu[s+1];  cu[s] <= pmax[s] - g[s];  sum_k min(h[k],H[t,j])*S[k,t] <= e[t+j] - elo[t+j];
    sum_k h[k]*S[k,t] <= A[t+m]        (down: the same with B, ehi - e and g - pmin)

    :math:`H_{t,j}`: hours from the start of :math:`t` to the end of :math:`t+j`; :math:`m`: the last snapshot of the longest product that ends before
    the closing. A product that would not end before it is not held then.

    **Reductions**: :math:`\sum X \le \overline r_s - r_s` (up) and :math:`\le r_s - \underline r_s` (down), and up within the energy that the plan
    leaves in the period, :math:`\sum_k h_k X_{k,t} \le Q`, :math:`Q + \sum_s w_s r_s \le E`.

    **Calls** of a reduction. Up is more reduction in a call that lasts through the reserve call, or a call of its own, :math:`z_t \in \{0,1\}`:

    $$ \sum X_{k,t} + r_s \le \overline r_s u_s + \overline r_s z_t, \quad \sum_{s \in N(t)} u_s + |N(t)|\,z_t \le |N(t)|, \quad z_t + \sum_s v_s \le N - n $$
    ASCII: sum X[k,t] + r[s] <= rhi[s]*u[s] + rhi[s]*z[t];  sum_{s in N(t)} u[s] + |N|*z[t] <= |N|;  z[t] + sum v <= Nmax - used

    :math:`N(t)`: the snapshots of the call, the rest before and after it, and its neighbours. Down keeps the call: :math:`\sum X \le r_s - \underline r_s u_s`.

    **Rate of change** :math:`\rho` (MW per snapshot, :math:`\rho^h` MW/h): going into the call, coming out of it, catching up, and going back to the
    schedule each stay within :math:`\rho_s`; products with a response time obey :math:`\sum_{T_k \le T} R_{k,t} \le \rho^h T / 60`.

    Units: r, R, S, X, g, c in MW; e, A, B, Q in MWh; h, H, w in h; T in min; f: MWh drawn per MWh served. Derivation: ``docs/ALGORITHM.md``.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import numpy as np
import pandas as pd
import pypsa
import xarray as xr
from linopy import LinearExpression

from backend.app.hook_registry.table import use

from . import flex_calls
from .flex_windows import PREFIX as MOVES
from .flex_windows import Move, Site, under_name

if TYPE_CHECKING:
    from backend.market.market.reserves.products import Product

OTHERS = use("engine.OTHERS")
time_units = use("network_engine.time_units")

PREFIX = "flex_reserve"
_ROW = "flex_reserve_row"
_EPS = 1e-9

#: One term of a row: a factor and the labels of a variable, one per row; label -1 is no term there.
Term = tuple[Any, np.ndarray]


def chosen(product: Product, moves: list[Move], known: list[str]) -> list[Move]:
    """The resources that may hold ``product``: those with something to do in this run. A name that is not ``known`` raises ``ValueError``."""
    if not product.cfg.get("includeFlexDemand"):
        return []
    can = {m.name: m for m in moves if m.power is not None}
    names = names_of(product.cfg)
    if unknown := [x for x in names if x not in known]:
        raise ValueError(f"{product.name}: flexDemandNames: {', '.join(unknown)} is no shift, reduce or serve resource of the project "
                         f"({', '.join(known) or 'it has none'}). A site holds for the resource it serves.")
    return [can[x] for x in names if x in can] if names else list(can.values())


def names_of(cfg: dict[str, Any]) -> list[str]:
    """``flexDemandNames`` as a list: names separated by commas, none for all."""
    return list(dict.fromkeys(x.strip() for x in str(cfg.get("flexDemandNames") or "").split(",") if x.strip()))


def provide(n: pypsa.Network, snapshots: pd.Index, products: list[Product], notes: list[str], *, moves: list[Move] | Callable[[pypsa.Network], list[Move]],
            known: list[str]) -> dict[int, list[Any]]:
    """Add the reserve of flexible demand to ``n.model``. Returns the variables that hold each product, by its index (MW at the grid).

    ``moves``: the resources that act in this run, or a function that gives them for this solve; ``known``: all names of the project that can hold reserve."""
    moves = moves(n) if callable(moves) else moves
    wanted = {p.index: chosen(p, moves, known) for p in products}
    if not any(wanted.values()):
        if any(p.cfg.get("includeFlexDemand") for p in products):
            notes.append("Operating reserve: no flexible demand in this run can hold it.")
        return {}
    held = _held(n, snapshots, products, wanted)
    at = n.snapshots.get_indexer(snapshots)
    for link in dict.fromkeys(m.link for ms in wanted.values() for m in ms):
        on_link = [m for m in moves if m.link == link and m.power is not None]
        for up in (True, False):
            asked = [p for p in products if p.up == up and any(m.link == link for m in wanted[p.index])]
            if asked:
                _Draw(n, at, link, on_link, up, asked, wanted, held).build()
    for p in products:
        if wanted[p.index]:
            notes.append(f"Operating reserve: {p.name} ({'up' if p.up else 'down'}) may be held by flexible demand: "
                         + ", ".join(m.name for m in wanted[p.index]) + ". Each can still finish its work after a call.")
    return {i: list(found.values()) for i, found in held.items()}


def _held(n: pypsa.Network, snapshots: pd.Index, products: list[Product], wanted: dict[int, list[Move]]) -> dict[int, dict[str, Any]]:
    """The reserve variables by product and component, in the names that PyPSA stores as series: ``Link-r_flex``, ``Generator-r_flex``."""
    out: dict[int, dict[str, Any]] = {}
    for p in products:
        names: dict[str, list[str]] = {"Link": [], "Generator": []}
        for m in wanted[p.index]:
            holders = [("Link", s.link) for s in m.places] if m.places else [m.power]
            for component, name in holders:  # type: ignore[misc]
                if name not in names[component]:
                    names[component].append(name)
        for component, some in names.items():
            if some:
                like = n.model[f"{component}-p"].sel(name=some).labels
                out.setdefault(p.index, {})[component] = n.model.add_variables(lower=0, coords=like.coords, name=f"{component}-{p.attr}{OTHERS}")
    return out


@dataclass
class _Power:
    """A power that a call changes: a draw, a site or a reduction. Labels and arrays run along the axis of the draw."""

    name: str
    labels: np.ndarray
    low: np.ndarray
    high: np.ndarray
    #: MW per snapshot, infinite where free; ``None`` without a rate of change.
    ramp: np.ndarray | None
    #: Power in the snapshot before the axis, from an earlier window.
    before: float | None = None
    #: How far the power may be below ``low`` (labels), when the limit gives way (:func:`.flex_windows._draw_less`).
    under: np.ndarray | None = None


class _Draw:
    """The rows of one draw from the grid (a load or a ``serve`` resource) and one direction, for one window."""

    def __init__(self, n: pypsa.Network, at: np.ndarray, link: str, moves: list[Move], up: bool, products: list[Product],
                 wanted: dict[int, list[Move]], held: dict[int, dict[str, Any]]) -> None:
        self.n, self.m, self.at, self.link, self.up, self.products, self.held = n, n.model, at, link, up, products, held
        #: A call up lowers the draw; one down raises it.
        self.sign = -1.0 if up else 1.0
        self.tag = f"{PREFIX}-{link}-{'up' if up else 'down'}"
        self.count = 0
        self.step = time_units.step_hours(n)[0]
        self.energy = next((m for m in moves if m.store), None)
        self.reductions = [m for m in moves if m.power is not None and m.power[0] == "Generator"]
        self.gives = {p.index: {m.name for m in wanted[p.index]} for p in products}
        self.sites = moves[0].places
        later = f"{MOVES}-later-{self.energy.name}" if self.energy is not None else ""
        self.copy = later if later and f"{later}-p" in self.m.variables else ""
        end = at[-1] + (len(self.m.variables[f"{self.copy}-p"].labels) if self.copy else 1)
        #: Positions in the run: the window, and what the resource still has to do after it (:func:`.flex_windows._rest_of_run`).
        self.pos = np.arange(at[0], end)
        self.size, self.window = len(self.pos), len(at)
        self.t = np.arange(self.window)
        self.hours = n.snapshot_weightings["stores"].to_numpy(float)
        years = n.snapshots.get_level_values(0).to_numpy() if isinstance(n.snapshots, pd.MultiIndex) else np.zeros(len(n.snapshots))
        self.new_period = np.append(False, years[1:] != years[:-1])
        self._calls_cover()

    # ── the calls ───────────────────────────────────────────────────────────

    def _calls_cover(self) -> None:
        """``last[k][t]``: last position (on the axis) that a call of product k at t covers, ``size`` when it runs beyond the axis."""
        w = self.hours[self.pos]
        self.end = np.cumsum(w)
        self.begin = self.end - w
        self.last = {p.index: np.searchsorted(self.end, self.begin[self.t] + p.hours - _EPS * max(1.0, p.hours)) for p in self.products}
        self.offsets = 1 + max(int((np.minimum(x, self.size - 1) - self.t).max()) for x in self.last.values())

    # ── rows ────────────────────────────────────────────────────────────────

    def rows(self, what: str, terms: list[Term], most: Any, where: Any = None) -> None:
        """``sum of terms <= most``, for the rows ``where``."""
        size = max(len(labels) for _, labels in terms)
        keep = np.ones(size, dtype=bool) if where is None else np.broadcast_to(where, size).copy()
        keep &= np.isfinite(np.broadcast_to(np.asarray(most, dtype=float), size))
        if not keep.any():
            return
        labels = np.column_stack([np.broadcast_to(x, size) for _, x in terms])[keep]
        factors = np.column_stack([np.broadcast_to(np.asarray(c, dtype=float), size) for c, _ in terms])[keep]
        some = (labels >= 0).any(axis=1)
        if not some.any():
            return
        labels, factors = labels[some], factors[some]
        axis = pd.RangeIndex(len(labels), name=_ROW)
        data = xr.Dataset({"coeffs": ((_ROW, "_term"), np.where(labels >= 0, factors, np.nan)), "vars": ((_ROW, "_term"), labels)}, coords={_ROW: axis})
        limit = xr.DataArray(np.broadcast_to(np.asarray(most, dtype=float), size)[keep][some], coords=[axis])
        self.count += 1
        self.m.add_constraints(LinearExpression(data, self.m) <= limit, name=f"{self.tag}-{what}-{self.count}")

    def variable(self, what: str, size: int, lower: Any = 0.0, upper: Any = np.inf, binary: bool = False) -> np.ndarray:
        axis = pd.RangeIndex(size, name=f"{_ROW}_{what}")
        if binary:
            return self.m.add_variables(binary=True, coords=[axis], name=f"{self.tag}-{what}").labels.to_numpy()
        lower, upper = (xr.DataArray(np.broadcast_to(np.asarray(x, dtype=float), size).copy(), coords=[axis]) for x in (lower, upper))
        return self.m.add_variables(lower=lower, upper=upper, coords=[axis], name=f"{self.tag}-{what}").labels.to_numpy()

    @staticmethod
    def take(values: np.ndarray, at: np.ndarray, blank: float = -1) -> np.ndarray:
        """``values[at]``, ``blank`` where ``at`` lies outside."""
        inside = (at >= 0) & (at < len(values))
        return np.where(inside, values[np.where(inside, at, 0)], blank)

    # ── what is there ───────────────────────────────────────────────────────

    def _power(self, component: str, name: str, ramp: np.ndarray | None, copy: str = "") -> _Power:
        labels = self.m[f"{component}-p"].sel(name=name).labels.to_numpy().ravel()
        rest = self.m.variables[copy].labels.to_numpy()[1:] if copy and copy in self.m.variables else np.full(self.size - self.window, -1)
        c = self.n.components[component.lower() + "s"]
        size = float(c.static.at[name, "p_nom"])
        low, high = (self.n.get_switchable_as_dense(component, a)[name].to_numpy(float)[self.pos] * size for a in ("p_min_pu", "p_max_pu"))
        done = c.dynamic["p0" if component == "Link" else "p"]
        before = float(done[name].iloc[self.at[0] - 1]) if self.at[0] > 0 and name in done.columns else None
        if ramp is not None:  # no rate is kept from one investment period to the next
            ramp = np.where(self.new_period, np.inf, np.asarray(ramp, dtype=float))[self.pos]
        return _Power(name, np.concatenate([labels, rest]), low, high, ramp, before)

    def _reserve(self, component: str, name: str, products: list[Product]) -> dict[int, np.ndarray]:
        return {p.index: self.held[p.index][component].sel(name=name).labels.to_numpy().ravel() for p in products
                if component in self.held.get(p.index, {}) and name in self.held[p.index][component].indexes["name"]}

    # ── build ───────────────────────────────────────────────────────────────

    def build(self) -> None:
        givers = [m for m in ([self.energy] if self.energy else []) + self.reductions if any(m.name in g for g in self.gives.values())]
        parts: dict[str, dict[int, np.ndarray]] = {}
        for m in givers:
            mine = [p for p in self.products if m.name in self.gives[p.index]]
            if self.sites:
                parts[m.name] = {p.index: self.variable(f"{p.attr}-{m.name}", self.window) for p in mine}
            else:
                assert m.power is not None
                parts[m.name] = self._reserve(*m.power, mine)
        total: dict[int, list[Term]] = {p.index: [(1.0, part[p.index]) for part in parts.values() if p.index in part] for p in self.products}
        draw = self._power("Link", self.link, self.energy.ramp if self.energy else None, f"{self.copy}-p" if self.copy else "")
        if self.energy is not None and self.energy.under is not None:
            draw.low = np.maximum(draw.low, self.energy.low[self.pos])
            if (less := under_name(self.energy)) in self.m.variables:
                draw.under = self.m.variables[less].labels.to_numpy().ravel()
        self._room(draw, total, self.sign)
        self._rate(draw, total, self.sign)
        places = []
        for i, site in enumerate(self.sites):
            power = self._power("Link", site.link, site.ramp, f"{self.copy}-site{i}" if self.copy else "")
            mine_here = {k: [(1.0, x)] for k, x in self._reserve("Link", site.link, self.products).items()}
            self._room(power, mine_here, self.sign)
            self._rate(power, mine_here, self.sign)
            places.append((site, power, mine_here))
        for p in self.products if self.sites else []:  # what the sites give is what the resources give
            terms = [(1.0 / site.factor * c, x) for site, _, here in places for c, x in here[p.index]]
            both = [*terms, *((-c, x) for c, x in total[p.index])]
            self.rows("sites", both, 0.0)
            self.rows("sites", [(-c, x) for c, x in both], 0.0)
        for m in givers:
            if m.store:
                self._energy(m, parts[m.name], draw, [(s, p) for s, p, _ in places])
            else:
                self._reduction(m, parts[m.name])

    def _active(self, k: int, j: int) -> np.ndarray:
        """Snapshots whose call of product ``k`` still lasts ``j`` snapshots later."""
        return self.t + j <= self.last[k]

    def _sum(self, reserve: dict[int, list[Term]], j: int, factor: float = 1.0) -> list[Term]:
        return [(factor * c, np.where(self._active(k, j), x, -1)) for k, terms in reserve.items() for c, x in terms]

    def _room(self, p: _Power, reserve: dict[int, list[Term]], sign: float) -> None:
        """The power stays within its limits in every snapshot of a call. ``sign``: 1 when the call raises it."""
        for j in range(self.offsets):
            s = self.t + j
            here = self.take(p.labels, s)
            most = self.take(p.high, s, np.inf) if sign > 0 else -self.take(p.low, s, -np.inf)
            less = [(-1.0, self.take(p.under, s))] if sign < 0 and p.under is not None else []
            self.rows("room", [*self._sum(reserve, j), (sign, here), *less], most, here >= 0)

    def _rate(self, p: _Power, reserve: dict[int, list[Term]], sign: float) -> None:
        """The rate of change into the call, inside it and out of it, and within a response time."""
        if p.ramp is None:
            return
        before = np.concatenate([[-1], p.labels[:-1]])
        known = np.zeros(self.window)
        if p.before is not None:
            known[0] = sign * p.before
        first = np.ones(self.window, dtype=bool)
        first[0] = p.before is not None
        t = self.t
        self.rows("ramp_in", [*self._sum(reserve, 0), (sign, p.labels[t]), (-sign, before[t])], p.ramp[t] + known, first)
        for j in range(1, self.offsets + 1):
            s = t + j
            here, was = self.take(p.labels, s), self.take(p.labels, s - 1)
            ends = np.zeros(self.window, dtype=bool)
            for k in reserve:
                ends |= self._active(k, j - 1) & ~self._active(k, j)
            self.rows("ramp_out", [*self._sum(reserve, j - 1), *self._sum(reserve, j, -1.0), (sign, was), (-sign, here)],
                      self.take(p.ramp, s, np.inf), ends & (here >= 0) & (was >= 0))
        self._response(reserve, float(np.min(p.ramp)) / self.step)

    def _response(self, reserve: dict[int, list[Term]], per_hour: float, more: list[Term] | None = None) -> None:
        """What is called within T minutes comes out of one ramp."""
        timed = [p for p in self.products if p.minutes is not None and p.index in reserve]
        for minutes in sorted({p.minutes for p in timed if p.minutes is not None}):
            terms = [x for p in timed if p.minutes is not None and p.minutes <= minutes for x in reserve[p.index]]
            self.rows("response", [*terms, *(more or [])], per_hour * minutes / 60.0)

    # ── energy moved in time ────────────────────────────────────────────────

    def _energy(self, move: Move, part: dict[int, np.ndarray], draw: _Power, sites: list[tuple[Site, _Power]]) -> None:
        """The path of the level during a call, and enough room to come back to the schedule after it."""
        level = self.m["Store-e"].sel(name=move.store).labels.to_numpy().ravel()
        if self.copy:
            level = np.concatenate([level, self.m.variables[f"{self.copy}-e"].labels.to_numpy()[1:]])
        group = move.group[self.pos]
        #: The level is given at the end of these: the deadline, the closing of a buffer, and every snapshot outside a period.
        closes = (group < 0) | (group != np.append(move.group, -1)[self.pos + 1])
        size = float(self.n.stores.at[move.store, "e_nom"])
        low = move.level_low[self.pos] if len(move.level_low) else np.zeros(self.size)
        high = move.level_high[self.pos] if len(move.level_high) else np.full(self.size, size)
        # up: energy goes missing, the level falls; down: it runs ahead
        sign, edge = (-1.0, -low) if self.up else (1.0, high)
        base = np.full(self.size, -1)
        if move.reach is not None:
            for k in np.unique(group[group >= 0]):
                name = f"{MOVES}-base-{move.name}-{k}"
                if name in self.m.variables:
                    base[group == k] = int(self.m.variables[name].labels.to_numpy())
        reach = 0.0 if self.up else float(move.reach or 0.0)

        room = self.variable("still", self.size, upper=np.where(closes, 0.0, np.inf))
        self.rows("level", [(1.0, room), (sign, level)], edge)
        self.rows("reach", [(1.0, room), (sign, level), (sign, base)], reach, base >= 0)
        following = np.append(room[1:], -1)
        hours = np.append(self.hours[self.pos][1:], 0.0)
        back, limit = self._way_back(move, draw, sites)
        self.rows("catch_up", [(1.0, room), (-1.0, following), *((-c * hours, np.append(x[1:], -1)) for c, x in back)],
                  hours * np.append(limit[1:], 0.0), ~closes)

        allowed = {}
        for k in part:
            last = self.last[k]
            allowed[k] = (last < self.size) & ~closes[np.minimum(last, self.size - 1)] & (self.take(group, last, -2) == group[self.t]) & (group[self.t] >= 0)
        if any((~x).any() for x in allowed.values()):
            for k, x in allowed.items():
                self.rows("closed", [(1.0, part[k])], 0.0, ~x)
        final = np.max([np.where(allowed[k], self.last[k], -1) for k in part], axis=0)
        by = {p.index: p.hours for p in self.products}
        for j in range(self.offsets):
            s, on = self.t + j, self.t + j <= final
            passed = self.take(self.end, s, np.inf) - self.begin[self.t]
            moved = [(np.where(on, np.minimum(by[k], passed), 0.0), np.where(allowed[k], x, -1)) for k, x in part.items()]
            self.rows("path", [*moved, (sign, self.take(level, s))], self.take(edge, s, np.inf), on)
            self.rows("path_reach", [*moved, (sign, self.take(level, s)), (sign, self.take(base, s))], reach, on & (self.take(base, s) >= 0))
        self.rows("finish", [*((by[k], np.where(allowed[k], x, -1)) for k, x in part.items()), (-1.0, self.take(room, final))], 0.0, final >= 0)

    def _way_back(self, move: Move, draw: _Power, sites: list[tuple[Site, _Power]]) -> tuple[list[Term], np.ndarray]:
        """What each snapshot can catch up, in MW served: ``sum of terms + numbers``. With a rate of change it is a variable :math:`c`, such that the
        power can go from the schedule to schedule + c and back in any snapshot; so it can stop when the work is caught up."""
        sign = -self.sign  # catching up goes against the call
        free = (np.where(draw.labels >= 0, draw.high if sign > 0 else -draw.low, 0.0), [(-sign, draw.labels)])
        ramped = [(1.0, draw)] if draw.ramp is not None else []
        by_site = any(p.ramp is not None for _, p in sites)
        if not ramped and not by_site:
            return free[1], free[0]
        out = self.variable("back", self.size)
        self.rows("back_room", [(1.0, out), (sign, draw.labels)], free[0])
        self._can_switch(out, draw, sign)
        if by_site:
            each = []
            for i, (site, power) in enumerate(sites):
                c = self.variable(f"back_site{i}", self.size, upper=np.where(power.labels >= 0, np.inf, 0.0))
                self.rows("back_room", [(1.0, c), (sign, power.labels)], power.high if sign > 0 else -power.low, power.labels >= 0)
                self._can_switch(c, power, sign)
                each.append((-1.0 / site.factor, c))
                self._leaves_call(c, power, sign, [(1.0, x) for x in self._reserve("Link", site.link, self.products).values()])
            self.rows("back_sites", [(1.0, out), *each], 0.0)
        if ramped:
            self._leaves_call(out, draw, sign, self._all_parts())
        return [(1.0, out)], np.zeros(self.size)

    def _all_parts(self) -> list[Term]:
        """All reserve of the draw, in MW served."""
        if not self.sites:
            out = [x for m in self.reductions + ([self.energy] if self.energy else []) if m.power is not None
                   for x in self._reserve(*m.power, [p for p in self.products if m.name in self.gives[p.index]]).values()]
            return [(1.0, x) for x in out]
        return [(1.0 / s.factor, x) for s in self.sites for x in self._reserve("Link", s.link, self.products).values()]

    def _can_switch(self, c: np.ndarray, p: _Power, sign: float) -> None:
        if p.ramp is None:
            return
        was, c_was = np.concatenate([[-1], p.labels[:-1]]), np.concatenate([[-1], c[:-1]])
        inside = np.arange(self.size) > 0
        self.rows("back_ramp", [(1.0, c), (sign, p.labels), (-sign, was)], p.ramp, inside)
        self.rows("back_ramp", [(1.0, c_was), (sign, was), (-sign, p.labels)], p.ramp, inside)

    def _leaves_call(self, c: np.ndarray, p: _Power, sign: float, reserve: list[Term]) -> None:
        """From the last snapshot of the call straight to catching up. All products are counted until the last one ends."""
        if p.ramp is None:
            return
        for last in {x.tobytes(): x for x in self.last.values()}.values():
            s = last + 1
            here = self.take(p.labels, s)
            self.rows("ramp_back", [*reserve, (1.0, self.take(c, s)), (sign, here), (-sign, self.take(p.labels, last))], self.take(p.ramp, s, np.inf), here >= 0)

    # ── reductions ──────────────────────────────────────────────────────────

    def _reduction(self, move: Move, part: dict[int, np.ndarray]) -> None:
        assert move.power is not None
        sign = 1.0 if self.up else -1.0  # a call up reduces more
        reserve = {k: [(1.0, x)] for k, x in part.items()}
        if move.calls is not None and not move.calls.relaxed:
            _Calls(self, move, part).build()
            return
        power = self._power(*move.power, move.ramp)
        self._room(power, reserve, sign)
        self._rate(power, reserve, sign)
        if not self.up:
            return
        w, counted = self.hours, self.n.snapshot_weightings["generators"].to_numpy(float)
        done = self._done(move.power[1])
        if (totals := self._totals(move)) is not None:
            left = self._left(move, totals, counted, done, move.low)
            self._within(move, part, "energy", counted[self.at], left)
        if move.calls is not None:  # relaxed: the time that calls can last in all
            c = move.calls
            share = np.where(c.can, 1.0 / np.where(c.can, c.high, 1.0), 0.0)
            left = {k: max(0.0, c.hours_in_calls(move.group, k) - float((done * share * w)[:self.at[0]][move.group[:self.at[0]] == k].sum())) for k in self._periods(move)}
            self._within(move, part, "time", (share * w)[self.at], left, share[self.at])

    def _periods(self, move: Move) -> list[int]:
        return [int(k) for k in np.unique(move.group[self.at]) if k >= 0]

    def _done(self, generator: str) -> np.ndarray:
        p = self.n.generators_t.p
        return p[generator].to_numpy(float) if generator in p.columns else np.zeros(len(self.n.snapshots))

    def _totals(self, move: Move) -> np.ndarray | None:
        """MWh of each period; a run solved in one go keeps the one amount as ``e_sum_max``."""
        if move.totals is not None:
            return move.totals
        assert move.power is not None
        whole = float(self.n.generators.at[move.power[1], "e_sum_max"]) if move.power[0] == "Generator" else np.inf
        return np.array([whole]) if np.isfinite(whole) else None

    def _left(self, move: Move, totals: np.ndarray, counted: np.ndarray, done: np.ndarray, low: np.ndarray) -> dict[int, float]:
        """What the window may use of each period, with what it must: the total less earlier windows and the least of later ones."""
        position, out = np.arange(len(counted)), {}
        for k in self._periods(move):
            own = move.group == k
            used = float((done * counted)[own & (position < self.at[0])].sum())
            forced = float((low * counted)[own & np.isin(position, self.at)].sum())
            later = float((low * counted)[own & (position > self.at[-1])].sum())
            out[k] = forced + max(0.0, float(totals[k]) - used - later - forced)
        return out

    def _within(self, move: Move, part: dict[int, np.ndarray], what: str, weight: np.ndarray, left: dict[int, float], share: Any = 1.0) -> np.ndarray:
        """``Q + sum of weight * power <= left`` and ``sum of h * share * X <= Q``. Returns the label of Q for each snapshot."""
        assert move.power is not None
        labels = self.m["Generator-p"].sel(name=move.power[1]).labels.to_numpy().ravel()
        return self.left_over(move, part, what, labels, weight, move.group[self.at], left, share)

    def left_over(self, move: Move, part: dict[int, np.ndarray], what: str, labels: np.ndarray, weight: np.ndarray, group: np.ndarray,
                  left: dict[int, float], share: Any = 1.0) -> np.ndarray:
        q = self.variable(f"{what}-{move.name}", len(left))
        for i, (k, most) in enumerate(left.items()):
            rows = np.flatnonzero(group == k)
            self.rows(what, [(1.0, q[[i]]), *((weight[r], labels[[r]]) for r in rows)], most)
        numbers = list(left)
        mine = np.array([q[numbers.index(k)] if k in numbers else -1 for k in move.group[self.at]])
        hours = {p.index: p.hours for p in self.products}
        self.rows(what, [*((hours[k] * share, x) for k, x in part.items()), (-1.0, mine)], 0.0)
        return mine


class _Calls:
    """Reserve of a reduction that comes in calls (:mod:`.flex_calls`): more or less inside a call, or a call of its own."""

    def __init__(self, draw: _Draw, move: Move, part: dict[int, np.ndarray]) -> None:
        assert move.calls is not None and move.power is not None
        self.d, self.move, self.part, self.c = draw, move, part, move.calls
        self.first = int(draw.at[0])
        self.done = draw._done(move.power[1])
        self.seen = flex_calls.past(self.c, self.done, self.first)
        tag = f"{MOVES}-call-{move.name}"
        self.on, self.start, self.power = (draw.m.variables[f"{tag}-{x}"].labels.to_numpy() for x in ("on", "start", "power"))
        self.hours = {p.index: p.hours for p in draw.products}
        self.last = {k: np.searchsorted(self.c.end, self.c.begin[draw.at] + self.hours[k] - _EPS * max(1.0, self.hours[k])) for k in part}

    def see(self, labels: np.ndarray, s: np.ndarray) -> np.ndarray:
        """Labels of the call variables at the positions ``s`` of the run."""
        return self.d.take(labels, s - self.first)

    def active(self, j: int, factor: float = 1.0) -> list[Term]:
        return [(factor, np.where(self.d.at + j <= self.last[k], x, -1)) for k, x in self.part.items()]

    def build(self) -> None:
        d, c, at = self.d, self.c, self.d.at
        runs = [_run_ends(c)[t] for t in at]
        fits = {k: (last <= runs) & (c.longest is None or c.end[np.minimum(last, len(c.end) - 1)] - c.begin[at] <= (c.longest or 0.0) + _EPS)
                for k, last in self.last.items()}
        for k, x in self.part.items():  # a call has to be able to last as long as the reserve
            d.rows("no_call", [(1.0, x)], 0.0, ~fits[k])
        ready = self._own_call(fits) if d.up else None
        for j in range(max(int((last - at)[fits[k]].max()) + 1 if fits[k].any() else 0 for k, last in self.last.items())):
            s = at + j
            x, u, r = self.active(j), self.see(self.on, s), self.see(self.power, s)
            inside = s < len(c.can)
            if ready is not None:
                most = d.take(np.where(c.can, c.high, 0.0), s, 0.0)
                d.rows("in_call", [*x, (1.0, r), (-most, u), (-most, ready)], 0.0, inside)
            else:
                d.rows("in_call", [*x, (-1.0, r), (d.take(np.where(c.can, c.low, 0.0), s, 0.0), u)], 0.0, inside)
        if c.ramp is not None:
            self._rate(ready)

    def _own_call(self, fits: dict[int, np.ndarray]) -> np.ndarray:
        """``z``: 1 where a call of its own could begin, next to all calls that the schedule holds."""
        d, c, at, seen = self.d, self.c, self.d.at, self.seen
        last = np.maximum(np.max([np.where(fits[k], x, -1) for k, x in self.last.items()], axis=0), at + c.lasts[at] - 1)
        may = np.any(list(fits.values()), axis=0) & (c.lasts[at] > 0) & (c.begin[at] >= seen.rested - _EPS)
        may &= c.longest is None or c.end[last] - c.begin[at] <= (c.longest or 0.0) + _EPS
        if seen.on:
            may[0] = False
        z = d.variable(f"ready-{self.move.name}", d.window, binary=True)
        d.rows("not_ready", [(1.0, z)], 0.0, ~may)
        near = []
        for t, q in zip(at, last):
            s = np.arange(self.first, self.first + len(self.on))
            close = ((s < t) & ((c.end[s] + c.rest > c.begin[t] + _EPS) | (s == t - 1))) | ((s >= t) & ((c.begin[s] < c.end[q] + c.rest - _EPS) | (s == q + 1)))
            near.append(s[close & (c.stretch[s] == c.stretch[t])])
        wide = max(len(x) for x in near)
        table = np.full((d.window, wide), -1)
        for i, s in enumerate(near):
            table[i, :len(s)] = self.see(self.on, s)
        number = np.array([len(s) for s in near], dtype=float)
        d.rows("apart", [*((1.0, table[:, i]) for i in range(wide)), (number, z)], number, may)

        group, w = self.move.group, c.hours
        if c.most is not None:
            begun = flex_calls.starts(c.is_on(self.done), c.stretch)[:self.first]
            for k in d._periods(self.move):
                own = np.flatnonzero(group[at] == k)
                left = max(0.0, c.most - np.count_nonzero(begun & (group[:self.first] == k)))
                planned = d.variable(f"calls-{self.move.name}-{k}", 1)
                d.rows("number", [(1.0, planned), *((1.0, self.start[[r]]) for r in own)], left)
                d.rows("number", [(1.0, z[own]), (-1.0, np.full(len(own), planned[0]))], 0.0)
        if (totals := d._totals(self.move)) is not None:
            counted = d.n.snapshot_weightings["generators"].to_numpy(float)
            must = flex_calls.must_finish(c, self.done, self.first)
            pos = np.arange(self.first, self.first + len(self.power))
            left = {}
            for k in d._periods(self.move):
                used = float((self.done * counted)[:self.first][group[:self.first] == k].sum())
                left[k] = max(float((must * counted)[group == k].sum()), float(totals[k]) - used)
            q = d.left_over(self.move, self.part, "energy", self.power, counted[pos], group[pos], left)
            # A call of its own goes on at its least power until it has lasted long enough.
            shortest = min(self.hours[k] for k in self.part)
            before = np.concatenate([[0.0], np.cumsum(c.low * w)])
            whole = before[last + 1] - before[at]
            tail = np.maximum(0.0, whole - c.low[at] * np.minimum(shortest, c.end[last] - c.begin[at]))
            d.rows("energy", [*((self.hours[k], x) for k, x in self.part.items()), (tail, z), (-1.0, q)], 0.0)
            d.rows("energy", [(whole, z), (-1.0, q)], 0.0)
        return z

    def _rate(self, ready: np.ndarray | None) -> None:
        """Inside a call the reserve obeys the rate of change; a call begins and ends at any power."""
        d, c, at = self.d, self.c, self.d.at
        ramp, top = float(c.ramp or 0.0), float(c.high.max())
        z = [(-top, ready)] if ready is not None else []
        sign = 1.0 if d.up else -1.0
        r, was, u, v = self.see(self.power, at), self.see(self.power, at - 1), self.see(self.on, at), self.see(self.start, at)
        known = np.zeros(d.window)
        known[0] = self.seen.power if self.seen.on else 0.0
        if d.up:
            d.rows("ramp_in", [*self.active(0), (1.0, r), (-1.0, was), (-top, v), *z], ramp + known)
        else:
            d.rows("ramp_in", [*self.active(0), (-1.0, r), (1.0, was), (top, u)], ramp + top - known)
        for j in range(1, max(int((x - at).max()) for x in self.last.values()) + 2):
            s = at + j
            here, before = self.see(self.power, s), self.see(self.power, s - 1)
            loose = [(top, self.see(self.on, s))] if d.up else [(-top, self.see(self.start, s))]
            d.rows("ramp_out", [*self.active(j - 1), *self.active(j, -1.0), (sign, before), (-sign, here), *loose, *z],
                   ramp + (top if d.up else 0.0), (here >= 0) & (before >= 0))
        d._response({k: [(1.0, x)] for k, x in self.part.items()}, ramp / d.step, z)


def _run_ends(c: flex_calls.Calls) -> np.ndarray:
    """For each snapshot the last one that a call through it could reach; -1 where none can last."""
    out = np.full(len(c.can), -1)
    for t in range(len(c.can) - 1, -1, -1):
        if c.can[t]:
            out[t] = out[t + 1] if t + 1 < len(c.can) and c.can[t + 1] and c.stretch[t + 1] == c.stretch[t] else t
    return out

