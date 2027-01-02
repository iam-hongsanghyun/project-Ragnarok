"""Market simulation adapter (B2) — time-stepped, non-optimization.

Steps the system through the horizon under explicit dispatch rules instead of
solving an optimization: generators bid a price (their cost of that snapshot
unless overridden), each snapshot clears a single-market merit order against demand,
and storage follows a price-threshold arbitrage rule. Reports dispatch, clearing
prices, per-unit revenues/profits, price-setting hours, unserved energy and
storage behaviour.

Deliberately a **copper-plate market** (single clearing zone, no network limits):
network physics is B3's power-flow study; the LP/MILP optimum is B1's
optimization. This mode answers "what happens under these *rules*", e.g. a fixed
bidding strategy under uniform vs pay-as-bid settlement — and is the clearing
engine B4's strategic best-response sweeps drive.

Algorithm (per snapshot t):
    True cost and default bid of unit i (currency/MWh):
    $$ c_{i,t} = mc_{i,t} + a_{i,t}, \\qquad b_{i,t} = c_{i,t} $$
    ASCII: c[i,t] = mc[i,t] + a[i,t];  b[i,t] = c[i,t]
    mc[i,t] is the ``generators_t.marginal_cost`` series where there is one (a
    workbook series, or what the fuel-costs module writes: fuel price /
    efficiency + VOM), else the static ``marginal_cost``; a[i,t] is the carbon
    adder of that snapshot. The merit order is therefore re-sorted every
    snapshot. A bid override (``bids``) is one number for all snapshots and
    changes b, never c.

    $$ P_t = b_{m,t},\\ m = \\text{marginal unit at } L_t \\quad (\\text{VOLL if } L_t > \\textstyle\\sum \\bar{p}_{i,t}) $$
    ASCII: sort units by bid; dispatch up the stack until load is met; the last
    (marginal) unit's bid sets the uniform price; unmet load prices at VOLL.

Storage rule (two passes): pass 1 clears without storage to get a price shape;
storage then charges in hours priced at/below the charge quantile and
discharges at/above the discharge quantile (chronologically, SoC-bounded);
pass 2 re-clears with storage charge added to load and discharge as zero-bid
supply. The unit's own columns hold: start level or cycle, inflow, standing loss,
efficiencies and power limits, all per snapshot (:func:`_storage_path`).

Settlement:
    uniform      — every dispatched unit is paid the clearing price.
    payAsBid     — every dispatched unit is paid its own bid.
Profit is always revenue − true cost of the same snapshot × energy (bids may
differ). The single ``bid`` / ``marginalCost`` number reported per unit is the
time-weighted mean over the snapshots.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd
import pypsa

from backend.app.hook_registry.table import use

from . import auction_inputs, settings

mh = use("hook_registry.module_hooks")
emission_charges = use("emission_charges.package")
carrier_color = use("engine.carrier_color")
number = use("utils.number")
_snapshot_label = use("results_engine._snapshot_label")
backstop_names = use("utils.backstop_names")
products = None
with mh.part_may_be_absent():
    products = use("reserves.products")

_EPS = 1e-9


def _as_series(
    network: pypsa.Network, component_t: Any, attr: str, index: list[str], static: pd.Series
) -> pd.DataFrame:
    """Dense per-snapshot frame of ``attr`` for ``index`` (series over static)."""
    snapshots = network.snapshots
    tv = getattr(component_t, attr, pd.DataFrame())
    out = pd.DataFrame(
        {name: np.full(len(snapshots), float(static.get(name, 0.0))) for name in index},
        index=snapshots,
    )
    for name in tv.columns.intersection(index):
        out[name] = tv[name].reindex(snapshots).fillna(float(static.get(name, 0.0)))
    return out


def _load_profile(network: pypsa.Network) -> pd.Series:
    """Total demand (MW) per snapshot from static + time-varying p_set."""
    if len(network.loads) == 0:
        return pd.Series(0.0, index=network.snapshots)
    dense = network.get_switchable_as_dense("Load", "p_set")
    return dense.sum(axis=1).reindex(network.snapshots).fillna(0.0)


def _clear_market(
    load: np.ndarray,
    avail: np.ndarray,  # (T, G) available MW per unit
    bids: np.ndarray,  # (T, G) bid €/MWh per unit
    voll: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Merit-order clearing. Returns (dispatch (T,G), price (T,), unserved (T,),
    marginal-unit index (T,), −1 when VOLL sets the price)."""
    T, G = avail.shape
    orders = np.argsort(bids, axis=1, kind="stable")
    dispatch = np.zeros((T, G))
    price = np.zeros(T)
    unserved = np.zeros(T)
    marginal = np.full(T, -1)
    for t in range(T):
        order, bid = orders[t], bids[t]
        remaining = float(load[t])
        if remaining <= _EPS:
            # No load: price at the cheapest bid (nothing dispatched).
            price[t] = float(bid[order[0]]) if G else 0.0
            continue
        for g in order:
            cap = float(avail[t, g])
            if cap <= _EPS:
                continue
            take = min(cap, remaining)
            dispatch[t, g] = take
            remaining -= take
            if remaining <= _EPS:
                price[t] = float(bid[g])
                marginal[t] = g
                break
        else:
            unserved[t] = remaining
            price[t] = voll
    return dispatch, price, unserved, marginal


def _clear_two_sided(
    firm: np.ndarray,      # (T,) must-serve demand (MW)
    segments: list[tuple[np.ndarray, float]],  # elastic demand steps: (mw (T,), wtp)
    avail: np.ndarray,     # (T, G) available MW per unit
    bids: np.ndarray,      # (T, G) supply offer €/MWh per unit
    voll: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Two-sided merit-order clearing: supply offers cross a **stepped** demand
    curve — firm demand (willing at any price) plus one or more elastic steps,
    each a quantity willing to pay up to its own ``wtp``.

    Elastic steps are served highest-WTP first; a step is accepted only while the
    marginal supply bid ≤ its WTP (and since offers ascend by bid, once a step is
    priced out it stays out). Returns (dispatch (T,G), price (T,), unserved (T,),
    curtailed (T,), marginal-unit index (T,)). ``unserved`` is unmet *firm* demand
    (priced at VOLL); ``curtailed`` is *elastic* demand priced out (a voluntary
    reduction valued below the clearing price)."""
    T, G = avail.shape
    orders = np.argsort(bids, axis=1, kind="stable")
    # Serve elastic steps highest willingness-to-pay first.
    seg_order = sorted(range(len(segments)), key=lambda k: -segments[k][1])
    dispatch = np.zeros((T, G))
    price = np.zeros(T)
    unserved = np.zeros(T)
    curtailed = np.zeros(T)
    marginal = np.full(T, -1)
    for t in range(T):
        order, bid = orders[t], bids[t]
        firm_rem = float(firm[t])
        seg_rem = [[float(segments[k][0][t]), float(segments[k][1])] for k in seg_order]
        last_bid: float | None = None
        for g in order:
            cap = float(avail[t, g])
            if cap <= _EPS:
                continue
            if firm_rem > _EPS:  # firm demand is willing at any price — serve first
                take = min(cap, firm_rem)
                dispatch[t, g] += take
                firm_rem -= take
                cap -= take
                last_bid = float(bid[g])
                marginal[t] = g
            for seg in seg_rem:  # then elastic steps, only while this bid ≤ their WTP
                if cap <= _EPS:
                    break
                if seg[0] <= _EPS or bid[g] > seg[1] + _EPS:
                    continue
                take = min(cap, seg[0])
                dispatch[t, g] += take
                seg[0] -= take
                cap -= take
                last_bid = float(bid[g])
                marginal[t] = g
            # Nothing further can clear once firm is met and every remaining step
            # is either served or priced out (offers only get more expensive).
            if firm_rem <= _EPS and all(s[0] <= _EPS or bid[g] > s[1] + _EPS for s in seg_rem):
                break
        if firm_rem > _EPS:
            unserved[t] = firm_rem
            price[t] = voll
            marginal[t] = -1
        else:
            curtailed[t] = sum(max(0.0, s[0]) for s in seg_rem)
            price[t] = last_bid if last_bid is not None else (float(bid[order[0]]) if G else 0.0)
    return dispatch, price, unserved, curtailed, marginal


def _time_mean(values: np.ndarray, weights: np.ndarray) -> np.ndarray:
    """Weighted mean over time (axis 0) of a (T, G) array; a constant column returns its value exactly."""
    if not len(values):
        return np.zeros(values.shape[1])
    total = float(weights.sum())
    mean = (values * weights[:, None]).sum(axis=0) / total if total > _EPS else values.mean(axis=0)
    return np.where((values == values[0]).all(axis=0), values[0], mean)


def _storage_schedule(
    prices: np.ndarray,
    power_mw: float,
    energy_mwh: float,
    eta_round: float,
    q_charge: float,
    q_discharge: float,
    weights: np.ndarray | None = None,
) -> np.ndarray:
    """Chronological price-threshold arbitrage. Positive = discharge (MW),
    negative = charge. Only acts when the spread beats round-trip losses.

    A unit that starts empty, with the same efficiency both ways ($\\eta=\\sqrt{\\eta_{rt}}$), no inflow and no standing loss:
    :func:`_storage_path` with those values.
    """
    n = len(prices)
    eta = np.full(n, float(np.sqrt(eta_round)))
    return _storage_path(prices, np.ones(n) if weights is None else np.asarray(weights, dtype=float), energy_mwh, np.full(n, power_mw),
                         np.full(n, power_mw), eta, eta, q_charge, q_discharge).schedule


@dataclass(frozen=True)
class _Path:
    """What the price rule does with one storage unit."""

    schedule: np.ndarray  # MW, positive = discharge
    end: float  # MWh left after the last snapshot
    spilled: float  # MWh of inflow that found no room
    missing: float  # MWh that a negative inflow took and the unit did not have


def _level(values: np.ndarray) -> float:
    return float(values[0] if (values == values[0]).all() else values.mean())


def _storage_path(
    prices: np.ndarray, hours: np.ndarray, energy: float, charge: np.ndarray, discharge: np.ndarray, eta_in: np.ndarray, eta_out: np.ndarray,
    q_charge: float, q_discharge: float, *, start: float = 0.0, inflow: np.ndarray | None = None, loss: np.ndarray | None = None,
) -> _Path:
    """The price rule on one storage unit, with its own limits per snapshot.

    Algorithm:
        A snapshot represents $w_t$ hours. With the stored energy $e\\le E$ (MWh), the inflow $f_t$ (MW), the standing loss $\\lambda_t$ (per hour),
        the most it charges and discharges $\\bar c_t, \\bar d_t$ (MW), and the efficiencies $\\eta^+_t, \\eta^-_t$:
            $$ e \\leftarrow \\min\\big(E,\\ e(1-\\lambda_t)^{w_t} + f_t w_t\\big) $$
            $$ c=\\min\\big(\\bar c_t,\\ (E-e)/(\\eta^+_t w_t)\\big),\\ e\\leftarrow e+c\\,\\eta^+_t w_t \\quad
               d=\\min\\big(\\bar d_t,\\ e\\,\\eta^-_t/w_t\\big),\\ e\\leftarrow e-d\\,w_t/\\eta^-_t $$
        ASCII: e=min(E, e*(1-loss)^w + f*w); charge c=min(C,(E-e)/(ein*w)), e+=c*ein*w; discharge d=min(D,e*eout/w), e-=d*w/eout.
        It charges at a price up to the quantile ``q_charge``, when the spread pays for the losses, and discharges from ``q_discharge`` on. Inflow above
        the discharge of the hour that finds no room is spilled.
    """
    n = len(prices)
    schedule = np.zeros(n)
    if not n or energy <= _EPS:
        return _Path(schedule, 0.0, 0.0, 0.0)
    lo, hi = float(np.quantile(prices, q_charge)), float(np.quantile(prices, q_discharge))
    pays = hi * _level(eta_in * eta_out) > lo
    soc, spilled, missing = start, 0.0, 0.0
    for t, p in enumerate(prices):
        w = float(hours[t])
        if w <= _EPS:
            continue
        if loss is not None:
            soc *= (1.0 - float(loss[t])) ** w
        if inflow is not None:
            soc += float(inflow[t]) * w
            if soc < 0.0:
                missing, soc = missing - soc, 0.0
        ein, eout = float(eta_in[t]), float(eta_out[t])
        if p <= lo and pays and soc < energy - _EPS:
            take = min(float(charge[t]), (energy - soc) / (ein * w)) if ein > 0 else float(charge[t])
            schedule[t] = -take
            soc += take * ein * w  # charge-side losses
        elif p >= hi and soc > _EPS and eout > 0:
            give = min(float(discharge[t]), soc * eout / w)  # discharge-side losses
            schedule[t] = give
            soc -= give * w / eout
        if soc > energy:
            spilled, soc = spilled + soc - energy, energy
    return _Path(schedule, soc, spilled, missing)


def storage_rule(network: pypsa.Network, prices: np.ndarray, weights: np.ndarray, power: np.ndarray, config: dict[str, Any]) -> tuple[np.ndarray, list[str]]:
    """``(T, S)`` MW of every storage unit under the price rule, positive = discharge, and what to say about it.

    ``prices``: (T, S), the price each unit sees; ``power``: its rating (MW). A cyclic unit starts with the level it ends with: the rule is repeated
    from its own end level until both agree."""
    su, names = network.storage_units, list(network.storage_units.index)
    out, notes = np.zeros((len(prices), len(names))), []

    def of(attribute: str, blank: float = 0.0) -> np.ndarray:
        return network.get_switchable_as_dense("StorageUnit", attribute).reindex(columns=names).fillna(blank).to_numpy(dtype=float)

    eta_in, eta_out, inflow, loss = of("efficiency_store", 1.0), of("efficiency_dispatch", 1.0), of("inflow"), of("standing_loss")
    charge, discharge = np.clip(-of("p_min_pu", -1.0) * power, 0.0, None), np.clip(of("p_max_pu", 1.0) * power, 0.0, None)
    q_charge, q_discharge = settings.quantiles(config, names)
    for i, name in enumerate(names):
        if eta_in[:, i].min(initial=1.0) <= 0 or eta_out[:, i].min(initial=1.0) <= 0:
            notes.append(f"Storage {name}: an efficiency of 0 or below is used as entered; what is charged or discharged at it is lost.")
        energy = float(power[i] * su.at[name, "max_hours"])
        cyclic, start = bool(su.at[name, "cyclic_state_of_charge"]), number(su.at[name, "state_of_charge_initial"], 0.0)
        level = 0.0 if cyclic else min(start, energy)
        if not cyclic and start > energy:
            notes.append(f"Storage {name}: it starts with {start:g} MWh and holds {energy:g} MWh, so it starts full.")

        def path(start: float, i: int = i, energy: float = energy) -> _Path:
            return _storage_path(prices[:, i], weights, energy, charge[:, i], discharge[:, i], np.clip(eta_in[:, i], 0, None), np.clip(eta_out[:, i], 0, None),
                                 q_charge, q_discharge, start=start, inflow=inflow[:, i], loss=loss[:, i])

        found = path(level)
        for _ in range(200 if cyclic else 0):
            if abs(found.end - level) <= 1e-9 * max(1.0, energy):
                break
            level = found.end
            found = path(level)
        else:
            if cyclic:
                notes.append(f"Storage {name}: it starts with {level:,.1f} MWh and ends with {found.end:,.1f} MWh. The price rule found no level that returns.")
        out[:, i] = found.schedule
        if found.spilled > 1e-6:
            notes.append(f"Storage {name}: {found.spilled:,.1f} MWh of inflow found no room under the price rule and are spilled.")
        if found.missing > 1e-6:
            notes.append(f"Storage {name}: its inflow is below 0 and takes {found.missing:,.1f} MWh that the unit did not hold. The price rule does not charge for it in time.")
    return out, notes


def run_market_simulation(network: pypsa.Network, config: dict[str, Any] | None = None) -> dict[str, Any]:
    """Simulate the market over the network's snapshots under explicit rules.

    ``config`` keys (all optional):
        pricing        — "uniform" (default) | "payAsBid"
        voll           — currency/MWh for unserved energy; needed as soon as some demand cannot be met (an error names it)
        bids           — {generator_name: bid currency/MWh} overriding the
                         unit's cost, the same number in every snapshot
        markups        — {generator_name: adder currency/MWh} bid the unit's cost of each
                         snapshot plus the adder; wins over ``bids`` (B4)
        withheldMw     — {generator_name: MW withheld from every hour} (B4)
        chargeQuantile / dischargeQuantile — storage thresholds, shares of the hours; needed with storage units

    Basis: every energy (MWh) and currency total is snapshot-weight weighted —
    a snapshot represents ``snapshot_weightings['objective']`` hours, so e.g.
    ``energyMWh = Σ_t w_t · p_t`` and ``revenue = Σ_t w_t · p_t · π_t``. This
    matches ``runMeta.modeledHours``; per-snapshot MW/price series and prices
    stay instantaneous, and ``avgPrice`` is the time-weighted mean price.
    """
    cfg = config or {}
    pricing = str(cfg.get("pricing") or "uniform")
    voll = settings.stated(cfg, "voll")
    bid_overrides = {str(k): float(v) for k, v in (cfg.get("bids") or {}).items() if v is not None}
    markups = {str(k): float(v) for k, v in (cfg.get("markups") or {}).items() if v is not None}
    withheld = {str(k): float(v) for k, v in (cfg.get("withheldMw") or {}).items() if v is not None}
    # Clearing model: single-sided (fixed demand + VOLL) or two-sided (a share of
    # demand is price-elastic, bidding a willingness-to-pay).
    clearing_model = str(cfg.get("clearingModel") or "singleSided")
    # Demand curve for the two-sided auction: a base elastic block
    # (demandElasticFraction @ demandWtp) plus optional extra steps (demandBids:
    # [{fraction, wtp}, …]) → a stepped demand curve.
    # Steps that add up to more than the load leave no firm demand, and are more demand than the load.
    demand_steps = settings.demand_steps(cfg)
    total_elastic_fraction = sum(f for f, _ in demand_steps)
    firm_share, whole_share = max(0.0, 1.0 - total_elastic_fraction), max(1.0, total_elastic_fraction)
    two_sided = clearing_model == "twoSided" and total_elastic_fraction > _EPS
    # Keep a representative WTP for reporting (highest-value step).
    demand_wtp = max((w for _, w in demand_steps), default=None) if two_sided else None
    elastic_fraction = total_elastic_fraction

    snapshots = network.snapshots
    T = len(snapshots)
    # Represented hours per snapshot: energy/currency totals below are on the
    # weighted basis (a 3-hour-stride run counts 3 h per snapshot), matching
    # the study's runMeta.modeledHours convention.
    weights = (
        network.snapshot_weightings["objective"].reindex(snapshots).fillna(1.0).to_numpy(dtype=float)
    )
    hours_total = float(weights.sum())
    gens = network.generators
    names = [str(g) for g in gens.index]
    G = len(names)

    # True cost per snapshot (T, G): the marginal_cost series over the static value, plus the
    # carbon-pricing module's adder of that snapshot. It is also the default bid.
    cost = _as_series(network, network.generators_t, "marginal_cost", names, gens["marginal_cost"])
    mc = emission_charges.add_adder(network, cost).to_numpy(dtype=float)
    bids = mc.copy()
    for i, n in enumerate(names):
        if n in markups:
            bids[:, i] = mc[:, i] + markups[n]
        elif n in bid_overrides:
            bids[:, i] = bid_overrides[n]
    p_nom = np.array([float(gens.at[g, "p_nom"]) for g in gens.index]) if G else np.zeros(0)
    pmax = _as_series(network, network.generators_t, "p_max_pu", names,
                      gens.get("p_max_pu", pd.Series(1.0, index=gens.index))).to_numpy()
    avail = pmax * p_nom[None, :]
    avail_before = avail.copy()
    for n, w in withheld.items():
        if n in names:
            avail[:, names.index(n)] = np.clip(avail[:, names.index(n)] - w, 0.0, None)

    notes = settings.notes(cfg, names, avail_before)
    notes += settings.not_in_the_stack(network)
    load = _load_profile(network).to_numpy()
    if two_sided and whole_share > 1.0:
        load = load * whole_share

    def _clear(demand: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """Clear one demand profile under the chosen model. Returns
        (dispatch, price, unserved, curtailed, marginal)."""
        if two_sided:
            firm = demand * firm_share / whole_share
            segments = [(demand * frac / whole_share, wtp) for frac, wtp in demand_steps]
            found = _clear_two_sided(firm, segments, avail, bids, np.nan if voll is None else voll)
        else:
            d, p, u, m = _clear_market(demand, avail, bids, np.nan if voll is None else voll)
            found = d, p, u, np.zeros(len(demand)), m
        if voll is None and (short := np.flatnonzero(found[2] > _EPS)).size:
            raise settings.missing("voll", f"demand cannot be met in {short.size} hour(s), the first at {_snapshot_label(snapshots[short[0]])[0]}, so those hours have no price")
        return found

    # Pass 1: clear without storage → the price shape the storage rule reads.
    dispatch, price, unserved, curtailed, marginal = _clear(load)

    # Storage responds to pass-1 prices; pass 2 re-clears with it in the market.
    storage_rows: list[dict[str, Any]] = []
    su = network.storage_units
    if len(su.index) and T:
        extra_load = np.zeros(T)
        extra_supply = np.zeros(T)
        # Solved size (p_nom_opt) of an extendable unit in a solved network.
        solved = su["p_nom_extendable"].astype(bool) & bool(getattr(network, "is_solved", False))
        ratings = su["p_nom_opt"].where(solved, su["p_nom"]).to_numpy(dtype=float)
        schedules, said = storage_rule(network, np.repeat(price[:, None], len(su.index), axis=1), weights, ratings, cfg)
        notes += said
        for s, sched in zip(su.index, schedules.T, strict=True):
            extra_load += np.clip(-sched, 0.0, None)
            extra_supply += np.clip(sched, 0.0, None)
            charged = float((np.clip(-sched, 0, None) * weights).sum())
            discharged = float((np.clip(sched, 0, None) * weights).sum())
            storage_rows.append({
                "name": str(s), "energyChargedMWh": round(charged, 3),
                "energyDischargedMWh": round(discharged, 3),
                "arbitrageRevenue": round(float((np.clip(sched, 0, None) * price * weights).sum()
                                                - (np.clip(-sched, 0, None) * price * weights).sum()), 2),
            })
        if extra_load.any() or extra_supply.any():
            net_load = np.clip(load + extra_load - extra_supply, 0.0, None)
            dispatch, price, unserved, curtailed, marginal = _clear(net_load)

    # Settlement + per-unit economics.
    revenue_per_unit = dispatch * bids if pricing == "payAsBid" else dispatch * price[:, None]
    cost_per_unit = dispatch * mc

    # (period, timestep) snapshots of a pathway run labelled like dispatch.py.
    parts = [_snapshot_label(s) for s in snapshots]
    labels = [p[0] for p in parts]
    stamps = [p[1] for p in parts]
    periods = [p[2] for p in parts]
    carriers = [str(gens.at[g, "carrier"]) for g in gens.index] if G else []

    # Same row shape as the optimise-path series (period None when single-period),
    # so the standard dispatch/price charts render simulation output directly.
    price_series = [
        {"label": labels[t], "timestamp": stamps[t], "period": periods[t],
         "value": round(float(price[t]), 4)}
        for t in range(T)
    ]
    dispatch_series = []
    for t in range(T):
        values: dict[str, float] = {}
        for i in range(G):
            if dispatch[t, i] > _EPS:
                values[carriers[i]] = values.get(carriers[i], 0.0) + float(dispatch[t, i])
        if unserved[t] > _EPS:
            values["unserved"] = float(unserved[t])
        dispatch_series.append({"label": labels[t], "timestamp": stamps[t], "period": periods[t],
                                "values": {k: round(v, 4) for k, v in values.items()},
                                "total": round(float(load[t]), 4)})

    mean_bid, mean_mc = _time_mean(bids, weights), _time_mean(mc, weights)
    units = []
    for i, n in enumerate(names):
        energy = float((dispatch[:, i] * weights).sum())
        revenue = float((revenue_per_unit[:, i] * weights).sum())
        cost = float((cost_per_unit[:, i] * weights).sum())
        units.append({
            "name": n, "carrier": carriers[i],
            "bid": round(float(mean_bid[i]), 4), "marginalCost": round(float(mean_mc[i]), 4),
            "energyMWh": round(energy, 3),
            "revenue": round(revenue, 2),
            "cost": round(cost, 2),
            "profit": round(revenue - cost, 2),
            # Weighted energy over weighted hours: invariant to the weighting.
            "capacityFactor": round(energy / (float(p_nom[i]) * hours_total), 4)
            if p_nom[i] > _EPS and hours_total > _EPS else 0.0,
            "priceSettingHours": int((marginal == i).sum()),
        })

    # Auction book — the sorted supply offers at the representative (highest-price)
    # hour, with the clearing point, so the frontend can draw the bid stack.
    auction_book: dict[str, Any] = {}
    if T and G:
        t_star = int(np.argmax(price))
        offers = []
        cum = 0.0
        for g in np.argsort(bids[t_star], kind="stable"):
            cap = float(avail[t_star, g])
            if cap <= _EPS:
                continue
            offers.append({
                "name": names[g], "carrier": carriers[g],
                "bid": round(float(bids[t_star, g]), 4),
                "capacityMW": round(cap, 3),
                "cumulativeMW": round(cum + cap, 3),
                "dispatchedMW": round(float(dispatch[t_star, g]), 3),
                "marginal": bool(marginal[t_star] == g),
            })
            cum += cap
        firm_star = float(load[t_star]) * firm_share / whole_share if two_sided else float(load[t_star])
        auction_book = {
            "hourLabel": labels[t_star], "timestamp": stamps[t_star],
            "clearingPrice": round(float(price[t_star]), 4),
            "clearedMW": round(float(dispatch[t_star].sum()), 3),
            "firmDemandMW": round(firm_star, 3),
            "elasticDemandMW": round(float(load[t_star]) * elastic_fraction / whole_share if two_sided else 0.0, 3),
            "wtp": round(demand_wtp, 4) if two_sided else None,
            "unservedMW": round(float(unserved[t_star]), 3),
            "curtailedMW": round(float(curtailed[t_star]), 3),
            "offers": offers,
        }

    served = load - unserved - curtailed
    total_cost = (
        float((served * price * weights).sum())
        if pricing == "uniform"
        else float((revenue_per_unit * weights[:, None]).sum())
    )
    return {
        "pricing": pricing,
        "voll": voll,
        "clearingModel": "twoSided" if two_sided else "singleSided",
        "demandWtp": demand_wtp if two_sided else None,
        "elasticFraction": elastic_fraction if two_sided else 0.0,
        "summary": {
            "avgPrice": round(float((price * weights).sum() / hours_total), 4)
            if T and hours_total > _EPS else 0.0,
            "peakPrice": round(float(price.max()), 4) if T else 0.0,
            "totalLoadMWh": round(float((load * weights).sum()), 3),
            "totalCost": round(total_cost, 2),
            "unservedMWh": round(float((unserved * weights).sum()), 3),
            "unservedHours": int((unserved > _EPS).sum()),
            "curtailedMWh": round(float((curtailed * weights).sum()), 3),
        },
        "priceSeries": price_series,
        "dispatchSeries": dispatch_series,
        "units": sorted(units, key=lambda u: -u["energyMWh"]),
        "storage": storage_rows,
        "auctionBook": auction_book,
        "notes": notes,
    }


_UNASSIGNED = "(unassigned)"


def _aggregate_participants(
    units: list[dict[str, Any]],
    model: dict[str, Any] | None,
    owner_column: str,
) -> list[dict[str, Any]]:
    """Group per-unit auction results by owner tag → per-participant profit.

    Falls back to one ``(unassigned)`` participant when no generator carries an
    owner tag, so the view always has something to show.
    """
    column = (owner_column or "owner").strip() or "owner"
    owner_of: dict[str, str] = {}
    p_nom_of: dict[str, float] = {}
    for row in (model or {}).get("generators", []) or []:
        name = str(row.get("name", "")).strip()
        if not name:
            continue
        tag = str(row.get(column) or "").strip()
        if tag:
            owner_of[name] = tag
        try:
            p_nom_of[name] = float(row.get("p_nom", 0.0) or 0.0)
        except (TypeError, ValueError):
            p_nom_of[name] = 0.0

    acc: dict[str, dict[str, float]] = {}
    for u in units:
        owner = owner_of.get(str(u["name"]), _UNASSIGNED)
        b = acc.setdefault(owner, {
            "energyMWh": 0.0, "revenue": 0.0, "cost": 0.0, "profit": 0.0,
            "capacityMW": 0.0, "priceSettingHours": 0.0, "units": 0.0,
        })
        b["energyMWh"] += float(u["energyMWh"])
        b["revenue"] += float(u["revenue"]) + float(u.get("reserveRevenue", 0.0)) + float(u.get("makeWhole", 0.0))
        b["cost"] += float(u["cost"])
        b["profit"] += float(u["profit"])
        b["capacityMW"] += p_nom_of.get(str(u["name"]), 0.0)
        b["priceSettingHours"] += float(u["priceSettingHours"])
        b["units"] += 1

    participants = [
        {
            "participant": owner,
            "energyMWh": round(v["energyMWh"], 3),
            "revenue": round(v["revenue"], 2),
            "cost": round(v["cost"], 2),
            "profit": round(v["profit"], 2),
            "capacityMW": round(v["capacityMW"], 3),
            "priceSettingHours": int(v["priceSettingHours"]),
            "unitCount": int(v["units"]),
        }
        for owner, v in acc.items()
    ]
    participants.sort(key=lambda p: -p["profit"])
    return participants


def _present(network: pypsa.Network) -> pypsa.Network:
    """``network`` without what is switched off (``active`` = false); the same object when nothing is."""
    off = {c.name: list(c.static.index[~c.static["active"].astype(bool)]) for c in network.components if "active" in c.static and len(c.static)}
    if not any(off.values()):
        return network
    out = network.copy()
    for component, names in off.items():
        if names:
            out.remove(component, names)
    return out


def _energy(network: pypsa.Network, units: list[dict[str, Any]], unserved_mwh: float) -> dict[str, Any]:
    """Energy sold by carrier and by unit (MWh), in the form of a solved run: the headline figures and energy cards read it.

    ``dispatchByUnit`` also has the unserved load, as the dispatch by carrier does."""
    by_carrier: dict[str, float] = {}
    for unit in units:
        by_carrier[unit["carrier"]] = by_carrier.get(unit["carrier"], 0.0) + unit["energyMWh"]
    sold = [
        {"name": u["name"], "value": u["energyMWh"], "carrier": u["carrier"], "color": carrier_color(network, u["carrier"]), "curtailmentMwh": None}
        for u in units if u["energyMWh"] > 0
    ]
    lost = [{"name": "unserved", "value": unserved_mwh, "carrier": "unserved", "color": carrier_color(network, "unserved")}] if unserved_mwh > 0 else []
    return {
        "carrierMix": [{"label": c, "value": v, "color": carrier_color(network, c)} for c, v in sorted(by_carrier.items(), key=lambda x: -x[1]) if v > 0],
        "generatorEnergy": sold,
        "dispatchByUnit": [*sold, *lost],
    }


def _in_market(network: pypsa.Network, config: dict[str, Any]) -> tuple[pypsa.Network, pypsa.Network, list[str]]:
    """``network`` without its shedding generators (changed in place), the part of it that is in the market, and what is left out."""
    if backstop := backstop_names(network.generators):
        network.remove("Generator", backstop)
    inside, left_out = settings.on_carriers(_present(network), config)
    return network, inside, left_out


def check_values(network: pypsa.Network, config: dict[str, Any], model: dict[str, Any] | None = None, reserve_cfg: dict[str, Any] | None = None) -> None:
    """Raises :class:`~.auction_engine.AuctionError` for a number the rules need and nobody stated, as the simulation itself does. Solves nothing.

    Whether the value of lost load is needed shows only when the hours are cleared, so the merit order, which is no solve, is cleared here. An auction is a
    solve: its offers are read, and an hour that has too little of them is named."""
    asked = ("voll", "chargeQuantile", "dischargeQuantile")
    _, inside, _ = _in_market(network.copy(), config)
    if all(settings.stated(config, key) is not None for key in asked):
        return
    if config.get("engine") != "auction":
        run_market_simulation(inside, config)
        return
    if (config.get("auction") or {}).get("storage") != "cleared":
        settings.quantiles(config, list(inside.storage_units.index))
    from .auction import run_auction

    run_auction(inside, config, model, reserve_cfg, check_only=True)


def run_market_sim_study(
    network: pypsa.Network,
    config: dict[str, Any],
    *,
    currency: str,
    snapshot_count: int,
    snapshot_weight: float,
    notes: list[str],
    model: dict[str, Any] | None = None,
    owner_column: str = "owner",
    reserve_cfg: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The market-simulation STUDY payload (mirrors ``run_power_flow``'s shape).

    Like the power-flow study, this replaces the optimization: the payload keeps
    every optimise-only field (empty) so the frontend renders any run — but the
    dispatch and system-price series are filled from the simulation, so the
    standard charts show the simulated market directly.
    """
    build_full_outputs = use("results_engine.build_full_outputs")
    build_merit_order = use("results_engine.build_merit_order")
    EMPTY_OPTIMISE_FIELDS = use("security.EMPTY_OPTIMISE_FIELDS")

    # Lost load is the market's own (at the value of lost load): the optimisation's shedding generators are not sellers.
    whole, network, left_out = _in_market(network, config)
    notes = [*notes, *left_out]
    auction = str(config.get("engine") or "stack") == "auction"
    if auction:
        from .auction import run_auction

        sim = run_auction(network, config, model, reserve_cfg, currency)
        for p in products.of(reserve_cfg) if products is not None and network is not whole else []:  # the hourly reserve belongs to the results of the whole model
            for part, all_of in ((network.generators_t, (whole.generators_t, whole.generators)), (network.storage_units_t, (whole.storage_units_t, whole.storage_units))):
                if p.attr in part:
                    all_of[0][p.attr] = part[p.attr].reindex(columns=all_of[1].index, fill_value=0.0)
    else:
        sim = run_market_simulation(network, config)
        unread = [sheet for sheet in (auction_inputs.OFFERS, auction_inputs.BLOCKS) if (model or {}).get(sheet)]
        if unread:
            notes = [*notes, f"The merit-order stack does not read {' and '.join(unread)}. Choose the auction in the market simulation settings to use them."]
        if (reserve_cfg or {}).get("enabled"):
            notes = [*notes, "The merit-order stack holds no operating reserve. Choose the auction to clear energy and reserve together."]
    s = sim["summary"]

    # Per-participant (owner) profit — aggregate the per-unit auction results by
    # the owner tag, so "who profits from the auction" is answerable directly.
    participants = _aggregate_participants(sim["units"], model, owner_column)

    summary = [
        {"label": "Average price", "value": f"{currency}{s['avgPrice']:,.2f}/MWh",
         "detail": f"{sim['pricing']} settlement"},
        {"label": "Peak price", "value": f"{currency}{s['peakPrice']:,.2f}/MWh",
         "detail": f"VOLL {currency}{sim['voll']:,.0f}/MWh" if sim["voll"] is not None else "All demand is met"},
        {"label": "Cost to load", "value": f"{currency}{s['totalCost']:,.0f}",
         "detail": f"{s['totalLoadMWh']:,.0f} MWh served"},
    ]
    load = network.get_switchable_as_dense("Load", "p_set").sum(axis=1).to_numpy(float)
    if load.size:
        summary.append({"label": "Peak demand", "value": f"{round(float(load.max())):,} MW", "detail": "from the load of the model"})
    drawn = load * network.snapshot_weightings["objective"].to_numpy(float)
    prices = np.array([float(p["value"]) for p in sim["priceSeries"]])
    average = float(drawn @ prices / drawn.sum()) if drawn.sum() > 0 and len(prices) == len(drawn) else None
    if s["unservedMWh"] > 0:
        summary.append({"label": "Unserved energy", "value": f"{s['unservedMWh']:,.1f} MWh",
                        "detail": f"{s['unservedHours']} hour(s) short"})
    setters = [u for u in sim["units"] if u["priceSettingHours"] > 0]
    if setters:
        top = max(setters, key=lambda u: u["priceSettingHours"])
        summary.append({"label": "Price setter", "value": top["name"],
                        "detail": f"marginal in {top['priceSettingHours']} hour(s)"})

    model_desc = (
        f"two-sided auction ({sim['elasticFraction'] * 100:.0f}% of demand elastic at "
        f"a {currency}{sim['demandWtp']:,.0f}/MWh willingness-to-pay)"
        if sim["clearingModel"] == "twoSided"
        else "single-sided merit order (fixed demand)"
    )
    narrative = [*notes, *sim.get("notes", [])]
    if auction:
        found = sim["auction"]
        where = {"single": "one zone without network limits", "zones": f"{len(found['zones'])} zones", "nodes": f"{len(found['zones'])} nodes"}
        narrative.append(f"Auction: offers accepted for the largest welfare, {where[found['settings']['network']]}, {found['auctions']} auction(s), {sim['pricing']} settlement.")
        for r in found["reserves"]:
            narrative.append(f"Reserve product {r['name']} ({r['direction']}): average price {currency}{r['avgPrice']:,.2f} per MW and hour, "
                             f"{currency}{r['payment']:,.0f} paid by the load" + (f", {r['missingMWh']:,.1f} MWh missing." if r["missingMWh"] > 0 else "."))
        losing = [b["name"] for b in found["blocks"] if b["status"] == "loss"]
        if losing:
            narrative.append(f"{len(losing)} accepted block(s) earn less than their offer at the price: {', '.join(losing)}.")
        if found["settlement"]["makeWhole"] > 0:
            narrative.append(f"Units whose revenue did not cover their offers and start-up costs receive {currency}{found['settlement']['makeWhole']:,.0f}, paid by the load.")
    else:
        narrative.append(
            f"Market simulation (rule-based, not optimised): {model_desc} with "
            f"{sim['pricing']} settlement on a single zone (copper plate — network limits "
            f"are not enforced; run a power-flow study for physics).",
        )
    if s.get("curtailedMWh", 0) > 0:
        narrative.append(
            f"Two-sided clearing priced out {s['curtailedMWh']:,.1f} MWh of elastic "
            f"demand (its bid fell below the clearing price)."
        )
    if sim["storage"] and not (auction and sim["auction"]["settings"]["storage"] == "cleared"):
        cycled = sum(r["energyDischargedMWh"] for r in sim["storage"])
        narrative.append(f"Storage followed a price-threshold arbitrage rule "
                         f"({cycled:,.0f} MWh discharged).")

    # Strategic price-maker analysis (B4) rides the same clearing engine.
    strategic_cfg = config.get("strategic") or {}
    strategic = None
    if bool(strategic_cfg.get("enabled")) and model is not None:
        build_strategic_bidding = use("bidding.build_strategic_bidding")

        strategic = build_strategic_bidding(
            network, model,
            config=strategic_cfg, sim_config=config,
            owner_column=owner_column, currency=currency,
        )
        if strategic is None:
            narrative.append(
                f"Strategic bidding was enabled but owner "
                f"{strategic_cfg.get('owner')!r} has no generators (column "
                f"'{owner_column}') — analysis skipped."
            )
        else:
            narrative.extend(strategic["notes"])

    return {
        **EMPTY_OPTIMISE_FIELDS,
        **_energy(network, sim["units"], sim["summary"]["unservedMWh"]),
        "dispatchSeries": sim["dispatchSeries"],
        "systemPriceSeries": sim["priceSeries"],
        "meritOrder": build_merit_order(network),
        "summary": summary,
        "marketSimulation": {
            "pricing": sim["pricing"],
            "voll": sim["voll"],
            "clearingModel": sim["clearingModel"],
            "demandWtp": sim.get("demandWtp"),
            "elasticFraction": sim.get("elasticFraction", 0.0),
            "currency": currency,
            "summary": s,
            "units": sim["units"],
            "participants": participants,
            "auctionBook": sim.get("auctionBook") or {},
            "storage": sim["storage"],
            "auction": sim.get("auction"),
        },
        "strategicBidding": strategic,
        **({"reserve": sim["reserve"]} if sim.get("reserve") else {}),
        "narrative": narrative,
        "runMeta": {
            "snapshotCount": snapshot_count,
            "snapshotWeight": snapshot_weight,
            "modeledHours": snapshot_count * snapshot_weight,
            "studyMode": "marketSim",
            "averageSystemPrice": average,
        },
        "outputs": build_full_outputs(whole, model),
    }
