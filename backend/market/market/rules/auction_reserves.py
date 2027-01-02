"""Reserve products in the auction: the products of ``reserveConfig`` with their offers, laid out for :mod:`.auction_engine`, and their settlement.

Requirement, providers, response time, duration, ceilings and the spinning rule are those of :mod:`backend.market.market.reserves`, read with its own
functions, so a run without blocks agrees with the reserve that the cost optimisation holds.

A unit without a row in ``RAGNAROK_AuctionReserves`` offers all it can hold at the holding cost of the product (``reserveCost``, 0 when blank).
That is all that holding costs: the energy margin it gives up is found by the clearing and is in the price, so an offer that contained it would count
it twice.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd
import pypsa

from backend.app.hook_registry.table import use

from . import auction_engine as engine
from . import auction_inputs as sheets
from .auction_engine import AuctionError

mh = use("hook_registry.module_hooks")
products = None
with mh.part_may_be_absent():
    from backend.market.market.reserves import products

    reserves = use("reserves.reserves")


@dataclass
class ReserveMarket:
    """The products in the order of the engine, and who may hold each."""

    products: list[products.Product] = field(default_factory=list)
    generators: list[list[str]] = field(default_factory=list)
    holding_cost: list[float] = field(default_factory=list)  # currency per MW and hour


def build(network: pypsa.Network, cfg: dict[str, Any], model: dict[str, Any], rows: list[sheets.ReserveRow], times: pd.DatetimeIndex, auction: engine.Auction,
          *, storage_cleared: bool, notes: list[str]) -> ReserveMarket:
    """Put the products of ``cfg`` into ``auction``. Raises ``ValueError`` with what to change."""
    out = ReserveMarket(products.of(cfg) if products is not None else [])
    if not out.products:
        if rows:
            notes.append(f"{sheets.RESERVES} is not read: the run holds no reserve. Switch the operating reserve on to use it.")
        return out
    reserves.validate_reserve_config(cfg)
    by_name = {p.name.strip().lower(): k for k, p in enumerate(out.products)}
    offered: dict[int, list[sheets.ReserveRow]] = {}
    for r in rows:
        if r.product.lower() not in by_name:
            raise AuctionError(f"{sheets.RESERVES}: the run has no reserve product {r.product!r}. The products are {', '.join(p.name for p in out.products)}")
        offered.setdefault(by_name[r.product.lower()], []).append(r)

    names, units = [str(g) for g in network.generators.index], [str(s) for s in network.storage_units.index]
    G, power = len(names), network.storage_units["p_nom"].to_numpy(dtype=float)
    most_up = np.column_stack([auction.available, *(s.discharge for s in auction.storages)])
    most_down = np.column_stack([auction.available, *(s.discharge + s.charge for s in auction.storages)])
    for k, p in enumerate(out.products):
        can = reserves.providers_of_network(network, p.cfg, model)
        stores = [s for s, mw in zip(units, power, strict=True) if mw > 0] if p.cfg.get("includeStorageUnits") else []
        if stores and not storage_cleared:
            raise AuctionError(f"{p.name}: storage units may hold this reserve, which needs their schedule from the auction. Set auction.storage to 'cleared', "
                               "or take the storage units out of the product")
        if p.cfg.get("includeFlexDemand"):
            if str(p.cfg.get("flexDemandNames") or "").strip():
                raise AuctionError(f"{p.name}: flexDemandNames names flexible demand, which the auction does not have")
            notes.append(f"{p.name}: no flexible demand in the auction can hold it.")
        selector, penalty = str(p.cfg.get("providerSelector") or "").strip(), reserves.shortfall_price(p.cfg)
        if not can and (selector or not stores):
            raise AuctionError(f"{p.name}: no generator{' or storage unit' if p.cfg.get('includeStorageUnits') else ''} of this run can hold it"
                               + (f" (providerSelector {selector!r})" if selector else ""))
        cost = reserves._number(p.cfg, "reserveCost", 0.0)
        holder = {n: i for i, n in enumerate(names) if n in set(can)} | {n: G + i for i, n in enumerate(units) if n in set(stores)}
        auction.reserves.append(engine.Reserve(
            p.name, p.up, reserves.requirement_of_network(network, p.cfg, network.snapshots, model).to_numpy(dtype=float),
            *_steps(offered.get(k, []), holder, times, most_up if p.up else most_down, cost, p.name, notes), penalty=penalty, spinning=p.spinning, hours=p.hours))
        out.generators.append(can)
        out.holding_cost.append(cost)
    committed = {names[c.unit] for c in auction.commitments}
    every = [n for n in names if any(n in can for can in out.generators)]
    auction.stable_load = np.zeros(G)
    if need := [n for n in every if n not in committed and any(n in can for p, can in zip(out.products, out.generators, strict=True) if p.spinning)]:
        auction.stable_load[[names.index(n) for n in need]] = reserves.min_stable_loads(network, cfg, need, model)[0].to_numpy(dtype=float)
    auction.reserve_caps = _caps(network, out, names, every, reserves.max_reserve(network, every, model))
    return out


def _steps(rows: list[sheets.ReserveRow], holder: dict[str, int], times: pd.DatetimeIndex, most: np.ndarray, cost: float,
           product: str, notes: list[str]) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """``(holder, hour, price, MW)``, one entry per step and snapshot. ``most``: MW a holder could give at best."""
    stated = np.zeros(most.shape, bool)
    parts = []
    for r in rows:
        if r.unit not in holder:
            raise AuctionError(f"{sheets.RESERVES}: {r.unit} may not hold {product}. Its providers are set in the reserve settings")
        h, t = holder[r.unit], sheets.covered(r, times)
        stated[t, h] = True
        if np.isfinite(r.quantity) and len(t) and r.quantity > most[t, h].min() + 1e-6:
            notes.append(f"{sheets.RESERVES}: {r.unit} offers {r.quantity:g} MW of {product} and can give {most[t, h].min():g} MW in some hours. It offers what it can give.")
        if r.price < 0:
            notes.append(f"{sheets.RESERVES}: {r.unit} offers {product} below 0, so all of it is accepted, also above the requirement.")
        parts.append((np.full(len(t), h), t, np.full(len(t), r.price), np.minimum(r.quantity, most[t, h])))
    free = np.zeros(most.shape, bool)
    free[:, sorted(holder.values())] = True
    t, h = np.nonzero(free & ~stated)
    parts.append((h, t, np.full(len(t), cost), most[t, h]))
    who, hour, price, mw = (np.concatenate(x) for x in zip(*parts, strict=True))
    some = mw > 1e-9
    return who[some].astype(int), hour[some].astype(int), price[some].astype(float), mw[some].astype(float)


def _caps(network: pypsa.Network, market: ReserveMarket, names: list[str], every: list[str], ceiling: pd.Series) -> list[engine.ReserveCap]:
    """What a unit can ramp within each response time, and the column ``reserve_max_pu`` (:mod:`backend.market.market.reserves.products`)."""
    out = []
    p_nom = network.generators["p_nom"].astype(float)
    T = len(network.snapshots)
    for up in (True, False):
        rate = products.ramp_per_hour(network, network.snapshots, every, up)
        for n in every:
            mine = [k for k, p in enumerate(market.products) if p.up == up and n in market.generators[k]]
            if not mine:
                continue
            unit, minutes = names.index(n), {k: market.products[k].minutes for k in mine}
            known = bool(rate[n].notna().all())
            if known:
                for limit in sorted({m for m in minutes.values() if m is not None}):
                    reach = rate[n].to_numpy(dtype=float) * limit / 60.0
                    if (reach < 1.0).any():
                        out.append(engine.ReserveCap(unit, tuple(k for k, m in minutes.items() if m is not None and m <= limit), reach * p_nom[n]))
            if np.isfinite(ceiling[n]):
                groups = {tuple(k for k in mine if not known or minutes[k] is None)} | ({(0,)} if 0 in mine else set())
                out += [engine.ReserveCap(unit, g, np.full(T, ceiling[n] * p_nom[n])) for g in sorted(groups) if g]
    return out


@dataclass
class Held:
    """Per snapshot and holder (generators, then storage units), over all products."""

    mwh: np.ndarray  # MW held times the hours of the snapshot
    asked: np.ndarray  # currency at the offers
    paid: np.ndarray  # currency
    cost: np.ndarray  # currency, the holding cost
    by_product: list[tuple[np.ndarray, np.ndarray]]  # (MWh, currency paid) per holder


def settle(a: engine.Auction, market: ReserveMarket, accepted: list[np.ndarray], price: np.ndarray, weights: np.ndarray, pay_as_bid: bool,
           storage_units: int) -> Held:
    """What the holders receive: the price of the product (uniform) or their own offers (pay as bid)."""
    T, n = len(weights), a.available.shape[1] + storage_units
    out = Held(*(np.zeros((T, n)) for _ in range(4)), by_product=[])
    for k, r in enumerate(a.reserves):
        mwh, asked = np.zeros((T, n)), np.zeros((T, n))
        np.add.at(mwh, (r.hour, r.holder), accepted[k] * weights[r.hour])
        np.add.at(asked, (r.hour, r.holder), accepted[k] * weights[r.hour] * r.price)
        paid = asked if pay_as_bid else mwh * price[:, [k]]
        out.mwh += mwh
        out.asked += asked
        out.paid += paid
        out.cost += mwh * market.holding_cost[k]
        out.by_product.append((mwh.sum(axis=0), paid.sum(axis=0)))
    return out


def per_product(a: engine.Auction, accepted: list[np.ndarray], price: np.ndarray, missing: np.ndarray, weights: np.ndarray, held: Held, names: list[str],
                storage: list[str]) -> list[dict[str, Any]]:
    """The result of each product: price, amounts, payment and holders."""
    out, hours, everyone = [], float(weights.sum()), [*names, *storage]
    for k, r in enumerate(a.reserves):
        mwh, paid = held.by_product[k]
        out.append({
            "name": r.name, "direction": "up" if r.up else "down",
            "avgPrice": round(float((price[:, k] * weights).sum() / hours), 4) if hours > 0 else 0.0, "maxPrice": round(float(price[:, k].max(initial=0.0)), 4),
            "requiredMWh": round(float((r.required * weights).sum()), 3), "heldMWh": round(float(mwh.sum()), 3),
            "missingMWh": round(float((missing[:, k] * weights).sum()), 3), "payment": round(float(paid.sum()), 2),
            "units": sorted(({"name": everyone[i], "heldMWh": round(float(mwh[i]), 3), "revenue": round(float(paid[i]), 2)}
                             for i in np.flatnonzero(mwh > 1e-6)), key=lambda u: -u["heldMWh"]),
        })
    return out


def standard_result(network: pypsa.Network, cfg: dict[str, Any], model: dict[str, Any], market: ReserveMarket, a: engine.Auction, accepted: list[np.ndarray],
                    price: np.ndarray, missing: np.ndarray, settled: list[dict[str, Any]], currency: str = "") -> dict[str, Any] | None:
    """The ``reserve`` block of an optimised run, from the auction: hourly requirement, reserve held, price and shortfall. ``None`` without reserve.

    ``settled`` is the result of :func:`per_product`. What each holder earned comes from there: with pay as bid it is not price times reserve.
    The reserve held is written to the network under the names an optimisation uses (``generators_t.r``, ``r2``, ...)."""
    if not market.products:
        return None
    G, T = a.available.shape[1], len(network.snapshots)
    solved = reserves.SolvedReserve()
    for k, (p, r) in enumerate(zip(market.products, a.reserves, strict=True)):
        mw = np.zeros((T, G + len(network.storage_units)))
        np.add.at(mw, (r.hour, r.holder), accepted[k])
        network.generators_t[p.attr] = pd.DataFrame(mw[:, :G], index=network.snapshots, columns=network.generators.index)
        if mw[:, G:].any():
            network.storage_units_t[p.attr] = pd.DataFrame(mw[:, G:], index=network.snapshots, columns=network.storage_units.index)
        solved.of(p.suffix).state(network, r.required, market.generators[k], price[:, k], missing[:, k])
    out = reserves.extract_reserve_results(network, cfg, solved, model, currency)
    for block, product in zip((out, *out.get("products", [])), settled, strict=False):
        paid = {u["name"]: u["revenue"] for u in product["units"]}
        for row in block["byGenerator"]:
            row["meanReservePriceRevenue"] = paid.get(row["name"], 0.0)
    return out
