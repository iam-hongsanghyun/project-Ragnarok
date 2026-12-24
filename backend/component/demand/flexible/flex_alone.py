r"""Flexible demand by itself: the same resources with the same limits, without the rest of the power system.

Two uses. **The reference schedule** is what the demand does when nobody uses its flexibility: the system without flexibility
(``options.flexDemandFixed``) and the buyer without it (:mod:`backend.component.demand.flexible.flexibility`) both draw it. **Against prices** is the
schedule that costs a buyer least who takes prices as they are.

Both solve the resources as :mod:`.flex_network` and :mod:`.flex_windows` build them, so every limit holds in both: energy, deadlines, rates of
change, calls, sites. So a resource whose limits leave no choice has the same schedule in both, and a value of 0.

Algorithm:
    The reference keeps, in this order: as much demand served as possible, nothing moved in time, work of ``serve`` done as soon as possible, and
    each demand at its own bus or else at its first site. It is the solution of least

    $$ \sum_t w_t \Big( K_r \sum_n r_{n,t} + K_m \sum_l m_{l,t} + \sum_j t\,K_e\, g_{j,t} + \sum_i \frac{k_i}{f_i}\, g_{i,t} \Big), \qquad K_r > T K_e,\quad K_m, K_e > \max_i k_i $$
    ASCII: min sum_t w[t]*(Kr*sum_n r[n,t] + Km*sum_l m[l,t] + sum_j t*Ke*g[j,t] + sum_i k[i]/f[i]*g[i,t]);  Kr > T*Ke;  Km, Ke > max k[i]

    r: not served (MW), m: moved in time (MW), g_j: draw of a ``serve`` resource (MW), g_i: draw at site i (MW), k_i: 0, 1, 2, ... in the order of the
    sites with the own bus first, f_i: MWh drawn per MWh served there, w: hours, t: number of the snapshot, T: snapshots. The K have no unit and only
    set the order.

    Against prices, with :math:`P_{b,t}` the price at bus :math:`b` (currency/MWh), :math:`d_{b,t}` the draw there (MW), :math:`c` the costs of the
    resources themselves, :math:`o_t` the draw covered by own energy :math:`C_t` (MW) and :math:`\rho_t \ge 0` what a covered MWh is worth more
    than one that is not:

    $$ \min \sum_t w_t \Big( \sum_b P_{b,t}\, d_{b,t} - \rho_t\, o_t \Big) + c, \qquad 0 \le o_t \le C_t, \quad o_t \le \sum_b d_{b,t} $$
    ASCII: min sum_t w[t]*(sum_b P[b,t]*d[b,t] - rho[t]*o[t]) + c;  0 <= o[t] <= C[t];  o[t] <= sum_b d[b,t]

The whole run is solved at once: the schedule against prices knows all prices of the run.
"""
from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from typing import Any

import numpy as np
import pandas as pd
import pypsa
import xarray as xr

from backend.app.hook_registry.table import use as from_table

from . import flex_network, flex_windows
from .flex import REDUCE, SERVE, SHIFT, SITE, FlexResource, check_places
from .flex_network import LOAD_BUS, LOAD_LINK, LOAD_STORE
from .flex_rest import Rest

LEGACY_PREFIX = from_table("utils.LEGACY_PREFIX")

_log = logging.getLogger(__name__)

#: Generator that sells at a bus.
MARKET = "flexmarket_"


@dataclass
class Schedule:
    """What the demand of a buyer does. Arrays have one entry per snapshot."""

    #: Load or ``serve`` resource -> bus -> draw (MW).
    draw: dict[str, dict[str, np.ndarray]] = field(default_factory=dict)
    #: MWh not served (reductions, work given up) and moved in time.
    given_up_mwh: float = 0.0
    moved_mwh: float = 0.0
    #: Costs the resources state themselves (currency): moving, reducing, work given up, sites.
    own_cost: float = 0.0

    def by_bus(self) -> dict[str, np.ndarray]:
        out: dict[str, np.ndarray] = {}
        for places in self.draw.values():
            for bus, mw in places.items():
                out[bus] = out.get(bus, 0.0) + mw
        return out

    def total(self) -> np.ndarray:
        return sum(self.by_bus().values())


def bus_of(network: pypsa.Network, load: str) -> str:
    """The bus a load draws from, also when the old settings have put it behind a link."""
    link = LOAD_LINK + load
    return str(network.links.at[link, "bus0"] if link in network.links.index else network.loads.at[load, "bus"])


def _alone(network: pypsa.Network, resources: list[FlexResource], loads: Iterable[str]) -> pypsa.Network:
    """A network with the snapshots of ``network``, the loads and buses the resources need, and a seller at each of those buses."""
    check_places(resources, network.loads.index, network.buses.index)
    m = pypsa.Network()
    m.set_snapshots(network.snapshots)
    if isinstance(network.snapshots, pd.MultiIndex):
        m.investment_period_weightings = network.investment_period_weightings.copy()
    m.snapshot_weightings = network.snapshot_weightings.copy()
    m.meta = {}
    served = list(dict.fromkeys([*loads, *(r.load for r in resources if r.load in network.loads.index)]))
    where = {load: bus_of(network, load) for load in served}
    buses = dict.fromkeys([*where.values(), *(r.bus for r in resources if r.kind in (SERVE, SITE))])
    carriers = {b: str(network.buses.at[b, "carrier"]) for b in buses}
    m.add("Carrier", list(dict.fromkeys(c for c in carriers.values() if c)))
    dense = network.get_switchable_as_dense("Load", "p_set").reindex(network.snapshots)
    for bus in buses:
        m.add("Bus", bus, carrier=carriers[bus])
    for load, bus in where.items():
        m.add("Load", load, bus=bus, p_set=dense[load])
    most = float(dense[served].clip(lower=0).sum(axis=1).max() if served else 0.0)
    for r in resources:
        if r.kind != REDUCE:
            most += max([r.p_max_mw or 0.0, *r.p_max_by_hour.values()])
    for bus in buses:
        m.add("Generator", MARKET + bus, bus=bus, p_nom=2 * most + 1.0, carrier="")
    return m


def _solve(m: pypsa.Network, moves: list[flex_windows.Move], more: Any = None) -> None:
    def rows(n: pypsa.Network, snapshots: pd.Index) -> None:
        if moves:
            flex_windows.contribute(n, snapshots, moves)
        if more is not None:
            more(n, snapshots)

    if not any((m.components[c].static["marginal_cost"] != 0).any() or (m.components[c].dynamic["marginal_cost"] != 0).any(axis=None) for c in ("generators", "links")):
        m.generators["marginal_cost"] = 1e-9  # PyPSA refuses a problem without any cost
    status, condition = m.optimize(solver_name="highs", extra_functionality=rows, multi_investment_periods=isinstance(m.snapshots, pd.MultiIndex),
                                   include_objective_constant=False, solver_options={"output_flag": False})
    if status != "ok":
        raise ValueError(f"The flexible demand by itself has no solution ({condition}): its limits contradict each other. Preview the resources.")


def _series(m: pypsa.Network, component: str, attr: str, name: str) -> np.ndarray:
    frame = m.components[component].dynamic[attr]
    values = frame[name].reindex(m.snapshots).fillna(0.0).to_numpy(float) if name in frame.columns else np.zeros(len(m.snapshots))
    return np.where(np.abs(values) < 1e-7, 0.0, values)


def _read(m: pypsa.Network, resources: list[FlexResource], moves: list[flex_windows.Move]) -> Schedule:
    out = Schedule()
    hours = flex_windows.objective_weights(m, m.snapshots)
    sites = {r.load: [s for s in resources if s.kind == SITE and s.load == r.load] for r in resources if r.kind == SITE}
    serves = {r.name: r.bus for r in resources if r.kind == SERVE}
    for name in [*m.loads.index, *serves]:
        if name in sites:
            places: dict[str, np.ndarray] = {}
            for s in sites[name]:
                places[s.bus] = places.get(s.bus, 0.0) + _series(m, "links", "p0", flex_network.SITE_LINK + s.name)
            out.own_cost += sum(float(s.cost or 0.0) * float(_series(m, "links", "p0", flex_network.SITE_LINK + s.name) @ hours) for s in sites[name])
        elif name in serves:
            places = {serves[name]: _series(m, "links", "p0", flex_network.SERVE_LINK + name)}
        elif LOAD_LINK + name in m.links.index:
            places = {str(m.links.at[LOAD_LINK + name, "bus0"]): _series(m, "links", "p0", LOAD_LINK + name)}
        else:
            places = {str(m.loads.at[name, "bus"]): m.get_switchable_as_dense("Load", "p_set")[name].reindex(m.snapshots).to_numpy(float)}
        out.draw[name] = places
    for r in resources:
        if r.kind in (REDUCE, SERVE):
            mwh = float(_series(m, "generators", "p", flex_network.UNSERVED + r.name) @ hours)
            out.given_up_mwh += mwh
            out.own_cost += mwh * float(r.cost or 0.0)
        elif r.kind == SHIFT:
            out.moved_mwh += float(np.abs(_series(m, "stores", "p", LOAD_STORE + r.load)) @ hours) / 2.0
    out.own_cost += flex_windows.cost_of_moving(m, moves)
    return out


def reference(network: pypsa.Network, resources: list[FlexResource], *, loads: Iterable[str] = (), coarse: bool = False, relaxed: bool = False,
              rest: dict[str, Rest] | None = None) -> Schedule:
    """What the demand draws when its flexibility is not used. ``loads``: further loads to report, as they are.

    ``network`` has the loads and buses, not the components of the resources. Raises ``ValueError`` when the resources contradict it or themselves.
    """
    rank: dict[str, float] = {}
    for served in dict.fromkeys(r.load for r in resources if r.kind == SITE):
        own = next((r.bus for r in resources if r.kind == SERVE and r.name == served), None) or (bus_of(network, served) if served in network.loads.index else "")
        for k, r in enumerate(sorted((r for r in resources if r.kind == SITE and r.load == served), key=lambda r: r.bus != own)):
            rank[r.name] = k / (r.factor or 1.0)
    step = 10.0 * (1.0 + len(rank))
    last = step * (len(network.snapshots) + 1)
    order = {SITE: lambda r: rank[r.name], SHIFT: lambda r: step, REDUCE: lambda r: last, SERVE: lambda r: None if r.cost is None else last}
    plain = [replace(r, cost=order[r.kind](r)) for r in resources]
    m = _alone(network, plain, loads)
    moves = flex_network.apply(m, plain, [], coarse=coarse, relaxed=relaxed, rest=rest)
    for r in plain:
        if flex_network.SERVE_LINK + r.name in m.links.index:
            m.links_t.marginal_cost[flex_network.SERVE_LINK + r.name] = pd.Series(step * np.arange(len(m.snapshots)), index=m.snapshots)
    _solve(m, moves)
    out = _read(m, resources, [replace(move, move_cost=next((float(r.cost or 0.0) for r in resources if r.name == move.name), 0.0)) for move in moves])
    _log.info("reference schedule: %d demand(s), %d snapshots", len(out.draw), len(m.snapshots))
    return out


def against_prices(network: pypsa.Network, resources: list[FlexResource], prices: dict[str, np.ndarray], *, loads: Iterable[str] = (),
                   own_mw: np.ndarray | None = None, own_worth: np.ndarray | None = None) -> Schedule:
    """The schedule of least cost at ``prices`` (bus -> currency/MWh by snapshot).

    ``own_mw``: energy of its own the buyer can cover its draw with (MW); ``own_worth``: what a covered MWh is worth more than one that is not
    (currency/MWh, not below 0).
    """
    m = _alone(network, resources, loads)
    moves = flex_network.apply(m, resources, [])
    for bus in [g.removeprefix(MARKET) for g in m.generators.index if g.startswith(MARKET)]:
        m.generators_t.marginal_cost[MARKET + bus] = pd.Series(np.asarray(prices[bus], dtype=float), index=m.snapshots)

    def cover(n: pypsa.Network, snapshots: pd.Index) -> None:
        bought = n.model["Generator-p"].sel(name=[g for g in n.generators.index if g.startswith(MARKET)]).sum("name")
        time = n.model["Generator-p"].indexes["snapshot"]

        def along(values: np.ndarray) -> xr.DataArray:
            return xr.DataArray(np.asarray(values, dtype=float), coords={"snapshot": time}, dims=["snapshot"])

        own = n.model.add_variables(lower=0, upper=along(own_mw), name="flex-own_use")
        n.model.add_constraints(own - bought <= 0, name="flex-own_use_most")
        worth = along(np.asarray(own_worth) * flex_windows.objective_weights(n, snapshots))
        n.model.objective.expression = n.model.objective.expression - (own * worth).sum()

    use = own_mw is not None and own_worth is not None and bool(np.any(np.asarray(own_worth) > 0))
    _solve(m, moves, cover if use else None)
    return _read(m, resources, moves)


# ── the system without flexibility ──────────────────────────────────────────────

#: Name under which a rolling run hands the rest of its reference schedule to a new MT, and prefix of the loads that hold it.
REST_NAME = "flexible-demand-fixed"
FIXED = "flexfixed_"


def hold(network: pypsa.Network, resources: list[FlexResource], notes: list[str], *, coarse: bool = False, relaxed: bool = False,
         given: dict[str, Any] | None = None) -> pd.DataFrame:
    """Put the reference schedule into ``network`` as plain loads and take the old demand-response components out. Returns the loads (MW).

    ``given``: the schedule of the rolling run this one belongs to (:func:`so_far`), used instead of working out a new one.
    """
    moved = [str(link).removeprefix(LOAD_LINK) for link in network.links.index if str(link).startswith(LOAD_LINK)]
    if given is not None:
        plan = _spread(given, network)
    elif not resources:
        plan = {}
    else:
        schedule = reference(network, resources, coarse=coarse, relaxed=relaxed)
        names, plan = _load_names(network, schedule), {}
        for served, places in schedule.draw.items():
            for bus, mw in places.items():
                plan[names[served, bus]] = (bus, mw)
    for load in moved:
        network.loads.at[load, "bus"] = bus_of(network, load)
    for component, prefix in (("Store", LOAD_STORE), ("Link", LOAD_LINK), ("Generator", LEGACY_PREFIX + "elastic_"), ("Bus", LOAD_BUS)):
        static = network.components[component].static
        if gone := [n for n in static.index if str(n).startswith(prefix)]:
            network.remove(component, gone)
    out = pd.DataFrame(index=network.snapshots)
    for name, (bus, mw) in plan.items():
        if name not in network.loads.index:
            network.add("Load", name, bus=bus, carrier=_carrier_of(network, name))
        network.loads.at[name, "bus"] = bus
        out[name] = mw
        network.loads_t.p_set[name] = pd.Series(mw, index=network.snapshots)
    network.meta[REST_NAME] = {name: bus for name, (bus, _) in plan.items()}
    if plan or moved:
        notes.append("Flexible demand stands still in this run (flexDemandFixed): it is served as it comes, work is done as soon as it can be, and each demand draws at its own "
                     "bus or its first site. The difference to a run without this setting is the value of the flexibility to the system.")
    return out


def _load_names(network: pypsa.Network, schedule: Schedule) -> dict[tuple[str, str], str]:
    """The load that holds each part: the load itself for the first place, a load of its own for the others and for ``serve`` work."""
    out = {}
    for served, places in schedule.draw.items():
        for k, bus in enumerate(places):
            name = served if k == 0 and served in network.loads.index else f"{FIXED}{served}" + (f"_{bus}" if k else "")
            if name != served and name in network.loads.index:
                raise ValueError(f"Flexible demand {served!r}: the model already has a load {name!r}. Rename it to run without flexibility.")
            out[served, bus] = name
    return out


def _carrier_of(network: pypsa.Network, name: str) -> str:
    return next((str(c) for c in network.loads.get("carrier", pd.Series(dtype=str)) if c), "") if name.startswith(FIXED) else ""


def so_far(network: pypsa.Network, plan: pd.DataFrame, at: int) -> dict[str, Any]:
    """The reference schedule from snapshot ``at`` on, as plain data for a run that starts there."""
    return {
        "times": [str(t) for t in plan.index[at:]], "hours": network.snapshot_weightings["stores"].reindex(plan.index).to_numpy(float)[at:].tolist(),
        "loads": {name: [network.meta[REST_NAME][name], [float(v) for v in plan[name].iloc[at:]]] for name in plan.columns},
    }


def _spread(given: dict[str, Any], network: pypsa.Network) -> dict[str, tuple[str, np.ndarray]]:
    """The schedule on the snapshots of this run, each the mean over the time to the next one."""
    times, hours = pd.DatetimeIndex(given["times"]), np.asarray(given["hours"], dtype=float)
    block = np.clip(np.searchsorted(network.snapshots.to_numpy(), times.to_numpy(), side="right") - 1, 0, len(network.snapshots) - 1)
    size = np.bincount(block, hours, len(network.snapshots))
    return {name: (bus, np.bincount(block, hours * np.asarray(mw, dtype=float), len(size)) / np.where(size > 0, size, 1.0)) for name, (bus, mw) in given["loads"].items()}
