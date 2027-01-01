"""The result block ``procurement``: what is signed, the bill by line, the own equipment and the total of each site."""
from __future__ import annotations

from typing import Any

import numpy as np

from backend.app.hook_registry.table import use

from . import terms
from .resolve import OfferRun, SiteRun
from .solve import EXPORT, OFFER, TARIFF, ProcurementRun
from .tables import CAP, COLLAR, FIXED, FIXED_PART, FLOOR, FOLLOWS

fixed_cost_table = use("results_engine.fixed_cost_table")
fixed_cost_of = use("results_engine.fixed_cost_of")
emission_charges = use("emission_charges.package")
shedding_names = use("utils.shedding_names")

#: The column whose change :meth:`ProcurementRun.break_even` states.
PRICE_COLUMN = {FIXED: "price", FOLLOWS: "margin", FLOOR: "premium", CAP: "premium", COLLAR: "premium"}
DEFINITION = (
    "All amounts are for the hours the run stands for; yearly amounts are taken for that part of a year. An offer that is not taken shows the price at which it would be, "
    "from the prices by hour of this run."
)
LIMITS = (
    "The demand charge is not part of this step. What a battery saves by lowering the highest power drawn is not counted, so its value is understated.",
    "Prices are taken as given: the purchases of the site do not change them.",
)
_LISTS = {"Generator": "generators", "StorageUnit": "storage_units", "Store": "stores", "Link": "links"}


def _offer(run: ProcurementRun, site: SiteRun, x: OfferRun) -> dict[str, Any]:
    o, mw = x.offer, run.size(x)
    row = {"offer": o.name, "seller": o.seller, "kind": o.kind, "structure": o.structure, "signed": o.signed, "renewable": o.renewable, "mw": mw, "maxMw": o.max_mw,
           "fixedCost": run.years * o.fixed_cost * mw}
    if o.delivered:
        power = run.power(OFFER + o.name)
        for_resale, resale = run.resale_cost(x)
        unused = run.unused.get(o.name, 0.0)
        row |= {
            "energyMwh": float(run.hours @ power), "resoldMwh": float(run.hours @ run.resold[o.name]) if o.name in run.resold else 0.0, "unusedMwh": unused,
            "energyCost": float(run.cost_hours @ (power * x.price)) + for_resale, "deliveryCost": float(run.cost_hours @ power) * o.delivery_charge,
            "unusedCost": run.mean_price(x) * unused if unused else 0.0, "resaleIncome": resale, "settlement": 0.0,
        }
    else:
        row |= {"energyMwh": 0.0, "resoldMwh": 0.0, "unusedMwh": 0.0, "energyCost": 0.0, "deliveryCost": 0.0, "unusedCost": 0.0, "resaleIncome": 0.0,
                "settlement": run.settlement(x) * mw}
    row["cost"] = row["energyCost"] + row["deliveryCost"] + row["unusedCost"] + row["settlement"] + row["fixedCost"] - row["resaleIncome"]
    row["renewableMwh"] = row["energyMwh"] if o.renewable else 0.0
    return row | _would_be_taken(run, site, x, mw)


def _would_be_taken(run: ProcurementRun, site: SiteRun, x: OfferRun, mw: float) -> dict[str, Any]:
    o, column = x.offer, PRICE_COLUMN[x.offer.structure]
    out: dict[str, Any] = {"takenAt": None, "takenAtColumn": column, "takenAtReason": None}
    if o.signed:
        out["takenAtReason"] = "It is in force."
    elif mw > 0:
        out["takenAtReason"] = "It is taken."
    elif run.whole_numbers:
        out["takenAtReason"] = "A least power or whole lots make this a problem with whole numbers, and that has no prices by hour."
    else:
        shift = run.break_even(site, x)
        if shift is None:
            out["takenAtReason"] = "Its profile is 0 in every hour of the run."
        else:
            out["takenAt"] = getattr(o, column) + shift
    return out


def _lines(run: ProcurementRun, site: SiteRun, offers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The bill, line by line; what comes in is below 0."""
    out: list[dict[str, Any]] = []

    def add(source: str, name: str, line: str, quantity: float | None, unit: str, cost: float) -> None:
        out.append({"source": source, "name": name, "line": line, "quantity": quantity, "unit": unit, "cost": cost})

    for row in offers:
        name = row["offer"]
        if row["mw"] <= 0:
            continue
        if row["energyMwh"] or row["resoldMwh"]:
            add("offer", name, "energy", row["energyMwh"] + row["resoldMwh"], "MWh", row["energyCost"])
        for line, quantity, unit, cost in (
            ("delivery charge", row["energyMwh"], "MWh", row["deliveryCost"]), ("paid and not taken", row["unusedMwh"], "MWh", row["unusedCost"]),
            ("output sold on", row["resoldMwh"], "MWh", -row["resaleIncome"]), ("settlement", None, "", row["settlement"]), ("fixed cost", row["mw"], "MW", row["fixedCost"]),
        ):
            if cost:
                add("offer", name, line, quantity, unit, cost)
    drawn = run.power(TARIFF + site.energy_lines[0].tariff) if site.energy_lines else np.zeros(len(run.hours))
    for x in site.lines:
        if x.part == FIXED_PART:
            add("tariff", x.tariff, x.name, run.years * len(x.months), "month", run.years * terms.fixed_per_year(x))
        else:
            add("tariff", x.tariff, x.name, float((run.hours * site.holds[x.name]) @ drawn), "MWh", x.price * float((run.cost_hours * site.holds[x.name]) @ drawn))
    if site.export is not None:
        sold = run.power(EXPORT + site.site.name)
        add("export", site.site.name, "sold", float(run.hours @ sold), "MWh", 0.0 - float(run.cost_hours @ (sold * site.export)))
    return out


def _equipment(run: ProcurementRun, site: SiteRun) -> list[dict[str, Any]]:
    """What stands on the buses of the site: its size and what it costs in the run."""
    n, fixed = run.n, fixed_cost_table(run.n)
    running = n.statistics.opex(groupby=False)
    carbon = emission_charges.carbon_cost_by_generator(n, emission_charges.plan_of(n))
    buses = set(site.site.buses)
    shed = set(shedding_names(n.generators))
    own = set(run.own_generators(site))
    out = []
    for component, sheet in _LISTS.items():
        table = getattr(n, sheet)
        size = "e_nom" if component == "Store" else "p_nom"
        for name, row in table.iterrows():
            ends = {row[c] for c in table.columns if c == "bus" or (c.startswith("bus") and c[3:].isdigit())}
            if not ends & buses or (component == "Generator" and (name not in own or name in shed)):
                continue
            chosen = bool(row[f"{size}_extendable"])
            costs = fixed_cost_of(fixed, component, name)
            invest = costs["capex_horizon"] + costs["fom_horizon"]
            run_cost = float(running.get((component, name), 0.0)) + (float(carbon.get(name, 0.0)) if component == "Generator" else 0.0)
            out.append({
                "component": component, "name": str(name), "carrier": str(row.get("carrier") or ""), "chosen": chosen, "size": float(row[f"{size}_opt"]) if chosen else float(row[size]),
                "before": float(row[size]), "unit": "MWh" if component == "Store" else "MW", "fixedCost": invest, "runningCost": run_cost, "cost": invest + run_cost,
                "energyMwh": _energy(run, component, str(name)),
            })
    return out


def _energy(run: ProcurementRun, component: str, name: str) -> float:
    """What it gave in the run [MWh]; storage: what it discharged."""
    n = run.n
    frame = {"Generator": n.generators_t.p, "StorageUnit": n.storage_units_t.p, "Store": n.stores_t.p}.get(component)
    if frame is None:
        frame, sign = n.links_t.p1, -1.0
    else:
        sign = 1.0
    return float(run.hours @ np.maximum(sign * frame[name].to_numpy(dtype=float), 0.0)) if name in frame.columns else 0.0


def _site(run: ProcurementRun, site: SiteRun) -> dict[str, Any]:
    n, buses = run.n, list(site.site.buses)
    offers = [_offer(run, site, x) for x in site.offers]
    lines, equipment = _lines(run, site, offers), _equipment(run, site)
    loads = n.loads.index[n.loads["bus"].isin(buses) & (n.loads["carrier"].isin(["", "AC"]) | (n.loads["bus"] == site.site.meter))]
    demand = float(run.hours @ n.get_switchable_as_dense("Load", "p_set")[loads].sum(axis=1).to_numpy(dtype=float))
    shed = [g for g in shedding_names(n.generators) if n.generators.at[g, "bus"] in buses and g in n.generators_t.p.columns]
    unserved = float(run.hours @ n.generators_t.p[shed].sum(axis=1).to_numpy(dtype=float)) if shed else 0.0
    bill, own = sum(x["cost"] for x in lines), sum(x["cost"] for x in equipment)
    bought = sum(x["energyMwh"] for x in offers) + sum(float(run.hours @ run.power(TARIFF + t)) for t in dict.fromkeys(x.tariff for x in site.energy_lines))
    notes = []
    if unserved > 1e-6 * max(demand, 1.0):
        notes.append(f"{unserved:,.1f} MWh of the load are not served. Their cost is not part of this bill.")
    if standing := [x["name"] for x in equipment if not x["chosen"] and x["fixedCost"]]:
        notes.append(f"Counted in the total, and no part of the choice, for it stands already: {', '.join(standing)}.")
    return {
        "site": site.site.name, "meter": site.site.meter, "demandMwh": demand, "boughtMwh": bought, "renewableMwh": sum(x["renewableMwh"] for x in offers), "unservedMwh": unserved,
        "offers": offers, "bill": lines, "billTotal": bill, "equipment": equipment, "equipmentTotal": own, "total": bill + own,
        "averageCost": (bill + own) / demand if demand > 0 else None, "notes": notes,
    }


def results(run: ProcurementRun) -> dict[str, Any]:
    """The result block. Costs in the currency of the project, energy in MWh."""
    steps = run.n.snapshot_weightings["generators"]
    times = run.n.snapshots
    step = float((times[1] - times[0]).total_seconds() / 3600) if len(times) > 1 and hasattr(times[0], "timestamp") else None
    sites = [_site(run, s) for s in run.sites]
    notes = [*LIMITS]
    if step is not None:
        notes.append(f"The time step is {step:g} h. Shorter peaks of load and output are not seen.")
    return {
        "definition": DEFINITION, "sites": sites, "total": sum(s["total"] for s in sites), "hours": float(steps.sum()), "years": run.years, "stepHours": step,
        "wholeNumbers": run.whole_numbers, "notes": notes,
    }
