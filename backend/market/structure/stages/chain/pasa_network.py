r"""Transmission limits in PASA: buses in regions, and what can pass between them (setting ``pasaNetwork``).

The shortfall comes from the cuts between the regions (:mod:`backend.results.analysis.reliability.region_cuts`). This module makes the regions and reads
the capacities from the model.

**Regions.** ``column``: one region for each value of a column of the sheet ``buses``. ``auto``: ``pasaRegions`` regions. Buses are joined, the strongest
tie first, until that many are left:

$$ \rho_{ab} = \frac{c_{ab}}{\min(z_a, z_b)}, \qquad z_a = \max(\text{load}_a, \text{capacity}_a) $$
ASCII: rho = capacity between a and b / size of the smaller one; size = max(peak load, capacity of generators and storage)

:math:`c_{ab}`: capacity between the two groups (MW), :math:`z`: the most a group could take or send (MW). A tie with :math:`\rho \ge 1` never binds, so what
stays between regions are the bottlenecks. Parts without any tie between them are never joined.

**What can pass** (MW). Lines and transformers: ``s_nom * s_max_pu``, both ways. Links between two electric buses: ``p_nom * p_max_pu * efficiency`` into
``bus1`` and ``p_nom * -p_min_pu`` into ``bus0`` when ``p_min_pu`` is below 0. Losses are not taken from the sending side, voltage angles are left
out, so the shortfall is a lower estimate. The setting ``pasaPowerFactor`` says how many MW one MVA carries (1 at first). A link, a line or a transformer
fails like any unit when it states ``forced_outage_rate`` (and ``mean_time_to_repair``); one that states none never fails. Planned
outages in the schedule count. ST does not take lines out, so the ranking of outage samples leaves their outages out. A link whose power counts as generation (from a fuel) or that belongs to a store is no tie.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd
from fastapi import HTTPException

from backend.app.hook_registry.table import use
from backend.market.structure.stages.chain.paths import Settings
from backend.results.analysis.reliability.adequacy import StorageFleet
from backend.results.analysis.reliability.region_cuts import Shortfall, Ties

EPS_MW = use("reliability.EPS_MW")
ms = use("outages_app.maintenance_schedule")
store_link_pairs = use("utils.store_link_pairs")
is_on = use("utils.is_on")
samples = use("outages_app.samples")

OFF, COLUMN, AUTO = "off", "column", "auto"
_LINES = {"lines": "Line", "transformers": "Transformer"}


def _bad(detail: str) -> HTTPException:
    return HTTPException(status_code=400, detail=f"Regions of PASA: {detail}")


def check(model: dict[str, Any], settings: Settings) -> None:
    """A 400 when the column of the regions is missing. The rest is found when the regions are made."""
    if settings.pasa_network != COLUMN:
        return
    column = settings.pasa_region_column.strip()
    rows = [r for r in model.get("buses") or [] if isinstance(r, dict)]
    known = sorted({k for r in rows for k, v in r.items() if k != "name" and not ms.blank(v)})
    if not column:
        raise _bad(f"state the column of the sheet buses that names the region (pasaRegionColumn). Columns with values: {', '.join(known) or 'none'}.")
    if column not in known:
        raise _bad(f"the sheet buses has no values in a column {column!r} (pasaRegionColumn). Columns with values: {', '.join(known) or 'none'}.")


@dataclass(frozen=True)
class Tie:
    """One asset between two electric buses: MW it can bring to ``bus1`` and to ``bus0``, both ``(T,)``."""

    component: str
    name: str
    bus0: str
    bus1: str
    forward: np.ndarray
    back: np.ndarray


def failing_lines(model: dict[str, Any]) -> list[Any]:
    """Lines and transformers that state a ``forced_outage_rate``, as units that can fail, with their column ``mean_time_to_repair`` (h). One without the other is a 400."""
    out = []
    for sheet in _LINES:
        for r in model.get(sheet) or []:
            if not isinstance(r, dict) or all(ms.blank(r.get(c)) for c in ("forced_outage_rate", "mean_time_to_repair")) or not (ms.blank(r.get("active")) or is_on(r["active"])):
                continue
            rate, repair = (_stated(r, column, sheet) for column in ("forced_outage_rate", "mean_time_to_repair"))
            if rate is None:
                raise _bad(f"{sheet} {r.get('name')}: mean_time_to_repair is stated, but forced_outage_rate is blank. Enter the share of time it is out in that column of the sheet {sheet}; 0 = never.")
            if not 0.0 <= rate < 1.0:
                raise _bad(f"{sheet} {r.get('name')}: forced_outage_rate must be a share of time from 0 to below 1, got {r['forced_outage_rate']!r}.")
            if repair is not None and repair <= 0:
                raise _bad(f"{sheet} {r.get('name')}: mean_time_to_repair must be above 0 h, got {r['mean_time_to_repair']!r}.")
            if rate > 0 and repair is None:
                raise _bad(f"{sheet} {r.get('name')}: forced_outage_rate = {rate:g} is stated, but mean_time_to_repair is blank. Enter the mean length of an outage (h) in that column of the sheet {sheet}.")
            out.append(samples.Unit(sheet, str(r.get("name")), rate, 1.0 if repair is None else repair))
    return out


def _stated(row: dict[str, Any], column: str, sheet: str) -> float | None:
    if ms.blank(row.get(column)):
        return None
    try:
        return float(row[column])
    except (TypeError, ValueError):
        raise _bad(f"{sheet} {row.get('name')}: {column} must be a number, got {row[column]!r}.") from None


def ties(n: Any, electric: set[str], generating: set[tuple[str, str]], power_factor: float = 1.0) -> list[Tie]:
    """Every asset that joins two electric buses, planned outages taken off. ``generating``: links that count as generation. ``power_factor``: MW per MVA."""
    out = []
    for sheet, component in _LINES.items():
        static = n.components[sheet].static
        if static.empty:
            continue
        limit = n.get_switchable_as_dense(component, "s_max_pu")
        for name, row in static[static["active"].astype(bool)].iterrows():
            if row["bus0"] in electric and row["bus1"] in electric and row["bus0"] != row["bus1"]:
                mw = float(row["s_nom"]) * power_factor * limit[name].to_numpy(dtype=float)
                out.append(Tie(sheet, str(name), str(row["bus0"]), str(row["bus1"]), mw, mw))
    links = n.links
    if len(links):
        of_stores = {link for pair in store_link_pairs(n).values() for link in (*pair.discharge, *pair.charge)}
        high, low = (n.get_switchable_as_dense("Link", f"p_{x}_pu") for x in ("max", "min"))
        for name, row in links[links["active"].astype(bool)].iterrows():
            if row["bus0"] not in electric or row["bus1"] not in electric or row["bus0"] == row["bus1"] or name in of_stores or ("links", str(name)) in generating:
                continue
            size = float(row["p_nom"])
            out.append(Tie("links", str(name), str(row["bus0"]), str(row["bus1"]), size * float(row["efficiency"]) * np.clip(high[name].to_numpy(dtype=float), 0.0, None),
                           size * np.clip(-low[name].to_numpy(dtype=float), 0.0, None)))
    return out


def fleet_buses(n: Any, fleet: StorageFleet) -> list[str]:
    """The electric bus of each unit of a fleet. Storage units come first in one."""
    units = [str(s) for s in n.storage_units.index if float(n.storage_units.at[s, "p_nom_opt"]) > 0]
    pairs = store_link_pairs(n)
    return [str(n.storage_units.at[name, "bus"]) if i < len(units) else str(n.links.at[pairs[name].discharge[0], "bus1"]) for i, name in enumerate(fleet.names)]


@dataclass
class Regions:
    """The regions and their buses. ``of``: bus -> position of its region."""

    names: list[str]
    of: dict[str, int]
    method: str
    column: str | None = None
    ties: list[Tie] = field(default_factory=list)
    #: ``(R, T)`` MW
    load: np.ndarray = field(default_factory=lambda: np.zeros((0, 0)))
    #: MW of generators and of storage in each region
    capacity: list[float] = field(default_factory=list)
    storage: list[float] = field(default_factory=list)

    def __len__(self) -> int:
        return len(self.names)

    @property
    def cuts(self) -> int:
        return 2 ** len(self) - 1

    def between(self, tie: Tie) -> tuple[int, int] | None:
        """``(region of bus0, region of bus1)``; ``None`` inside one region."""
        pair = self.of[tie.bus0], self.of[tie.bus1]
        return None if pair[0] == pair[1] else pair

    def capacities(self, left: dict[tuple[str, str], np.ndarray], samples: int) -> Ties:
        """What can pass, by ordered pair. ``left``: share of a failing link that is up, ``(component, name) -> (N, T)``."""
        steps = self.load.shape[1]
        fixed: dict[tuple[int, int], np.ndarray] = {}
        failing: dict[tuple[int, int], np.ndarray] = {}
        for tie in self.ties:
            pair = self.between(tie)
            if pair is None:
                continue
            up = left.get((tie.component, tie.name))
            for way, mw in ((pair, tie.forward), (pair[::-1], tie.back)):
                if not mw.any():
                    continue
                if up is None:
                    fixed[way] = fixed.get(way, np.zeros(steps)) + mw
                else:
                    failing[way] = failing.get(way, np.zeros((samples, steps))) + up * mw
        pairs = sorted(fixed.keys() | failing.keys())
        for way, mw in failing.items():
            mw += fixed.pop(way, 0.0)
        return Ties(np.array(pairs, dtype=int).reshape(-1, 2), np.array([fixed.get(p, np.zeros(steps)) for p in pairs]).reshape(len(pairs), steps),
                    {pairs.index(p): mw for p, mw in failing.items()})

    def tie_rows(self) -> list[dict[str, Any]]:
        """What can pass between each two regions when no link has failed: mean MW each way, and by which assets."""
        rows: dict[tuple[int, int], dict[str, Any]] = {}
        for tie in self.ties:
            pair = self.between(tie)
            if pair is None:
                continue
            a, b = sorted(pair)
            row = rows.setdefault((a, b), {"from": self.names[a], "to": self.names[b], "mw": 0.0, "backMw": 0.0, "assets": []})
            there, back = (tie.forward, tie.back) if pair == (a, b) else (tie.back, tie.forward)
            row["mw"] += float(there.mean())
            row["backMw"] += float(back.mean())
            row["assets"].append(tie.name)
        return [rows[k] for k in sorted(rows)]

    def about(self, samples: int) -> dict[str, Any]:
        """The regions as the screen and MCP show them, and how much work they are."""
        buses: list[list[str]] = [[] for _ in self.names]
        for bus, r in self.of.items():
            buses[r].append(bus)
        steps = self.load.shape[1]
        values = self.cuts * samples * steps
        ways = len({way for t in self.ties if (p := self.between(t)) for way in (p, p[::-1])})
        held = self.cuts * (len(self) + ways) * 8 / 1e6
        return {
            "method": self.method, "column": self.column, "cuts": self.cuts, "values": values,
            "note": f"{len(self)} region(s) have {self.cuts:,} cut(s). Each is worked out for {samples:,} samples x {steps:,} snapshots: {values:,} values for one "
                    f"measurement of LOLE. {f'The list of cuts takes about {held:,.0f} MB. ' if held >= 1 else ''}One more region doubles this. With storage, every search step for missing capacity measures again.",
            "regions": [{"name": name, "buses": sorted(buses[r]), "peakLoadMw": float(self.load[r].max(initial=0.0)), "capacityMw": self.capacity[r], "storageMw": self.storage[r]}
                        for r, name in enumerate(self.names)],
            "ties": self.tie_rows(),
        }


def make(n: Any, model: dict[str, Any], settings: Settings, electric: set[str], power: dict[tuple[str, str], tuple[str, float]], fleet: StorageFleet) -> Regions:
    """Put the electric buses into regions.

    Args:
        n: the network, capacities fixed and planned outages applied.
        model: the workbook, for the column of the regions.
        electric: the electric buses.
        power: what generates, ``(component, name) -> (bus, MW)``.
        fleet: storage.
    """
    check(model, settings)
    found = ties(n, electric, set(power), settings.pasa_power_factor)
    loads = n.loads[n.loads["bus"].isin(electric) & n.loads["active"].astype(bool)]
    demand = n.get_switchable_as_dense("Load", "p_set")[loads.index].T.groupby(loads["bus"].astype(str)).sum().T
    stores = list(zip(fleet_buses(n, fleet), fleet.discharge_mw.max(axis=1, initial=0.0)))
    generation = [(bus, mw) for bus, mw in power.values()]
    joined = [b for t in found for b in (t.bus0, t.bus1)]
    used = [b for b in map(str, n.buses.index) if b in {*demand.columns, *joined, *(b for b, _ in generation), *(b for b, _ in stores)}]
    if settings.pasa_network == COLUMN:
        column = settings.pasa_region_column.strip()
        cells = {str(r.get("name")): r.get(column) for r in model.get("buses") or [] if isinstance(r, dict)}
        blank = [b for b in used if ms.blank(cells.get(b))]
        if blank:
            raise _bad(f"{len(blank)} electric bus(es) have no value in the column {column!r}: {', '.join(blank[:10])}{' ...' if len(blank) > 10 else ''}.")
        names = sorted({str(cells[b]).strip() for b in used})
        out = Regions(names, {b: names.index(str(cells[b]).strip()) for b in used}, COLUMN, column)
    else:
        capacity = pd.Series(0.0, index=used)
        for bus, mw in (*generation, *stores):
            capacity[bus] += mw
        out = _strongest(used, demand.max().reindex(used, fill_value=0.0).to_numpy(dtype=float), capacity.to_numpy(dtype=float), found, int(settings.pasa_regions))
    out.ties = found
    out.load = np.zeros((len(out), len(n.snapshots)))
    for bus in demand.columns:
        out.load[out.of[bus]] += demand[bus].to_numpy(dtype=float)
    out.capacity, out.storage = [0.0] * len(out), [0.0] * len(out)
    for values, rows in ((out.capacity, generation), (out.storage, stores)):
        for bus, mw in rows:
            values[out.of[bus]] += float(mw)
    return out


def _strongest(buses: list[str], load: np.ndarray, capacity: np.ndarray, found: list[Tie], number: int) -> Regions:
    """Join buses, the strongest tie first, until ``number`` regions are left. A region has the name of its bus with the highest load."""
    at = {b: i for i, b in enumerate(buses)}
    group = np.arange(len(buses))
    a, b = np.array([at[t.bus0] for t in found], dtype=int), np.array([at[t.bus1] for t in found], dtype=int)
    mw = np.array([max(t.forward.mean(), t.back.mean()) for t in found])
    load_of, capacity_of = load.copy(), capacity.copy()

    def join(keep: int, other: int) -> None:
        group[group == other] = keep
        load_of[keep] += load_of[other]
        capacity_of[keep] += capacity_of[other]
        load_of[other] = capacity_of[other] = 0.0

    while len(np.unique(group)) > number:
        low, high = np.minimum(group[a], group[b]), np.maximum(group[a], group[b])
        apart = (low != high) & (mw > 0)
        if not apart.any():
            break
        pairs, which = np.unique(np.stack([low[apart], high[apart]], axis=1), axis=0, return_inverse=True)
        between = np.bincount(which.ravel(), weights=mw[apart])
        size = np.maximum(load_of, capacity_of)[pairs].min(axis=1)
        ratio = np.full(len(pairs), np.inf)
        np.divide(between, size, out=ratio, where=size > 0)
        join(*(int(x) for x in pairs[int(np.argmax(ratio))]))
    # What has neither load nor power cannot be short or help, so it needs no region of its own.
    heads = np.unique(group)
    empty = [int(g) for g in heads if max(load_of[g], capacity_of[g]) <= 0]
    heads = [int(g) for g in heads if g not in empty]
    if len(heads) > number:
        raise _bad(f"the network has {len(heads)} parts with nothing between them, which cannot be joined. Set pasaRegions to at least {len(heads)}.")
    if not heads:
        heads, empty = empty[:1], empty[1:]
    for g in empty:
        join(heads[0], g)
    size = np.maximum(load, 0) + 1e-9 * capacity
    members = [np.flatnonzero(group == g) for g in heads]
    named = [buses[int(m[np.argmax(size[m])])] for m in members]
    return Regions(named, {buses[int(i)]: r for r, m in enumerate(members) for i in m}, AUTO)


def said(regions: Regions, found: Shortfall, weights: np.ndarray, imports: np.ndarray, one_bus_lole: float, samples: int) -> dict[str, Any]:
    """The result: unserved load of each region and the cuts that bind.

    Args:
        found: with ``detail``.
        weights: ``(T,)`` hours each snapshot stands for.
        imports: ``(N, T)`` what could enter the binding cut (MW).
        one_bus_lole: LOLE of the same samples without transmission limits (h per year).
    """
    assert found.by_region is not None and found.cut is not None
    year = 8760.0 / float(weights.sum()) / len(found.missing)
    short = np.clip(found.missing, 0.0, None)
    base = regions.about(samples)
    rows = [{**r, "lole": float(((mw > EPS_MW) @ weights).sum() * year), "unservedMwh": float((mw @ weights).sum() * year)} for r, mw in zip(base["regions"], found.by_region)]
    cuts = []
    for bits in np.unique(found.cut[found.cut > 0]):
        here = found.cut == bits
        hours = float((here @ weights).sum())
        inside = [r for r in range(len(regions)) if int(bits) >> r & 1]
        everything = len(inside) == len(regions)
        cuts.append({
            "regions": [regions.names[r] for r in inside], "all": everything, "lole": hours * year, "unservedMwh": float(((short * here) @ weights).sum() * year),
            "importMw": None if everything else float(((imports * here) @ weights).sum() / hours) if hours else 0.0,
            "assets": sorted({t.name for t in regions.ties if (p := regions.between(t)) and (p[0] in inside) != (p[1] in inside)}),
        })
    return {
        **base, "regions": rows, "binding": sorted(cuts, key=lambda c: (-c["lole"], c["regions"])), "oneBusLole": one_bus_lole,
        "note": f"PASA counted the transmission limits between {len(regions)} regions ({regions.cuts:,} cuts).",
    }
