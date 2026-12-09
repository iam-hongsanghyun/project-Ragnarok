"""Run a built network on mago (agent-based market) and return Ragnarok's result payload.

A step of mago's ``power_market`` model: each generator offers its available capacity at its cost
times (1 + markup) (rule ``offer_with_markup``), each load bids its demand (``bid_with_threshold``),
the exchange clears in merit order at one uniform price (``clear_merit_order``), and the dispatch
flows over the lines by DC load-flow distribution factors (part ``line_flow``). Line limits are
reported (loading, overload), not enforced in the price.

The payload has the shape of the rule-based market simulation's (``studyMode`` ``mago``): the
optimise-only fields empty, the dispatch and price series filled, and the network's ``*_t`` tables
written with mago's dispatch, prices and flows so ``outputs`` carries them.

Algorithm:
    Uniform-price clearing each snapshot t over offers (q_g, c_g (1 + m_g)) and bids d_l:

    $$\\pi_t = \\min\\{P \\in [\\underline{P}, \\overline{P}] : \\sum_l d_{l,t} \\le \\sum_g q_{g,t}\\,[P \\ge c_g(1+m_g)]\\}$$

    pi_t = lowest P in [floor, cap] at which the offers priced at or below P cover the bids.
    Symbols: q_{g,t} = p_nom_g * p_max_pu_{g,t} (MW), c_g (currency/MWh), m_g markup (-),
    d_{l,t} demand (MW), pi_t price (currency/MWh). Energy and money are weighted by the
    snapshot weighting w_t (h): E_g = sum_t w_t p_{g,t}.
"""
from __future__ import annotations

import logging
import time
from typing import Any

import numpy as np
import pandas as pd
import pypsa

from backend.pypsa.results.dispatch import _snapshot_label
from backend.pypsa.results.full_outputs import build_full_outputs
from backend.pypsa.results.power_flow import EMPTY_OPTIMISE_FIELDS

from .world import MODEL, PACK, World, settings, world_from_network

_log = logging.getLogger(__name__)
_EPS = 1e-9


def _series(res: Any, name: str, T: int) -> np.ndarray:
    values = res.series.get(name)
    if values is None:
        return np.zeros(T)
    return np.asarray(values, dtype=float)[:T]


def run_world(world: World) -> Any:
    """Run the world on mago's power pack; the engine's result (``time``, ``series``, ``decisions``)."""
    from mago import packs
    from mago import structure as st

    pack = packs.get(PACK)
    structure = pack.structure(MODEL)
    tables = pack.tables(MODEL, world.world_tables, world.scenario, True)
    return st.run(structure, tables, None, "vector", True)


def _frame(network: pypsa.Network, ids: dict[str, str], values: dict[str, np.ndarray]) -> pd.DataFrame:
    return pd.DataFrame({ids[k]: v for k, v in values.items()}, index=network.snapshots)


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
        MagoUnsupported: For what the power library cannot run yet (see :mod:`.world`).
    """
    world = world_from_network(network, model=model, owner_column=owner_column, config=config)
    cfg = settings(config)
    snapshots = network.snapshots
    T = len(snapshots)
    weights = network.snapshot_weightings["objective"].reindex(snapshots).fillna(1.0).to_numpy(dtype=float)
    hours = float(weights.sum())

    t0 = time.perf_counter()
    res = run_world(world)
    _log.info("mago run: %d snapshots, %d generators, %d loads in %.2fs", T, len(world.ids("generators")),
              len(world.ids("consumers")), time.perf_counter() - t0)

    gen_names, load_names, line_names = world.names["generators"], world.names["consumers"], world.names["lines"]
    price = _series(res, "price[x0]", T)
    dispatch = {g: _series(res, f"dispatch[{g}]", T) for g in gen_names}
    served = {c: _series(res, f"served[{c}]", T) for c in load_names}
    flow = {ln: _series(res, f"flow[{ln}]", T) for ln in line_names}
    demand = {c: np.asarray(network.get_switchable_as_dense("Load", "p_set")[load_names[c]], dtype=float)
              for c in load_names}

    # The solution tables PyPSA would write, so ``outputs`` and every reader of them see this run.
    network.generators_t.p = _frame(network, gen_names, dispatch)
    network.loads_t.p = _frame(network, load_names, served)
    network.buses_t.marginal_price = pd.DataFrame(
        {b: price for b in world.names["buses"].values()}, index=snapshots)
    line_frame = {k: v for k, v in flow.items() if line_names[k] in network.lines.index}
    trafo_frame = {k: v for k, v in flow.items() if line_names[k] not in network.lines.index}
    if line_frame:
        network.lines_t.p0 = _frame(network, line_names, line_frame)
        network.lines_t.p1 = -network.lines_t.p0
    if trafo_frame:
        network.transformers_t.p0 = _frame(network, line_names, trafo_frame)
        network.transformers_t.p1 = -network.transformers_t.p0

    gens = network.generators
    by_id = {g["id"]: g for g in world.world_tables["generators"]}
    unit_names = world.names["units"]
    parts = [_snapshot_label(s) for s in snapshots]
    price_series = [{"label": p[0], "timestamp": p[1], "period": p[2], "value": round(float(price[t]), 4)}
                    for t, p in enumerate(parts)]
    total_demand = sum(demand.values()) if demand else np.zeros(T)
    total_served = sum(served.values()) if served else np.zeros(T)
    unserved = np.clip(total_demand - total_served, 0.0, None)
    dispatch_series = []
    for t, p in enumerate(parts):
        values: dict[str, float] = {}
        for g, name in gen_names.items():
            if dispatch[g][t] > _EPS:
                carrier = str(gens.at[name, "carrier"])
                values[carrier] = values.get(carrier, 0.0) + float(dispatch[g][t])
        if unserved[t] > _EPS:
            values["unserved"] = float(unserved[t])
        dispatch_series.append({"label": p[0], "timestamp": p[1], "period": p[2],
                                "values": {k: round(v, 4) for k, v in values.items()},
                                "total": round(float(total_demand[t]), 4)})

    units = []
    for g, name in gen_names.items():
        row = by_id[g]
        offer = row["running_cost"] * (1.0 + row["markup"])
        energy = float((dispatch[g] * weights).sum())
        revenue = float((dispatch[g] * price * weights).sum())
        cost = energy * row["running_cost"]
        units.append({
            "name": name, "carrier": str(gens.at[name, "carrier"]), "owner": unit_names[row["unit"]],
            "bus": world.names["buses"][row["bus"]], "marginalCost": round(row["running_cost"], 4),
            "markup": row["markup"], "offerPrice": round(offer, 4), "energyMWh": round(energy, 3),
            "revenue": round(revenue, 2), "cost": round(cost, 2), "profit": round(revenue - cost, 2),
            "emissionsT": round(energy * row["emission"], 3),
            "priceSettingHours": int(sum(1 for t in range(T) if dispatch[g][t] > _EPS
                                         and abs(offer - price[t]) <= 1e-6 * max(1.0, abs(price[t])))),
        })
    units.sort(key=lambda u: -u["energyMWh"])
    companies: dict[str, dict[str, float]] = {}
    for u in units:
        acc = companies.setdefault(u["owner"], {"energyMWh": 0.0, "revenue": 0.0, "cost": 0.0, "profit": 0.0,
                                                "emissionsT": 0.0})
        for k in acc:
            acc[k] += u[k]
    participants = sorted(({"owner": o, **{k: round(v, 3) for k, v in acc.items()}} for o, acc in companies.items()),
                          key=lambda r: -r["profit"])

    s_nom = {r["id"]: r["s_nom"] for r in world.world_tables["lines"]}
    lines = []
    for ln, name in line_names.items():
        peak = float(np.abs(flow[ln]).max()) if T else 0.0
        cap = s_nom[ln]
        lines.append({"name": name, "peakFlowMW": round(peak, 3), "sNom": cap,
                      "peakLoading": round(peak / cap, 4) if cap > _EPS else None,
                      "overloadedHours": int((np.abs(flow[ln]) > cap + 1e-6).sum()) if cap > _EPS else 0})
    lines.sort(key=lambda r: -(r["peakLoading"] or 0.0))
    overloaded = [r for r in lines if r["overloadedHours"]]

    decisions = [{"time": float(d["time"]), "agent": d["agent"], "values": d.get("values") or {},
                  "reasons": d.get("reasons") or {}} for d in res.decisions if d.get("reasons")]

    served_mwh = float((total_served * weights).sum())
    unserved_mwh = float((unserved * weights).sum())
    summary_stats = {
        "avgPrice": round(float((price * weights).sum() / hours), 4) if T and hours > _EPS else 0.0,
        "peakPrice": round(float(price.max()), 4) if T else 0.0,
        "totalLoadMWh": round(served_mwh, 3),
        "totalCost": round(float((total_served * price * weights).sum()), 2),
        "unservedMWh": round(unserved_mwh, 3),
        "unservedHours": int((unserved > _EPS).sum()),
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
    if overloaded:
        summary.append({"label": "Overloaded lines", "value": str(len(overloaded)),
                        "detail": f"worst {overloaded[0]['name']} at {overloaded[0]['peakLoading']:.0%}"})

    narrative = [
        *notes, *world.notes,
        (f"Agent-based market on mago ({PACK}/{MODEL}, not optimised): {len(units)} generator(s) of "
         f"{len(companies)} company(ies) offer at cost x (1 + markup); one exchange clears at a uniform "
         "price each snapshot. Line flows follow DC distribution factors; line limits are reported, not enforced."),
    ]
    if overloaded:
        narrative.append(f"{len(overloaded)} line(s) exceed s_nom in at least one snapshot "
                         f"(worst: {overloaded[0]['name']}, {overloaded[0]['peakLoading']:.0%}).")

    return {
        **EMPTY_OPTIMISE_FIELDS,
        "dispatchSeries": dispatch_series,
        "systemPriceSeries": price_series,
        "summary": summary,
        "mago": {
            "pack": PACK, "model": MODEL, "currency": currency, "summary": summary_stats,
            "units": units, "participants": participants, "lines": lines, "decisions": decisions,
            "settings": cfg,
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
