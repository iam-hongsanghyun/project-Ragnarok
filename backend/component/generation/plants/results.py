"""Results of the generation plants: fuel, H2 share, emissions and starts of a turbine, and the water balance of a hydro cascade.

Algorithm (fuel of a turbine plant; ``w_t`` snapshot weighting in h):
    $$s_t=\\frac{h_t}{h_t+g_t},\\qquad x_t=\\frac{s_t/L_H}{s_t/L_H+(1-s_t)/L_G}$$
    $$M^{act}=e_g\\sum_t w_t\\,g_t + e_h\\sum_t w_t\\,h_t,\\qquad
      M^{gas}=e_g\\sum_t w_t\\,(g_t+h_t),\\qquad M^{avoided}=M^{gas}-M^{act}$$
    ASCII: s_t = h/(h+g); x_t = (s/L_H)/(s/L_H+(1-s)/L_G);
    avoided = e_g*sum w*(g+h) - (e_g*sum w*g + e_h*sum w*h) = (e_g - e_h) * sum w*h.
    ``g`` and ``h`` are the gas and H2 fuel flows (MW_th, LHV), ``e_g`` and ``e_h`` their CO2 factors (tCO2/MWh_th), ``L_*`` MJ/Nm3.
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

from backend.app.composites.results import PlantRead
from backend.app.composites.stored_run import StoredRun
from backend.app.hook_registry.table import use

from . import cofiring as cf
from . import configurations_results
from . import startcosts as sc
from .hydro import flow_factor, volume_factor

energy = use("composites.energy")
tech = use("composites.technologies")
to_float = use("composites.to_float")

TOL = 1e-6


def _starts(run: StoredRun, sheet: str, name: str, power: np.ndarray) -> tuple[int, str]:
    """Number of starts: the solved ``start_up`` series of a committable unit, else off-to-on steps of the dispatch."""
    su = run.series.get(f"{sheet}-start_up")
    if su and name in (su[0] if su else {}):
        return round(float(np.sum([to_float(r.get(name)) for r in su]))), "solved (committable)"
    on = power > TOL
    return int(np.sum(on[1:] & ~on[:-1]) + (1 if on.size and on[0] else 0)), "counted from dispatch (not committable)"


def _start_costs(run: StoredRun, sheet: str, name: str) -> dict[str, Any] | None:
    """Starts by type (hot / warm / cold) and what they cost, from the solved ``status`` and the unit's ``RAGNAROK_StartCosts`` rows.

    Algorithm: a start at t is of the highest tier j whose threshold ``K_j`` (snapshots, from hours with the run's step) it follows with the unit
    off in all of them; the charge is that tier's cost (the hot cost is PyPSA's ``start_up_cost``). ASCII: tier_t = #{j : sum_{k=1..K_j} u[t-k] = 0}.
    ``None`` for a unit without tier rows or a run without a stored status series. Under Force-LP the status is fractional and rounded at 0.5.
    """
    tu = use("network_engine.time_units")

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


def _gas_ef(run: StoredRun, reg: dict[str, Any]) -> float:
    """CO2 per MWh_th of the gas a plant burns: that of the model's gas carrier, but a fixed blend runs on a carrier of its own, with its own gas."""
    if reg.get("type") == "cofiring_simple":
        return to_float((reg.get("blend") or {}).get("gasCo2"))
    row = run.rows.get("carriers", {}).get("gas") or {}
    ef = row.get("co2_emissions")
    if ef not in (None, ""):
        return to_float(ef)
    return to_float((reg.get("fuel") or {}).get("gasCo2") or (reg.get("blend") or {}).get("gasCo2"))


def _fuel_price(run: StoredRun, bus: str) -> tuple[np.ndarray, str]:
    """Price (per MWh_th) of the fuel on ``bus``: its nodal marginal price, or - in a MILP (commitment) the duals are absent
    and every price reads 0 - the marginal cost of the supplier generator at that bus."""
    price = run.col("buses-marginal_price", bus)
    if price.size and float(np.abs(price).max()) > 0.0:
        return price, "nodal price of the fuel bus"
    mc = [to_float(g.get("marginal_cost")) for g in run.model.get("generators") or [] if str(g.get("bus")) == bus]
    return np.full(run.n, mc[0] if mc else 0.0), "marginal cost of the fuel-bus supplier (no duals in a MILP)"


def _cascade(run: StoredRun, reg: dict[str, Any], include_series: bool) -> dict[str, Any]:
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
        v = {k: energy(run, a) * m3 for k, a in (("inflowM3", inflow), ("arrivalsM3", arrivals), ("turbinedM3", turbined), ("spilledM3", spilled))}
        change = (end - start) * m3
        released = run.col("links-p0", d["river"])
        mwh, dam_revenue = energy(run, power), float((power * run.col("buses-marginal_price", d["bus"]) * run.w).sum())
        water_price = run.col("buses-marginal_price", d["waterBus"])
        cap = run.capacity("links", d["turbine"]) * to_float(run.row("links", d["turbine"]).get("efficiency"))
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
            arrived = energy(run, -run.col("links-p1", d["river"]))
            entry["underWayAtEndM3"] = None if run.period is not None else (before + energy(run, released) - arrived) * m3
        if include_series:
            entry["series"] = {"generationMw": power.tolist(), "turbinedM3s": (turbined / per_m3s).tolist(), "spilledM3s": (spilled / per_m3s).tolist(),
                               "inflowM3s": (inflow / per_m3s).tolist(), "arrivalsM3s": (arrivals / per_m3s).tolist(), "volumeM3": (level * m3).tolist()}
        rows.append(entry)
        generation, revenue = generation + power, revenue + dam_revenue
    cap_total = sum(r["capacityMw"] for r in rows)
    total = energy(run, generation)
    out: dict[str, Any] = {
        "generationMwh": total, "capacityMwEl": cap_total, "capacityFactor": total / (cap_total * hours) if cap_total > 0 and hours > 0 else 0.0,
        "fullLoadHours": total / cap_total if cap_total > 0 else 0.0, "revenueAtBusPrice": revenue, "dams": rows,
        "waterBasis": "volumes in m3 over the run; inflow + arrivals = turbined + spilled + storage change (the difference is balanceErrorM3); "
                      "waterValuePerM3 = time-average shadow price of water at the dam, currency per m3"}
    if include_series:
        out["series"] = {"snapshots": run.snapshots, "generationMw": generation.tolist()}
    return out


def _left_out(run: StoredRun, main: dict[str, str], starts: int, tiers: bool) -> str | None:
    """The costs of starting and stopping that the run paid and the total cost of the plant leaves out; ``None`` when there are none.

    ``tiers``: the plant has warm or cold start costs, so its starts are in the total."""
    sheet, name = main["sheet"], main["name"]
    row = run.row(sheet, name)
    stops = round(float(run.col(f"{sheet}-shut_down", name).sum()))
    solved = bool((rows := run.series.get(f"{sheet}-start_up")) and name in rows[0])      # without on/off decisions nothing was paid
    left = [f"{count} {what}(s) at {cost:g} each" for what, count, cost, counted in (
        ("start", starts, to_float(row.get("start_up_cost")), tiers), ("stop", stops, to_float(row.get("shut_down_cost")), False)) if solved and count and cost and not counted]
    return f"totalCost leaves out {' and '.join(left)}: start-up costs are in it only for a plant with warm or cold start costs or with configurations." if left else None


def read_generator(plant: PlantRead) -> None:
    """A plain generator has only the figures of its output."""
    plant.electricity_figures()


def read_cascade(plant: PlantRead) -> None:
    """Electricity and water per dam; the rows of the cascade are in thousand m3, not in MW / MWh."""
    plant.out.update(_cascade(plant.run, plant.registry, plant.include_series))
    for p in plant.parts:
        if p["sheet"] in ("links", "generators", "stores"):
            p["capacityUnit"] = "1000 m3" if p["sheet"] == "stores" else "1000 m3/h"
            p["throughput1000M3"] = p.pop("throughputMwh")


def read_thermal(plant: PlantRead) -> None:
    """Fuel, H2 share, emissions, starts and what running costs beside the energy, of a CCGT, an OCGT or a co-firing plant."""
    plant.electricity_figures()
    if not plant.main:
        return
    run, reg, main, out, parts, gen, eta = plant.run, plant.registry, plant.main, plant.out, plant.parts, plant.power, plant.efficiency
    include_series, ptype = plant.include_series, reg.get("type")
    starts, basis = _starts(run, main["sheet"], main["name"], gen)
    out["starts"], out["startsBasis"] = starts, basis
    tiers_out = _start_costs(run, main["sheet"], main["name"])
    if tiers_out is not None:
        out["startCosts"] = tiers_out
    main_comp = next((p for p in parts if p["name"] == main["name"] and p["sheet"] == main["sheet"]), {})
    found = configurations_results.of_plant(run, reg, gen, include_series)
    if found is not None:
        out["configurations"] = found
        if found["used"] and not found["single"]:
            out["starts"], out["startsBasis"] = found["starts"], "transitions out of off"
            out["operatingCost"] += found["variableOmCost"] - main_comp.get("operatingCost", 0.0)
            main_comp["operatingCost"] = found["variableOmCost"]
    if "standByCost" in main_comp:
        out["standByCost"] = main_comp["standByCost"]
    ef = _gas_ef(run, reg)
    K = reg.get("lhvMjPerNm3") or (reg.get("blend") or {}).get("lhvMjPerNm3") or {}
    C = tech.constants()
    lh, lg = float(K.get("H2", C["h2_lhv_mj_per_nm3"])), float(K.get("CH4", C["ch4_lhv_mj_per_nm3"]))
    if ptype == "cofiring_network":
        g = run.col("links-p0", reg["feeders"]["gas"])
        h = run.col("links-p0", reg["feeders"]["h2"])
    elif ptype == "cofiring_simple":
        fuel = gen / eta if eta > 0 else np.zeros(run.n)
        s = float(reg["blend"]["energyShare"])
        g, h = (1.0 - s) * fuel, s * fuel
    else:
        g, h = run.col("links-p0", main["name"]), np.zeros(run.n)
    e_g, e_h = energy(run, g), energy(run, h)
    ef_h = to_float(((reg.get("blend") or {}).get("h2Co2") if ptype == "cofiring_simple" else None), 0.0)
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
                   "h2KgEquivalent": e_h * 1000.0 / C["h2_lhv_kwh_per_kg"], "lhvMjPerNm3": {"H2": lh, "CH4": lg}}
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
    plant.commitment = out.get("standByCost", 0.0) + (out["startCosts"]["startCost"] if "startCosts" in out else 0.0)
    if (cfg := out.get("configurations")) and cfg["used"] and not cfg["single"]:
        plant.commitment += cfg["transitionCost"]
    elif note := _left_out(run, main, starts, "startCosts" in out):
        out["totalCostNote"] = note
