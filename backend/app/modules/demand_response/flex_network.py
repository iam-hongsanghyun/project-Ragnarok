"""Flexible demand on a PyPSA network: the components of each resource, the checks that need the network, and the outcome.

A load with a ``shift`` or ``reduce`` resource gets its own bus behind a one-way lossless link (``dr_<load>``, ``drlink_<load>``);
a store there moves energy in time and a priced generator stands for demand that is not served. ``serve`` work is a store that has to
be full at its deadline (``flex_<name>``). Only ordinary PyPSA components are used. Diagram: ``docs/flexible-demand.md`` section 3.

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

from typing import Any

import numpy as np
import pandas as pd
import pypsa

from backend.pypsa.network import time_units

from .flex import REDUCE, SERVE, SHIFT, FlexResource, HourValues, check_places, instant

LOAD_BUS, LOAD_LINK, LOAD_STORE = "dr_", "drlink_", "drstore_"
SERVE_BUS, SERVE_LINK, SERVE_STORE = "flex_", "flexlink_", "flexstore_"
#: Demand that is not served, at a price. Results treat the prefix as unserved load and not as generation (``pypsa/utils/shedding.py``).
UNSERVED = "load_shedding_elastic_"
UNSERVED_CARRIER = "elastic_demand"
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


def add_unserved(network: pypsa.Network, name: str, bus: str, p_nom: float, cost: float) -> str:
    """Demand on ``bus`` that may stay unserved, up to ``p_nom`` MW at ``cost`` per MWh. Returns the generator's name."""
    generator = UNSERVED + name
    network.add("Generator", generator, bus=bus, carrier=UNSERVED_CARRIER, p_nom=p_nom, marginal_cost=cost)
    network.generators_t.p_max_pu.loc[:, generator] = 1.0
    return generator


# ── limits by hour ──────────────────────────────────────────────────────────────────

class _Axis:
    """The snapshots of the run: their instants, investment periods and length in hours."""

    def __init__(self, network: pypsa.Network) -> None:
        snapshots = network.snapshots
        self.snapshots = snapshots
        multi = isinstance(snapshots, pd.MultiIndex)
        labels = snapshots.get_level_values(1) if multi else snapshots
        self.dated = isinstance(labels, pd.DatetimeIndex)
        self.instants = list(labels) if self.dated else [instant(x) for x in labels]
        self.periods = [int(p) for p in snapshots.get_level_values(0)] if multi else [None] * len(snapshots)
        self.hours = network.snapshot_weightings["stores"].reindex(snapshots).to_numpy(float)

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
                inside &= np.array([t >= at if column == "start" else t <= at for t in self.instants])
                outside = at < min(self.instants) or at > max(self.instants)
            else:
                outside = at not in self.instants
                if not outside:
                    bounds[column] = self.instants.index(at)
                    position = np.arange(len(inside))
                    inside &= position >= bounds["start"] if column == "start" else position <= bounds["end"]
            if outside and (r.energy_mwh is not None or not self.dated):
                raise ValueError(f"{who}: {column} {label} is outside the run ({self.instants[0]} to {self.instants[-1]}), "
                                 "so its window and energy cannot be met here.")
        if len(bounds) == 2 and bounds["start"] > bounds["end"]:
            raise ValueError(f"{who}: the window ends ({r.end}) before it starts ({r.start}).")
        if not inside.any() and r.energy_mwh is not None:
            raise ValueError(f"{who}: no snapshot of the run lies in its window ({r.start or 'start of the run'} to {r.end or 'end of the run'}).")
        return inside


def _limits(axis: _Axis, r: FlexResource) -> tuple[np.ndarray, np.ndarray]:
    """``(lower, upper)`` in MW by snapshot; both 0 outside the window."""
    inside = axis.window(r)
    low = np.where(inside, axis.values(r, r.p_min_mw or 0.0, r.p_min_by_hour, "lower"), 0.0)
    high = np.where(inside, axis.values(r, r.p_max_mw, r.p_max_by_hour, "upper"), 0.0)
    if (wrong := np.flatnonzero(low > high + _TOL)).size:
        i = wrong[0]
        raise ValueError(f"Flexible demand {r.name!r}: the lower limit ({low[i]:g} MW) is above the upper limit ({high[i]:g} MW) at {axis.instants[i]}.")
    return low, high


def _set_limits(network: pypsa.Network, component: str, name: str, p_nom: float, low: np.ndarray, high: np.ndarray,
                ramp_mw_per_h: float | None) -> None:
    c = network.components[component]
    for attribute, values in (("p_min_pu", low / p_nom), ("p_max_pu", high / p_nom)):
        c.dynamic[attribute][name] = pd.Series(values, index=network.snapshots)
    if ramp_mw_per_h is not None:  # PyPSA: a share of p_nom per snapshot
        share = min(1.0, ramp_mw_per_h * time_units.step_hours(network)[0] / p_nom)
        c.static.loc[name, ["ramp_limit_up", "ramp_limit_down"]] = share


def _demand(network: pypsa.Network, load: str) -> np.ndarray:
    return network.get_switchable_as_dense("Load", "p_set")[load].reindex(network.snapshots).to_numpy(float)


def _refuse_existing(network: pypsa.Network, r: FlexResource, names: dict[str, str]) -> None:
    for component, name in names.items():
        if name in network.components[component].static.index:
            raise ValueError(f"Flexible demand {r.name!r}: the model already has {name!r} in {component}. Rename the resource or that row.")


# ── build ───────────────────────────────────────────────────────────────────────────

def apply(network: pypsa.Network, resources: list[FlexResource], notes: list[str]) -> list[dict[str, Any]]:
    """Add the components of every resource. Raises ``ValueError`` when one contradicts the network or itself.

    Returns the resources as built (also kept in ``network.meta``), one ``{"name", "kind", "place", ...}`` each.
    """
    if not resources:
        return []
    check_places(resources, network.loads.index, network.buses.index)
    axis = _Axis(network)
    if UNSERVED_CARRIER not in network.carriers.index and any(r.cost is not None for r in resources):
        network.add("Carrier", UNSERVED_CARRIER)
    built: list[dict[str, Any]] = []
    for load in dict.fromkeys(r.load for r in resources if r.load):
        built += _add_on_load(network, axis, load, [r for r in resources if r.load == load], notes)
    for r in resources:
        if r.kind == SERVE:
            built.append(_add_serve(network, axis, r))
    if built:
        notes.append("Flexible demand: " + ", ".join(f"{b['name']} ({b['kind']}, {b['place']})" for b in built) + ".")
    network.meta[META_KEY] = built
    return built


def _add_on_load(network: pypsa.Network, axis: _Axis, load: str, resources: list[FlexResource], notes: list[str]) -> list[dict[str, Any]]:
    demand = _demand(network, load)
    if (demand < -_TOL).any():
        raise ValueError(f"Flexible demand {resources[0].name!r}: the load {load!r} is below 0 in some hours, so it feeds in and cannot be flexible demand.")
    limits = {r.name: _limits(axis, r) for r in resources}
    shift = next((r for r in resources if r.kind == SHIFT), None)
    reduce = []
    for r in resources:
        if r.kind != REDUCE:
            continue
        low, high = limits[r.name]
        if not (np.minimum(high, demand) > 0).any():
            notes.append(f"Flexible demand {r.name}: nothing to do in this run, because its window lies outside it or its limit or the load is 0.")
            continue
        reduce.append(r)
        planned = float(low @ axis.hours)
        if r.energy_mwh is not None and planned > r.energy_mwh + _TOL:
            raise ValueError(f"Flexible demand {r.name!r}: the lower limit alone reduces {planned:g} MWh, more than energy_mwh ({r.energy_mwh:g}).")
    least = sum((limits[r.name][0] for r in reduce), np.zeros(len(demand)))
    most = np.minimum(sum((limits[r.name][1] for r in reduce), np.zeros(len(demand))), demand)
    if (over := np.flatnonzero(least > demand + _TOL)).size:
        names = ", ".join(r.name for r in reduce if limits[r.name][0][over[0]] > 0)
        raise ValueError(f"Flexible demand {names}: the lower limit asks to reduce {least[over[0]]:g} MW at {axis.instants[over[0]]}, "
                         f"but the load {load!r} is {demand[over[0]]:g} MW.")
    if shift is None and not reduce:
        return []
    if shift is not None:
        _check_shift(axis, shift, load, demand, limits[shift.name], least, most)
    own_bus = LOAD_LINK + load in network.links.index and str(network.loads.at[load, "bus"]) == LOAD_BUS + load
    if own_bus and shift is not None:
        raise ValueError(f"Flexible demand {shift.name!r}: the load {load!r} already moves in time by the demand response settings (link {LOAD_LINK + load}). "
                         "Turn those off for this load, or remove their rows, or remove this resource.")
    if not own_bus:
        some = shift or reduce[0]
        _refuse_existing(network, some, {"buses": LOAD_BUS + load, "links": LOAD_LINK + load, "stores": LOAD_STORE + load})
        p_nom = float(limits[shift.name][1].max()) if shift else float(demand.max())
        add_load_bus(network, load, p_nom)
    built = []
    if shift is not None:
        low, high = limits[shift.name]
        _set_limits(network, "links", LOAD_LINK + load, p_nom, low, high, shift.ramp_mw_per_h)
        store = add_shift_store(network, load, float(shift.energy_mwh or 0.0))
        if isinstance(network.snapshots, pd.MultiIndex):  # nothing is carried from one investment period to the next
            network.stores.at[store, "e_cyclic_per_period"] = True
        built.append({"name": shift.name, "kind": SHIFT, "place": load, "energyMwh": shift.energy_mwh, "cost": None})
    for r in reduce:
        low, high = limits[r.name]
        _refuse_existing(network, r, {"generators": UNSERVED + r.name})
        generator = add_unserved(network, r.name, LOAD_BUS + load, float(high.max()), float(r.cost or 0.0))
        _set_limits(network, "generators", generator, float(high.max()), low, high, r.ramp_mw_per_h)
        if r.energy_mwh is not None:
            network.generators.at[generator, "e_sum_max"] = r.energy_mwh
        built.append({"name": r.name, "kind": REDUCE, "place": load, "energyMwh": r.energy_mwh, "cost": r.cost})
    return built


def _check_shift(axis: _Axis, r: FlexResource, load: str, demand: np.ndarray, limits: tuple[np.ndarray, np.ndarray],
                 least: np.ndarray, most: np.ndarray) -> None:
    """Conditions every schedule needs: enough and not too much energy in total, and in one hour with the whole buffer."""
    low, high = limits
    who = f"Flexible demand {r.name!r}"
    if high.max() <= 0:
        raise ValueError(f"{who}: the upper limit is 0 in every hour.")
    for period in dict.fromkeys(axis.periods):  # the store closes in each investment period
        at = np.array([p == period for p in axis.periods])
        where = f" in {period}" if period is not None else ""
        need, reach = float((demand - most)[at] @ axis.hours[at]), float(high[at] @ axis.hours[at])
        if reach < need * (1 - 1e-9) - _TOL:
            raise ValueError(f"{who}: the upper limit lets the load {load!r} draw {reach:g} MWh{where}, but it needs {need:g} MWh.")
        room, forced = float((demand - least)[at] @ axis.hours[at]), float(low[at] @ axis.hours[at])
        if forced > room * (1 + 1e-9) + _TOL:
            raise ValueError(f"{who}: the lower limit makes the load {load!r} draw {forced:g} MWh{where}, but it uses only {room:g} MWh.")
    swing = float(r.energy_mwh or 0.0) / axis.hours
    if (short := np.flatnonzero(high + swing < demand - most - _TOL)).size:
        i = short[0]
        raise ValueError(f"{who}: at {axis.instants[i]} the load {load!r} needs {demand[i]:g} MW, but the upper limit ({high[i]:g} MW) "
                         f"and energy_mwh ({r.energy_mwh:g}) cannot cover it.")
    if (much := np.flatnonzero(low - swing > demand - least + _TOL)).size:
        i = much[0]
        raise ValueError(f"{who}: at {axis.instants[i]} the lower limit ({low[i]:g} MW) is more than the load {load!r} ({demand[i]:g} MW) and energy_mwh can take up.")


def _add_serve(network: pypsa.Network, axis: _Axis, r: FlexResource) -> dict[str, Any]:
    low, high = _limits(axis, r)
    who, energy = f"Flexible demand {r.name!r}", float(r.energy_mwh or 0.0)
    reach, forced = float(high @ axis.hours), float(low @ axis.hours)
    if forced > energy * (1 + 1e-9) + _TOL:
        raise ValueError(f"{who}: the lower limit draws {forced:g} MWh in its window, more than energy_mwh ({energy:g}).")
    if r.cost is None and reach < energy * (1 - 1e-9) - _TOL:
        raise ValueError(f"{who}: with the upper limit it can draw {reach:g} MWh by the deadline, but it needs {energy:g} MWh. "
                         "Raise the limit, widen the window, or give a cost for the energy that is not served.")
    bus, link, store = SERVE_BUS + r.name, SERVE_LINK + r.name, SERVE_STORE + r.name
    _refuse_existing(network, r, {"buses": bus, "links": link, "stores": store, "generators": UNSERVED + r.name})
    network.add("Bus", bus, carrier=_bus_carrier(network, r.bus))
    p_nom = float(high.max())
    if p_nom <= 0:
        raise ValueError(f"{who}: the upper limit is 0 in its whole window.")
    network.add("Link", link, bus0=r.bus, bus1=bus, p_nom=p_nom, efficiency=1.0, marginal_cost=0.0)
    _set_limits(network, "links", link, p_nom, low, high, r.ramp_mw_per_h)
    # The store only fills: nothing on its bus takes energy out. From the last snapshot of the window on it has to be full.
    done = np.zeros(len(high))
    done[np.flatnonzero(axis.window(r))[-1]:] = 1.0
    network.add("Store", store, bus=bus, e_nom=energy, e_initial=0.0, e_cyclic=False, marginal_cost=0.0)
    network.stores_t.e_min_pu[store] = pd.Series(done, index=network.snapshots)
    if r.cost is not None:
        add_unserved(network, r.name, bus, energy / float(axis.hours[axis.hours > 0].min()), r.cost)
    return {"name": r.name, "kind": SERVE, "place": r.bus, "energyMwh": energy, "cost": r.cost}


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
    hours = network.snapshot_weightings["stores"].reindex(network.snapshots).to_numpy(float)

    def series(frame: pd.DataFrame, name: str) -> np.ndarray:
        return frame[name].reindex(network.snapshots).fillna(0.0).to_numpy(float) if name in frame.columns else np.zeros(len(hours))

    rows = []
    for b in built:
        name, kind = b["name"], b["kind"]
        given_up = float(series(network.generators_t.p, UNSERVED + name).clip(min=0.0) @ hours)
        if kind == SHIFT:
            energy, power = float(series(network.stores_t.p, LOAD_STORE + b["place"]).clip(min=0.0) @ hours), series(network.links_t.p0, LOAD_LINK + b["place"])
        elif kind == SERVE:
            power = series(network.links_t.p0, SERVE_LINK + name)
            energy = float(power @ hours)
        else:
            power, energy = series(network.generators_t.p, UNSERVED + name), given_up
        rows.append({
            "name": name, "kind": kind, "place": b["place"], "energyMWh": round(energy, 3), "peakMW": round(float(power.max()), 3),
            "unservedMWh": round(given_up, 3) if kind == SERVE else None,
            "cost": None if b["cost"] is None else round(given_up * b["cost"], 2),
        })
    return {"resources": rows}
