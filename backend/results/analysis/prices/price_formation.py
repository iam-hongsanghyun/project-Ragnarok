"""Price-formation view (Tier 0) — why is the price what it is?

The system marginal price is set, hour by hour, by the most expensive unit that
has to run. That in turn is driven by how much *residual* demand is left after
the zero-marginal-cost variable renewables (wind, solar, …) have been used —
low renewables ⇒ higher residual demand ⇒ a pricier unit sets the price.

This surfaces that relationship directly: per snapshot it reports the price, the
demand, the residual demand (demand − variable renewables), the renewable share,
and the carrier of the price-setting generator (the most expensive dispatched
unit). No re-optimisation — read straight off the solved network.

A second reading, ``setterCarrier``, does not look at costs only: a unit that runs strictly inside its limits could give one MWh
more or less, so the price follows it, whatever it is. Generators, storage and links count.

Algorithm:
    $$ I_t = \\{u : \\underline p_{u,t} + \\epsilon < p_{u,t} < \\bar p_{u,t} - \\epsilon,\\ |p_{u,t}| > \\epsilon\\}, \\qquad
       u^*_t = \\arg\\min_{g \\in I_t} |c_{g,t} - \\pi_{b(g),t}| $$
    ASCII: I[t] = units with pmin+eps < p < pmax-eps and |p| > eps; setter = the generator of I[t] whose cost c is nearest to the
    price of its bus; without one, the storage unit, store or link of I[t] with the most power
    p: power [MW]; pmin, pmax: its limits [MW]; c: cost with every charge [currency/MWh]; pi: price of the bus [currency/MWh].

Variable renewables are identified structurally, by a time-varying ``p_max_pu``
(weather-driven availability), so the split needs no carrier-name assumptions.
"""
from __future__ import annotations

import logging
from typing import Any

import numpy as np
import pandas as pd
import pypsa

from backend.app.hook_registry.table import use

emission_charges = use("emission_charges.package")
electricity_bus_scope = use("results_engine.electricity_bus_scope")
system_price_series = use("results_engine.system_price_series")

_log = logging.getLogger("pypsa.solver")

#: MW below which a unit counts as off, where ``lmpDecompositionConfig.offBelowMw`` states none.
DEFAULT_OFF_BELOW_MW = 1e-3


def _inside(p: pd.DataFrame, low: pd.DataFrame | float, high: pd.DataFrame, off_mw: float) -> pd.DataFrame:
    return (p > low + off_mw) & (p < high - off_mw) & (p.abs() > off_mw)


def price_setters(network: pypsa.Network, cost: pd.DataFrame, off_mw: float = DEFAULT_OFF_BELOW_MW) -> list[tuple[str, str]]:
    """``(component, carrier)`` of the unit inside its limits that the price follows, by snapshot (``("", "")`` = none)."""
    T = len(network.snapshots)
    out = [("", "")] * T
    # The last component written wins, so the generators come last.
    for component, sheet, flow in (("Link", network.links, network.links_t.p0), ("Store", network.stores, network.stores_t.p),
                                   ("StorageUnit", network.storage_units, network.storage_units_t.p)):
        if sheet.empty or flow.empty:
            continue
        p = flow.reindex(columns=sheet.index).fillna(0.0)
        if component == "Store":  # no power limit of its own: any power that is not 0 is inside
            inside = p.abs() > off_mw
        else:
            nom = sheet["p_nom_opt"]
            low, high = (network.get_switchable_as_dense(component, a).reindex(columns=sheet.index) * nom for a in ("p_min_pu", "p_max_pu"))
            inside = _inside(p, low, high, off_mw)
        size = p.abs().where(inside, -1.0).to_numpy(dtype=float)
        best = size.argmax(axis=1)
        for t in np.flatnonzero(size[np.arange(T), best] > 0):
            out[t] = (component, str(sheet["carrier"].iloc[best[t]]))
    gens = network.generators
    p = network.generators_t.p.reindex(columns=gens.index).fillna(0.0)
    low, high = (network.get_switchable_as_dense("Generator", a).reindex(columns=gens.index) * gens["p_nom_opt"] for a in ("p_min_pu", "p_max_pu"))
    price = network.buses_t.marginal_price.reindex(columns=gens["bus"])
    gap = (cost.reindex(columns=gens.index).to_numpy(dtype=float) - price.to_numpy(dtype=float))
    gap = np.where(_inside(p, low, high, off_mw).to_numpy() & np.isfinite(gap), np.abs(gap), np.inf)
    best = gap.argmin(axis=1)
    for t in np.flatnonzero(np.isfinite(gap[np.arange(T), best])):
        out[t] = ("Generator", str(gens["carrier"].iloc[best[t]]))
    return out


def _summary(hours: dict[str, float], price_wsum: dict[str, float]) -> list[dict[str, Any]]:
    # Hours a carrier sets the price and the mean price then, both by represented hours (a snapshot counts its weight).
    total = sum(hours.values()) or 1.0
    return [
        {"carrier": c, "hours": round(h, 1), "shareOfHours": round(h / total, 4), "avgPrice": round(price_wsum.get(c, 0.0) / h, 2) if h > 0 else 0.0}
        for c, h in sorted(hours.items(), key=lambda kv: kv[1], reverse=True)
    ]


def build_price_formation(network: pypsa.Network, *, currency: str, off_mw: float = DEFAULT_OFF_BELOW_MW) -> dict[str, Any] | None:
    """Per-snapshot price / residual-demand / marginal-carrier table.

    Returns ``None`` when the run has no marginal prices (a non-LP run) or no
    generators — there is no price to explain. ``off_mw``: output (MW) below which a unit counts as off.
    """
    mp = network.buses_t.marginal_price
    if mp is None or mp.empty or network.generators.empty:
        return None
    gen_p = network.generators_t.p
    if gen_p is None or gen_p.empty:
        return None

    # System price per snapshot: nodal prices weighted by nodal load (an
    # unweighted bus mean lets a load-free bus drag it), scoped to the
    # electricity buses of a sector-coupled model.
    price = system_price_series(
        network, electricity_bus_scope(network), network.get_switchable_as_dense("Load", "p_set")
    )

    # Demand per snapshot: the served load (fall back to the set profile).
    if not network.loads_t.p.empty:
        demand = network.loads_t.p.sum(axis=1)
    elif not network.loads_t.p_set.empty:
        demand = network.loads_t.p_set.sum(axis=1)
    else:
        demand = pd.Series(0.0, index=network.snapshots)

    # Variable renewables: generators with a time-varying availability profile.
    vre_gens = [g for g in network.generators.index if g in network.generators_t.p_max_pu.columns]
    vre_gen = gen_p[vre_gens].sum(axis=1) if vre_gens else pd.Series(0.0, index=network.snapshots)
    total_gen = gen_p.sum(axis=1)
    residual = demand - vre_gen
    share = (vre_gen / total_gen).where(total_gen > off_mw, 0.0)

    # Price-setting carrier: among generators actually running each snapshot, the
    # one with the highest effective marginal cost (the marginal unit in a
    # merit-order dispatch). The cost holds every charge on emissions, and of a cost curve the realised average.
    mc = emission_charges.effective_marginal_cost(network)
    mc_running = mc.where(gen_p > off_mw)  # NaN where the unit is off
    # idxmax(axis=1) raises on all-NaN rows (a snapshot with nothing running, e.g.
    # a window served entirely by storage) in modern pandas — guard per row.
    marg_gen = mc_running.apply(lambda r: r.idxmax() if r.notna().any() else None, axis=1)
    carrier = network.generators["carrier"]

    weights = network.snapshot_weightings["objective"]

    rows: list[dict[str, Any]] = []
    marginal_hours: dict[str, float] = {}
    price_wsum: dict[str, float] = {}  # Σ w·price while the carrier is marginal
    setters = price_setters(network, mc, off_mw)
    setter_hours: dict[str, float] = {}
    setter_wsum: dict[str, float] = {}
    for (component, setter), ts in zip(setters, network.snapshots):
        g = marg_gen.get(ts)
        marg_carrier = str(carrier.get(g, "")) if isinstance(g, str) else ""
        w = float(weights.get(ts, 1.0))
        if marg_carrier:
            marginal_hours[marg_carrier] = marginal_hours.get(marg_carrier, 0.0) + w
            price_wsum[marg_carrier] = (
                price_wsum.get(marg_carrier, 0.0) + w * float(price.get(ts, 0.0))
            )
        if component:
            key = setter or component
            w_set = float(weights.get(ts, 1.0))
            setter_hours[key] = setter_hours.get(key, 0.0) + w_set
            setter_wsum[key] = setter_wsum.get(key, 0.0) + w_set * float(price.get(ts, 0.0))
        iso_text = use("utils.iso_text")

        # Pathway snapshots are (period, timestep) tuples: label by the ISO
        # timestep and carry the period, rather than stringifying the tuple.
        is_tuple = isinstance(ts, tuple) and len(ts) == 2
        rows.append({
            "snapshot": pd.Timestamp(ts[1]).isoformat() if is_tuple else iso_text(ts),
            **({"period": int(ts[0])} if is_tuple else {}),
            "price": round(float(price.get(ts, 0.0)), 2),
            "demand": round(float(demand.get(ts, 0.0)), 1),
            "residualDemand": round(float(residual.get(ts, 0.0)), 1),
            "renewableShare": round(float(share.get(ts, 0.0)), 4),
            "marginalCarrier": marg_carrier,
            "setterCarrier": setter or component,
            "setterComponent": component,
        })

    summary = _summary(marginal_hours, price_wsum)

    _log.info("price formation: %d snapshots, %d price-setting carriers", len(rows), len(summary))
    return {
        "currency": currency,
        "series": rows,
        "marginalSummary": summary,
        "setterSummary": _summary(setter_hours, setter_wsum),
        "hoursWithoutSetter": round(float(weights.sum()) - sum(setter_hours.values()), 1),
    }
