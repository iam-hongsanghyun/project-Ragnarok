"""Flexible demand in the solve: totals per period, the cost of moving, and limits that hold over the windows of a rolling run.

PyPSA components carry the limits of one hour and the level of the stores (:mod:`.flex_network`). What they cannot state is added here for
the snapshots being solved, one window or the whole run:

* the reach of a ``shift`` buffer between two closings, when the store counts from the demand (:class:`Move`);
* the cost per MWh moved;
* the most a ``reduce`` resource may reduce in a period, less what earlier windows used;
* the rest of the run after the window. A copy of the resource alone, without the grid and without a cost, has to be able to finish: meet
  its deadlines, close its buffer and keep its limits and rate of change. So a window never leaves work too late.

Algorithm:
    For a window that ends at snapshot :math:`L`, the copy has the draw :math:`g'_t` and the level :math:`e'_t` for :math:`t > L`:

    $$ e'_L = e_L, \\quad g'_L = g_L, \\quad e'_t = e'_{t-1} + w_t (g'_t - d_t), \\quad \\underline e_t \\le e'_t \\le \\overline e_t,
       \\quad \\underline p_t \\le g'_t \\le \\overline p_t, \\quad |g'_t - g'_{t-1}| \\le \\rho_t $$

    ASCII: e'[L] = e[L]; g'[L] = g[L]; e'[t] = e'[t-1] + w[t]*(g'[t] - d[t]); elo[t] <= e'[t] <= ehi[t]; pmin[t] <= g'[t] <= pmax[t];
    |g'[t] - g'[t-1]| <= rho[t]

    Any solution of one window can be continued by the next, because the copy is that continuation. Symbols: ``docs/ALGORITHM.md``.

    A day-ahead run changes the demand between two solves. The levels that can still be reached from the present one are

    $$ b_t = \\min(b_{t-1} + w_t (\\overline p_t - d_t),\\ \\overline e_t), \\quad a_t = \\max(a_{t-1} + w_t (\\underline p_t - d_t),\\ \\underline e_t) $$

    ASCII: b[t] = min(b[t-1] + w[t]*(pmax[t] - d[t]), ehi[t]); a[t] = max(a[t-1] + w[t]*(pmin[t] - d[t]), elo[t])

    Where b falls below the lower limit of the level, that limit becomes b, and where a rises above the upper one, that becomes a.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any

import numpy as np
import pandas as pd
import pypsa
import xarray as xr

from . import flex_calls

PREFIX = "flex_demand"
_DIM = "flex_t"
_TOL = 1e-6


@dataclass
class Site:
    """One place where a demand can draw. Arrays have one entry per snapshot of the run (MW at the grid)."""

    link: str
    low: np.ndarray
    high: np.ndarray
    #: MWh drawn per MWh served.
    factor: float
    ramp: np.ndarray | None = None


@dataclass
class Move:
    """A resource as the solve sees it. Arrays have one entry per snapshot of the run; power in MW, energy in MWh."""

    name: str
    kind: str
    low: np.ndarray
    high: np.ndarray
    #: Period of each snapshot, -1 outside the window of the resource.
    group: np.ndarray
    #: Component that holds the power: ``("Link", name)`` or ``("Generator", name)``. ``None``: a load at several sites that does not
    #: move in time, whose draw lies between ``low`` and ``high`` in each hour by itself.
    power: tuple[str, str] | None
    store: str = ""
    #: Bounds of the store's level; empty for a resource without a store.
    level_low: np.ndarray = field(default_factory=lambda: np.zeros(0))
    level_high: np.ndarray = field(default_factory=lambda: np.zeros(0))
    #: What takes energy from the store (MW): the demand less the reductions that always happen. 0 for ``serve``.
    demand: np.ndarray = field(default_factory=lambda: np.zeros(0))
    #: ``shift`` whose store counts from the demand: most energy between the most ahead and the most behind (MWh).
    reach: float | None = None
    #: The lowest and highest level its first period had in a run before this one (MWh).
    past: tuple[float, float] | None = None
    #: ``reduce``: most energy of each period (MWh).
    totals: np.ndarray | None = None
    #: Largest change of power from the snapshot before (MW), infinite where there is none; ``None`` without a rate of change.
    ramp: np.ndarray | None = None
    #: Most power that may stay unserved beyond what ``demand`` leaves out (MW): the optional reductions on the load of a ``shift``,
    #: infinite for ``serve`` with a cost. ``None``: nothing.
    relief: np.ndarray | None = None
    #: Cost per MWh moved (``shift``).
    move_cost: float = 0.0
    #: Places the power comes from; empty when it comes from the bus. Their limits are part of ``low`` and ``high`` already.
    sites: list[Site] = field(default_factory=list)
    #: Limits on the calls of a ``reduce`` resource.
    calls: flex_calls.Calls | None = None
    #: The link whose power is the draw this resource changes, and the places that draw comes from (:mod:`.flex_reserve`).
    link: str = ""
    places: list[Site] = field(default_factory=list)
    #: The load behind ``demand``, and its power when the network was built (MW). Another value in a solve is a forecast.
    load: str = ""
    load_mw: np.ndarray = field(default_factory=lambda: np.zeros(0))
    #: Highest and lowest level that this solve can still reach (MWh).
    level_high_reachable: np.ndarray = field(default_factory=lambda: np.zeros(0))
    level_low_reachable: np.ndarray = field(default_factory=lambda: np.zeros(0))
    #: A solve of this run had a forecast of the load that differs from ``load_mw``.
    uncertain: bool = False


def objective_weights(n: pypsa.Network, snapshots: pd.Index) -> np.ndarray:
    """Hours of each snapshot in the objective, times the weight of its investment period."""
    weight = n.snapshot_weightings["objective"].reindex(snapshots).astype(float)
    if isinstance(snapshots, pd.MultiIndex):
        weight = weight.mul(n.investment_period_weightings["objective"], level=0)
    return weight.to_numpy(float)


def _var(n: pypsa.Network, variable: str, name: str) -> Any:
    return n.model[variable].sel(name=name, drop=True)


def _along(values: np.ndarray, like: Any) -> xr.DataArray:
    dim = like.dims[0]
    return xr.DataArray(values, coords={dim: like.coords[dim]}, dims=[dim])


def _forecast(n: pypsa.Network, move: Move) -> Move:
    """``move`` with the demand and the level limits of this solve (module docstring), when the run forecasts its load."""
    if not move.load:
        return move
    now = n.loads_t.p_set[move.load].to_numpy(float) if move.load in n.loads_t.p_set.columns else move.load_mw
    error = now - move.load_mw
    move.uncertain = move.uncertain or bool(np.abs(error).max() > _TOL)
    return replace(move, demand=move.demand + error if move.demand.size else move.demand, load_mw=now) if move.uncertain else move


def _reachable(n: pypsa.Network, move: Move, at: np.ndarray) -> None:
    """Widen the level limits of ``move``, and of its store in the solve, to what can still be reached."""
    first, total = int(at[0]), len(n.snapshots)
    hours = n.snapshot_weightings["stores"].to_numpy(float)
    level = float(n.stores_t.e[move.store].iloc[first - 1]) if first else float(n.stores.at[move.store, "e_initial"])
    low, high = move.level_low.copy(), move.level_high.copy()
    draw_low, draw_high = move.low, move.high
    if move.ramp is not None and first and move.power is not None:
        before = float(n.links_t.p0[move.power[1]].iloc[first - 1])
        change = np.zeros(total)
        change[first:] = np.cumsum(move.ramp[first:])
        draw_low, draw_high = np.maximum(draw_low, before - change), np.minimum(draw_high, before + change)
    relief = move.relief if move.relief is not None else np.zeros(total)
    least = most = level
    move.level_low_reachable, move.level_high_reachable = np.zeros(total), np.zeros(total)
    for t in range(first, total):
        least, most = least + hours[t] * (draw_low[t] - move.demand[t]), most + hours[t] * (draw_high[t] - move.demand[t] + relief[t])
        low[t], high[t] = min(low[t], most), max(high[t], least)
        least, most = max(least, low[t]), min(most, high[t])
        move.level_low_reachable[t], move.level_high_reachable[t] = least, most
    move.level_low, move.level_high = low, high
    for side, limit in (("lower", low), ("upper", high)):
        name = f"Store-fix-e-{side}"
        if name in n.model.constraints:
            _set_limit(n, name, move.store, at, limit[at])


def _set_limit(n: pypsa.Network, constraint: str, name: str, at: np.ndarray, values: np.ndarray) -> None:
    held = n.model.constraints[constraint]
    rhs = held.rhs.copy()
    rhs.loc[{"name": name, "snapshot": n.snapshots[at]}] = values
    held.rhs = rhs


def contribute(n: pypsa.Network, snapshots: pd.Index, moves: list[Move]) -> None:
    """Add the rows of every resource for the snapshots being solved. Earlier windows are read from the results in ``n``."""
    at = n.snapshots.get_indexer(snapshots)
    for built in moves:
        move = _forecast(n, built)
        if move.uncertain and move.store and move.level_low.size:
            _reachable(n, move, at)
        elif move.uncertain and move.kind == "reduce" and float(move.load_mw[at].max()) > float(n.links.at[move.link, "p_nom"]) and not move.places \
                and not any(m.store and m.link == move.link for m in moves):
            _set_limit(n, "Link-fix-p-upper", move.link, at, np.maximum(move.load_mw[at], float(n.links.at[move.link, "p_nom"])))  # built for the actual peak
        if move.reach is not None:
            _reach(n, move, at)
        if move.move_cost > 0:
            _cost_of_moving(n, move, snapshots)
        if move.totals is not None:
            _totals(n, move, at)
        if move.calls is not None and move.power is not None:
            if move.calls.relaxed:
                _time_in_calls(n, move, at)
            else:
                flex_calls.contribute(n, move.name, move.power[1], move.calls, move.group, move.totals, at, PREFIX)
        if at[-1] < len(n.snapshots) - 1:
            _rest_of_run(n, move, int(at[-1]))


def _reach(n: pypsa.Network, move: Move, at: np.ndarray) -> None:
    r"""``0 <= b_k + e_t <= E`` for one free base :math:`b_k` per period: the start level of the buffer is a choice, as in a cyclic store.

    A window that starts inside a period keeps the levels already committed there: they bound :math:`b_k`.
    """
    level = _var(n, "Store-e", move.store)
    past = n.stores_t.e[move.store].to_numpy(float) if move.store in n.stores_t.e.columns else np.zeros(0)
    for k in np.unique(move.group[at]):
        if k < 0:
            continue
        lowest, highest = 0.0, float(move.reach or 0.0)
        before = np.flatnonzero(move.group[:at[0]] == k)
        if before.size:
            lowest, highest = max(lowest, -float(past[before].min())), min(highest, highest - float(past[before].max()))
        if move.past is not None and k == 0:
            lowest, highest = max(lowest, -move.past[0]), min(highest, float(move.reach or 0.0) - move.past[1])
        base = n.model.add_variables(lower=min(lowest, highest), upper=highest, name=f"{PREFIX}-base-{move.name}-{k}")
        rows = np.flatnonzero(move.group[at] == k)
        inside = level.isel(snapshot=rows)
        if move.uncertain:  # as the limits of the level: what cannot be reached any more is not asked for
            below = np.minimum(0.0, move.level_high_reachable[at][rows] + highest)
            above = np.maximum(float(move.reach or 0.0), move.level_low_reachable[at][rows] + min(lowest, highest))
            n.model.add_constraints(inside + base >= _along(below, inside), name=f"{PREFIX}-behind-{move.name}-{k}")
            n.model.add_constraints(inside + base <= _along(above, inside), name=f"{PREFIX}-ahead-{move.name}-{k}")
            continue
        n.model.add_constraints(inside + base >= 0, name=f"{PREFIX}-behind-{move.name}-{k}")
        n.model.add_constraints(inside + base <= float(move.reach or 0.0), name=f"{PREFIX}-ahead-{move.name}-{k}")


def _cost_of_moving(n: pypsa.Network, move: Move, snapshots: pd.Index) -> None:
    r"""Cost :math:`\tfrac{c}{2} \sum_t w^o_t |p_t|` of the store's power. What goes in comes out, so half of both is the energy moved.
    ASCII: ``c/2 * sum_t wo[t]*q[t];  q[t] >= p[t];  q[t] >= -p[t]``"""
    power = _var(n, "Store-p", move.store)
    size = n.model.add_variables(lower=0, coords=[power.indexes["snapshot"]], name=f"{PREFIX}-moved-{move.name}")
    n.model.add_constraints(size - power >= 0, name=f"{PREFIX}-moved_out-{move.name}")
    n.model.add_constraints(size + power >= 0, name=f"{PREFIX}-moved_in-{move.name}")
    weight = _along(objective_weights(n, snapshots), size)
    n.model.objective.expression = n.model.objective.expression + (move.move_cost / 2.0 * (size * weight)).sum()


def _totals(n: pypsa.Network, move: Move, at: np.ndarray) -> None:
    r"""The most reduced in each period :math:`k`. A window that holds a part of a period may use a part of what is left:

    $$ \sum_{t \in k \cap W} w_t r_t \le F_W + (E_k - U - F_W - F_{>W}) \frac{H_W}{H_W + H_{>W}} $$

    ASCII: sum_{t in k and W} w*r <= F_W + (E - U - F_W - F_later) * H_W / (H_W + H_later), with U the energy committed before the window,
    F the energy of the lower limit and H the hours in which the resource can act.
    """
    assert move.power is not None  # a reduction is a generator
    power = _var(n, f"{move.power[0]}-p", move.power[1])
    hours = n.snapshot_weightings["generators"].to_numpy(float)
    done = n.generators_t.p[move.power[1]].to_numpy(float) if move.power[1] in n.generators_t.p.columns else np.zeros(len(hours))
    can = hours * (move.high > 0)
    position = np.arange(len(hours))
    exact = move.calls if move.calls is not None and not move.calls.relaxed else None
    low = flex_calls.must_finish(exact, done, int(at[0])) if exact else move.low
    for k in np.unique(move.group[at]):
        if k < 0:
            continue
        own = move.group == k
        window, later = own & np.isin(position, at), own & (position > at[-1])
        used = float(done[own & (position < at[0])] @ hours[own & (position < at[0])])
        forced, forced_later = float(low[window] @ hours[window]), float(low[later] @ hours[later])
        rest = float((move.totals if move.totals is not None else [])[k]) - used - forced - forced_later
        now, then = float(can[window].sum()), float(can[later].sum())
        limit = forced + max(rest, 0.0) * (now / (now + then) if now + then > 0 else 1.0)
        if exact:  # a call is not divisible, so a share of one is no use to a window
            whole = float((move.totals if move.totals is not None else [])[k])
            limit = max(limit, forced + min(max(rest, 0.0), flex_calls.allowed(whole, used + forced, exact.smallest(), exact, own, int(at[-1]))))
        rows = np.flatnonzero(move.group[at] == k)
        inside = power.isel(snapshot=rows)
        n.model.add_constraints((inside * _along(hours[at][rows], inside)).sum() <= limit, name=f"{PREFIX}-total-{move.name}-{k}")


def _time_in_calls(n: pypsa.Network, move: Move, at: np.ndarray) -> None:
    r"""Call limits without on/off variables: :math:`r_t / \overline r_t` is the part of a snapshot in calls, and calls can last
    :math:`\tau_k` hours in all (:meth:`.flex_calls.Calls.hours_in_calls`). A window gets its share of what is left, by hours.
    ASCII: ``sum_{t in k} w[t]*r[t]/rhi[t] <= tau[k]``"""
    c = move.calls
    assert c is not None and move.power is not None
    power = _var(n, "Generator-p", move.power[1])
    done = n.generators_t.p[move.power[1]].to_numpy(float) if move.power[1] in n.generators_t.p.columns else np.zeros(len(c.can))
    part = np.where(c.can, c.hours / np.where(c.can, c.high, 1.0), 0.0)
    position = np.arange(len(part))
    for k in np.unique(move.group[at]):
        if k < 0:
            continue
        own = move.group == k
        now, then = float((c.hours * c.can)[own & np.isin(position, at)].sum()), float((c.hours * c.can)[own & (position > at[-1])].sum())
        left = c.hours_in_calls(move.group, int(k)) - float((done * part)[:at[0]][own[:at[0]]].sum())
        rows = np.flatnonzero(own[at])
        inside = power.isel(snapshot=rows)
        limit = max(0.0, left) * (now / (now + then) if now + then > 0 else 1.0)
        n.model.add_constraints((inside * _along(part[at][rows], inside)).sum() <= limit, name=f"{PREFIX}-time-{move.name}-{k}")


def _rest_of_run(n: pypsa.Network, move: Move, last: int) -> None:
    """The copy of the resource after the window (module docstring), as far as the window can influence it: to the end of the period it
    stops in, or with a rate of change (of its own or of a site) to the end of the run."""
    total = len(n.snapshots)
    sites = [s for s in move.sites if s.ramp is not None]
    if move.ramp is None and not sites:
        if not move.store or move.group[last] < 0 or last + 1 >= total or move.group[last + 1] != move.group[last]:
            return
        end = int(np.flatnonzero(move.group == move.group[last])[-1])
    else:
        end = total - 1
    t = pd.RangeIndex(last, end + 1, name=_DIM)
    s = slice(last, end + 1)
    m, tag = n.model, f"{PREFIX}-later-{move.name}"

    def limited_change(variable: Any, ramp: np.ndarray, name: str) -> None:
        change, step = 1.0 * variable - previous(variable), xr.DataArray(np.where(np.isfinite(ramp[s]), ramp[s], 0.0), coords=[t])
        limited = not_first & xr.DataArray(np.isfinite(ramp[s]), coords=[t])
        m.add_constraints(change <= step, name=f"{name}-up", mask=limited)
        m.add_constraints(change >= -step, name=f"{name}-down", mask=limited)

    def previous(variable: Any) -> Any:
        return variable.to_linexpr().shift({_DIM: 1}).fillna(0)

    # The first entry repeats the last snapshot of the window, where the limits hold already.
    not_first = xr.DataArray(np.arange(len(t)) > 0, coords=[t])
    free = np.where(not_first, 0.0, np.inf)
    power = m.add_variables(lower=xr.DataArray(move.low[s] - free, coords=[t]), upper=xr.DataArray(move.high[s] + free, coords=[t]), name=f"{tag}-p")
    if move.power is not None:
        here = _var(n, f"{move.power[0]}-p", move.power[1]).isel(snapshot=-1, drop=True)
        m.add_constraints(power.isel({_DIM: 0}, drop=True) - here == 0, name=f"{tag}-p_start")
    if move.ramp is not None:
        limited_change(power, move.ramp, tag)
    if sites:  # without a rate of change at a site, `low` and `high` say all there is to say about them
        served = 0.0 * power
        for i, site in enumerate(move.sites):
            draw = m.add_variables(lower=xr.DataArray(site.low[s] - free, coords=[t]), upper=xr.DataArray(site.high[s] + free, coords=[t]), name=f"{tag}-site{i}")
            now = _var(n, "Link-p", site.link).isel(snapshot=-1, drop=True)
            m.add_constraints(draw.isel({_DIM: 0}, drop=True) - now == 0, name=f"{tag}-site{i}_start")
            if site.ramp is not None:
                limited_change(draw, site.ramp, f"{tag}-site{i}")
            served = served + draw / site.factor
        m.add_constraints(served - power == 0, name=f"{tag}-sites", mask=not_first)
    if not move.store:
        return
    level = m.add_variables(lower=xr.DataArray(move.level_low[s] - free, coords=[t]), upper=xr.DataArray(move.level_high[s] + free, coords=[t]), name=f"{tag}-e")
    m.add_constraints(level.isel({_DIM: 0}, drop=True) - _var(n, "Store-e", move.store).isel(snapshot=-1, drop=True) == 0, name=f"{tag}-e_start")
    hours = xr.DataArray(n.snapshot_weightings["stores"].to_numpy(float)[s], coords=[t])
    balance = 1.0 * level - previous(level) - power * hours
    if move.relief is not None:
        balance = balance - m.add_variables(lower=0, upper=xr.DataArray(move.relief[s], coords=[t]), name=f"{tag}-given_up") * hours
    m.add_constraints(balance == -hours * xr.DataArray(move.demand[s], coords=[t]), name=f"{tag}-balance", mask=not_first)
    if move.reach is not None:
        groups = move.group[s].copy()
        groups[0] = -1
        for k in np.unique(groups[groups >= 0]):
            name = f"{PREFIX}-base-{move.name}-{k}"
            base = m.variables[name] if name in m.variables else m.add_variables(lower=0, upper=move.reach, name=name)
            inside = level.isel({_DIM: np.flatnonzero(groups == k)})
            m.add_constraints(inside + base >= 0, name=f"{tag}-behind-{k}")
            m.add_constraints(inside + base <= move.reach, name=f"{tag}-ahead-{k}")


def not_made_up(n: pypsa.Network, move: Move) -> float:
    """Most energy (MWh) by which forecast errors left the level of a shift beside its limits, where a period ends for example."""
    if not move.uncertain or not move.level_low.size or move.store not in n.stores_t.e.columns:
        return 0.0
    level = n.stores_t.e[move.store].reindex(n.snapshots).to_numpy(float)
    return float(np.nanmax(np.maximum(move.level_low - level, level - move.level_high), initial=0.0))


def cost_of_moving(n: pypsa.Network, moves: list[Move]) -> float:
    """What moving energy added to the objective, from the result."""
    weight = objective_weights(n, n.snapshots)
    return float(sum(
        move.move_cost / 2.0 * (n.stores_t.p[move.store].reindex(n.snapshots).fillna(0.0).abs().to_numpy(float) @ weight)
        for move in moves if move.move_cost > 0 and move.store in n.stores_t.p.columns
    ))
