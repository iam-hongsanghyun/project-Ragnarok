"""Auction clearing of a built network: offers, zones and unit limits in, prices, settlement and block results out.

:mod:`.auction_engine` clears one auction (the hours cleared together); this module cuts the run into auctions, carries unit and storage state
from one to the next, and settles the result in the shape of :func:`.simulation.run_market_simulation`, plus the block ``auction``.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field, replace
from typing import Any

import numpy as np
import pandas as pd
import pypsa

from backend.app.hook_registry.table import use

from . import auction_engine as engine
from . import auction_inputs as sheets
from . import auction_reserves
from . import settings as shared
from .auction_engine import AuctionError
from .simulation import _as_series, _time_mean, storage_rule

mh = use("hook_registry.module_hooks")
emission_charges = use("emission_charges.package")
_snapshot_label = use("results_engine._snapshot_label")
coerce_number = use("utils.number")
LINK_PREFIX = None
with mh.part_may_be_absent():
    LINK_PREFIX = use("flexible.LINK_PREFIX")

_log = logging.getLogger("pypsa.solver")
_EPS = 1e-6
SINGLE = "System"


@dataclass(frozen=True)
class AuctionSettings:
    """``marketSimConfig.auction``. Defaults: one zone, one auction per day, no unit limits - the merit-order stack with welfare as its rule."""

    network: str = "single"  # single | zones | nodes
    zone_column: str = "zone"
    zone_limits: str = "lines"  # lines | sheet
    hours: float = 24.0  # hours cleared together, 0 = the whole run
    commitment: bool = False  # start-up cost, minimum output, minimum times
    ramps: bool = False
    storage: str = "rule"  # rule | cleared
    make_whole: bool = False
    on_loss: str = "mark"  # mark | drop | exact
    gap: float = 1e-4

    @classmethod
    def parse(cls, raw: dict[str, Any] | None) -> AuctionSettings:
        """Raises ``ValueError`` for a value that is not allowed."""
        raw = raw or {}

        def choice(key: str, allowed: tuple[str, ...]) -> str:
            value = str(raw.get(key) or allowed[0])
            if value not in allowed:
                raise ValueError(f"Auction setting {key} must be one of {', '.join(allowed)}, not {value!r}")
            return value

        def number(key: str, default: float) -> float:
            value = default if raw.get(key) is None else raw[key]
            try:
                value = float(value)
            except (TypeError, ValueError):
                raise ValueError(f"Auction setting {key} must be a number, not {value!r}") from None
            if not np.isfinite(value) or value < 0:
                raise ValueError(f"Auction setting {key} must be 0 or more, not {value!r}")
            return value

        out = cls(
            network=choice("network", ("single", "zones", "nodes")), zone_column=str(raw.get("zoneColumn") or "zone").strip(),
            zone_limits=choice("zoneLimits", ("lines", "sheet")), hours=number("hours", 24.0), commitment=bool(raw.get("unitCommitment")),
            ramps=bool(raw.get("ramps")), storage=choice("storage", ("rule", "cleared")), make_whole=bool(raw.get("makeWhole")),
            on_loss=choice("blockLoss", ("mark", "drop", "exact")), gap=number("mipGap", 1e-4),
        )
        if out.on_loss == "exact" and out.commitment:
            raise ValueError("Auction: the exact search for a result without losing blocks compares block combinations only, so it cannot be combined with unit "
                             "commitment. Choose 'drop' or 'mark', or switch unit commitment off")
        return out


@dataclass
class _Grid:
    """The zones, and what connects them."""

    names: list[str]
    of_bus: dict[str, int]
    edges: list[engine.Edge]


def _dense(network: pypsa.Network, component: str, attribute: str, names: list[str]) -> np.ndarray:
    return network.get_switchable_as_dense(component, attribute).reindex(columns=names).to_numpy(dtype=float)


def _links(network: pypsa.Network, zone_of: dict[str, int]) -> list[engine.Edge]:
    """Every link with an end in another zone: power leaves bus0 and arrives, times the efficiency, at the other buses."""
    links = network.links
    if links.empty:
        return []
    names = list(links.index)
    ports = [c[3:] for c in links.columns if c.startswith("bus") and c[3:].isdigit() and c != "bus0"]
    p_nom = links["p_nom"].to_numpy(dtype=float)
    low, high = _dense(network, "Link", "p_min_pu", names) * p_nom, _dense(network, "Link", "p_max_pu", names) * p_nom
    cost = _dense(network, "Link", "marginal_cost", names)
    efficiency = {port: _dense(network, "Link", "efficiency" if port == "1" else f"efficiency{port}", names) for port in ports}
    out = []
    for i, name in enumerate(names):
        ends = [(zone_of[str(links.at[name, f"bus{port}"])], efficiency[port][:, i]) for port in ports if str(links.at[name, f"bus{port}"]) in zone_of]
        start = zone_of[str(links.at[name, "bus0"])]
        if any(z != start for z, _ in ends):
            out.append(engine.Edge(str(name), start, ends, low[:, i], high[:, i], cost[:, i]))
    return out


def _grid(network: pypsa.Network, model: dict[str, Any], settings: AuctionSettings, limits: list[sheets.LimitRow]) -> _Grid:
    buses = [str(b) for b in network.buses.index]
    T = len(network.snapshots)
    one = np.ones(T)
    if settings.network == "single":
        return _Grid([SINGLE], dict.fromkeys(buses, 0), [])
    if settings.network == "nodes":
        names, of_bus = buses, {b: i for i, b in enumerate(buses)}
    else:
        stated = {str(r.get("name", "")).strip(): str(r.get(settings.zone_column) or "").strip() for r in model.get("buses") or [] if isinstance(r, dict)}
        without = [b for b in buses if stated.get(b, "") in ("", "nan")]
        if without:
            raise AuctionError(f"Auction zones: these buses have no value in the column {settings.zone_column!r} of the buses sheet: {', '.join(without)}")
        names = sorted({stated[b] for b in buses})
        of_bus = {b: names.index(stated[b]) for b in buses}
        if settings.zone_limits == "sheet":
            edges = []
            for r in limits:
                if missing := [z for z in (r.start, r.end) if z not in names]:
                    raise AuctionError(f"{sheets.LIMITS}: no bus is in zone {', '.join(missing)}. The zones are {', '.join(names)}")
                edges.append(engine.Edge(f"{r.start} - {r.end}", names.index(r.start), [(names.index(r.end), one)], -r.back * one, r.forward * one))
            return _Grid(names, of_bus, edges)

    branches: list[tuple[str, int, int, np.ndarray, float | None]] = []
    network.calculate_dependent_values()
    for component, frame in (("Line", network.lines), ("Transformer", network.transformers)):
        if frame.empty:
            continue
        s_max = _dense(network, component, "s_max_pu", list(frame.index))
        for i, name in enumerate(frame.index):
            row = frame.loc[name]
            dc = component == "Line" and str(network.buses.at[row["bus0"], "carrier"]) == "DC"
            branches.append((str(name), of_bus[str(row["bus0"])], of_bus[str(row["bus1"])], s_max[:, i] * float(row["s_nom"]),
                             float(row["r_pu_eff" if dc else "x_pu_eff"])))
    edges = []
    if settings.network == "nodes":
        for name, a, b, cap, x in branches:
            if not x:
                raise AuctionError(f"Auction on nodes: the reactance of {name} is zero, so its flow cannot be computed. State x, or clear between zones")
            edges.append(engine.Edge(name, a, [(b, one)], -cap, cap, None, x))
    else:
        between: dict[tuple[int, int], np.ndarray] = {}
        for _, a, b, cap, _ in branches:
            if a != b:
                pair = (min(a, b), max(a, b))
                between[pair] = between.get(pair, 0.0) + cap
        edges = [engine.Edge(f"{names[a]} - {names[b]}", a, [(b, one)], -cap, cap) for (a, b), cap in sorted(between.items())]
    return _Grid(names, of_bus, edges + _links(network, of_bus))


def _times(network: pypsa.Network) -> pd.DatetimeIndex:
    try:
        times = pd.DatetimeIndex(network.snapshots)
    except (TypeError, ValueError):
        raise AuctionError("The auction needs snapshots with a date and time") from None
    if not len(times) or not times.is_monotonic_increasing:
        raise AuctionError("The auction needs snapshots in the order of time")
    return times


def _auctions(times: pd.DatetimeIndex, hours: float) -> list[np.ndarray]:
    """The snapshots of each auction: ``hours`` of clock time from the first snapshot on, all of them when 0."""
    if not hours or not len(times):
        return [np.arange(len(times))]
    number = np.floor((times - times[0]) / pd.Timedelta(hours=hours) + 1e-9).astype(int)
    return [np.flatnonzero(number == k) for k in np.unique(number)]


@dataclass
class _Offers:
    unit: np.ndarray
    hour: np.ndarray
    price: np.ndarray
    mw: np.ndarray


def _offers(rows: list[sheets.OfferRow], blocks: list[sheets.PlacedBlock], names: list[str], times: pd.DatetimeIndex, available: np.ndarray,
            default: np.ndarray, cost: np.ndarray) -> _Offers:
    """One entry per step and snapshot. A unit without a row for a snapshot offers its available output at ``default``, less what its blocks offer."""
    T, G = available.shape
    index = {n: i for i, n in enumerate(names)}
    parts: list[tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]] = []
    stated = np.zeros((T, G), bool)
    for r in rows:
        if r.generator not in index:
            continue
        g = index[r.generator]
        t = sheets.covered(r, times)
        stated[t, g] = True
        if r.quantity > 0:
            parts.append((np.full(len(t), g), t, r.of(cost[t, g]), np.full(len(t), r.quantity)))
    in_blocks = np.zeros((T, G))
    groups: dict[tuple[str, int], np.ndarray] = {}
    for b in blocks:
        g = index[b.row.generator]
        if b.group:  # only one of a group is accepted: the largest counts
            most = groups.setdefault((b.group, g), np.zeros(T))
            most[b.hours] = np.maximum(most[b.hours], b.row.quantity)
        else:
            in_blocks[b.hours, g] += b.row.quantity
    for (_, g), most in groups.items():
        in_blocks[:, g] += most
    rest = np.where(stated, 0.0, np.clip(available - in_blocks, 0.0, None))
    t, g = np.nonzero(rest > 1e-9)
    parts.append((g, t, default[t, g], rest[t, g]))
    unit, hour, price, mw = (np.concatenate(x) for x in zip(*parts, strict=True))
    return _Offers(unit.astype(int), hour.astype(int), price.astype(float), mw.astype(float))


def _unit_limits(network: pypsa.Network, names: list[str], settings: AuctionSettings) -> tuple[list[engine.Commitment], list[engine.Ramp], np.ndarray | None]:
    """The limits of the whole run, with the state before its first snapshot."""
    gens, p_nom = network.generators, network.generators["p_nom"].to_numpy(dtype=float)
    committed = gens["committable"].astype(bool).to_numpy() if settings.commitment and "committable" in gens else np.zeros(len(names), bool)
    commitments, must_run = [], None
    if settings.commitment:
        minimum = np.clip(_dense(network, "Generator", "p_min_pu", names) * p_nom, 0.0, None)
        must_run = np.where(committed, 0.0, minimum)
        for i in np.flatnonzero(committed):
            g = gens.iloc[i]
            up, down = int(g.get("up_time_before", 1) or 0), int(g.get("down_time_before", 0) or 0)
            commitments.append(engine.Commitment(
                int(i), minimum[:, i], float(g["start_up_cost"]), float(g["shut_down_cost"]), float(g.get("stand_by_cost", 0.0) or 0.0),
                int(g["min_up_time"]), int(g["min_down_time"]), on=up > 0, since=up if up > 0 else down,
            ))
    ramps = []
    if settings.ramps:
        up, down = _dense(network, "Generator", "ramp_limit_up", names) * p_nom, _dense(network, "Generator", "ramp_limit_down", names) * p_nom
        for i in range(len(names)):
            g = gens.iloc[i]
            start, stop = (float(g.get(c, np.nan)) * p_nom[i] for c in ("ramp_limit_start_up", "ramp_limit_shut_down"))
            if not (np.isnan(up[:, i]).all() and np.isnan(down[:, i]).all()) or (committed[i] and not (np.isnan(start) and np.isnan(stop))):
                before = float(g.get("p_init", np.nan))
                ramps.append(engine.Ramp(i, up[:, i], down[:, i], start, stop, None if np.isnan(before) else before))
    return commitments, ramps, must_run


def _storages(network: pypsa.Network, of_bus: dict[str, int], whole_run: bool, notes: list[str]) -> list[engine.Storage]:
    su = network.storage_units
    out = []
    if su.empty:
        return out
    names = list(su.index)
    p_nom = su["p_nom"].to_numpy(dtype=float)
    charge = np.clip(-_dense(network, "StorageUnit", "p_min_pu", names) * p_nom, 0.0, None)
    discharge = np.clip(_dense(network, "StorageUnit", "p_max_pu", names) * p_nom, 0.0, None)
    cost, inflow = _dense(network, "StorageUnit", "marginal_cost", names), _dense(network, "StorageUnit", "inflow", names)
    eta_in, eta_out = _dense(network, "StorageUnit", "efficiency_store", names), _dense(network, "StorageUnit", "efficiency_dispatch", names)
    loss = _dense(network, "StorageUnit", "standing_loss", names)
    for i, name in enumerate(names):
        s = su.loc[name]
        cyclic, level, energy = bool(s["cyclic_state_of_charge"]), float(s["state_of_charge_initial"]), float(p_nom[i] * s["max_hours"])
        if level > energy + _EPS and not (cyclic and whole_run):
            raise AuctionError(f"Storage {name}: it starts with {level:g} MWh and holds {energy:g} MWh. Change state_of_charge_initial, p_nom or max_hours")
        if cyclic and not whole_run:
            notes.append(f"Storage {name}: the run is cleared in several auctions, so its level does not return to the start. It starts at "
                         f"{level:g} MWh. Clear the whole run at once (hours 0) to keep the cycle.")
        out.append(engine.Storage(
            str(name), of_bus[str(s["bus"])], charge[:, i], discharge[:, i], energy, eta_in[:, i], eta_out[:, i],
            loss[:, i], inflow[:, i], cost[:, i], level, cyclic and whole_run,
        ))
    return out


def _part(whole: engine.Auction, h: np.ndarray, blocks: list[engine.Block]) -> tuple[engine.Auction, np.ndarray, np.ndarray, list[np.ndarray]]:
    """The hours ``h`` of the run as one auction, and which offer, demand and reserve entries it holds."""
    first, last = int(h[0]), int(h[-1])
    offers = np.flatnonzero((whole.offer_hour >= first) & (whole.offer_hour <= last))
    demand = np.flatnonzero((whole.demand_hour >= first) & (whole.demand_hour <= last))

    held = [np.flatnonzero((k.hour >= first) & (k.hour <= last)) for k in whole.reserves]

    def cut(x: Any, names: tuple[str, ...]) -> Any:
        return type(x)(**{**x.__dict__, **{n: getattr(x, n)[h] for n in names if getattr(x, n) is not None}})

    return engine.Auction(
        whole.weights[h], whole.energy_hours[h], whole.load[h], whole.voll, whole.unit_zone, whole.available[h],
        whole.offer_unit[offers], whole.offer_hour[offers] - first, whole.offer_price[offers], whole.offer_mw[offers],
        whole.demand_zone[demand], whole.demand_hour[demand] - first, whole.demand_price[demand], whole.demand_mw[demand],
        blocks=blocks,
        edges=[engine.Edge(e.name, e.start, [(z, eff[h]) for z, eff in e.ends], e.low[h], e.high[h], None if e.cost is None else e.cost[h], e.reactance)
               for e in whole.edges],
        commitments=[cut(c, ("minimum",)) for c in whole.commitments], ramps=[cut(r, ("up", "down")) for r in whole.ramps],
        storages=[cut(s, ("charge", "discharge", "inflow", "cost", "eta_store", "eta_dispatch", "standing_loss")) for s in whole.storages],
        must_run=None if whole.must_run is None else whole.must_run[h],
        reserves=[engine.Reserve(k.name, k.up, k.required[h], k.holder[i], k.hour[i] - first, k.price[i], k.mw[i], k.penalty, k.spinning, k.hours)
                  for k, i in zip(whole.reserves, held, strict=True)],
        reserve_caps=[cut(c, ("most",)) for c in whole.reserve_caps], stable_load=whole.stable_load,
        times=[whole.times[i] for i in h], zones=whole.zones,
    ), offers, demand, held


def _carry(whole: engine.Auction, cleared: engine.Cleared, output: np.ndarray, following: int) -> None:
    """The state at the end of one auction is the state before the next, whose first snapshot is ``following``."""
    more = following < len(whole.energy_hours)
    for j, c in enumerate(whole.commitments):
        status = cleared.status[:, j]
        on = bool(status[-1] > 0.5)
        same = 0
        for s in status[::-1]:
            if bool(s > 0.5) != on:
                break
            same += 1
        c.since = same + (c.since if same == len(status) and c.on == on else 0)
        c.on = on
    for r in whole.ramps:
        r.before = float(output[-1, r.unit])
    for i, s in enumerate(whole.storages):
        s.level = float(np.clip(cleared.level[-1, i], 0.0, s.energy)) * ((1.0 - s.standing_loss[following]) ** whole.energy_hours[following] if more else 1.0)


@dataclass
class _Run:
    """The cleared run: the engine's result over all auctions."""

    price: np.ndarray
    offer: np.ndarray
    demand: np.ndarray
    shed: np.ndarray
    block: np.ndarray
    flow: np.ndarray
    charge: np.ndarray
    discharge: np.ndarray
    status: np.ndarray
    output: np.ndarray  # (T, G) MW
    welfare: float = 0.0
    gap: float = 0.0
    solves: int = 0
    dropped: tuple[int, ...] = ()
    reserve: list[np.ndarray] = field(default_factory=list)  # as in engine.Cleared
    reserve_price: np.ndarray = field(default_factory=lambda: np.zeros((0, 0)))
    reserve_missing: np.ndarray = field(default_factory=lambda: np.zeros((0, 0)))
    block_reserve: np.ndarray = field(default_factory=lambda: np.zeros(0))


def _clear_all(whole: engine.Auction, parts: list[np.ndarray], blocks: list[sheets.PlacedBlock], names: list[str], times: pd.DatetimeIndex,
               settings: AuctionSettings) -> _Run:
    T, G = whole.available.shape
    Z = whole.load.shape[1]
    out = _Run(np.zeros((T, Z)), np.zeros(len(whole.offer_mw)), np.zeros(len(whole.demand_mw)), np.zeros((T, Z)), np.zeros(len(blocks)),
               np.zeros((T, len(whole.edges))), np.zeros((T, len(whole.storages))), np.zeros((T, len(whole.storages))),
               np.zeros((T, len(whole.commitments))), np.zeros((T, G)), reserve=[np.zeros(len(k.mw)) for k in whole.reserves],
               reserve_price=np.zeros((T, len(whole.reserves))), reserve_missing=np.zeros((T, len(whole.reserves))), block_reserve=np.zeros(len(blocks)))
    index = {n: i for i, n in enumerate(names)}
    start_state = ([(c.on, c.since) for c in whole.commitments], [r.before for r in whole.ramps], [s.level for s in whole.storages])
    for h in parts:
        inside = [i for i, b in enumerate(blocks) if b.hours[0] <= h[-1] and b.hours[-1] >= h[0]]
        for i in inside:
            if blocks[i].hours[0] < h[0] or blocks[i].hours[-1] > h[-1]:
                raise AuctionError(f"{sheets.BLOCKS}: block {blocks[i].name!r} runs over the end of an auction ({times[h[-1]]}). An auction clears "
                                   f"{settings.hours:g} hours together. Raise that number, or 0 for the whole run")
        position = {blocks[i].name: k for k, i in enumerate(inside)}
        mine = []
        for i in inside:
            b = blocks[i]
            if b.parent and b.parent not in position:
                raise AuctionError(f"{sheets.BLOCKS}: block {b.name!r} and the block it depends on, {b.parent!r}, are in different auctions")
            mine.append(engine.Block(b.name, index[b.row.generator], b.hours - h[0], b.row.price, b.row.quantity, b.row.min_accept,
                                     position[b.parent] if b.parent else None, b.group))
        part, offers, demand, held = _part(whole, h, mine)
        try:
            c = engine.clear(part, gap=settings.gap, on_loss=settings.on_loss)
        except AuctionError as exc:
            raise AuctionError(f"Auction from {times[h[0]]} to {times[h[-1]]}: {exc}") from None
        output = np.zeros((len(h), G))
        np.add.at(output, (part.offer_hour, part.offer_unit), c.offer)
        for k, b in enumerate(mine):
            output[b.hours, b.unit] += c.block[k] * b.quantity
        out.price[h], out.shed[h], out.flow[h], out.charge[h], out.discharge[h], out.status[h], out.output[h] = (
            c.price, c.shed, c.flow, c.charge, c.discharge, c.status, output)
        out.offer[offers], out.demand[demand], out.block[inside] = c.offer, c.demand, c.block
        out.reserve_price[h], out.reserve_missing[h], out.block_reserve[inside] = c.reserve_price, c.reserve_missing, c.block_reserve
        for k, i in enumerate(held):
            out.reserve[k][i] = c.reserve[k]
        out.welfare += c.welfare
        out.gap, out.solves = max(out.gap, c.gap), out.solves + c.solves
        out.dropped += tuple(inside[k] for k in c.dropped)
        _carry(whole, c, output, int(h[-1]) + 1)
    for c, (on, since) in zip(whole.commitments, start_state[0], strict=True):
        c.on, c.since = on, since
    for r, before in zip(whole.ramps, start_state[1], strict=True):
        r.before = before
    for s, level in zip(whole.storages, start_state[2], strict=True):
        s.level = level
    return out


def _refuse_moving_demand(network: pypsa.Network) -> None:
    if LINK_PREFIX is not None and (moved := [str(x)[len(LINK_PREFIX):] for x in network.links.index if str(x).startswith(LINK_PREFIX)]):
        raise AuctionError(f"Demand that can be moved in time ({', '.join(moved)}) is not in the auction: it would be cleared in the hour it is stated for, "
                           "as if it could not move. Remove the demand response rows, or set the option flexDemandFixed to clear it as fixed demand")


def run_auction(network: pypsa.Network, config: dict[str, Any], model: dict[str, Any] | None = None, reserve_cfg: dict[str, Any] | None = None,
                currency: str = "", *, check_only: bool = False) -> dict[str, Any]:
    """Clear the run as auctions and settle them. ``config`` is ``marketSimConfig``, ``reserve_cfg`` is ``reserveConfig``.
    ``check_only``: read and check the offers, clear nothing and return nothing.

    Raises ``ValueError`` with what to change."""
    _refuse_moving_demand(network)
    model = model or {}
    settings = AuctionSettings.parse(config.get("auction"))
    rows = sheets.read(model)
    times = _times(network)
    T = len(times)
    notes: list[str] = []
    voll = shared.stated(config, "voll")
    gens = network.generators
    names = [str(g) for g in gens.index]
    grid = _grid(network, model, settings, rows.limits)
    Z = len(grid.names)
    weights = network.snapshot_weightings["objective"].reindex(network.snapshots).fillna(1.0).to_numpy(dtype=float)
    clearing_weights = np.where(weights > 0, weights, 1.0)  # an hour that counts for nothing is still cleared

    # Units: true cost, default offer (cost, or the fixed bid / markup of the settings), what is available.
    cost = emission_charges.add_adder(network, _as_series(network, network.generators_t, "marginal_cost", names, gens["marginal_cost"])).to_numpy(dtype=float)
    default = cost.copy()
    for i, n in enumerate(names):
        if (config.get("markups") or {}).get(n) is not None:
            default[:, i] = cost[:, i] + float(config["markups"][n])
        elif (config.get("bids") or {}).get(n) is not None:
            default[:, i] = float(config["bids"][n])
    p_nom = gens["p_nom"].to_numpy(dtype=float)
    withheld = np.array([float((config.get("withheldMw") or {}).get(n) or 0.0) for n in names])
    rated = _dense(network, "Generator", "p_max_pu", names) * p_nom
    available = np.clip(rated - withheld, 0.0, None)
    notes += shared.notes(config, names, rated) + _not_held(network, settings) + _not_offered(rows, names, times)
    unit_zone = np.array([grid.of_bus[str(b)] for b in gens["bus"]], dtype=int)

    load = np.zeros((T, Z))
    if len(network.loads):
        dense = network.get_switchable_as_dense("Load", "p_set")
        for name in dense.columns:
            load[:, grid.of_bus[str(network.loads.at[name, "bus"])]] += dense[name].fillna(0.0).to_numpy(dtype=float)
    steps = shared.demand_steps(config)
    elastic, share = np.clip(load, 0.0, None), sum(f for f, _ in steps)
    if share > 1.0:  # no demand is firm, and the steps are more demand than the load
        firm = np.clip(load, None, 0.0)
        load = firm + elastic * share
    else:
        firm = load - elastic * share
    hour, zone = (x.ravel() for x in np.indices((T, Z)))
    parts_of_demand = [(zone, hour, np.full(T * Z, wtp), elastic.ravel() * f) for f, wtp in steps]
    demand_zone, demand_hour, demand_price, demand_mw = (
        (np.concatenate(x) for x in zip(*parts_of_demand, strict=True)) if steps else (np.zeros(0, int), np.zeros(0, int), np.zeros(0), np.zeros(0)))

    blocks, outside = sheets.place_blocks([b for b in rows.blocks if b.generator in names], times)
    if outside:
        notes.append(f"Blocks not offered, because a part of their hours (or the block they depend on) is outside the run: {', '.join(outside)}.")
    offers = _offers(rows.offers, blocks, names, times, available, default, cost)
    commitments, ramps, must_run = _unit_limits(network, names, settings)
    parts = _auctions(times, settings.hours)
    stores = network.snapshot_weightings["stores"].reindex(network.snapshots).fillna(1.0).to_numpy(dtype=float)
    whole = engine.Auction(
        clearing_weights, stores, firm, voll, unit_zone, available, offers.unit, offers.hour, offers.price, offers.mw,
        demand_zone, demand_hour, demand_price, demand_mw, edges=grid.edges, commitments=commitments, ramps=ramps,
        storages=_storages(network, grid.of_bus, len(parts) == 1, notes) if settings.storage == "cleared" else [], must_run=must_run,
        times=[str(t) for t in times], zones=grid.names,
    )
    if settings.storage == "rule" and len(network.storage_units):
        names_su = list(network.storage_units.index)
        if drained := [str(n) for n, x in zip(names_su, _dense(network, "StorageUnit", "inflow", names_su).T, strict=True) if (x < 0).any()]:
            raise AuctionError(f"The price rule cannot charge {', '.join(drained)} in time: energy is taken from it (inflow below 0, as with electric vehicles). "
                               "Set auction.storage to 'cleared'")
    try:
        reserve = auction_reserves.build(network, reserve_cfg or {}, model, rows.reserves, times, whole, storage_cleared=settings.storage == "cleared", notes=notes)
    except ValueError as exc:
        raise AuctionError(str(exc)) from None
    index = {n: i for i, n in enumerate(names)}
    engine.check_voll(replace(whole, blocks=[engine.Block(b.name, index[b.row.generator], b.hours, b.row.price, b.row.quantity) for b in blocks]))
    if check_only:
        return {}
    run = _clear_all(whole, parts, blocks, names, times, settings)
    schedule = np.zeros((T, len(network.storage_units)))
    storage_zone = np.array([grid.of_bus[str(b)] for b in network.storage_units["bus"]], dtype=int) if len(network.storage_units) else np.zeros(0, int)
    if settings.storage == "cleared":
        schedule = run.discharge - run.charge
    elif len(network.storage_units) and T:
        schedule, said = storage_rule(network, run.price[:, storage_zone], weights, network.storage_units["p_nom"].to_numpy(dtype=float), config)
        notes += said
        if schedule.any():
            whole.load = firm.copy()
            for i, z in enumerate(storage_zone):
                whole.load[:, z] -= schedule[:, i]
            if Z == 1:
                whole.load = np.clip(whole.load, 0.0, None)  # as the stack does
            run = _clear_all(whole, parts, blocks, names, times, settings)
    if len(network.stores):
        notes.append(f"Stores are not in the auction: {', '.join(map(str, network.stores.index))}.")
    if network.components["generators"].has_piecewise("marginal_cost"):
        notes.append("Piecewise cost curves are not read by the auction. State them as steps in the offers.")
    result = _settle(network, config, settings, whole, run, blocks, grid, names, cost, load, weights, schedule, storage_zone, p_nom, notes, steps, reserve)
    result["reserve"] = auction_reserves.standard_result(network, reserve_cfg or {}, model, reserve, whole, run.reserve, run.reserve_price, run.reserve_missing,
                                                        result["auction"]["reserves"], currency)
    return result


def _not_held(network: pypsa.Network, settings: AuctionSettings) -> list[str]:
    """Unit limits in the model that the settings leave out of the clearing."""
    g, series, out = network.generators, network.generators_t, []
    if not settings.commitment and ((g["p_min_pu"] > 0).any() or (series.p_min_pu > 0).any(axis=None) or g["committable"].astype(bool).any()):
        out.append("Minimum output, start-up costs and minimum times of the generators are not in the clearing. Switch auction.unitCommitment on to use them.")
    limits = g[["ramp_limit_up", "ramp_limit_down"]].notna().any(axis=None) or len(series.ramp_limit_up.columns) or len(series.ramp_limit_down.columns)
    if not settings.ramps and limits:
        out.append("Ramp limits of the generators are not in the clearing. Switch auction.ramps on to use them.")
    return out


def _not_offered(rows: sheets.AuctionSheets, names: list[str], times: pd.DatetimeIndex) -> list[str]:
    """Rows of generators that are in the model but not in this run (switched off, or outside its bus carriers), and rows whose time is not in the run."""
    away = sorted({r.generator for r in (*rows.offers, *rows.blocks)} - set(names))
    out = [f"Offers and blocks of {', '.join(away)} are not used: these generators are not in the run."] if away else []
    for sheet, found in ((sheets.OFFERS, [(r.generator, r) for r in rows.offers]), (sheets.RESERVES, [(r.unit, r) for r in rows.reserves])):
        if late := sorted({name for name, r in found if not len(sheets.covered(r, times))}):
            out.append(f"{sheet}: rows of {', '.join(late)} are not used, because no snapshot of the run is between their from and to.")
    return out


def _settle(network: pypsa.Network, config: dict[str, Any], settings: AuctionSettings, a: engine.Auction, run: _Run, blocks: list[sheets.PlacedBlock],
            grid: _Grid, names: list[str], cost: np.ndarray, load: np.ndarray, weights: np.ndarray, schedule: np.ndarray, storage_zone: np.ndarray,
            p_nom: np.ndarray, notes: list[str], steps: list[tuple[float, float]], reserve: auction_reserves.ReserveMarket) -> dict[str, Any]:
    """Money: what loads pay, what units, storage and connections receive."""
    T, G = a.available.shape
    Z = len(grid.names)
    gens = network.generators
    pay_as_bid = str(config.get("pricing") or "uniform") == "payAsBid"
    index = {n: i for i, n in enumerate(names)}
    times = _times(network)
    parts = _auctions(times, settings.hours)
    hours_total = float(weights.sum())

    # What units asked for the accepted quantity, per snapshot.
    asked = np.zeros((T, G))
    np.add.at(asked, (a.offer_hour, a.offer_unit), a.offer_price * run.offer)
    for i, b in enumerate(blocks):
        asked[b.hours, index[b.row.generator]] += b.row.price * b.row.quantity * run.block[i]
    unit_price = run.price[:, a.unit_zone] if G else np.zeros((T, 0))
    held = auction_reserves.settle(a, reserve, run.reserve, run.reserve_price, weights, pay_as_bid, len(network.storage_units))
    revenue = (asked if pay_as_bid else run.output * unit_price) * weights[:, None]
    fixed = np.zeros((T, G))  # start-up, shut-down and stand-by cost, currency
    starts = np.zeros(G, int)
    for j, c in enumerate(a.commitments):
        on = run.status[:, j]
        change = np.diff(on, prepend=float(c.on))
        fixed[:, c.unit] = np.clip(change, 0, None) * c.start_cost + np.clip(-change, 0, None) * c.stop_cost + on * c.standby_cost * weights
        starts[c.unit] = int((change > 0.5).sum())
    make_whole = np.zeros(G)
    if settings.make_whole:
        for h in parts:
            make_whole += np.clip((asked[h] * weights[h, None] + fixed[h] + held.asked[h, :G]).sum(axis=0) - (revenue[h] + held.paid[h, :G]).sum(axis=0), 0.0, None)

    refused = np.zeros((T, Z))
    if len(a.demand_mw):
        np.add.at(refused, (a.demand_hour, a.demand_zone), a.demand_mw - run.demand)
    served = load - run.shed - refused
    zone_payment = (served * run.price * weights[:, None]).sum(axis=0)
    storage_money = (schedule * run.price[:, storage_zone] * weights[:, None]).sum(axis=0) if schedule.size else np.zeros(schedule.shape[1])
    flows = [(e, run.flow[:, i]) for i, e in enumerate(grid.edges)]
    rents = [float(((sum(run.price[:, z] * eff for z, eff in e.ends) - run.price[:, e.start]) * f * weights).sum()) for e, f in flows]
    units_revenue = float(revenue.sum())
    uplift = float(make_whole.sum())
    if pay_as_bid:
        load_payment, rent = units_revenue + float(storage_money.sum()), 0.0
    else:
        load_payment, rent = float(zone_payment.sum()), float(sum(rents))

    total_load = load.sum(axis=1)
    positive = np.clip(load, 0.0, None)
    share = np.divide(positive, positive.sum(axis=1, keepdims=True), out=np.full((T, Z), 1.0 / Z), where=positive.sum(axis=1, keepdims=True) > _EPS)
    price = (run.price * share).sum(axis=1)

    # Who sets the price: the accepted offer at the price of its zone.
    setting = np.zeros((T, G), bool)
    asked_price = np.full((T, Z), -1)
    offer_zone = a.unit_zone[a.offer_unit]
    here = run.price[a.offer_hour, offer_zone]
    for k in np.flatnonzero((run.offer > _EPS) & (np.abs(a.offer_price - here) <= 1e-5 * np.maximum(1.0, np.abs(here)))):
        t, z, g = a.offer_hour[k], offer_zone[k], a.offer_unit[k]
        asked_price[t, z] = max(asked_price[t, z], g)
    asked_price[run.shed > _EPS] = -1
    t, z = np.nonzero(asked_price >= 0)
    setting[t, asked_price[t, z]] = True

    parts_of = [_snapshot_label(s) for s in network.snapshots]
    head = [{"label": p[0], "timestamp": p[1], "period": p[2]} for p in parts_of]
    carriers = [str(c) for c in gens["carrier"]]
    dispatch_series = []
    for t in range(T):
        values: dict[str, float] = {}
        for i in np.flatnonzero(run.output[t] > _EPS):
            values[carriers[i]] = values.get(carriers[i], 0.0) + float(run.output[t, i])
        if run.shed[t].sum() > _EPS:
            values["unserved"] = float(run.shed[t].sum())
        dispatch_series.append({**head[t], "values": {k: round(v, 4) for k, v in values.items()}, "total": round(float(total_load[t]), 4)})

    mean_cost = _time_mean(cost, weights)
    produced = (run.output * weights[:, None]).sum(axis=0)
    offered_mw = np.zeros((T, G))
    offered_money = np.zeros((T, G))
    np.add.at(offered_mw, (a.offer_hour, a.offer_unit), a.offer_mw)
    np.add.at(offered_money, (a.offer_hour, a.offer_unit), a.offer_mw * a.offer_price)
    for b in blocks:
        g = index[b.row.generator]
        offered_mw[b.hours, g] += b.row.quantity
        offered_money[b.hours, g] += b.row.quantity * b.row.price
    units = []
    for i, n in enumerate(names):
        spent = float((run.output[:, i] * cost[:, i] * weights).sum() + fixed[:, i].sum() + held.cost[:, i].sum())
        for_reserve = float(held.paid[:, i].sum())
        got = float(revenue[:, i].sum())
        volume = float((offered_mw[:, i] * weights).sum())
        units.append({
            "name": n, "carrier": carriers[i], "zone": grid.names[a.unit_zone[i]],
            "bid": round(float((offered_money[:, i] * weights).sum()) / volume if volume > _EPS else float(mean_cost[i]), 4),
            "marginalCost": round(float(mean_cost[i]), 4), "energyMWh": round(float(produced[i]), 3), "revenue": round(got, 2), "cost": round(spent, 2),
            "makeWhole": round(float(make_whole[i]), 2), "starts": int(starts[i]), "startCost": round(float(fixed[:, i].sum()), 2),
            "reserveMWh": round(float(held.mwh[:, i].sum()), 3), "reserveRevenue": round(for_reserve, 2),
            "profit": round(got + for_reserve + float(make_whole[i]) - spent, 2),
            "capacityFactor": round(float(produced[i]) / (float(p_nom[i]) * hours_total), 4) if p_nom[i] > _EPS and hours_total > _EPS else 0.0,
            "priceSettingHours": int(setting[:, i].sum()),
        })
    storage = [{
        "name": str(s), "energyChargedMWh": round(float((np.clip(-schedule[:, i], 0, None) * weights).sum()), 3),
        "energyDischargedMWh": round(float((np.clip(schedule[:, i], 0, None) * weights).sum()), 3), "arbitrageRevenue": round(float(storage_money[i]), 2),
        "reserveRevenue": round(float(held.paid[:, G + i].sum()), 2),
    } for i, s in enumerate(network.storage_units.index)]

    served_mwh = float((served * weights[:, None]).sum())
    elastic_share = sum(f for f, _ in steps)
    result = {
        "pricing": "payAsBid" if pay_as_bid else "uniform", "voll": a.voll, "clearingModel": "twoSided" if steps else "singleSided",
        "demandWtp": max((v for _, v in steps), default=None), "elasticFraction": elastic_share,
        "summary": {
            "avgPrice": round(float((price * weights).sum() / hours_total), 4) if hours_total > _EPS else 0.0,
            "peakPrice": round(float(run.price.max()), 4) if run.price.size else 0.0,
            "totalLoadMWh": round(float((total_load * weights).sum()), 3), "totalCost": round(load_payment + uplift + float(held.paid.sum()), 2),
            "unservedMWh": round(float((run.shed * weights[:, None]).sum()), 3), "unservedHours": int((run.shed.sum(axis=1) > _EPS).sum()),
            "curtailedMWh": round(float((refused * weights[:, None]).sum()), 3),
        },
        "priceSeries": [{**head[t], "value": round(float(price[t]), 4)} for t in range(T)],
        "dispatchSeries": dispatch_series, "units": sorted(units, key=lambda u: -u["energyMWh"]), "storage": storage,
        "auctionBook": _book(a, run, blocks, grid, names, carriers, load, refused, head, steps, asked_price),
        "auction": {
            "settings": {"network": settings.network, "hours": settings.hours, "unitCommitment": settings.commitment, "ramps": settings.ramps,
                         "storage": settings.storage, "makeWhole": settings.make_whole, "blockLoss": settings.on_loss},
            "auctions": len(parts), "solves": run.solves, "gap": run.gap, "welfare": round(run.welfare, 2),
            "zones": [{
                "zone": n, "avgPrice": round(float((run.price[:, z] * weights).sum() / hours_total), 4) if hours_total > _EPS else 0.0,
                "minPrice": round(float(run.price[:, z].min()), 4), "maxPrice": round(float(run.price[:, z].max()), 4),
                "loadMWh": round(float((load[:, z] * weights).sum()), 3), "generationMWh": round(float(produced[a.unit_zone == z].sum()), 3),
                "unservedMWh": round(float((run.shed[:, z] * weights).sum()), 3),
                "loadPayment": None if pay_as_bid else round(float(zone_payment[z]), 2),
            } for z, n in enumerate(grid.names)] if T else [],
            "zonePrices": [{**head[t], "values": {n: round(float(run.price[t, z]), 4) for z, n in enumerate(grid.names)}} for t in range(T)] if Z > 1 else [],
            "connections": [_connection(e, f, r, grid, weights, pay_as_bid) for (e, f), r in zip(flows, rents, strict=True)],
            "blocks": _block_results(a, run, blocks, grid, index, weights, times, pay_as_bid),
            "reserves": auction_reserves.per_product(a, run.reserve, run.reserve_price, run.reserve_missing, weights, held, names,
                                                     [str(s) for s in network.storage_units.index]),
            "settlement": {
                "loadPayment": round(load_payment, 2), "unitRevenue": round(units_revenue, 2), "storageRevenue": round(float(storage_money.sum()), 2),
                "congestionRent": round(rent, 2), "makeWhole": round(uplift, 2), "reservePayment": round(float(held.paid.sum()), 2),
                "makeWholePerMWh": round(uplift / served_mwh, 4) if served_mwh > _EPS else 0.0,
            },
        },
        "notes": notes,
    }
    _log.info("auction: %d auctions, %d zones, %d blocks, %d yes/no problems, gap %.2g", len(parts), Z, len(blocks), run.solves, run.gap)
    return result


def _connection(e: engine.Edge, flow: np.ndarray, rent: float, grid: _Grid, weights: np.ndarray, pay_as_bid: bool) -> dict[str, Any]:
    full = ((flow >= e.high - _EPS * np.maximum(1.0, np.abs(e.high))) & (e.high > e.low)) | ((flow <= e.low + _EPS * np.maximum(1.0, np.abs(e.low))) & (e.low < 0))
    return {
        "name": e.name, "from": grid.names[e.start], "to": ", ".join(dict.fromkeys(grid.names[z] for z, _ in e.ends)),
        "forwardMWh": round(float((np.clip(flow, 0, None) * weights).sum()), 3), "backMWh": round(float((np.clip(-flow, 0, None) * weights).sum()), 3),
        "fullHours": round(float(weights[full].sum()), 3), "rent": None if pay_as_bid else round(rent, 2),
    }


def _block_results(a: engine.Auction, run: _Run, blocks: list[sheets.PlacedBlock], grid: _Grid, index: dict[str, int], weights: np.ndarray,
                   times: pd.DatetimeIndex, pay_as_bid: bool) -> list[dict[str, Any]]:
    """What became of each block. ``surplus`` is what it was paid above its offer: 0 with pay as bid, where it gets the offer itself."""
    position = {b.name: i for i, b in enumerate(blocks)}
    family = engine.families([position[b.parent] if b.parent else None for b in blocks])
    zone = [int(a.unit_zone[index[b.row.generator]]) for b in blocks]
    full = np.array([float((weights[b.hours] * b.row.quantity * (run.price[b.hours, z] - b.row.price)).sum()) for b, z in zip(blocks, zone, strict=True)])
    from_reserve = np.zeros(len(blocks)) if pay_as_bid else np.asarray(run.block_reserve, dtype=float)
    earned = from_reserve if pay_as_bid else full * run.block + from_reserve
    group_taken = {b.group for i, b in enumerate(blocks) if b.group and run.block[i] > _EPS}
    out = []
    for i, b in enumerate(blocks):
        share, w, row = float(run.block[i]), weights[b.hours], b.row
        volume = float(w.sum()) * row.quantity
        tolerance = 1e-6 * max(1.0, volume * max(1.0, abs(row.price)))
        if share > _EPS:
            status = "loss" if earned[family[i]].sum() < -tolerance else "accepted" if share >= 1.0 - _EPS else "part"
        elif (a.available[b.hours, index[row.generator]] < row.quantity * row.min_accept - _EPS).any():
            status = "notPossible"
        elif i in run.dropped:
            status = "dropped"
        elif full[i] > tolerance and b.group not in group_taken and not (b.parent and run.block[position[b.parent]] <= _EPS):
            status = "rejectedInTheMoney"
        else:
            status = "rejected"
        out.append({
            "name": b.name, "generator": row.generator, "zone": grid.names[zone[i]], "from": times[b.hours[0]].isoformat(), "to": times[b.hours[-1]].isoformat(),
            "offerPrice": row.price, "quantityMW": row.quantity, "accepted": round(share, 6), "energyMWh": round(volume * share, 3),
            "averagePrice": round(float((w * run.price[b.hours, zone[i]]).sum() / w.sum()), 4) if w.sum() > 0 else None,
            "surplus": round(float(earned[i]), 2), "reserveSurplus": round(float(from_reserve[i]), 2), "status": status, "parent": b.parent or None, "group": b.group or None,
        })
    return out


def _book(a: engine.Auction, run: _Run, blocks: list[sheets.PlacedBlock], grid: _Grid, names: list[str], carriers: list[str], load: np.ndarray,
          refused: np.ndarray, head: list[dict[str, Any]], steps: list[tuple[float, float]], setter: np.ndarray) -> dict[str, Any]:
    """The sorted offers of the zone and snapshot with the highest price."""
    if not run.price.size or not names:
        return {}
    t, z = np.unravel_index(int(np.argmax(run.price)), run.price.shape)
    rows = [(float(a.offer_price[k]), int(a.offer_unit[k]), names[a.offer_unit[k]], float(a.offer_mw[k]), float(run.offer[k]))
            for k in np.flatnonzero((a.offer_hour == t) & (a.unit_zone[a.offer_unit] == z))]
    rows += [(b.row.price, g, f"{b.name} (block)", b.row.quantity, float(run.block[i]) * b.row.quantity) for i, b in enumerate(blocks)
             if t in b.hours and a.unit_zone[g := names.index(b.row.generator)] == z]
    offers, total = [], 0.0
    price = float(run.price[t, z])
    for bid, g, name, mw, taken in sorted(rows, key=lambda r: r[0]):
        total += mw
        offers.append({"name": name, "carrier": carriers[g], "bid": round(bid, 4), "capacityMW": round(mw, 3), "cumulativeMW": round(total, 3),
                       "dispatchedMW": round(taken, 3), "marginal": bool(setter[t, z] == g and taken > _EPS and abs(bid - price) <= 1e-5 * max(1.0, abs(price)))})
    elastic = sum(f for f, _ in steps)
    return {
        "hourLabel": head[t]["label"], "timestamp": head[t]["timestamp"], "clearingPrice": round(price, 4),
        "clearedMW": round(float(run.output[t, a.unit_zone == z].sum()), 3), "firmDemandMW": round(float(load[t, z]) * (1.0 - elastic), 3),
        "elasticDemandMW": round(float(load[t, z]) * elastic, 3), "wtp": round(max(v for _, v in steps), 4) if steps else None,
        "unservedMW": round(float(run.shed[t, z]), 3), "curtailedMW": round(float(refused[t, z]), 3), "offers": offers,
        "zone": grid.names[z] if len(grid.names) > 1 else None,
    }
