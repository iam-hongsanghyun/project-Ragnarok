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
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd
import pypsa
import xarray as xr

from backend.app.hook_registry.table import use

from . import flex_calls

operating_cost_range = use("engine.operating_cost_range")
share_of = use("engine.share_of")

PREFIX = "flex_demand"
_DIM = "flex_t"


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
    #: ``shift``: snapshots (bool) whose draw may fall below ``low`` at the price of lost load (:mod:`.flex_forecast`); ``None``: never.
    under: np.ndarray | None = None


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


def contribute(n: pypsa.Network, snapshots: pd.Index, moves: list[Move]) -> None:
    """Add the rows of every resource for the snapshots being solved. Earlier windows are read from the results in ``n``."""
    at = n.snapshots.get_indexer(snapshots)
    for move in moves:
        if move.reach is not None:
            _reach(n, move, at)
        if move.move_cost > 0:
            _cost_of_moving(n, move, snapshots)
        if move.under is not None and move.under[at].any():
            _draw_less(n, move, snapshots, at)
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
        inside = level.isel(snapshot=np.flatnonzero(move.group[at] == k))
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


def under_name(move: Move) -> str:
    """The variable of :func:`_draw_less`: how far the draw is below its lower limit (MW)."""
    return f"{PREFIX}-under-{move.name}"


def _draw_less(n: pypsa.Network, move: Move, snapshots: pd.Index, at: np.ndarray) -> None:
    r"""The lower limit of the draw, which gives way at the price of lost load: :math:`g_t + s_t \ge \underline p_t`.
    ASCII: ``p[t] + s[t] >= plo[t];  cost += VOLL*wo[t]*s[t];  0 <= s[t] <= plo[t] where it may give way``"""
    draw = _var(n, "Link-p", move.link)
    low = move.low[at]
    s = n.model.add_variables(lower=0, upper=_along(np.where(move.under[at], low, 0.0), draw), name=under_name(move))
    n.model.add_constraints(draw + s >= _along(low, draw), name=f"{PREFIX}-least-{move.name}")
    price = operating_cost_range(n)[1] or 0.0
    n.model.objective.expression = n.model.objective.expression + (s * _along(price * objective_weights(n, snapshots), s)).sum()


def _totals(n: pypsa.Network, move: Move, at: np.ndarray) -> None:
    r"""The most reduced in each period :math:`k`. A window that holds a part of a period may use a part of what is left:

    $$ \sum_{t \in k \cap W} w_t r_t \le F_W + (E_k - U - F_W - F_{>W}) \frac{H_W}{H_W + H_{>W}} $$

    ASCII: sum_{t in k and W} w*r <= F_W + (E - U - F_W - F_later) * H_W / (H_W + H_later), with U the energy committed before the window,
    F the energy of the lower limit and H the hours in which the resource can act. Real time takes W as its day-ahead window, less what is used
    in it outside the solve (:class:`backend.run.engine.rolling.Share`).
    """
    assert move.power is not None  # a reduction is a generator
    power = _var(n, f"{move.power[0]}-p", move.power[1])
    hours = n.snapshot_weightings["generators"].to_numpy(float)
    done = n.generators_t.p[move.power[1]].to_numpy(float) if move.power[1] in n.generators_t.p.columns else np.zeros(len(hours))
    can = hours * (move.high > 0)
    position, share = np.arange(len(hours)), share_of(n, n.snapshots[at])
    exact = move.calls if move.calls is not None and not move.calls.relaxed else None
    low = flex_calls.must_finish(exact, done, share.first) if exact else move.low
    now_low = flex_calls.must_finish(exact, done, int(at[0])) if exact else move.low
    for k in np.unique(move.group[at]):
        if k < 0:
            continue
        own = move.group == k
        before = own & (position < share.first)
        window, later = own & (position >= share.first) & (position < share.end), own & (position >= share.end)
        used = float(done[before] @ hours[before])
        forced, forced_later = float(low[window] @ hours[window]), float(low[later] @ hours[later])
        rest = float((move.totals if move.totals is not None else [])[k]) - used - forced - forced_later
        now, then = float(can[window].sum()), float(can[later].sum())
        limit = forced + max(rest, 0.0) * (now / (now + then) if now + then > 0 else 1.0)
        if exact:  # a call is not divisible, so a share of one is no use to a window
            whole = float((move.totals if move.totals is not None else [])[k])
            limit = max(limit, forced + min(max(rest, 0.0), flex_calls.allowed(whole, used + forced, exact.smallest(), exact, own, share.end - 1)))
        if share.has():  # what has to be reduced now comes first
            solved, known = own & np.isin(position, at), own & share.known
            limit = max(limit - float(done[known] @ hours[known]), float(now_low[solved] @ hours[solved]))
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
    position, share = np.arange(len(part)), share_of(n, n.snapshots[at])
    for k in np.unique(move.group[at]):
        if k < 0:
            continue
        own = move.group == k
        now, then = (float((c.hours * c.can * own)[rows].sum()) for rows in (share.rows, slice(share.end, None)))
        left = c.hours_in_calls(move.group, int(k)) - float((done * part)[own & (position < share.first)].sum())
        rows = np.flatnonzero(own[at])
        inside = power.isel(snapshot=rows)
        limit = max(0.0, left) * (now / (now + then) if now + then > 0 else 1.0)
        limit = max(0.0, limit - float((done * part)[own & share.known].sum()))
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


def cost_of_moving(n: pypsa.Network, moves: list[Move]) -> float:
    """What moving energy added to the objective, from the result."""
    weight = objective_weights(n, n.snapshots)
    return float(sum(
        move.move_cost / 2.0 * (n.stores_t.p[move.store].reindex(n.snapshots).fillna(0.0).abs().to_numpy(float) @ weight)
        for move in moves if move.move_cost > 0 and move.store in n.stores_t.p.columns
    ))
