"""Run a built network on mago (agent-based market) and return Ragnarok's result payload.

``magoConfig.bidMode`` says how generators bid, and with it which model of the power pack runs:

    cost    (the default) a cost-based pool, the pack's ``cost_pool``: each generator offers what it has
            at its own cost, the carbon charge in it, snapshot by snapshot (:mod:`.pool`)
    profit  the pack's ``power_market``: each offers at its cost times (1 + markup) (:mod:`.world`)

Both clear in merit order at one uniform price, and the dispatch flows over the lines by DC load-flow
distribution factors. Line limits are reported (loading, overload), not enforced in the price; a market
whose ``magoConfig.marketRules`` name ``redispatch`` moves generators after the clearing to keep them.

The payload has the shape of the rule-based market simulation's (``studyMode`` ``mago``): the
optimise-only fields empty, the dispatch and price series filled, and the network's ``*_t`` tables
written with mago's dispatch, prices and flows so ``outputs`` carries them.

Algorithm:
    Uniform-price clearing each snapshot t over offers (q_g, c_g (1 + m_g)) and demand d_l:

    $$\\pi_t = \\min\\{P \\in [\\underline{P}, \\overline{P}] : \\sum_l d_{l,t} \\le \\sum_g q_{g,t}\\,[P \\ge c_{g,t}(1+m_g)]\\}$$

    pi_t = lowest P in [floor, cap] at which the offers priced at or below P cover the demand.
    Symbols: q_{g,t} = p_nom_g * p_max_pu_{g,t} (MW), c_{g,t} cost with the carbon charge (currency/MWh),
    m_g markup (-, 0 in cost mode), d_{l,t} demand (MW), pi_t price (currency/MWh). Energy and money are
    weighted by the snapshot weighting w_t (h): E_g = sum_t w_t p_{g,t}.
"""
from __future__ import annotations

import logging
import time
from typing import Any

import numpy as np
import pandas as pd
import pypsa

from backend.pypsa.results.dispatch import (
    _snapshot_label,
    build_storage_series,
    build_storage_soc_series,
)
from backend.pypsa.results.full_outputs import build_full_outputs
from backend.pypsa.results.power_flow import EMPTY_OPTIMISE_FIELDS

from .pool import Outcome, run_pool
from .world import (
    MODEL,
    PACK,
    MagoUnsupported,
    World,
    branch_limit,
    settings,
    with_names,
    world_from_network,
)

_log = logging.getLogger(__name__)
_EPS = 1e-9
BID_MODES = ("cost", "profit")


def _series(res: Any, name: str, T: int) -> np.ndarray:
    values = res.series.get(name)
    if values is None:
        return np.zeros(T)
    return np.asarray(values, dtype=float)[:T]


def run_world(world: World) -> Any:
    """Run the world on the pack's ``power_market``; the engine's result (``time``, ``series``, ``decisions``)."""
    from mago import packs
    from mago import structure as st

    pack = packs.get(PACK)
    structure = pack.structure(MODEL)
    tables = pack.tables(MODEL, world.world_tables, world.scenario, True)
    return st.run(structure, tables, None, "vector", True)


def run_market(
    network: pypsa.Network,
    *,
    model: dict[str, list[dict[str, Any]]] | None,
    owner_column: str,
    cfg: dict[str, Any],
    weights: np.ndarray,
) -> Outcome:
    """Run ``network`` with markups on cost (bid mode ``profit``)."""
    world = world_from_network(network, model=model, owner_column=owner_column, config=cfg)
    T = len(network.snapshots)
    try:
        res = run_world(world)
    except ValueError as exc:  # mago's NoData is one
        raise MagoUnsupported(f"mago's power pack cannot run this model: {with_names(str(exc), world.names['buses'])}") from exc
    names = world.names
    price = _series(res, "price[x0]", T)
    flow = {ln: _series(res, f"flow[{ln}]", T) for ln in names["lines"]}
    # world_from_network numbers the active lines first, then the active transformers
    n_lines = len(network.lines if "active" not in network.lines.columns
                  else network.lines[network.lines["active"].astype(bool)])
    ordered = list(names["lines"].items())
    rows = {names["generators"][g["id"]]: g for g in world.world_tables["generators"]}
    dispatch = {name: _series(res, f"dispatch[{g}]", T) for g, name in names["generators"].items()}
    sums = {}
    for name, g in rows.items():
        energy = dispatch[name] * weights
        sums[name] = {"energy_mwh": float(energy.sum()), "revenue": float((energy * price).sum()),
                      "cost_paid": float(energy.sum()) * g["running_cost"],
                      "emission_t": float(energy.sum()) * g["emission"]}
        sums[name]["settled"] = sums[name]["revenue"]
    decided = [{"time": float(d["time"]), "agent": d["agent"], "values": d.get("values") or {},
                "reasons": d.get("reasons") or {}} for d in res.decisions if d.get("reasons")]
    keep = int(cfg["decisionRows"])
    return Outcome(
        model=MODEL,
        price=price,
        dispatch=dispatch,
        served={name: _series(res, f"served[{c}]", T) for c, name in names["consumers"].items()},
        lines={name: flow[i] for i, name in ordered[:n_lines]},
        transformers={name: flow[i] for i, name in ordered[n_lines:]},
        cost={n: np.full(T, g["running_cost"]) for n, g in rows.items()},
        offer={n: np.full(T, g["running_cost"] * (1.0 + g["markup"])) for n, g in rows.items()},
        markup={n: g["markup"] for n, g in rows.items()},
        owner={n: names["units"][g["unit"]] for n, g in rows.items()},
        sums=sums,
        decisions=decided[:keep],
        decisions_dropped=max(len(decided) - keep, 0),
        notes=world.notes,
    )


def _owner(model: dict[str, list[dict[str, Any]]] | None, sheet: str, name: str, column: str, cfg: dict[str, Any]) -> str:
    """The company of a storage, from the workbook's row (the network drops columns PyPSA lacks)."""
    rows = (model or {}).get(sheet) or []
    return next((str(r[column]).strip() for r in rows if str(r.get("name")) == name and str(r.get(column) or "").strip()),
                str(cfg["unassignedUnit"]))


def run_mago(
    network: pypsa.Network,
    *,
    currency: str,
    notes: list[str],
    model: dict[str, list[dict[str, Any]]] | None = None,
    owner_column: str = "owner",
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run ``network`` (built from the workbook ``model``) on mago and return the run payload.

    Raises:
        MagoUnsupported: For what the power pack cannot run yet, or a bid mode there is none of.
    """
    cfg = settings(config)
    mode = str(cfg["bidMode"])
    if mode not in BID_MODES:
        raise MagoUnsupported(f"magoConfig.bidMode is {mode!r}; the mago backend bids by {' or '.join(BID_MODES)}.")
    if mode != "cost" and cfg["marketRules"]:
        raise MagoUnsupported(f"magoConfig.marketRules apply in bidMode cost only; bidMode is {mode}.")
    snapshots = network.snapshots
    T = len(snapshots)
    weights = network.snapshot_weightings["objective"].reindex(snapshots).fillna(1.0).to_numpy(dtype=float)
    hours = float(weights.sum())

    t0 = time.perf_counter()
    if mode == "cost":
        out = run_pool(network, model=model, owner_column=owner_column, cfg=cfg)
    else:
        out = run_market(network, model=model, owner_column=owner_column, cfg=cfg, weights=weights)
    _log.info("mago run (%s): %d snapshots, %d generators, %d loads in %.2fs", out.model, T, len(out.dispatch),
              len(out.served), time.perf_counter() - t0)

    price, dispatch, served = out.price, out.dispatch, out.served
    p_set = network.get_switchable_as_dense("Load", "p_set")
    demand = {name: p_set[name].to_numpy(dtype=float) for name in served}

    # The solution tables PyPSA would write, so ``outputs`` and every reader of them see this run.
    buses = network.buses[network.buses["active"].astype(bool)] if "active" in network.buses.columns else network.buses
    network.generators_t.p = pd.DataFrame(dispatch, index=snapshots)
    network.loads_t.p = pd.DataFrame(served, index=snapshots)
    network.buses_t.marginal_price = pd.DataFrame({b: price for b in buses.index}, index=snapshots)
    if out.lines:
        network.lines_t.p0 = pd.DataFrame(out.lines, index=snapshots)
        network.lines_t.p1 = -network.lines_t.p0
    if out.transformers:
        network.transformers_t.p0 = pd.DataFrame(out.transformers, index=snapshots)
        network.transformers_t.p1 = -network.transformers_t.p0
    for table, level in (("storage_units", "state_of_charge"), ("stores", "e")):
        did = {n: s for n, s in out.storages.items() if s.table == table}
        if did:
            series = getattr(network, f"{table}_t")
            series["p"] = pd.DataFrame({n: s.power for n, s in did.items()}, index=snapshots)
            series[level] = pd.DataFrame({n: s.level for n, s in did.items()}, index=snapshots)
            if table == "storage_units":
                series["spill"] = pd.DataFrame({n: s.spill for n, s in did.items()}, index=snapshots)
                series["p_dispatch"], series["p_store"] = series["p"].clip(lower=0.0), (-series["p"]).clip(lower=0.0)
    if out.links:
        network.links_t.p0 = pd.DataFrame({n: k.p0 for n, k in out.links.items()}, index=snapshots)
        network.links_t.p1 = pd.DataFrame({n: k.p1 for n, k in out.links.items()}, index=snapshots)

    gens = network.generators
    parts = [_snapshot_label(s) for s in snapshots]
    price_series = [{"label": p[0], "timestamp": p[1], "period": p[2], "value": round(float(price[t]), 4)}
                    for t, p in enumerate(parts)]
    total_demand = sum(demand.values()) if demand else np.zeros(T)
    total_served = sum(served.values()) if served else np.zeros(T)
    unserved = np.clip(total_demand - total_served, 0.0, None)
    dispatch_series = []
    for t, p in enumerate(parts):
        values: dict[str, float] = {}
        for name, p_mw in dispatch.items():
            if p_mw[t] > _EPS:
                carrier = str(gens.at[name, "carrier"])
                values[carrier] = values.get(carrier, 0.0) + float(p_mw[t])
        if unserved[t] > _EPS:
            values["unserved"] = float(unserved[t])
        dispatch_series.append({"label": p[0], "timestamp": p[1], "period": p[2],
                                "values": {k: round(v, 4) for k, v in values.items()},
                                "total": round(float(total_demand[t]), 4)})

    units = []
    for name, p_mw in dispatch.items():
        got = out.sums[name]
        offer = out.offer[name]
        cleared = p_mw - out.moved.get(name, 0.0)  # the price is the clearing's, before redispatch
        setting = (cleared > _EPS) & (np.abs(offer - price) <= 1e-6 * np.maximum(1.0, np.abs(price)))
        units.append({
            "name": name, "carrier": str(gens.at[name, "carrier"]), "owner": out.owner[name],
            "bus": str(gens.at[name, "bus"]), "marginalCost": round(float(out.cost[name].mean()), 4) if T else 0.0,
            "markup": out.markup[name], "offerPrice": round(float(offer.mean()), 4) if T else 0.0,
            "energyMWh": round(got["energy_mwh"], 3), "revenue": round(got["revenue"], 2),
            "cost": round(got["cost_paid"], 2),
            # the carbon charge inside the cost, where the pack reports it apart (None: it does not)
            "carbonCost": round(got["toll_paid"], 2) if "toll_paid" in got else None,
            # all it is paid: the price for its energy and every settlement rule's part
            "settled": round(got["settled"], 2),
            "settlement": {r: round(float((by[name] * weights).sum()), 2) for r, by in out.paid.items() if name in by},
            "raisedMWh": round(float((np.clip(out.moved[name], 0.0, None) * weights).sum()), 3) if name in out.moved else 0.0,
            "loweredMWh": round(float((np.clip(-out.moved[name], 0.0, None) * weights).sum()), 3) if name in out.moved else 0.0,
            "profit": round(got["settled"] - got["cost_paid"], 2), "emissionsT": round(got["emission_t"], 3),
            "priceSettingHours": int(setting.sum()),
        })
    units.sort(key=lambda u: -u["energyMWh"])
    storage_rows = []
    for name, st in out.storages.items():
        row = getattr(network, st.table).loc[name]
        storage_rows.append({
            "name": name, "kind": "storage unit" if st.table == "storage_units" else "store", "bus": str(row["bus"]),
            "carrier": str(row["carrier"]), "owner": _owner(model, st.table, name, owner_column, cfg),
            "dischargedMWh": round(st.sums["discharged_mwh"], 3), "chargedMWh": round(st.sums["charged_mwh"], 3),
            "levelChangeMWh": round(st.sums["level_change_mwh"], 3), "spillMWh": round(float((st.spill * weights).sum()), 3),
            # what it is paid for what it gives less what it pays for what it takes
            "profit": round(st.sums["settled"], 2),
        })
    link_rows = []
    for name, k in out.links.items():
        cap = float(network.links.at[name, "p_nom"])
        peak = float(np.abs(k.p0).max()) if T else 0.0
        link_rows.append({
            "name": name, "bus0": str(network.links.at[name, "bus0"]), "bus1": str(network.links.at[name, "bus1"]),
            "carriedMWh": round(k.sums["carried_mwh"], 3), "lostMWh": round(k.sums["lost_mwh"], 3),
            "cost": round(k.sums["cost_paid"], 2) if "cost_paid" in k.sums else None,
            "peakFlowMW": round(peak, 3), "pNom": cap, "peakLoading": round(peak / cap, 4) if cap > _EPS else None,
        })
    companies: dict[str, dict[str, float]] = {}
    for u in units:
        acc = companies.setdefault(u["owner"], {"energyMWh": 0.0, "revenue": 0.0, "settled": 0.0, "cost": 0.0,
                                                "profit": 0.0, "emissionsT": 0.0})
        for k in acc:
            acc[k] += u[k]
    for r in storage_rows:  # a storage's energy is what it gave less what it took
        acc = companies.setdefault(r["owner"], dict.fromkeys(("energyMWh", "revenue", "settled", "cost", "profit", "emissionsT"), 0.0))
        acc["energyMWh"] += r["dischargedMWh"] - r["chargedMWh"]
        for k in ("revenue", "settled", "profit"):
            acc[k] += r["profit"]
    participants = sorted(({"owner": o, **{k: round(v, 3) for k, v in acc.items()}} for o, acc in companies.items()),
                          key=lambda r: -r["profit"])

    moves = "redispatch" in out.rules
    over = float(cfg["redispatchTolerance"]) if moves else 1e-6  # MW past s_nom that counts as an overload
    lines = []
    branches = [(n, f, branch_limit(network.lines.loc[n])) for n, f in out.lines.items()]
    branches += [(n, f, branch_limit(network.transformers.loc[n])) for n, f in out.transformers.items()]
    for name, flow, cap in branches:
        peak = float(np.abs(flow).max()) if T else 0.0
        lines.append({"name": name, "peakFlowMW": round(peak, 3), "sNom": cap,
                      "peakLoading": round(peak / cap, 4) if cap > _EPS else None,
                      "overloadedHours": int((np.abs(flow) > cap + over).sum()) if cap > _EPS else 0})
    lines.sort(key=lambda r: -(r["peakLoading"] or 0.0))
    overloaded = [r for r in lines if r["overloadedHours"]]

    served_mwh = float((total_served * weights).sum())
    unserved_mwh = float((unserved * weights).sum())
    summary_stats = {
        "avgPrice": round(float((price * weights).sum() / hours), 4) if T and hours > _EPS else 0.0,
        "peakPrice": round(float(price.max()), 4) if T else 0.0,
        "totalLoadMWh": round(served_mwh, 3),
        "totalCost": round(float((total_served * price * weights).sum()), 2),
        "unservedMWh": round(unserved_mwh, 3),
        "unservedHours": int((unserved > _EPS).sum()),
        # what generators are paid besides the price (0 without a settlement rule)
        "settlementBesidesPrice": round(sum(u["settled"] - u["revenue"] for u in units), 2),
        "raisedMWh": round(sum(u["raisedMWh"] for u in units), 3),
        "loweredMWh": round(sum(u["loweredMWh"] for u in units), 3),
        "shedMWh": round(float(sum((v * weights).sum() for v in out.shed.values())), 3),
        "storageDischargedMWh": round(sum(r["dischargedMWh"] for r in storage_rows), 3),
        "storageChargedMWh": round(sum(r["chargedMWh"] for r in storage_rows), 3),
        "linkLossMWh": round(sum(r["lostMWh"] for r in link_rows), 3),
    }
    summary = [
        {"label": "Average price", "value": f"{currency}{summary_stats['avgPrice']:,.2f}/MWh",
         "detail": "uniform price, mago merit order"},
        {"label": "Peak price", "value": f"{currency}{summary_stats['peakPrice']:,.2f}/MWh",
         "detail": f"cap {currency}{float(cfg['priceCap']):,.0f}/MWh"},
        {"label": "Cost to load", "value": f"{currency}{summary_stats['totalCost']:,.0f}",
         "detail": f"{served_mwh:,.0f} MWh served"},
    ]
    if unserved_mwh > _EPS:
        summary.append({"label": "Unserved energy", "value": f"{unserved_mwh:,.1f} MWh",
                        "detail": f"{summary_stats['unservedHours']} snapshot(s) short"})
    if moves:
        summary.append({"label": "Redispatch", "value": f"{summary_stats['raisedMWh']:,.1f} MWh raised",
                        "detail": f"{summary_stats['loweredMWh']:,.1f} MWh lowered, {summary_stats['shedMWh']:,.1f} MWh shed"})
    if out.paid:
        summary.append({"label": "Paid besides the price", "value": f"{currency}{summary_stats['settlementBesidesPrice']:,.0f}",
                        "detail": ", ".join(out.paid)})
    if storage_rows:
        summary.append({"label": "Storage", "value": f"{summary_stats['storageDischargedMWh']:,.1f} MWh given",
                        "detail": f"{summary_stats['storageChargedMWh']:,.1f} MWh taken by {len(storage_rows)} storage(s)"})
    if overloaded:
        summary.append({"label": "Overloaded lines", "value": str(len(overloaded)),
                        "detail": f"worst {overloaded[0]['name']} at {overloaded[0]['peakLoading']:.0%}"})

    narrative = [
        *notes, *out.notes,
        (f"Agent-based market on mago ({PACK}/{out.model}, not optimised): {len(units)} generator(s) of "
         f"{len(companies)} company(ies) offer at "
         f"{'their cost' if mode == 'cost' else 'cost x (1 + markup)'}; one exchange clears at a uniform "
         "price each snapshot. Line flows follow DC distribution factors; "
         + ("redispatch then moves generators at the least cost to keep the line limits, and the price stays."
            if moves else "line limits are reported, not enforced.")),
    ]
    if out.rules:
        narrative.append(f"Market rules applied: {', '.join(out.rules)}.")
    if out.decisions_dropped:
        narrative.append(f"The first {len(out.decisions)} rows of the agents' decisions are kept; "
                         f"{out.decisions_dropped} more are not (magoConfig.decisionRows).")
    if overloaded:
        narrative.append(f"{len(overloaded)} line(s) exceed s_nom in at least one snapshot "
                         f"(worst: {overloaded[0]['name']}, {overloaded[0]['peakLoading']:.0%}).")

    return {
        **EMPTY_OPTIMISE_FIELDS,
        "dispatchSeries": dispatch_series,
        "systemPriceSeries": price_series,
        "storageSeries": build_storage_series(network) if storage_rows else [],
        "storageSocSeries": build_storage_soc_series(network) if storage_rows else [],
        "summary": summary,
        "mago": {
            "pack": PACK, "model": out.model, "bidMode": mode, "rules": out.rules, "currency": currency, "summary": summary_stats,
            "units": units, "participants": participants, "lines": lines,
            "storage": storage_rows, "links": link_rows, "decisions": out.decisions,
            # the rules' tables may be a year long: their size only
            "settings": {**cfg, "marketTables": {k: len(v) for k, v in cfg["marketTables"].items()}},
        },
        "narrative": narrative,
        "runMeta": {
            "snapshotCount": T,
            "snapshotWeight": float(weights[0]) if T else 1.0,
            "modeledHours": hours,
            "studyMode": "mago",
            "backend": "mago",
        },
        "outputs": build_full_outputs(network),
    }
