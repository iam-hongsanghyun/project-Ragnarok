"""Which buses are electric, what a unit gives them, and which links belong to a store.

There are two rules for the buses, and they can differ:

* :func:`electric_buses` reads the **carrier name** (:data:`ELECTRIC_CARRIERS`): the chain, reserves, retirement, capacity market and market
  simulation;
* :func:`electricity_buses` takes the carrier with the **most load**: adequacy, company and market studies, and :func:`store_link_pairs`.
"""
from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import pandas as pd
import pypsa

#: Carriers of a bus that make it electric; blank counts as one.
ELECTRIC_CARRIERS = ("ac", "dc", "", "electricity")


def electric_names(carriers: Mapping[str, str]) -> set[str]:
    """The electric ones of ``{bus: carrier}``; every bus when none has such a carrier."""
    return {b for b, c in carriers.items() if c.strip().lower() in ELECTRIC_CARRIERS} or set(carriers)


def electric_buses(n: Any) -> set[str]:
    """Buses of the electric system, by carrier; every bus when none has such a carrier."""
    return electric_names({str(b): str(c) for b, c in n.buses["carrier"].items()})


def _rate(value: Any) -> float:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return 0.0
    return 0.0 if math.isnan(out) else out


def electric_share(n: Any, component: str, name: str, electric: set[str]) -> float:
    """MW a unit adds to the electric buses at full output, per MW of capacity: 0 for an interconnector or an electrolyser."""
    row = n.components[component].static.loc[name]
    if component == "generators":
        net = 1.0 if row["bus"] in electric else 0.0
    elif component == "links":
        net = (float(row["efficiency"]) if row["bus1"] in electric else 0.0) - (1.0 if row["bus0"] in electric else 0.0)
    else:
        net = sum(_rate(row.get(f"rate{c[3:]}")) for c in row.index if c.startswith("bus") and c[3:].isdigit() and row[c] in electric)
    return max(0.0, net)


def electricity_buses(network: pypsa.Network) -> set[str]:
    """Buses of the electricity system, derived from the data.

    The carrier that carries the most load defines "electricity" (a lumped
    model with no bus carriers set takes every bus), less Store-only plumbing
    buses (a battery bus reached through Links). Nothing here names a carrier.
    """
    buses = network.buses
    if len(buses) == 0:
        return set()
    carrier = buses["carrier"].astype(str) if "carrier" in buses.columns else pd.Series("", index=buses.index)
    # A bus that only hosts a Store (a battery / tank bus reached through Links)
    # is storage plumbing, not part of the electricity system, even when bus
    # carriers are all left blank.
    direct = {
        str(b)
        for frame in (network.loads, network.generators, network.storage_units)
        for b in frame["bus"]
    }
    plumbing = {str(b) for b in network.stores["bus"]} - direct
    if len(network.loads) == 0:
        return {str(b) for b in buses.index} - plumbing
    load_peak = network.get_switchable_as_dense("Load", "p_set").abs().max(axis=0)
    by_bus = load_peak.groupby(network.loads["bus"].reindex(load_peak.index)).sum()
    by_carrier = by_bus.groupby(carrier.reindex(by_bus.index)).sum()
    if by_carrier.empty:
        return {str(b) for b in buses.index} - plumbing
    main = str(by_carrier.idxmax())
    return {str(b) for b in buses.index[carrier == main]} - plumbing


@dataclass(frozen=True)
class StoreLinks:
    """Links wiring one ``Store`` to the electricity system.

    ``discharge`` / ``charge`` are link names; ``share`` is this store's energy
    share of all stores on the same bus (links serving several stores are split
    pro rata, so nothing is counted twice).
    """

    discharge: tuple[str, ...]
    charge: tuple[str, ...]
    share: float


def store_link_pairs(network: pypsa.Network) -> dict[str, StoreLinks]:
    """Chargers / dischargers of every ``Store``, found by topology.

    A discharger is a link leaving the store's bus into an electricity bus; a
    charger one arriving from an electricity bus. Stores without a discharger
    are absent (they cannot serve load).
    """
    stores = network.stores
    links = network.links
    if len(stores) == 0 or len(links) == 0:
        return {}
    elec = electricity_buses(network)
    e_col = "e_nom_opt" if "e_nom_opt" in stores.columns else "e_nom"
    energy = stores[e_col].astype(float)
    on_bus = energy.groupby(stores["bus"].astype(str)).sum()
    bus0 = links["bus0"].astype(str)
    bus1 = links["bus1"].astype(str)
    out: dict[str, StoreLinks] = {}
    for s in stores.index:
        bus = str(stores.at[s, "bus"])
        dis = tuple(str(x) for x in links.index[(bus0 == bus) & bus1.isin(elec)])
        if not dis:
            continue
        chg = tuple(str(x) for x in links.index[(bus1 == bus) & bus0.isin(elec)])
        total = float(on_bus.get(bus, 0.0))
        share = float(energy[s]) / total if total > 0 else 1.0
        out[str(s)] = StoreLinks(dis, chg, share)
    return out
