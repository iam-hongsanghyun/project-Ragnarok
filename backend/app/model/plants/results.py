"""Plant results read from a stored run and aggregated by plant id (a server-side groupby).

Everything is computed from the run's stored model (the ``RAGNAROK_PLANTS`` registry and the ``plant`` column), its
solved series and its options, like the P2X results: the UI and MCP only draw them.

Algorithm (per plant, over the run window; ``w_t`` snapshot weighting in h, ``p`` in MW):
    $$E_{el}=\\sum_t w_t\\,p^{el}_t,\\qquad CF=\\frac{E_{el}}{P_{el}\\,\\sum_t w_t},\\qquad
      s_t=\\frac{h_t}{h_t+g_t},\\qquad x_t=\\frac{s_t/L_H}{s_t/L_H+(1-s_t)/L_G}$$
    $$M^{act}=e_g\\sum_t w_t\\,g_t + e_h\\sum_t w_t\\,h_t,\\qquad
      M^{gas}=e_g\\sum_t w_t\\,(g_t+h_t),\\qquad M^{avoided}=M^{gas}-M^{act}$$
    Fixed charge of an extendable component: ``P (k_eff + f)``, ``k_eff`` = PyPSA's effective capital cost per unit over the window (read from
    the rebuilt network), ``f`` = ``fom_cost`` per unit per modelled horizon (PyPSA adds it unscaled).
    ASCII: E_el = sum w*p_el; CF = E_el/(P_el*sum w); s_t = h/(h+g); x_t = (s/L_H)/(s/L_H+(1-s)/L_G);
    avoided = e_g*sum w*(g+h) - (e_g*sum w*g + e_h*sum w*h) = (e_g - e_h) * sum w*h.
    ``g`` and ``h`` are the gas and H2 fuel flows (MW_th, LHV), ``e_g`` = 0.198 and ``e_h`` = 0 tCO2/MWh_th, ``L_*`` MJ/Nm3.
    The comparison is the *same dispatch burnt as 100 % gas* (same fuel energy; an H2 derate, if on, is not re-priced).
    For the simple co-firing generator ``g = (1-s) E_el/eta`` and ``h = s E_el/eta`` with the fixed share ``s``.

Algorithm (water balance of dam ``d`` of a hydro cascade, volumes over the run window in m3):
    $$I_d + A_d = U_d + S_d + \\Delta V_d,\\qquad A_d=\\sum_{u\\in U(d)} \\sum_t w_t\\,a_{u,t},\\qquad
      \\Delta V_d = e_{d,T} - (e_{d,1} + w_1\\,p_{d,1})$$
    ASCII: inflow + arrivals = turbined + spilled + storage change; storage change = e[T] - (e[1] + w[1]*p[1]), ``p`` > 0 = water leaving the store.
    ``a_u`` arrivals from upstream dam ``u`` after its travel time (water released before the run included). The balance error is reported, not assumed 0.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from backend.app.model.plants import cofiring as cf
from backend.generation.plants import startcosts as sc

from backend.demand.p2x.results import P2XResultsError, _f, _Run
from backend.generation.plants import configurations_results
from backend.generation.plants.hydro import TYPE_ID as HYDRO
from backend.generation.plants.hydro import flow_factor, volume_factor
from backend.app.composites.registry import plant_ids, plant_rows, registry_map

TOL = 1e-6


class PlantResultsError(ValueError):
    """The run has no plants, or an unknown plant id was asked for."""


def _truthy(v: Any) -> bool:
    return str(v).strip().lower() in ("true", "1", "yes") if not isinstance(v, bool) else v


def _energy(run: _Run, arr: np.ndarray) -> float:
    return float((arr * run.w).sum())


def _series(run: _Run, sheet: str, attr: str, name: str) -> np.ndarray:
    return run.col(f"{sheet}-{attr}", name)


def _fixed(run: _Run, sheet: str, name: str, row: dict[str, Any], capacity: float, extendable: bool) -> float:
    """Capital charge of an extendable component over the window: capacity x PyPSA's effective capital cost (read from the network rebuilt
    from the stored model, never recomputed) + ``fom_cost`` x capacity, which PyPSA charges per modelled horizon (not scaled by the years)."""
    if not extendable:
        return 0.0
    return capacity * (run.effective_capital(sheet, name) + run.effective_fom(sheet, name))


def _component(run: _Run, comp: dict[str, str]) -> dict[str, Any]:
    """Capacity, throughput and cost of one component (see the module docstring for the cost convention)."""
    sheet, name = comp["sheet"], comp["name"]
    row = run.row(sheet, name)
    out: dict[str, Any] = {"sheet": sheet, "name": name, "role": comp.get("role", "")}
    if sheet in ("generators", "links", "processes", "storage_units"):
        cap = run.capacity(sheet, name)
        out["capacity"], out["capacityUnit"] = cap, "MW"
        if sheet == "generators":
            thr = _energy(run, _series(run, sheet, "p", name))
        elif sheet == "storage_units":
            thr = _energy(run, _series(run, sheet, "p_dispatch", name))
        else:
            thr = _energy(run, _series(run, sheet, "p0", name))
        out["throughputMwh"] = thr
        op = _f(row.get("marginal_cost")) * thr
        ext = _truthy(row.get("p_nom_extendable"))
        out["operatingCost"], out["fixedCost"], out["extendable"] = op, _fixed(run, sheet, name, row, cap, ext), ext
        stand_by = _f(row.get("stand_by_cost"))
        status = run.series.get(f"{sheet}-status")
        if stand_by > 0 and status and name in status[0]:        # part-load (Generator route): currency per hour committed x committed hours
            out["standByCost"] = stand_by * _energy(run, _series(run, sheet, "status", name))
    elif sheet == "stores":
        cap = run.capacity(sheet, name)
        out.update({"capacity": cap, "capacityUnit": "MWh", "throughputMwh": 0.0, "operatingCost": 0.0})
        ext = _truthy(row.get("e_nom_extendable"))
        out["fixedCost"] = _fixed(run, sheet, name, row, cap, ext)
        out["extendable"] = ext
    return out


def _starts(run: _Run, sheet: str, name: str, power: np.ndarray) -> tuple[int, str]:
    """Number of starts: the solved ``start_up`` series of a committable unit, else off-to-on steps of the dispatch."""
    su = run.series.get(f"{sheet}-start_up")
    if su and name in (su[0] if su else {}):
        return round(float(np.sum([_f(r.get(name)) for r in su]))), "solved (committable)"
    on = power > TOL
    return int(np.sum(on[1:] & ~on[:-1]) + (1 if on.size and on[0] else 0)), "counted from dispatch (not committable)"


def _start_costs(run: _Run, sheet: str, name: str) -> dict[str, Any] | None:
    """Starts by type (hot / warm / cold) and what they cost, from the solved ``status`` and the unit's ``RAGNAROK_StartCosts`` rows.

    Algorithm: a start at t is of the highest tier j whose threshold ``K_j`` (snapshots, from hours with the run's step) it follows with the unit
    off in all of them; the charge is that tier's cost (the hot cost is PyPSA's ``start_up_cost``). ASCII: tier_t = #{j : sum_{k=1..K_j} u[t-k] = 0}.
    ``None`` for a unit without tier rows or a run without a stored status series. Under Force-LP the status is fractional and rounded at 0.5.
    """
    from backend.run.engine.network import time_units as tu

    try:
        plans = sc.read_plans(run.model)
    except ValueError:
        return None
    plan = next((p for p in plans if p.component == sheet and p.name == name), None)
    st = run.series.get(f"{sheet}-status")
    if plan is None or not st or name not in st[0]:
        return None
    net = run.network()
    step, _ = tu.step_hours(net)
    counts, _ = sc.snapshot_thresholds([h for h, _ in plan.tiers], step, name, sheet)
    static = net.components[sheet].static
    tiers = sc.classify_starts(run.col(f"{sheet}-status", name), counts, float(static.at[name, "up_time_before"]), float(static.at[name, "down_time_before"]))
    costs = [plan.hot, *(c for _, c in plan.tiers)]
    labels = ["hot", *plan.labels]
    by_type = {lab: int(sum(1 for t in tiers if t == i)) for i, lab in enumerate(labels)}
    total = float(sum(costs[t] for t in tiers))
    native = plan.hot * len(tiers)
    return {"starts": by_type, "startCost": total, "nativeStartUpCost": native, "tierIncrement": total - native,
            "thresholdsSnapshots": dict(zip(plan.labels, counts)), "stepHours": step,
            "basis": "tier of each start from the solved status: off for all of the tier's snapshots before it; cost per start from RAGNAROK_StartCosts"}


def _gas_ef(run: _Run, reg: dict[str, Any]) -> float:
    row = run.rows.get("carriers", {}).get("gas") or {}
    ef = row.get("co2_emissions")
    if ef not in (None, ""):
        return _f(ef)
    return _f((reg.get("fuel") or {}).get("gasCo2") or (reg.get("blend") or {}).get("gasCo2"), 0.198)


def _fuel_price(run: _Run, bus: str) -> tuple[np.ndarray, str]:
    """Price (per MWh_th) of the fuel on ``bus``: its nodal marginal price, or - in a MILP (commitment) the duals are absent
    and every price reads 0 - the marginal cost of the supplier generator at that bus."""
    price = run.col("buses-marginal_price", bus)
    if price.size and float(np.abs(price).max()) > 0.0:
        return price, "nodal price of the fuel bus"
    mc = [_f(g.get("marginal_cost")) for g in run.model.get("generators") or [] if str(g.get("bus")) == bus]
    return np.full(run.n, mc[0] if mc else 0.0), "marginal cost of the fuel-bus supplier (no duals in a MILP)"


def _cascade(run: _Run, reg: dict[str, Any], include_series: bool) -> dict[str, Any]:
    """Electricity and water balance per dam of a hydro cascade (see the module docstring); volumes in m3, flows in m3/s."""
    m3, per_m3s = volume_factor(), flow_factor()
    dams = (reg.get("hydro") or {}).get("dams") or []
    hours = float(run.w.sum())
    zero = np.zeros(run.n)
    rows, generation, revenue = [], zero, 0.0
    for d in dams:
        power = -run.col("links-p1", d["turbine"])
        turbined, spilled = run.col("links-p0", d["turbine"]), run.col("links-p0", d["spill"])
        inflow = run.col("generators-p", d["inflow"]) if d.get("inflow") else zero
        arrivals = sum((-run.col("links-p1", u["river"]) for u in dams if u.get("downstream") == d["name"]), zero)
        level, start = zero, 0.0
        if d.get("reservoir") and run.n:
            level, out = run.col("stores-e", d["reservoir"]), run.col("stores-p", d["reservoir"])
            start = float(level[0] + run.w[0] * out[0])
        end = float(level[-1]) if run.n else 0.0
        v = {k: _energy(run, a) * m3 for k, a in (("inflowM3", inflow), ("arrivalsM3", arrivals), ("turbinedM3", turbined), ("spilledM3", spilled))}
        change = (end - start) * m3
        released = run.col("links-p0", d["river"])
        mwh, dam_revenue = _energy(run, power), float((power * run.col("buses-marginal_price", d["bus"]) * run.w).sum())
        water_price = run.col("buses-marginal_price", d["waterBus"])
        cap = run.capacity("links", d["turbine"]) * _f(run.row("links", d["turbine"]).get("efficiency"))
        entry: dict[str, Any] = {
            "name": d["name"], "bus": d["bus"], "downstream": d.get("downstream"), "capacityMw": cap, "generationMwh": mwh,
            "capacityFactor": mwh / (cap * hours) if cap > 0 and hours > 0 else 0.0, "revenueAtBusPrice": dam_revenue, **v,
            "startVolumeM3": start * m3, "endVolumeM3": end * m3, "storageChangeM3": change,
            "balanceErrorM3": v["inflowM3"] + v["arrivalsM3"] - v["turbinedM3"] - v["spilledM3"] - change,
            "underWayAtEndM3": 0.0, "minReleaseM3s": float(released.min(initial=np.inf)) / per_m3s if run.n else 0.0,
            "maxReleaseM3s": float(released.max(initial=0.0)) / per_m3s,
            "waterValuePerM3": float((water_price * run.w).sum()) / hours / m3 if hours > 0 else 0.0}
        if d.get("downstream"):
            delay = float(np.ceil(d["travelTimeH"] / run.row_hours - 1e-9)) * run.row_hours         # PyPSA rounds a delay up to whole steps
            before = d["releaseBeforeM3s"] * per_m3s * delay
            arrived = _energy(run, -run.col("links-p1", d["river"]))
            entry["underWayAtEndM3"] = None if run.period is not None else (before + _energy(run, released) - arrived) * m3
        if include_series:
            entry["series"] = {"generationMw": power.tolist(), "turbinedM3s": (turbined / per_m3s).tolist(), "spilledM3s": (spilled / per_m3s).tolist(),
                               "inflowM3s": (inflow / per_m3s).tolist(), "arrivalsM3s": (arrivals / per_m3s).tolist(), "volumeM3": (level * m3).tolist()}
        rows.append(entry)
        generation, revenue = generation + power, revenue + dam_revenue
    cap_total = sum(r["capacityMw"] for r in rows)
    total = _energy(run, generation)
    out: dict[str, Any] = {
        "generationMwh": total, "capacityMwEl": cap_total, "capacityFactor": total / (cap_total * hours) if cap_total > 0 and hours > 0 else 0.0,
        "fullLoadHours": total / cap_total if cap_total > 0 else 0.0, "revenueAtBusPrice": revenue, "dams": rows,
        "waterBasis": "volumes in m3 over the run; inflow + arrivals = turbined + spilled + storage change (the difference is balanceErrorM3); "
                      "waterValuePerM3 = time-average shadow price of water at the dam, currency per m3"}
    if include_series:
        out["series"] = {"snapshots": run.snapshots, "generationMw": generation.tolist()}
    return out


def _plant(run: _Run, pid: str, reg: dict[str, Any] | None, include_series: bool) -> dict[str, Any]:
    rows = plant_rows(run.model, pid)
    comps = (reg or {}).get("components") or [{"sheet": s, "name": n, "role": ""} for s, ns in rows.items() for n in ns]
    comps = [c for c in comps if c["sheet"] in ("generators", "links", "processes", "storage_units", "stores")
             and c["name"] in run.rows.get(c["sheet"], {})]
    parts = [_component(run, c) for c in comps]
    # A fuel supplier may be shared (a second plant reuses the gas bus the first one created), so its cost is not booked on the
    # plant that happens to own the row: suppliers are listed but excluded from the plant's cost; the fuel each plant burns is
    # valued below at the nodal price of its fuel bus instead.
    for p in parts:
        p["sharedSupply"] = p.get("role") in ("gas supply", "H2 supply")
    own = [p for p in parts if not p["sharedSupply"]]
    out: dict[str, Any] = {
        "plantId": pid, "type": (reg or {}).get("type"), "label": (reg or {}).get("label") or pid, "bus": (reg or {}).get("bus"),
        "components": parts, "operatingCost": sum(p.get("operatingCost", 0.0) for p in own),
        "fixedCost": sum(p.get("fixedCost", 0.0) for p in own), "fuelCost": 0.0, "warnings": [],
    }
    ptype = (reg or {}).get("type")
    main = (reg or {}).get("main")
    power_series = (reg or {}).get("powerSeries")
    hours = float(run.w.sum())
    eta = float((reg or {}).get("efficiency") or 1.0)
    ac_bus = (reg or {}).get("bus")
    price = run.col("buses-marginal_price", ac_bus) if ac_bus else np.zeros(run.n)
    gen = np.zeros(run.n)
    if main and power_series:
        sheet = power_series[0]
        if sheet == "links":
            gen = -run.col("links-p1", main["name"])
        elif sheet == "generators":
            gen = run.col("generators-p", main["name"])
        else:
            gen = run.col("storage_units-p_dispatch", main["name"]) - run.col("storage_units-p_store", main["name"])
    out["generationMwh"] = _energy(run, gen)
    cap_main = run.capacity(main["sheet"], main["name"]) if main and main["sheet"] in run.rows else 0.0
    cap_el = cap_main * eta if main and main["sheet"] == "links" else cap_main
    out["capacityMwEl"] = cap_el
    if ptype in ("generator", "ccgt", "ocgt", "cofiring_simple", "cofiring_network", "bess"):
        out["capacityFactor"] = out["generationMwh"] / (cap_el * hours) if cap_el > 0 and hours > 0 else 0.0
        out["fullLoadHours"] = out["generationMwh"] / cap_el if cap_el > 0 else 0.0
        out["revenueAtBusPrice"] = float((gen * price * run.w).sum())
    if ptype == HYDRO and reg:
        out.update(_cascade(run, reg, include_series))
        for p in parts:                                      # water rows are in thousand m3, not in MW / MWh
            if p["sheet"] in ("links", "generators", "stores"):
                p["capacityUnit"] = "1000 m3" if p["sheet"] == "stores" else "1000 m3/h"
                p["throughput1000M3"] = p.pop("throughputMwh")
    if ptype == "p2x" and main and main["sheet"] == "links":
        # the electrolyser is the main component: its output is the H2 on bus1 (MWh LHV), its input the electricity on bus0 (the size is MW_el)
        el_in, h2_out = run.col("links-p0", main["name"]), -run.col("links-p1", main["name"])
        out["generationMwh"] = _energy(run, h2_out)
        out["electricityInMwh"] = _energy(run, el_in)
        out["outputCarrier"] = "H2 (MWh LHV)"
        out["capacityMwEl"] = cap_main
        out["capacityFactor"] = out["electricityInMwh"] / (cap_main * hours) if cap_main > 0 and hours > 0 else 0.0
        out["fullLoadHours"] = out["electricityInMwh"] / cap_main if cap_main > 0 else 0.0
    if ptype == "bess" and main:
        ch, dis = _series(run, "storage_units", "p_store", main["name"]), _series(run, "storage_units", "p_dispatch", main["name"])
        e_cap = cap_main * _f(run.row("storage_units", main["name"]).get("max_hours"), 1.0)
        out["storage"] = {"chargeMwh": _energy(run, ch), "dischargeMwh": _energy(run, dis), "energyCapacityMwh": e_cap,
                          "equivalentCycles": _energy(run, dis) / e_cap if e_cap > 0 else 0.0}
        out["generationMwh"] = out["storage"]["dischargeMwh"]
        out["capacityFactor"] = out["generationMwh"] / (cap_el * hours) if cap_el > 0 and hours > 0 else 0.0
    if ptype in ("ccgt", "ocgt", "cofiring_simple", "cofiring_network") and main:
        starts, basis = _starts(run, main["sheet"], main["name"], gen)
        out["starts"], out["startsBasis"] = starts, basis
        tiers_out = _start_costs(run, main["sheet"], main["name"])
        if tiers_out is not None:
            out["startCosts"] = tiers_out
        main_comp = next((p for p in parts if p["name"] == main["name"] and p["sheet"] == main["sheet"]), {})
        found = configurations_results.of_plant(run, reg or {}, gen, include_series)
        if found is not None:
            out["configurations"] = found
            if found["used"] and not found["single"]:
                out["starts"], out["startsBasis"] = found["starts"], "transitions out of off"
                out["operatingCost"] += found["variableOmCost"] - main_comp.get("operatingCost", 0.0)
                main_comp["operatingCost"] = found["variableOmCost"]
        if "standByCost" in main_comp:
            out["standByCost"] = main_comp["standByCost"]
        ef = _gas_ef(run, reg or {})
        K = (reg or {}).get("lhvMjPerNm3") or (reg.get("blend") or {}).get("lhvMjPerNm3") or {}
        lh, lg = float(K.get("H2", 10.78)), float(K.get("CH4", 35.8))
        if ptype == "cofiring_network":
            g = run.col("links-p0", reg["feeders"]["gas"])
            h = run.col("links-p0", reg["feeders"]["h2"])
        elif ptype == "cofiring_simple":
            fuel = gen / eta if eta > 0 else np.zeros(run.n)
            s = float(reg["blend"]["energyShare"])
            g, h = (1.0 - s) * fuel, s * fuel
        else:
            g, h = run.col("links-p0", main["name"]), np.zeros(run.n)
        e_g, e_h = _energy(run, g), _energy(run, h)
        ef_h = _f(((reg.get("blend") or {}).get("h2Co2") if ptype == "cofiring_simple" else None), 0.0)
        actual = ef * e_g + ef_h * e_h
        baseline = ef * (e_g + e_h)
        share = e_h / (e_g + e_h) if (e_g + e_h) > TOL else 0.0
        fuel_cost = 0.0
        bases = []
        for bus, flow in ((reg.get("gasBus"), g), (reg.get("h2Bus"), h)):
            if bus:
                price, basis = _fuel_price(run, bus)
                fuel_cost += float((flow * price * run.w).sum())
                bases.append(basis)
        out["fuelCost"] = fuel_cost
        out["fuelCostBasis"] = ("fuel flows x " + " / ".join(dict.fromkeys(bases)) + "; supplier rows are shared and not booked on a plant") if bases else ""
        out["fuel"] = {"gasMwhTh": e_g, "h2MwhTh": e_h, "totalMwhTh": e_g + e_h, "h2EnergyShare": share,
                       "h2VolShare": cf.energy_to_vol_share(min(max(share, 0.0), 1.0), lh, lg) if (e_g + e_h) > TOL else 0.0,
                       "h2KgEquivalent": e_h * 1000.0 / 33.33, "lhvMjPerNm3": {"H2": lh, "CH4": lg}}
        out["emissions"] = {"gasCo2TPerMwhTh": ef, "actualT": actual, "gasOnlyBaselineT": baseline, "avoidedT": baseline - actual,
                            "avoidedShare": (baseline - actual) / baseline if baseline > TOL else 0.0,
                            "basis": "same dispatch and fuel energy burnt as 100 % gas; H2 emits 0 at the stack"}
        if ptype != "ccgt" and ptype != "ocgt":
            sh = cf.hourly_shares(h, g, lh, lg)
            on = (h + g) > TOL
            out["cofiring"] = {
                "hoursOn": int(on.sum()), "maxHourlyEnergyShare": float(sh["energy"][on].max()) if on.any() else 0.0,
                "minHourlyEnergyShare": float(sh["energy"][on].min()) if on.any() else 0.0,
                "maxHourlyVolShare": float(sh["vol"][on].max()) if on.any() else 0.0,
                "minHourlyVolShare": float(sh["vol"][on].min()) if on.any() else 0.0,
                "blend": (reg.get("blend") if ptype == "cofiring_network" else {k: reg["blend"][k] for k in ("energyShare", "volShare", "marginalCost", "carrierCo2")}),
                "derate": reg.get("derate"),
            }
            if include_series:
                out["series"] = {"snapshots": run.snapshots, "generationMw": gen.tolist(), "h2Mw": h.tolist(), "gasMw": g.tolist(),
                                 "h2EnergyShare": sh["energy"].tolist(), "h2VolShare": sh["vol"].tolist()}
    # An opted-in plant (part-load stand-by cost, hot / warm / cold start tiers) carries its commitment cost in the total; a plant without
    # them keeps the legacy total (operating + fixed + fuel), which has never included start-up costs.
    commitment = out.get("standByCost", 0.0) + (out["startCosts"]["startCost"] if "startCosts" in out else 0.0)
    if (cfg := out.get("configurations")) and cfg["used"] and not cfg["single"]:
        commitment += cfg["transitionCost"]
    if commitment:
        out["commitmentCost"] = commitment
    out["totalCost"] = out["operatingCost"] + out["fixedCost"] + out["fuelCost"] + commitment
    if ptype == "p2x":
        from backend.demand.p2x import results as p2x_results
        try:
            res = p2x_results.p2x_results({"model": run.model, "result": {"outputs": {"series": run.series, "static": run.static}, "runMeta": run.meta},
                                           "options": run.options, "scenario": run.scenario}, chain_id=pid)
            out["p2x"] = {"lcohPerKg": res["lcoh"]["perKg"], "h2Tonnes": res["electrolyser"]["h2Tonnes"],
                          "electrolyserCapacityFactor": res["electrolyser"]["capacityFactor"],
                          "products": {k: {"costPerTonne": v["costPerTonne"], "producedTonnes": v["producedTonnes"]} for k, v in res["products"].items()}}
        except P2XResultsError as exc:
            out["warnings"].append(f"P2X results unavailable: {exc}")
    return out


def plant_results(bundle: dict[str, Any], *, plant_id: str | None = None, period: int | None = None, include_series: bool = True) -> dict[str, Any]:
    """Results of every plant of a stored run (or one), grouped by the ``plant`` id.

    Args:
        bundle: ``run_store.get_run(name)`` (model, result with outputs, options, scenario).
        plant_id: only this plant.
        period: investment period of a pathway run (series sliced to it).
        include_series: per-hour series (H2 share, flows) for co-firing plants.

    Raises:
        PlantResultsError: the model has no plant, or ``plant_id`` is unknown, or no stored series.
    """
    try:
        run = _Run(bundle, period)
    except P2XResultsError as exc:
        raise PlantResultsError(str(exc)) from exc
    ids = plant_ids(run.model)
    if not ids:
        raise PlantResultsError("This run's model has no plants (no `plant` column and no RAGNAROK_PLANTS sheet). Add one from the Composites tab.")
    if plant_id is not None and plant_id not in ids:
        raise PlantResultsError(f"No plant {plant_id!r} in this run. Plants: {ids}.")
    regs = registry_map(run.model)
    plants = [_plant(run, pid, regs.get(pid), include_series) for pid in ids if plant_id in (None, pid)]
    keys = ("generationMwh", "operatingCost", "fixedCost", "fuelCost", "totalCost")
    totals: dict[str, float] = {k: float(sum(p.get(k, 0.0) for p in plants)) for k in keys}
    fuel_plants = [p for p in plants if "fuel" in p]
    totals.update({
        "gasMwhTh": float(sum(p["fuel"]["gasMwhTh"] for p in fuel_plants)), "h2MwhTh": float(sum(p["fuel"]["h2MwhTh"] for p in fuel_plants)),
        "emissionsT": float(sum(p["emissions"]["actualT"] for p in fuel_plants)),
        "emissionsAvoidedT": float(sum(p["emissions"]["avoidedT"] for p in fuel_plants)),
        "starts": int(sum(p.get("starts", 0) for p in plants)),
    })
    return {"currency": str(run.options.get("currencySymbol") or "EUR"), "windowYears": run.years, "hoursPerRow": run.row_hours,
            "period": period, "plants": plants, "totals": totals,
            "basis": "Costs in the model currency; fixed charge = capacity x PyPSA's effective capital cost (rebuilt network: PyPSA's periodised cost per horizon) + fom_cost x capacity (PyPSA charges it per horizon, unscaled); extendable components only."}
