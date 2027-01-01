"""The result block ``procurement``: what is signed, the bill by line, the own equipment and the total of each site."""
from __future__ import annotations

from typing import Any

import numpy as np

from backend.app.hook_registry.table import use

from .flows import load
from .resolve import OfferRun, SiteRun
from .solve import EXPORT, OFFER, TARIFF, ProcurementRun
from .tables import (
    CAP,
    COLLAR,
    CONTRACTED,
    DEMAND_PART,
    ENERGIES,
    FIXED,
    FLOOR,
    FOLLOWS,
    GAS,
    LAST_MONTHS,
    OF_METER,
    OF_TARIFF,
    POWER,
)

fixed_cost_table = use("results_engine.fixed_cost_table")
fixed_cost_of = use("results_engine.fixed_cost_of")
emission_charges = use("emission_charges.package")
shedding_names = use("utils.shedding_names")

#: The column whose change :meth:`ProcurementRun.break_even` states.
PRICE_COLUMN = {FIXED: "price", FOLLOWS: "margin", FLOOR: "premium", CAP: "premium", COLLAR: "premium"}
DEFINITION = (
    "All amounts are for the hours the run stands for; yearly amounts are taken for that part of a year, "
    "except a capital_cost of own equipment, which is stated for the hours of the run and counts in full. An offer that is not taken shows the price at which it would be, "
    "from the prices by hour of this run."
)
PRICES_GIVEN = "Prices are taken as given: the purchases of the site do not change them."
NO_DEMAND_CHARGE = "No demand charge is entered, so lowering the highest power drawn saves nothing in this run."
DEMAND = (
    "A month that is only partly in the run is charged for that part of a demand charge: "
    "the hours of the run in the month over the hours of the month.",
    "The run knows every hour before it comes, so a battery lowers the highest power by more than it can in operation.",
)
DEMAND_COUNTS = {
    OF_TARIFF: "is taken on the power bought under the tariff; power from an offer does not count (demand_of = tariff).",
    OF_METER: "is taken on all power through the meter, that of the offers included (demand_of = meter).",
}
TARGET_NOTES = (
    "The share of a target is that of all power the site uses: its loads, power that becomes heat or another energy, and the losses of storage. A year is the hours of the run.",
    "Power that is sold is not counted in a target unless counts names sold, and it is taken to be renewable as far as it goes. Output that is not used is not counted either.",
)
TODAY = (
    "The change is against the same site with the equipment that stands today, under the tariffs of the plan and with the same offers, and without a target that must be met. "
    "CO2 is stated only where the carriers sheet has co2_emissions for the gas and for the carrier of the meter (bought power); a renewable offer counts as 0."
)
PROGRAM_NOTES = (
    "Power that is promised to a program is not used in the same hour for the site, and power that is delivered does not lower the bill of the tariff: 1 MW is sold once in an hour.",
    "The run knows the calls that are entered before they come. Storage keeps the energy for one call of call_hours in every hour in which it can be called.",
)
AFTER_THE_RUN = "A peak near the end of the run also raises what is paid in the months after it. That is not in this run."
LEAST = (
    "Where a size costs nothing (an offer without a fixed cost and without take-or-pay, equipment without an investment cost), the run states the least that gives this plan at this cost. "
    "A larger one, up to what is shown, costs the same.",
    "Nothing is paid for power that is kept ready in {names}, so the run states the least promise that earns this much.",
)
COMPARED = ("Each tariff was solved again with the best purchases and equipment under it, not only billed on the same use. So the difference between two totals is what the choice of the tariff is worth.")
RISING = "The price of the tiers rises with the quantity, so they fill in order by themselves and need no whole numbers."
FALLING = "The price of a tier falls with the quantity. To fill the tiers in order the problem has whole numbers, so there are no prices by hour."
_LISTS = {"Generator": "generators", "StorageUnit": "storage_units", "Store": "stores", "Link": "links"}


def _certificate(run: ProcurementRun, x: OfferRun) -> dict[str, Any]:
    o, bought = x.offer, float(run.targets.bought[x.offer.name].sum())
    why = "It is in force." if o.signed else "It is taken." if bought > 0 else "The targets that count certificates are met at less cost without it, or there is none."
    return {
        "offer": o.name, "seller": o.seller, "kind": o.kind, "structure": o.structure, "energy": POWER, "signed": o.signed, "renewable": True, "mw": 0.0, "maxMw": 0.0, "sameCostUpToMw": None, "maxMwh": o.max_mwh, "group": "",
        "certificatesMwh": bought, "fixedCost": 0.0, "energyMwh": 0.0, "resoldMwh": 0.0, "unusedMwh": 0.0, "energyCost": run.certificate_cost(x), "deliveryCost": 0.0, "unusedCost": 0.0,
        "resaleIncome": 0.0, "settlement": 0.0, "cost": run.certificate_cost(x), "renewableMwh": 0.0, "takenAt": None, "takenAtColumn": "price", "takenAtReason": why,
    }


def _offer(run: ProcurementRun, site: SiteRun, x: OfferRun) -> dict[str, Any]:
    if x.offer.certificate:
        return _certificate(run, x)
    o, mw = x.offer, run.size(x)
    row = {"offer": o.name, "seller": o.seller, "energy": o.energy, "kind": o.kind, "structure": o.structure, "signed": o.signed, "renewable": o.renewable, "mw": mw, "maxMw": o.max_mw, "group": o.choose_one,
           "fixedCost": run.years * o.fixed_cost * mw, "sameCostUpToMw": o.max_mw if 0 < mw < o.max_mw * (1 - 1e-6) and run.size_is_free(x) else None}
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
    row["renewableMwh"] = row["energyMwh"] if o.renewable and o.energy == POWER else 0.0
    return row | _would_be_taken(run, site, x, mw)


def _would_be_taken(run: ProcurementRun, site: SiteRun, x: OfferRun, mw: float) -> dict[str, Any]:
    o, column = x.offer, PRICE_COLUMN[x.offer.structure]
    out: dict[str, Any] = {"takenAt": None, "takenAtColumn": column, "takenAtReason": None}
    if o.signed:
        out["takenAtReason"] = "It is in force."
    elif mw > 0:
        out["takenAtReason"] = "It is taken."
    elif other := next((y.offer.name for s in run.sites for y in s.offers if o.choose_one and y.offer.choose_one == o.choose_one and run.size(y) > 0), None):
        out["takenAtReason"] = f"{other} of the same group ({o.choose_one}) is signed, and the plan with it costs least."
    elif run.whole_numbers:
        out["takenAtReason"] = ("A least power, whole lots, a group of offers or tiers with a falling price make this a problem with whole numbers, and that has no prices by hour.")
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

    def add(source: str, name: str, line: str, quantity: float | None, unit: str, cost: float, energy: str = POWER) -> None:
        out.append({"source": source, "energy": energy, "name": name, "line": line, "quantity": quantity, "unit": unit, "cost": cost, "note": ""})

    for row in offers:
        name = row["offer"]
        if row.get("certificatesMwh"):
            add("offer", name, "certificates", row["certificatesMwh"], "MWh", row["cost"])
        if row["mw"] <= 0:
            continue
        if row["energyMwh"] or row["resoldMwh"]:
            add("offer", name, "energy", row["energyMwh"] + row["resoldMwh"], "MWh", row["energyCost"], row["energy"])
        for line, quantity, unit, cost in (
            ("delivery charge", row["energyMwh"], "MWh", row["deliveryCost"]), ("paid and not taken", row["unusedMwh"], "MWh", row["unusedCost"]),
            ("output sold on", row["resoldMwh"], "MWh", -row["resaleIncome"]), ("settlement", None, "", row["settlement"]), ("fixed cost", row["mw"], "MW", row["fixedCost"]),
        ):
            if cost:
                add("offer", name, line, quantity, unit, cost, row["energy"])
    for tariff in run.in_force(site):
        out += run.tariff_bill(tariff)
    if carbon := _carbon(run, site):
        add("carbon", site.site.name, "carbon price on gas", None, "", carbon, GAS)
    for t in run.targets.all:
        if t.site is site and t.shortfall:
            add("target", t.target.name, "shortfall", t.shortfall, "MWh", t.shortfall * (t.target.shortfall_price or 0.0))
    for x in site.programs:
        row = run.programs.result(x)
        for line, quantity, unit, cost in (("power kept ready", row["mw"], "MW", -row["availablePayment"]), ("energy delivered", row["deliveredMwh"], "MWh", -row["deliveredPayment"]),
                                           ("called and not delivered", row["missedMwh"], "MWh", row["penalty"])):
            if cost:
                add("program", x.program.name, line, quantity, unit, cost)
    if site.export is not None:
        sold = run.power(EXPORT + site.site.name)
        add("export", site.site.name, "sold", float(run.hours @ sold), "MWh", 0.0 - float(run.cost_hours @ (sold * site.export)))
    return out


def _gas(run: ProcurementRun, site: SiteRun) -> list[str]:
    """The generators through which the site buys gas."""
    return [*(OFFER + x.offer.name for x in site.offers if x.offer.delivered and x.offer.energy == GAS), *(TARIFF + t.name for t in run.in_force(site) if t.energy == GAS and t.sells)]


def _carbon(run: ProcurementRun, site: SiteRun) -> float:
    """What the carbon price of the run puts on the gas the site buys [currency]."""
    return sum(float(run.cost_hours @ (run.power(name) * run.carbon_price(name))) for name in _gas(run, site))


def _demand(run: ProcurementRun, site: SiteRun) -> list[dict[str, Any]]:
    """The power that is paid by month, for each demand line of the tariff in force."""
    times = run.n.snapshots
    return [{**row, "tariff": tariff.name, "energy": tariff.energy, "peakAt": None if row["peakAt"] is None else str(times[row["peakAt"]])} for tariff in run.in_force(site) for x in tariff.part(DEMAND_PART) for row in tariff.billed(x, run.drawn(tariff).of(x))]


def _tariffs(run: ProcurementRun, site: SiteRun, total: float) -> list[dict[str, Any]]:
    """The tariffs the site could be under: the bill of each and the total of the site with it. ``total``: with the one in force."""
    tried, out = run.compared.get(site.site.name), []
    for t in site.tariffs:
        chosen = run.chosen[site.site.name, t.energy]
        row = {"tariff": t.name, "energy": t.energy, "chosen": t is chosen, "bill": None, "billTotal": None, "total": None, "more": None, "reason": ""}
        if t is chosen:
            bill = run.tariff_bill(t)
            row |= {"bill": bill, "billTotal": sum(x["cost"] for x in bill), "total": total, "more": 0.0}
        elif tried and tried[t.name]["cost"] is not None and tried[chosen.name]["cost"] is not None:
            bill, more = run.tariff_bill(t, tried[t.name]["drawn"]), tried[t.name]["cost"] - tried[chosen.name]["cost"]
            row |= {"bill": bill, "billTotal": sum(x["cost"] for x in bill), "total": total + more, "more": more}
        elif tried:
            row["reason"] = f"No plan was found with it: the solver said {tried[t.name]['condition']}."
        out.append(row)
    return out


def _equipment(run: ProcurementRun, site: SiteRun) -> list[dict[str, Any]]:
    """What stands on the buses of the site: its size and what it costs in the run."""
    n, fixed = run.n, fixed_cost_table(run.n)
    running = n.statistics.opex(groupby=False)
    carbon = emission_charges.carbon_cost_by_generator(n, emission_charges.plan_of(n))
    buses = run.buses(site)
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
            free = chosen and float(row[f"{size}_opt"]) > 1e-6 and not _held_open(n, component, str(name)) and run.cost_of_size(component, str(name)) == 0
            costs = fixed_cost_of(fixed, component, name)
            invest = costs["capex_horizon"] + costs["fom_horizon"]
            run_cost = float(running.get((component, name), 0.0)) + (float(carbon.get(name, 0.0)) if component == "Generator" else 0.0)
            out.append({
                "component": component, "name": str(name), "carrier": str(row.get("carrier") or ""), "chosen": chosen, "size": float(row[f"{size}_opt"]) if chosen else float(row[size]),
                "before": float(row[size]), "unit": "MWh" if component == "Store" else "MW", "fixedCost": invest, "runningCost": run_cost, "cost": invest + run_cost,
                "sameCostAbove": free, "sameCostUpTo": most if free and np.isfinite(most := float(row[f"{size}_max"])) else None,
                "energyMwh": _energy(run, component, str(name)),
            })
    return out


def _held_open(n: Any, component: str, name: str) -> bool:
    """Whether its size sets a least output or a least content, so that a larger one is not free."""
    column = "e_min_pu" if component == "Store" else "p_min_pu"
    return component != "StorageUnit" and bool((n.get_switchable_as_dense(component, column)[name] > 0).any())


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
    n, buses = run.n, run.power_buses(site)
    offers = [_offer(run, site, x) for x in site.offers]
    lines, equipment = _lines(run, site, offers), _equipment(run, site)
    demand = float(run.hours @ load(n, buses))
    shed = [g for g in shedding_names(n.generators) if n.generators.at[g, "bus"] in buses and g in n.generators_t.p.columns]
    unserved = float(run.hours @ n.generators_t.p[shed].sum(axis=1).to_numpy(dtype=float)) if shed else 0.0
    bill, own = sum(x["cost"] for x in lines), sum(x["cost"] for x in equipment)
    bought, gas = (sum(x["energyMwh"] for x in offers if x["energy"] == e) + sum(float(run.hours @ run.power(TARIFF + t.name)) for t in site.sold(e)) for e in ENERGIES)
    notes = []
    if unserved > 1e-6 * max(demand, 1.0):
        notes.append(f"{unserved:,.1f} MWh of the load are not served. Their cost is not part of this bill.")
    if standing := [x["name"] for x in equipment if not x["chosen"] and x["fixedCost"]]:
        notes.append(f"Counted in the total, and no part of the choice, for it stands already: {', '.join(standing)}.")
    targets = [run.targets.result(t) for t in run.targets.all if t.site is site]
    if site.targets and (unsaid := [x["name"] for x in equipment if x["component"] == "Generator" and site.renewable.get(("generators", x["name"])) is None]):
        notes.append(f"Not counted in a target, for neither the row nor its carrier says whether it is renewable (column renewable, yes or no): {', '.join(unsaid)}.")
    others = run.buses(site) - buses
    heat = [{"carrier": str(c), "mwh": mwh} for c in dict.fromkeys(n.buses.at[b, "carrier"] for b in sorted(others))
            if (mwh := float(run.hours @ load(n, {b for b in others if n.buses.at[b, "carrier"] == c})))]
    in_force = {t.energy: t.name for t in run.in_force(site)}
    return {
        "otherDemand": heat, "gasMwh": gas, "gasTariff": in_force.get(GAS, ""), "bills": {e: sum(x["cost"] for x in lines if x["energy"] == e) for e in ENERGIES}, "emissions": _emissions(run, site),
        "site": site.site.name, "targets": targets, "programs": [run.programs.result(x) for x in site.programs], "meter": site.site.meter, "demandMwh": demand, "boughtMwh": bought, "renewableMwh": sum(x["renewableMwh"] for x in offers), "unservedMwh": unserved,
        "offers": offers, "bill": lines, "billTotal": bill, "equipment": equipment, "equipmentTotal": own, "total": bill + own,
        "tariff": in_force.get(POWER, ""), "tariffs": _tariffs(run, site, bill + own), "demand": _demand(run, site),
        "averageCost": (bill + own) / demand if demand > 0 and not site.site.gas_bus else None, "notes": notes,
    }


def _emissions(run: ProcurementRun, site: SiteRun) -> dict[str, Any] | None:
    """CO2 of what the site buys and burns [t], from ``co2_emissions`` of the carriers sheet: gas and power bought, and own generators. Only for a site with gas.

    ``tonnes`` is ``None`` while a carrier that matters has no factor; ``missing`` names it. Offers and equipment that are renewable count as 0.
    """
    if not site.site.gas_bus:
        return None
    n = run.n
    bought = {n.buses.at[site.site.gas_bus, "carrier"]: sum(float(run.hours @ run.power(g)) for g in _gas(run, site))}
    power = [*(OFFER + x.offer.name for x in site.offers if x.offer.delivered and x.offer.energy == POWER and not x.offer.renewable), *(TARIFF + t.name for t in run.in_force(site) if t.energy == POWER)]
    meter = n.buses.at[site.site.meter, "carrier"] or "AC"
    bought[meter] = sum(float(run.hours @ run.power(g)) for g in power)
    for g in run.own_generators(site):
        if not site.renewable.get(("generators", g)):
            row = n.generators.loc[g]
            bought[row["carrier"]] = bought.get(row["carrier"], 0.0) + float(run.hours @ run.power(g)) / (float(row["efficiency"]) or 1.0)
    missing = [str(c) for c in bought if str(c) not in site.co2]
    return {"tonnes": None if missing else sum(mwh * site.co2[str(c)] for c, mwh in bought.items()), "missing": missing}


def summary(run: ProcurementRun, site: SiteRun) -> dict[str, Any]:
    """The figures of a solution that are compared with another one of the same site."""
    found = _site(run, site)
    return {"powerMwh": found["boughtMwh"], "gasMwh": found["gasMwh"], "powerBill": found["bills"][POWER], "gasBill": found["bills"][GAS], "equipment": found["equipmentTotal"], "total": found["total"],
            "tonnes": (found["emissions"] or {}).get("tonnes")}


def _change(run: ProcurementRun, site: SiteRun) -> dict[str, Any] | None:
    """What the plan changes against the equipment of today; ``None`` where that is not compared."""
    today = run.today.get(site.site.name)
    if today is None or "reason" in today:
        return None if today is None else {"reason": today["reason"]}
    plan = summary(run, site)
    return {"today": today, "plan": plan, "change": {k: None if plan[k] is None or today[k] is None else plan[k] - today[k] for k in plan}, "reason": ""}


def results(run: ProcurementRun) -> dict[str, Any]:
    """The result block. Costs in the currency of the project, energy in MWh."""
    steps = run.n.snapshot_weightings["generators"]
    times = run.n.snapshots
    step = float((times[1] - times[0]).total_seconds() / 3600) if len(times) > 1 and hasattr(times[0], "timestamp") else None
    sites = [{**_site(run, s), "compared": _change(run, s)} for s in run.sites]
    lines = [x for t in run.chosen.values() for x in t.part(DEMAND_PART)]
    notes = [f"The demand charge {', '.join(f'{x.tariff} {x.name}' for x in lines if x.demand_of == of)} {said}" for of, said in DEMAND_COUNTS.items() if any(x.demand_of == of for x in lines)]
    notes += [*(DEMAND if lines else (NO_DEMAND_CHARGE,)), PRICES_GIVEN]
    tiered = [t for s in run.sites for t in s.tariffs if t.stacks()]
    if tiered:
        notes.append(FALLING if any(t.falling() for t in tiered) else RISING)
    if any(x.demand_basis == LAST_MONTHS for x in lines):
        notes.append(AFTER_THE_RUN)
    if any(x.demand_basis == CONTRACTED for x in lines):
        notes.append("The contracted power is chosen by the run: the lowest that no hour exceeds.")
    if any(x["sameCostUpToMw"] for s in sites for x in s["offers"]) or any(x["sameCostAbove"] for s in sites for x in s["equipment"]):
        notes.append(LEAST[0])
    if unpaid := [x.program.name for _, x in run.programs.all if x.payment == 0 and run.programs.promised(x) > 0]:
        notes.append(LEAST[1].format(names=", ".join(unpaid)))
    if run.targets.all:
        notes += TARGET_NOTES
    if run.programs.all:
        notes += PROGRAM_NOTES
    if any("reason" not in x for x in run.today.values()):
        notes.append(TODAY)
    if run.compared:
        notes.append(COMPARED)
    if len(run.compared) > 1:
        notes.append("The tariffs of each site were compared with the other sites on their first tariff.")
    if step is not None:
        notes.append(f"The time step is {step:g} h. Shorter peaks of load and output are not seen.")
    return {
        "definition": DEFINITION, "sites": sites, "total": sum(s["total"] for s in sites), "hours": float(steps.sum()), "years": run.years, "stepHours": step,
        "wholeNumbers": run.whole_numbers, "notes": notes,
    }
