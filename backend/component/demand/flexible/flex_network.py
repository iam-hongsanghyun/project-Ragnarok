"""Flexible demand on a PyPSA network: the components of each resource, the checks that need the network, and the outcome.

A load with a ``shift`` or ``reduce`` resource gets its own bus behind a one-way lossless link (``dr_<load>``, ``drlink_<load>``);
a store there moves energy in time and a priced generator stands for demand that is not served. ``serve`` work is a store that has to
be full at its deadline (``flex_<name>``). What no component can state is added in the solve (:mod:`.flex_windows`). Diagram: ``docs/flexible-demand.md`` section 3.

Algorithm:
    For a load with demand :math:`d_t` (MW), draw :math:`g_t`, reductions :math:`r_{k,t}`, energy ahead :math:`e_t` (MWh), step :math:`w_t` (h)

    $$ e_t = e_{t-1} + w_t \\left( g_t + \\sum_k r_{k,t} - d_t \\right), \\qquad 0 \\le e_t \\le E, \\qquad g_t \\ge 0 $$

    ASCII: e[t] = e[t-1] + w[t]*(g[t] + sum_k r[k,t] - d[t]);  0 <= e[t] <= E;  g[t] >= 0

    and for work of :math:`E` MWh by the deadline :math:`T`, with :math:`u_t` the part given up

    $$ \\sum_{t \\le T} w_t (g_t + u_t) = E $$

    ASCII: sum_{t <= T} w[t]*(g[t] + u[t]) = E

    All symbols and the limits: ``docs/ALGORITHM.md``.
"""
from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd
import pypsa

from backend.app.hook_registry.table import use

from .flex import (
    REDUCE,
    SERVE,
    SHIFT,
    SITE,
    FlexResource,
    HourValues,
    calendar_of,
    check_places,
    instant,
    level_values,
    per_hours,
)
from .flex_calls import Calls, count
from .flex_rest import Rest
from .flex_windows import Move, Site, objective_weights

time_units = use("network_engine.time_units")

LOAD_BUS, LOAD_LINK, LOAD_STORE = "dr_", "drlink_", "drstore_"
SERVE_BUS, SERVE_LINK, SERVE_STORE = "flex_", "flexlink_", "flexstore_"
#: The virtual node of a demand with several sites, and the link of each site into it.
NODE_BUS, SITE_LINK = "flexnode_", "flexsite_"
#: Demand that is not served, at a price. Results treat the prefix as unserved load and not as generation (``app/utils/shedding.py``).
UNSERVED = "load_shedding_elastic_"
UNSERVED_CARRIER = "Demand reduction"
#: The same of the price-elastic blocks, which are also rows of saved workbooks.
ELASTIC_CARRIER = "elastic_demand"
META_KEY = "ragnarok_flex_demand"
_TOL = 1e-6


# ── the components, shared with the old settings ────────────────────────────────────

def _bus_carrier(network: pypsa.Network, bus: str) -> str:
    # Keep the parent's carrier so the new bus introduces no phantom energy vector.
    return str(network.buses.at[bus, "carrier"]) if "carrier" in network.buses.columns else "AC"


def add_load_bus(network: pypsa.Network, load: str, p_nom: float) -> None:
    """Move ``load`` onto its own bus ``dr_<load>``, fed by a one-way lossless link of ``p_nom`` MW."""
    parent = str(network.loads.at[load, "bus"])
    network.add("Bus", LOAD_BUS + load, carrier=_bus_carrier(network, parent))
    network.loads.at[load, "bus"] = LOAD_BUS + load
    network.add("Link", LOAD_LINK + load, bus0=parent, bus1=LOAD_BUS + load, p_nom=p_nom, efficiency=1.0, marginal_cost=0.0)


def add_shift_store(network: pypsa.Network, load: str, energy_mwh: float) -> str:
    """The lossless store that lets the draw of ``load`` run ahead of its demand or behind it. It ends where it started."""
    network.add("Store", LOAD_STORE + load, bus=LOAD_BUS + load, e_nom=energy_mwh, e_cyclic=True, marginal_cost=0.0)
    return LOAD_STORE + load


def add_unserved(network: pypsa.Network, name: str, bus: str, p_nom: float, cost: float, carrier: str = UNSERVED_CARRIER) -> str:
    """Demand on ``bus`` that may stay unserved, up to ``p_nom`` MW at ``cost`` per MWh. Returns the generator's name."""
    generator = UNSERVED + name
    network.add("Generator", generator, bus=bus, carrier=carrier, p_nom=p_nom, marginal_cost=cost)
    network.generators_t.p_max_pu.loc[:, generator] = 1.0
    return generator


# ── limits by hour ──────────────────────────────────────────────────────────────────

class _Axis:
    """The snapshots of the run: their instants, investment periods and length in hours."""

    def __init__(self, network: pypsa.Network, coarse: bool = False, rest: dict[str, Rest] | None = None) -> None:
        snapshots = network.snapshots
        self.snapshots = snapshots
        multi = isinstance(snapshots, pd.MultiIndex)
        labels = snapshots.get_level_values(1) if multi else snapshots
        self.dated = isinstance(labels, pd.DatetimeIndex)
        self.instants = list(labels) if self.dated else [instant(x) for x in labels]
        self.periods = [int(p) for p in snapshots.get_level_values(0)] if multi else [None] * len(snapshots)
        self.hours = network.snapshot_weightings["stores"].reindex(snapshots).to_numpy(float)
        #: Hours a snapshot stands for in totals of generators (``e_sum_max``); in a sampled run more than its length.
        self.counted = network.snapshot_weightings["generators"].reindex(snapshots).to_numpy(float)
        #: The snapshots are block means (LT and MT of a chain): one that holds the start of a window belongs to it.
        self.coarse = coarse
        self._rest = rest

    def rest(self, r: FlexResource) -> Rest | None:
        """What a run before this one left of ``r``; ``None`` when this run starts from nothing."""
        return None if self._rest is None or r.kind == SITE else self._rest.get(r.name, Rest())

    def values(self, r: FlexResource, fixed: float | None, by_hour: HourValues, what: str) -> np.ndarray:
        """The limit in MW on each snapshot: the hourly value, else the fixed one."""
        out = np.empty(len(self.instants))
        for i, (t, p) in enumerate(zip(self.instants, self.periods)):
            value = by_hour.get((p, t), by_hour.get((None, t), fixed))
            if value is None:
                raise ValueError(f"Flexible demand {r.name!r}: no {what} power limit at {t}. Give every hour a value, or a fixed limit in the row.")
            out[i] = value
        return out

    def window(self, r: FlexResource) -> np.ndarray:
        """True on the snapshots from ``start`` to ``end``, both included."""
        who = f"Flexible demand {r.name!r}"
        #: One amount of energy for the whole window has to fit into the run. The energy of a period does not, nor does a load that moves.
        whole = (r.energy_mwh is not None or r.max_calls is not None) and not r.per and r.kind != SHIFT and self._rest is None
        inside = np.ones(len(self.instants), dtype=bool)
        bounds: dict[str, int] = {}
        for column in ("start", "end"):
            label = getattr(r, column)
            if not label:
                continue
            at = instant(label)
            if self.dated:
                if not isinstance(at, pd.Timestamp):
                    raise ValueError(f"{who}: {column} {label!r} is not a date and time.")
                if column == "start" and self.coarse:
                    inside &= np.array([t + pd.Timedelta(hours=h) > at for t, h in zip(self.instants, self.hours)])
                else:
                    inside &= np.array([t >= at if column == "start" else t <= at for t in self.instants])
                last = max(self.instants) + (pd.Timedelta(hours=float(self.hours[-1])) - pd.Timedelta(seconds=1) if self.coarse else pd.Timedelta(0))
                outside = at < min(self.instants) or at > last
            else:
                outside = at not in self.instants
                if not outside:
                    bounds[column] = self.instants.index(at)
                    position = np.arange(len(inside))
                    inside &= position >= bounds["start"] if column == "start" else position <= bounds["end"]
            if outside and (whole or not self.dated):
                raise ValueError(f"{who}: {column} {label} is outside the run ({self.instants[0]} to {self.instants[-1]}), "
                                 "so its window and energy cannot be met here.")
        if len(bounds) == 2 and bounds["start"] > bounds["end"]:
            raise ValueError(f"{who}: the window ends ({r.end}) before it starts ({r.start}).")
        if not inside.any() and whole:
            raise ValueError(f"{who}: no snapshot of the run lies in its window ({r.start or 'start of the run'} to {r.end or 'end of the run'}).")
        return inside

    def stretches(self) -> np.ndarray:
        """A number for each snapshot that goes up where the one before does not lead into it: another investment period, or a gap in time."""
        breaks = np.zeros(len(self.instants), dtype=int)
        for i in range(1, len(breaks)):
            gap = self.dated and (self.instants[i] - self.instants[i - 1]) / pd.Timedelta(hours=1) > self.hours[i - 1] * (1 + 1e-6)
            breaks[i] = gap or self.periods[i] != self.periods[i - 1]
        return np.cumsum(breaks)

    def groups(self, r: FlexResource, inside: np.ndarray) -> tuple[np.ndarray, list[float], list[str]]:
        """The periods of ``r``: ``(period of each snapshot, -1 outside the window; hours of each period; label of each)``.

        Without ``per`` the window is one period of any length (hours ``nan``); a ``shift`` then closes in every investment period.
        """
        if (rest := self.rest(r)) is not None:
            held = np.where(inside, rest.groups(self.instants, self.hours), -1)
            found = list(dict.fromkeys(held[held >= 0].tolist()))
            return (np.array([found.index(k) if k >= 0 else -1 for k in held], dtype=int), [math.nan] * len(found),
                    [str(self.instants[int(np.flatnonzero(held == k)[0])]) for k in found])
        keys: list[Any] = []
        length = per_hours(r.per) if r.per else None
        if r.per and not self.dated and length is None:
            raise ValueError(f"Flexible demand {r.name!r}: per {r.per} needs snapshots with dates. Give a number of hours instead, such as 24h.")
        origin: dict[Any, Any] = {}
        passed: dict[Any, float] = {}
        for i, (t, p) in enumerate(zip(self.instants, self.periods)):
            if not r.per:
                keys.append(p if r.kind == SHIFT else 0)
            elif length is not None:
                if self.dated:
                    first = instant(r.start) if r.start else origin.setdefault(p, t)
                    since = (t - first) / pd.Timedelta(hours=1)
                else:
                    since = passed.get(p, 0.0)
                    if inside[i]:
                        passed[p] = since + self.hours[i]
                keys.append((p, math.floor(since / length + 1e-9)))
            else:
                keys.append((p, _calendar(t, r.per)))
        number: dict[Any, int] = {}
        group = np.full(len(keys), -1)
        hours, labels = [], []
        for i in np.flatnonzero(inside):
            if keys[i] not in number:
                number[keys[i]] = len(number)
                hours.append(math.nan if not r.per else length if length is not None else _calendar_hours(self.instants[i], r.per))
                labels.append(str(self.instants[i]) + (f" ({self.periods[i]})" if self.periods[i] is not None else ""))
            group[i] = number[keys[i]]
        return group, hours, labels


def _calendar(t: pd.Timestamp, per: str) -> pd.Timestamp:
    """The first instant of the calendar period that holds ``t``. A week starts on Monday and a year in January unless ``per`` says otherwise
    (:func:`.flex.calendar_of`)."""
    day = t.normalize()
    name, month, first = calendar_of(per) or ("day", 1, 1)
    if name == "week":
        return day - pd.Timedelta(days=(day.weekday() - first) % 7)
    if name == "month":
        return day.replace(day=first) - pd.DateOffset(months=int(day.day < first))
    if name == "year":
        return day.replace(year=day.year - int((day.month, day.day) < (month, first)), month=month, day=first)
    return day


def _calendar_hours(t: pd.Timestamp, per: str) -> float:
    start = _calendar(t, per)
    name = per.partition("@")[0]
    return ((start + pd.DateOffset(**{f"{name}s": 1})) - start) / pd.Timedelta(hours=1)


def _limits(axis: _Axis, r: FlexResource) -> tuple[np.ndarray, np.ndarray]:
    """``(lower, upper)`` in MW by snapshot; both 0 outside the window."""
    inside = axis.window(r)
    low = np.where(inside, axis.values(r, r.p_min_mw or 0.0, r.p_min_by_hour, "lower"), 0.0)
    high = np.where(inside, axis.values(r, math.inf if r.p_max_mw is None and r.levels else r.p_max_mw, r.p_max_by_hour, "upper"), 0.0)
    if (wrong := np.flatnonzero(low > high + _TOL)).size:
        i = wrong[0]
        raise ValueError(f"Flexible demand {r.name!r}: the lower limit ({low[i]:g} MW) is above the upper limit ({high[i]:g} MW) at {axis.instants[i]}.")
    return low, high


def _totals(axis: _Axis, r: FlexResource, group: np.ndarray, hours: list[float], counted: np.ndarray) -> np.ndarray:
    """MWh of each period: ``energy_mwh``, and of a period that the run or the window covers in part, the same part of it. What is left of it,
    when a run before this one did a part."""
    if (rest := axis.rest(r)) is not None:
        return rest.energies(np.where(axis.window(r), rest.groups(axis.instants, axis.hours), -1), axis.instants)
    energy = float(r.energy_mwh or 0.0)
    return np.array([energy * (1.0 if math.isnan(h) else float(counted[group == k].sum()) / h) for k, h in enumerate(hours)])


def _in(r: FlexResource, labels: list[str], k: int) -> str:
    return f" in the {r.per if calendar_of(r.per) else 'period'} from {labels[k]}" if r.per else ""


def _set_limits(network: pypsa.Network, component: str, name: str, p_nom: float, low: np.ndarray, high: np.ndarray,
                ramp_mw_per_h: float | None, free: np.ndarray | None = None) -> np.ndarray | None:
    """Write the limits by hour and the rate of change. ``free``: snapshots whose change from the one before has no limit.

    Returns the largest change of each snapshot in MW, ``None`` without a rate of change.
    """
    c = network.components[component]
    for attribute, values in (("p_min_pu", low / p_nom), ("p_max_pu", high / p_nom)):
        c.dynamic[attribute][name] = pd.Series(values, index=network.snapshots)
    if ramp_mw_per_h is None:
        return None
    change = ramp_mw_per_h * time_units.step_hours(network)[0]
    share = min(1.0, change / p_nom)  # PyPSA: a share of p_nom per snapshot
    if free is None or not free.any():
        c.static.loc[name, ["ramp_limit_up", "ramp_limit_down"]] = share
        return np.full(len(low), change)
    for attribute in ("ramp_limit_up", "ramp_limit_down"):
        c.dynamic[attribute][name] = pd.Series(np.where(free, np.nan, share), index=network.snapshots)
    return np.where(free, np.inf, change)


def _demand(network: pypsa.Network, load: str) -> np.ndarray:
    return network.get_switchable_as_dense("Load", "p_set")[load].reindex(network.snapshots).to_numpy(float)


def _refuse_existing(network: pypsa.Network, r: FlexResource, names: dict[str, str]) -> None:
    for component, name in names.items():
        if name in network.components[component].static.index:
            raise ValueError(f"Flexible demand {r.name!r}: the model already has {name!r} in {component}. Rename the resource or that row.")


# ── build ───────────────────────────────────────────────────────────────────────────

def apply(network: pypsa.Network, resources: list[FlexResource], notes: list[str], *, windows: bool = False, coarse: bool = False,
          relaxed: bool = False, rest: dict[str, Rest] | None = None) -> list[Move]:
    """Add the components of every resource. Raises ``ValueError`` when one contradicts the network or itself.

    ``windows``: the run is solved in windows, so whole-run conditions of PyPSA (a cyclic store, ``e_sum_max``) are not used.
    ``coarse``: the snapshots are block means of a chain stage.
    ``relaxed``: limits on calls without on/off variables (chain stages, Force LP).
    ``rest``: what a run before this one left of each resource (:mod:`.flex_rest`); one that is not named has finished.
    Returns what the solve needs to know (:mod:`.flex_windows`). The resources as built are kept in ``network.meta``.
    """
    if not resources:
        return []
    check_places(resources, network.loads.index, network.buses.index)
    axis = _Axis(network, coarse, rest)
    if UNSERVED_CARRIER not in network.carriers.index and any(r.cost is not None and r.kind in (REDUCE, SERVE) for r in resources):
        network.add("Carrier", UNSERVED_CARRIER)
    built: list[dict[str, Any]] = []
    moves: list[Move] = []
    sites = {served: [r for r in resources if r.kind == SITE and r.load == served] for served in dict.fromkeys(r.load for r in resources if r.kind == SITE)}
    for load in dict.fromkeys(r.load for r in resources if r.load):
        if load in network.loads.index:
            node = _add_sites(network, axis, load, str(network.loads.at[load, "bus"]), sites[load], notes, built) if load in sites else []
            _add_on_load(network, axis, load, [r for r in resources if r.load == load and r.kind != SITE], node, notes, windows, relaxed or coarse, built, moves)
    for r in resources:
        if r.kind == SERVE:
            if (left := axis.rest(r)) is not None and sum(left.energy) <= _TOL * max(1.0, left.level):
                notes.append(f"Flexible demand {r.name}: its work is done before this run starts.")
                continue
            node = _add_sites(network, axis, r.name, r.bus, sites[r.name], notes, built) if r.name in sites else []
            _add_serve(network, axis, r, node, notes, built, moves)
    if built:
        notes.append("Flexible demand: " + ", ".join(f"{b['name']} ({b['kind']}, {b['place']})" for b in built) + ".")
    network.meta[META_KEY] = built
    return moves


def _built(r: FlexResource, axis: _Axis, group: np.ndarray, labels: list[str]) -> dict[str, Any]:
    """The resource as plain data: ``network.meta`` is exported with the network."""
    out: dict[str, Any] = {"name": r.name, "kind": r.kind, "place": r.place, "energyMwh": r.energy_mwh, "cost": r.cost}
    if r.per:
        out |= {"per": r.per, "from": labels, "group": [int(k) for k in group]}
    return out


def _add_sites(network: pypsa.Network, axis: _Axis, served: str, own_bus: str, rows: list[FlexResource], notes: list[str], built: list[dict[str, Any]]) -> list[Site]:
    """The virtual node of ``served`` and a one-way link into it from the bus of each site: 1 MWh served takes ``factor`` MWh there."""
    node = NODE_BUS + served
    _refuse_existing(network, rows[0], {"buses": node})
    network.add("Bus", node, carrier=_bus_carrier(network, own_bus))
    out = []
    for r in rows:
        low, high = _limits(axis, r)
        link, p_nom, factor = SITE_LINK + r.name, float(high.max()), r.factor or 1.0
        if p_nom <= 0:
            notes.append(f"Flexible demand {r.name}: draws nothing in this run, because its window lies outside it or its limit is 0.")
            continue
        _refuse_existing(network, r, {"links": link})
        network.add("Link", link, bus0=r.bus, bus1=node, p_nom=p_nom, efficiency=1.0 / factor, marginal_cost=float(r.cost or 0.0))
        out.append(Site(link, low, high, factor, _set_limits(network, "links", link, p_nom, low, high, r.ramp_mw_per_h)))
        built.append({**_built(r, axis, np.zeros(0), []), "serves": served, "factor": factor})
    if not out:
        raise ValueError(f"Flexible demand {rows[0].name!r}: no site of {served!r} can draw anything in this run.")
    notes.append(f"Flexible demand: {served} draws at its sites ({', '.join(dict.fromkeys(r.bus for r in rows))})"
                 + ("." if any(r.bus == own_bus for r in rows) else f" and no longer at {own_bus}, which is not one of them."))
    return out


def _through_sites(axis: _Axis, who: str, low: np.ndarray, high: np.ndarray, sites: list[Site]) -> tuple[np.ndarray, np.ndarray]:
    """The limits of a demand, narrowed to what its sites can and have to serve in each hour. Raises when nothing is left."""
    if not sites:
        return low, high
    least = sum((s.low / s.factor for s in sites), np.zeros(len(low)))
    most = sum((s.high / s.factor for s in sites), np.zeros(len(low)))
    if (much := np.flatnonzero(least > high + _TOL)).size:
        i = much[0]
        raise ValueError(f"{who}: at {axis.instants[i]} the lower limits of the sites serve {least[i]:g} MW, but it can take {high[i]:g} MW at most.")
    if (short := np.flatnonzero(most < low - _TOL)).size:
        i = short[0]
        raise ValueError(f"{who}: at {axis.instants[i]} the sites can serve {most[i]:g} MW together, but it needs {low[i]:g} MW.")
    return np.maximum(low, least), np.maximum(np.minimum(high, most), np.maximum(low, least))


def _add_on_load(network: pypsa.Network, axis: _Axis, load: str, resources: list[FlexResource], sites: list[Site], notes: list[str], windows: bool,
                 relaxed: bool, built: list[dict[str, Any]], moves: list[Move]) -> None:
    demand = _demand(network, load)
    if (demand < -_TOL).any():
        raise ValueError(f"Flexible demand {resources[0].name if resources else load!r}: the load {load!r} is below 0 in some hours, so it feeds in and cannot be flexible demand.")
    limits = {r.name: _limits(axis, r) for r in resources}
    groups = {r.name: axis.groups(r, axis.window(r)) for r in resources}
    shift = next((r for r in resources if r.kind == SHIFT), None)
    calls = {}
    for r in resources:
        if r.in_calls:
            calls[r.name] = c = _calls(axis, r, demand, limits[r.name], shift is not None, groups[r.name], relaxed)
            limits[r.name] = np.zeros(len(demand)), np.where(c.can, c.high, 0.0)  # nothing happens outside a call
    if shift is not None and not (groups[shift.name][0] >= 0).any():
        notes.append(f"Flexible demand {shift.name}: nothing moves in this run, because its window lies outside it.")
        shift = None
    reduce = []
    for r in resources:
        if r.kind != REDUCE:
            continue
        low, high = limits[r.name]
        if not (np.minimum(high, demand) > 0).any():
            notes.append(f"Flexible demand {r.name}: nothing to do in this run, because its window lies outside it or its limit or the load is 0.")
            continue
        reduce.append(r)
        if r.energy_mwh is None:
            continue
        group, hours, labels = groups[r.name]
        for k, most_energy in enumerate(_totals(axis, r, group, hours, axis.counted)):
            planned = float(low[group == k] @ axis.counted[group == k])
            if planned > most_energy + _TOL * max(1.0, planned):
                raise ValueError(f"Flexible demand {r.name!r}: the lower limit alone reduces {planned:g} MWh{_in(r, labels, k)}, more than energy_mwh ({most_energy:g}).")
    least = sum((limits[r.name][0] for r in reduce), np.zeros(len(demand)))
    most = np.minimum(sum((limits[r.name][1] for r in reduce), np.zeros(len(demand))), demand)
    if (over := np.flatnonzero(least > demand + _TOL)).size:
        names = ", ".join(r.name for r in reduce if limits[r.name][0][over[0]] > 0)
        raise ValueError(f"Flexible demand {names}: the lower limit asks to reduce {least[over[0]]:g} MW at {axis.instants[over[0]]}, "
                         f"but the load {load!r} is {demand[over[0]]:g} MW.")
    # A window counts on the reductions of later ones. Those that come in calls may not be there, so it does without them where it can.
    sure = np.minimum(sum((limits[r.name][1] for r in reduce if r.name not in calls), np.zeros(len(demand))), demand)
    own_bus = LOAD_LINK + load in network.links.index and str(network.loads.at[load, "bus"]) == LOAD_BUS + load  # moved by the old settings
    who = f"Flexible demand: the load {load!r} with its sites"
    if sites and not own_bus:
        outside = groups[shift.name][0] < 0 if shift is not None else np.ones(len(demand), dtype=bool)
        fixed = _through_sites(axis, who, np.where(outside, demand - most, 0.0), np.where(outside, demand - least, np.inf), sites)
        if shift is not None:
            low, high = limits[shift.name]
            narrowed = _through_sites(axis, who, np.where(outside, 0.0, low), np.where(outside, np.inf, high), sites)
            limits[shift.name] = np.where(outside, 0.0, narrowed[0]), np.where(outside, 0.0, narrowed[1])
        elif any(s.ramp is not None for s in sites):
            can = sum((s.high / s.factor for s in sites), np.zeros(len(demand)))
            fixed = np.minimum(np.maximum(fixed[0], demand - sure), np.maximum(can, fixed[0])), fixed[1]
            moves.append(Move(load, SITE, fixed[0], fixed[1], np.zeros(len(demand), dtype=int), None, sites=sites))
        network.loads.at[load, "bus"] = NODE_BUS + load
    elif sites:
        network.links.at[LOAD_LINK + load, "bus0"] = NODE_BUS + load
    if shift is None and not reduce:
        return
    if shift is not None:
        _check_shift(axis, shift, load, demand, limits[shift.name], least, most, groups[shift.name])
    if own_bus and shift is not None:
        raise ValueError(f"Flexible demand {shift.name!r}: the load {load!r} already moves in time by the demand response settings (link {LOAD_LINK + load}). "
                         "Turn those off for this load, or remove their rows, or remove this resource.")
    if not own_bus:
        some = shift or reduce[0]
        _refuse_existing(network, some, {"buses": LOAD_BUS + load, "links": LOAD_LINK + load, "stores": LOAD_STORE + load})
        add_load_bus(network, load, float(demand.max()))
    if shift is not None:
        try:
            _check_shift(axis, shift, load, demand, limits[shift.name], least, sure, groups[shift.name])
        except ValueError:  # it needs the calls as well
            sure = most
        moves.append(_add_shift(network, axis, shift, load, demand, limits[shift.name], least, sure, groups[shift.name], windows))
        moves[-1].sites = moves[-1].places = sites
        built.append(_built(shift, axis, groups[shift.name][0], groups[shift.name][2]))
    for r in reduce:
        low, high = limits[r.name]
        group, hours, labels = groups[r.name]
        _refuse_existing(network, r, {"generators": UNSERVED + r.name})
        generator = add_unserved(network, r.name, LOAD_BUS + load, float(high.max()), float(r.cost or 0.0))
        c = calls.get(r.name)
        ramp = _set_limits(network, "generators", generator, float(high.max()), low, high, r.ramp_mw_per_h if c is None else None)
        move = Move(r.name, REDUCE, low, np.minimum(high, demand), group, ("Generator", generator), ramp=ramp, calls=c, link=LOAD_LINK + load, places=sites)
        if c is not None:
            _note_calls(axis, r, c, group, notes)
        if r.energy_mwh is not None and (windows or r.per or axis.rest(r) is not None):
            move.totals = _totals(axis, r, group, hours, axis.counted)
        elif r.energy_mwh is not None:
            network.generators.at[generator, "e_sum_max"] = r.energy_mwh
        moves.append(move)
        built.append(_built(r, axis, group, labels))
        if c is not None:
            built[-1]["relaxed"] = c.relaxed
            if not c.relaxed:
                built[-1] |= {"onAbove": float(c.low[c.can].min()) / 2 if c.can.any() else 0.0, "stretch": [int(x) for x in c.stretch]}


def _calls(axis: _Axis, r: FlexResource, demand: np.ndarray, limits: tuple[np.ndarray, np.ndarray], moves_too: bool,
           groups: tuple[np.ndarray, list[float], list[str]], relaxed: bool) -> Calls:
    """The limits on the calls of ``r``. Raises when no call can keep them."""
    who = f"Flexible demand {r.name!r}"
    low, high = limits
    inside = groups[0] >= 0
    rest = axis.rest(r) or Rest()
    if rest.resting:  # no call may start yet
        high = np.where(np.cumsum(axis.hours) <= rest.resting + _TOL, 0.0, high)
    if not moves_too:  # the load can only be reduced by what it uses; a buffer could take more
        high = np.minimum(high, demand)
    levels = None
    if r.levels:
        mw = np.array([value * demand if share else np.full(len(demand), value) for value, share in level_values(r.levels)])
        levels = np.where((mw >= low - _TOL) & (mw <= high + _TOL) & inside, mw, 0.0)
        high = levels.max(axis=0)
        low = np.where(levels > _TOL, levels, np.inf).min(axis=0)
        low = np.where(np.isfinite(low), low, 0.0)
    elif (blank := np.flatnonzero(inside & (high > 0) & (low <= 0))).size:
        raise ValueError(f"{who}: limits on calls need a lower limit above 0 in every hour in which it can be called, but it is 0 at {axis.instants[blank[0]]}.")
    step = _step(axis)
    if not relaxed and r.max_call_h is not None and r.max_call_h < step - _TOL:
        raise ValueError(f"{who}: the longest call ({r.max_call_h:g} h) is shorter than a snapshot ({step:g} h). Use shorter snapshots, or a longer call.")
    ramp = None if r.ramp_mw_per_h is None or relaxed else r.ramp_mw_per_h * step
    c = Calls(low, high, axis.hours, axis.stretches(), levels, None if r.max_calls is None else int(r.max_calls), r.min_call_h or 0.0, r.max_call_h, r.rest_h or 0.0, ramp, relaxed,
              rest.begun, rest.going_on, rest.hours_left)
    if relaxed:
        return c
    if c.longest is not None and (long := next((k for t, k in enumerate(c.lasts) if k and c.end[t + k - 1] - c.begin[t] > c.longest + _TOL), None)):
        raise ValueError(f"{who}: in snapshots of {step:g} h the shortest call takes {long} of them, longer than the longest call ({c.longest:g} h).")
    if r.energy_mwh is not None and c.smallest() > r.energy_mwh + _TOL:
        raise ValueError(f"{who}: the smallest call takes {c.smallest():g} MWh, more than energy_mwh ({r.energy_mwh:g}).")
    if c.most is not None and (axis.counted > axis.hours * (1 + 1e-9)).any():
        for k, length in enumerate(groups[1]):
            if math.isnan(length) or float(axis.hours[groups[0] == k].sum()) < length - _TOL:
                raise ValueError(f"{who}: this run solves a sample of the time, so max_calls can only be kept in a period that it solves in full, such as per day.")
    return c


def _step(axis: _Axis) -> float:
    """The time step of the run in hours: its shortest snapshot."""
    return float(axis.hours[axis.hours > 0].min())


def _note_calls(axis: _Axis, r: FlexResource, c: Calls, group: np.ndarray, notes: list[str]) -> None:
    if c.relaxed:
        kept = "the longest time that calls can last in all" if c.longest is not None else "only the upper limit and the energy"
        notes.append(f"Flexible demand {r.name}: this run has no on/off decisions (a chain's LT and MT, or Force LP), so its limits on calls are relaxed. Kept: {kept}. "
                     "The levels, the least reduction, the rate of change and the calls themselves are not kept, so its use here is an upper estimate.")
        return
    if not c.lasts.any():
        notes.append(f"Flexible demand {r.name}: no call fits into this run, because its limits or the load leave no stretch as long as the shortest call.")
    notes.append(f"Flexible demand {r.name}: its limits on calls need on/off variables ({int(c.can.sum()) * (1 if c.levels is None else len(c.levels))}). A run with "
                 "on/off variables has no shadow prices, so its marginal prices are not reliable; run with Force LP for prices.")


def _add_shift(network: pypsa.Network, axis: _Axis, r: FlexResource, load: str, demand: np.ndarray, limits: tuple[np.ndarray, np.ndarray],
               least: np.ndarray, most: np.ndarray, groups: tuple[np.ndarray, list[float], list[str]], windows: bool) -> Move:
    low, high = limits
    group, reach = groups[0], float(r.energy_mwh or 0.0)
    link, inside = LOAD_LINK + load, group >= 0
    if not inside.all():  # outside the window the load draws what it uses, whatever the limits say
        high = np.where(inside, high, demand)
    p_nom = float(high.max())
    network.links.at[link, "p_nom"] = p_nom
    free = None if inside.all() else ~(inside & np.roll(inside, 1))
    move = Move(r.name, SHIFT, low, high, group, ("Link", link), link=link, store=LOAD_STORE + load, demand=demand - least,
                relief=most - least if (most > least).any() else None, move_cost=float(r.cost or 0.0),
                ramp=_set_limits(network, "links", link, p_nom, low, high, r.ramp_mw_per_h, free))
    store = add_shift_store(network, load, reach)
    rest = axis.rest(r)
    if not (windows or r.per or r.start or r.end or rest is not None):
        if isinstance(network.snapshots, pd.MultiIndex):  # nothing is carried from one investment period to the next
            network.stores.at[store, "e_cyclic_per_period"] = True
        return move
    # The level counts from the demand: above 0 the load has drawn ahead of it, below 0 it is behind. It is 0 where a period ends and outside the window.
    closes = ~inside | (group != np.append(group[1:], -1))
    move.level_low, move.level_high, move.reach = np.where(closes, 0.0, -reach), np.where(closes, 0.0, reach), reach
    network.stores.at[store, "e_cyclic"] = False
    if rest is not None:
        network.stores.at[store, "e_initial"], move.past = rest.level, rest.past
    network.stores_t.e_min_pu[store] = pd.Series(move.level_low / reach, index=network.snapshots)
    network.stores_t.e_max_pu[store] = pd.Series(move.level_high / reach, index=network.snapshots)
    return move


def _check_shift(axis: _Axis, r: FlexResource, load: str, demand: np.ndarray, limits: tuple[np.ndarray, np.ndarray],
                 least: np.ndarray, most: np.ndarray, groups: tuple[np.ndarray, list[float], list[str]]) -> None:
    """Conditions every schedule needs: enough and not too much energy in each period, and in one hour with the whole buffer."""
    low, high = limits
    who = f"Flexible demand {r.name!r}"
    if high.max() <= 0:
        raise ValueError(f"{who}: the upper limit is 0 in every hour.")
    group, _, labels = groups
    ahead = 0.0 if (rest := axis.rest(r)) is None else rest.level  # drawn before the run for use in it, below 0 the other way round
    for k in range(len(labels)):
        at = group == k
        period = next((p for p, own in zip(axis.periods, at) if own), None)
        where = _in(r, labels, k) or (f" in {period}" if period is not None else "")
        held = ahead if k == 0 else 0.0
        need, reach = float((demand - most)[at] @ axis.hours[at]) - held, float(high[at] @ axis.hours[at])
        if reach < need * (1 - 1e-9) - _TOL:
            raise ValueError(f"{who}: the upper limit lets the load {load!r} draw {reach:g} MWh{where}, but it needs {need:g} MWh.")
        room, forced = float((demand - least)[at] @ axis.hours[at]) - held, float(low[at] @ axis.hours[at])
        if forced > room * (1 + 1e-9) + _TOL:
            raise ValueError(f"{who}: the lower limit makes the load {load!r} draw {forced:g} MWh{where}, but it uses only {room:g} MWh.")
    inside = group >= 0
    swing = float(r.energy_mwh or 0.0) / axis.hours
    if (short := np.flatnonzero(inside & (high + swing < demand - most - _TOL))).size:
        i = short[0]
        raise ValueError(f"{who}: at {axis.instants[i]} the load {load!r} needs {demand[i]:g} MW, but the upper limit ({high[i]:g} MW) "
                         f"and energy_mwh ({r.energy_mwh:g}) cannot cover it.")
    if (much := np.flatnonzero(inside & (low - swing > demand - least + _TOL))).size:
        i = much[0]
        raise ValueError(f"{who}: at {axis.instants[i]} the lower limit ({low[i]:g} MW) is more than the load {load!r} ({demand[i]:g} MW) and energy_mwh can take up.")


def _add_serve(network: pypsa.Network, axis: _Axis, r: FlexResource, sites: list[Site], notes: list[str], built: list[dict[str, Any]], moves: list[Move]) -> None:
    low, high = _limits(axis, r)
    who = f"Flexible demand {r.name!r}"
    group, hours, labels = axis.groups(r, axis.window(r))
    if not labels:
        notes.append(f"Flexible demand {r.name}: nothing to do in this run, because its window lies outside it.")
        return
    low, high = _through_sites(axis, who + " with its sites", low, high, sites)
    rest = axis.rest(r)
    energy, before = _totals(axis, r, group, hours, axis.hours), 0.0 if rest is None else rest.level
    for k, needed in enumerate(energy):
        at = group == k
        reach, forced = float(high[at] @ axis.hours[at]), float(low[at] @ axis.hours[at])
        if rest is not None and reach < needed <= reach + _TOL * max(1.0, before + needed):  # the tolerance of the solver before
            needed = energy[k] = reach
        if forced > needed * (1 + 1e-9) + _TOL:
            raise ValueError(f"{who}: the lower limit draws {forced:g} MWh {_in(r, labels, k).strip() or 'in its window'}, more than energy_mwh ({needed:g}).")
        if r.cost is None and reach < needed * (1 - 1e-9) - _TOL:
            raise ValueError(f"{who}: with the upper limit it can draw {reach:g} MWh {_in(r, labels, k).strip() or 'by the deadline'}, but it needs {needed:g} MWh. "
                             "Raise the limit, widen the window, or give a cost for the energy that is not served.")
    bus, link, store = SERVE_BUS + r.name, SERVE_LINK + r.name, SERVE_STORE + r.name
    _refuse_existing(network, r, {"buses": bus, "links": link, "stores": store, "generators": UNSERVED + r.name})
    network.add("Bus", bus, carrier=_bus_carrier(network, r.bus))
    p_nom = float(high.max())
    if p_nom <= 0:
        raise ValueError(f"{who}: the upper limit is 0 in its whole window.")
    network.add("Link", link, bus0=NODE_BUS + r.name if sites else r.bus, bus1=bus, p_nom=p_nom, efficiency=1.0, marginal_cost=0.0)
    move = Move(r.name, SERVE, low, high, group, ("Link", link), store=store, demand=np.zeros(len(low)), relief=None if r.cost is None else np.full(len(low), np.inf), sites=sites, places=sites, link=link,
                ramp=_set_limits(network, "links", link, p_nom, low, high, r.ramp_mw_per_h))
    # The store only fills: nothing on its bus takes energy out. At the end of each period it has to hold the work of all periods so far.
    after = before + np.cumsum(energy)
    total = float(after[-1])
    floor, ceiling = np.zeros(len(group)), np.full(len(group), total)
    last = -1
    for k in range(len(energy)):
        own = np.flatnonzero(group == k)
        floor[own[-1]:] = after[k]
        ceiling[last + 1:own[-1] + 1] = after[k]
        last = own[-1]
    move.level_low, move.level_high = floor, ceiling
    network.add("Store", store, bus=bus, e_nom=total, e_initial=before, e_cyclic=False, marginal_cost=0.0)
    network.stores_t.e_min_pu[store] = pd.Series(floor / total, index=network.snapshots)
    if len(energy) > 1:
        network.stores_t.e_max_pu[store] = pd.Series(ceiling / total, index=network.snapshots)
    if r.cost is not None:
        add_unserved(network, r.name, bus, float(energy.max()) / float(axis.hours[axis.hours > 0].min()), r.cost)
    moves.append(move)
    built.append(_built(r, axis, group, labels))


# ── outcome ─────────────────────────────────────────────────────────────────────────

def names_built(network: pypsa.Network) -> set[str]:
    """Links and generators that belong to resources of the format, so the blocks of the old settings leave them out."""
    out: set[str] = set()
    for b in network.meta.get(META_KEY) or []:
        out.add(UNSERVED + b["name"])
        if b["kind"] == SHIFT or (b["kind"] == REDUCE and LOAD_STORE + b["place"] not in network.stores.index):
            out.add(LOAD_LINK + b["place"])
    return out


def outcome(network: pypsa.Network) -> dict[str, Any] | None:
    """Result block ``flexDemand``: per resource the energy moved, reduced or served, what stayed unserved, its cost and highest power."""
    built = network.meta.get(META_KEY) or []
    if not built or not getattr(network, "is_solved", False):
        return None
    hours = network.snapshot_weightings["generators"].reindex(network.snapshots).to_numpy(float)
    paid = objective_weights(network, network.snapshots)

    def series(frame: pd.DataFrame, name: str) -> np.ndarray:
        return frame[name].reindex(network.snapshots).fillna(0.0).to_numpy(float) if name in frame.columns else np.zeros(len(hours))

    rows = []
    for b in built:
        name, kind = b["name"], b["kind"]
        given_up = series(network.generators_t.p, UNSERVED + name).clip(min=0.0)
        if kind == SHIFT:
            store, power = series(network.stores_t.p, LOAD_STORE + b["place"]), series(network.links_t.p0, LOAD_LINK + b["place"])
            energy, priced = store.clip(min=0.0), np.abs(store) / 2.0
        elif kind == SITE:
            energy = power = priced = series(network.links_t.p0, SITE_LINK + name)
        elif kind == SERVE:
            energy = power = series(network.links_t.p0, SERVE_LINK + name)
            priced = given_up
        else:
            energy = power = priced = given_up
        row = {
            "name": name, "kind": kind, "place": b["place"], "energyMWh": round(float(energy @ hours), 3), "peakMW": round(float(power.max()), 3),
            "unservedMWh": round(float(given_up @ hours), 3) if kind == SERVE else None,
            "cost": None if b["cost"] is None else round(float(priced @ paid) * b["cost"], 2),
        }
        if kind == SITE:
            row |= {"serves": b["serves"], "servedMWh": round(float(energy @ hours) / b["factor"], 3)}
        begins = None
        if "relaxed" in b:
            row |= {"callsRelaxed": b["relaxed"]}
            if not b["relaxed"]:
                begins, longest = count(power > b["onAbove"], np.asarray(b["stretch"]), network.snapshot_weightings["stores"].reindex(network.snapshots).to_numpy(float))
                row |= {"calls": int(begins.sum()), "longestCallH": round(longest, 3)}
        if b.get("per"):
            group = np.asarray(b["group"])
            row |= {"per": b["per"], "periods": [
                {"from": label, "energyMWh": round(float((energy * hours)[group == k].sum()), 3), **({} if begins is None else {"calls": int(begins[group == k].sum())})}
                for k, label in enumerate(b["from"])]}
        rows.append(row)
    return {"resources": rows}
