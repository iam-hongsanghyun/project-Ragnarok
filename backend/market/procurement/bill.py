"""The result block ``procurement``: what is signed, the bill by line, the own equipment and the total of each site.

Everything is worked out for one modelled year at a time (:func:`_year`). A run of several years also has the sum over them: costs as present value, energy for all years the
periods stand for (:func:`_over_years`).
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

import numpy as np
import pandas as pd

from backend.app.hook_registry.table import use

from . import figures, grid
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
    Offer,
)
from .tariff import TariffRun
from .years import Year

asset_statistic = use("results_engine.asset_statistic")
shedding_names = use("utils.shedding_names")

#: The column whose change :meth:`ProcurementRun.break_even` states.
PRICE_COLUMN = {FIXED: "price", FOLLOWS: "margin", FLOOR: "premium", CAP: "premium", COLLAR: "premium"}
DEFINITION = (
    "All amounts are for the hours the run stands for; yearly amounts are taken for that part of a year, "
    "except a capital_cost of own equipment, which is stated for the hours of the run and counts in full. An offer that is not taken shows the price at which it would be, "
    "from the prices by hour of this run."
)
SEVERAL = (
    " The run has several years: costs are present values, each year with the objective weight of its investment period, and energy is that of all years the periods stand for. "
    "The blocks by year show the costs of one year, not discounted."
)
YEARS = (
    "A period of several years counts as its first year, repeated: prices, tariff lines and targets are those of this year, and a contract that is in force in it counts for the whole period.",
    "Each year pays only for the hours that are modelled of it, as in a run of one year: yearly amounts for that part of a year, monthly ones for that part of a month.",
    "The months are counted through: the months before January of a year are the last ones of the modelled year before it, so a peak of December still counts then.",
)
PRICES_GIVEN = "Prices are taken as given: the purchases of the site do not change them. Where a buyer is large enough to change the price, Market > Procurement > Price loop solves the grid and the site in turns."
PRICES_OF_GRID = "The market price is that of the grid run {run}, in which the site draws what it did in the pass before. Within this run it is taken as given: the plan never counts on lowering the price by drawing less."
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
    "The share of a target is that of all power the site uses: its loads, power that becomes heat or another energy, and the losses of storage. A year is the hours that the run models of it.",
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


#: What the rows of a year hold: money counts in the sum over the years with its present value, energy with the years the period stands for.
_MONEY = ("fixedCost", "energyCost", "deliveryCost", "unusedCost", "resaleIncome", "settlement", "cost", "runningCost")
_ENERGY = ("certificatesMwh", "energyMwh", "resoldMwh", "unusedMwh", "renewableMwh", "quantity", "mwh")


def _hours(run: ProcurementRun, y: Year) -> tuple[np.ndarray, np.ndarray]:
    """Hours of a year for energy and for money."""
    return run.hours * y.at, run.cost_hours * y.at


def _empty(o: Offer, why: str) -> dict[str, Any]:
    return {
        "offer": o.name, "seller": o.seller, "energy": o.energy, "kind": o.kind, "structure": o.structure, "signed": o.signed, "renewable": o.renewable, "mw": 0.0, "maxMw": o.max_mw, "sameCostUpToMw": None,
        "group": o.choose_one, "fixedCost": 0.0, "energyMwh": 0.0, "resoldMwh": 0.0, "unusedMwh": 0.0, "energyCost": 0.0, "deliveryCost": 0.0, "unusedCost": 0.0, "resaleIncome": 0.0, "settlement": 0.0, "cost": 0.0,
        "renewableMwh": 0.0, "start": None, "end": None, "countedFrom": None, "countedTo": None, "inForce": False, "takenAt": None, "takenAtColumn": PRICE_COLUMN[o.structure], "takenAtReason": why,
    }


def _term(run: ProcurementRun, x: OfferRun, y: Year) -> dict[str, Any]:
    """When a contract begins and ends, and the years it counts for; blank where nothing says anything about years."""
    here = any(v is y for v in x.years)
    if not (run.axis.several or x.offer.dated):
        return {"inForce": here}
    return {"start": x.start, "end": x.end, "countedFrom": x.years[0].number, "countedTo": x.years[-1].last, "inForce": here}


def _offer(run: ProcurementRun, site: SiteRun, began: list[OfferRun], y: Year) -> dict[str, Any]:
    """An offer in a year. ``began``: the same offer for each year in which it could begin; the one that is signed counts."""
    x = next((v for v in began if not v.offer.certificate and run.size(v) > 0), began[0])
    o, (hours, cost_hours) = x.offer, _hours(run, y)
    row = {**_empty(o, ""), **_term(run, x, y)}
    if o.certificate:
        bought = run.certificates(x, y)
        why = "It is in force." if o.signed else "It is taken." if run.targets.bought[o.name].any() else "The targets that count certificates are met at less cost without it, or there is none."
        cost = run.certificate_cost(x, y)
        return {**row, "energy": POWER, "maxMwh": o.max_mwh, "certificatesMwh": bought, "energyCost": cost, "cost": cost, "takenAtReason": why}
    size = run.size(x)
    mw = size if row["inForce"] else 0.0
    row |= {"mw": mw, "fixedCost": run.fixed_cost(x, y) * mw, "sameCostUpToMw": o.max_mw if 0 < size < o.max_mw * (1 - 1e-6) and run.size_is_free(x) else None}
    if o.delivered:
        power = run.power(OFFER + x.label)
        for_resale, resale = run.resale_cost(x, y)
        row |= {
            "energyMwh": float(hours @ power), "resoldMwh": float(hours @ run.resold[x.label]) if x.label in run.resold else 0.0, "unusedMwh": float(run.unused[x.label][y.place]) if x.label in run.unused else 0.0,
            "energyCost": float(cost_hours @ (power * x.price)) + for_resale, "deliveryCost": float(cost_hours @ power) * o.delivery_charge, "unusedCost": run.unused_cost(x, y), "resaleIncome": resale,
        }
    else:
        row["settlement"] = run.settlement(x, y) * mw
    row["cost"] = row["energyCost"] + row["deliveryCost"] + row["unusedCost"] + row["settlement"] + row["fixedCost"] - row["resaleIncome"]
    row["renewableMwh"] = row["energyMwh"] if o.renewable and o.energy == POWER else 0.0
    return row | _would_be_taken(run, site, x, size)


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
        out["takenAtReason"] = ("A least power, whole lots, a group of offers, a choice of the year in which an offer begins or tiers with a falling price make this a problem with whole numbers, and that has no prices by hour.")
    else:
        shift = run.break_even(site, x)
        if shift is None:
            out["takenAtReason"] = "Its profile is 0 in every hour of the run."
        else:
            out["takenAt"] = getattr(o, column) + shift
    return out


def _lines(run: ProcurementRun, site: SiteRun, offers: list[dict[str, Any]], y: Year) -> list[dict[str, Any]]:
    """The bill of a year, line by line; what comes in is below 0."""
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
        out += run.tariff_bill(tariff, y)
    if carbon := _carbon(run, site, y):
        add("carbon", site.site.name, "carbon price on gas", None, "", carbon, GAS)
    for t in run.targets.all:
        if t.site is site and t.year is y and t.shortfall:
            add("target", t.target.name, "shortfall", t.shortfall, "MWh", t.shortfall * (t.target.shortfall_price or 0.0))
    for x in (x for x in site.programs if x.year is y):
        row = run.programs.result(x)
        for line, quantity, unit, cost in (("power kept ready", row["mw"], "MW", -row["availablePayment"]), ("energy delivered", row["deliveredMwh"], "MWh", -row["deliveredPayment"]),
                                           ("called and not delivered", row["missedMwh"], "MWh", row["penalty"])):
            if cost:
                add("program", x.program.name, line, quantity, unit, cost)
    if site.export is not None:
        sold, (hours, cost_hours) = run.power(EXPORT + site.site.name), _hours(run, y)
        add("export", site.site.name, "sold", float(hours @ sold), "MWh", 0.0 - float(cost_hours @ (sold * site.export)))
    return out


def _gas(run: ProcurementRun, site: SiteRun) -> list[str]:
    """The generators through which the site buys gas."""
    return [*(OFFER + x.label for x in site.offers if x.offer.delivered and x.offer.energy == GAS), *(TARIFF + t.name for t in run.in_force(site) if t.energy == GAS and t.sells)]


def _carbon(run: ProcurementRun, site: SiteRun, y: Year) -> float:
    """What the carbon price of the run puts on the gas the site buys in a year [currency]."""
    return sum(float(_hours(run, y)[1] @ (run.power(name) * run.carbon_price(name))) for name in _gas(run, site))


def _demand(run: ProcurementRun, site: SiteRun, y: Year) -> list[dict[str, Any]]:
    """The power that is paid by month of a year, for each demand line of the tariff in force."""
    return [{**row, "tariff": tariff.name, "energy": tariff.energy, "peakAt": None if row["peakAt"] is None else str(run.axis.times[row["peakAt"]])}
            for tariff in run.in_force(site) for of in [tariff.in_year(y)] for x in of.part(DEMAND_PART) for row in of.billed(x, run.drawn(tariff).of(x))]


def _bill_of(run: ProcurementRun, tariff: TariffRun, drawn: Any = None) -> list[dict[str, Any]]:
    """The bill of a tariff over the run."""
    return _together([(y, run.tariff_bill(tariff, y, drawn)) for y in run.axis.years], ("line",))


def _tariffs(run: ProcurementRun, site: SiteRun, total: float) -> list[dict[str, Any]]:
    """The tariffs the site could be under: the bill of each and the total of the site with it. ``total``: with the one in force."""
    tried, out = run.compared.get(site.site.name), []
    for t in site.tariffs:
        chosen = run.chosen[site.site.name, t.energy]
        row = {"tariff": t.name, "energy": t.energy, "chosen": t is chosen, "bill": None, "billTotal": None, "total": None, "more": None, "reason": ""}
        if t is chosen:
            bill = _bill_of(run, t)
            row |= {"bill": bill, "billTotal": sum(x["cost"] for x in bill), "total": total, "more": 0.0}
        elif tried and tried[t.name]["cost"] is not None and tried[chosen.name]["cost"] is not None:
            bill, more = _bill_of(run, t, tried[t.name]["drawn"]), tried[t.name]["cost"] - tried[chosen.name]["cost"]
            row |= {"bill": bill, "billTotal": sum(x["cost"] for x in bill), "total": total + more, "more": more}
        elif tried:
            row["reason"] = f"No plan was found with it: the solver said {tried[t.name]['condition']}."
        out.append(row)
    return out


Costs = tuple[pd.DataFrame, pd.DataFrame]


def _costs_by_year(run: ProcurementRun) -> Costs:
    """``(fixed, running)`` cost of own equipment as PyPSA states them, by (component, name) and modelled year, not discounted [currency]."""
    n, parts = run.n, tuple(_LISTS)
    weights = n.investment_period_weightings["objective"].copy() if run.axis.several else None
    try:
        if weights is not None:
            n.investment_period_weightings["objective"] = 1.0  # the statistics multiply by it
        capex, fom, opex = (asset_statistic(n, name, parts) for name in ("capex", "fom", "opex"))
    finally:
        if weights is not None:
            n.investment_period_weightings["objective"] = weights
    return capex.add(fom, fill_value=0.0) if not fom.empty and not capex.empty else capex if fom.empty else fom, opex


def _cost(frame: pd.DataFrame, run: ProcurementRun, y: Year, component: str, name: str) -> float:
    column = y.number if run.axis.several else 0
    found = frame.at[(component, name), column] if (component, name) in frame.index and column in frame.columns else 0.0
    return 0.0 if pd.isna(found) else float(found)


def _equipment(run: ProcurementRun, site: SiteRun, y: Year, costs: Costs) -> list[dict[str, Any]]:
    """What stands on the buses of the site in a year: its size and what it costs."""
    n, (fixed, running) = run.n, costs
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
            if not row.get("active", True):
                continue
            chosen = bool(row[f"{size}_extendable"])
            free = chosen and float(row[f"{size}_opt"]) > 1e-6 and not _held_open(n, component, str(name)) and run.cost_of_size(component, str(name)) == 0
            stands, hours = run.stands(component, str(name)), _hours(run, y)
            invest = _cost(fixed, run, y, component, str(name))
            run_cost = _cost(running, run, y, component, str(name)) + (float(hours[1] @ (run.power(str(name)) * run.carbon_price(str(name)))) if component == "Generator" else 0.0)
            years = [v for v in run.axis.years if stands[v.at].any()] if run.axis.several else []
            here = float(bool(stands[y.at].any()))
            out.append({
                "component": component, "name": str(name), "carrier": str(row.get("carrier") or ""), "chosen": chosen, "size": here * (float(row[f"{size}_opt"]) if chosen else float(row[size])),
                "before": float(row[size]), "unit": "MWh" if component == "Store" else "MW", "fixedCost": invest, "runningCost": run_cost, "cost": invest + run_cost,
                "sameCostAbove": free, "sameCostUpTo": most if free and np.isfinite(most := float(row[f"{size}_max"])) else None,
                "energyMwh": _energy(run, component, str(name), hours[0]), "standsFrom": years[0].number if years else None, "standsTo": years[-1].last if years else None,
            })
    return out


def _held_open(n: Any, component: str, name: str) -> bool:
    """Whether its size sets a least output or a least content, so that a larger one is not free."""
    column = "e_min_pu" if component == "Store" else "p_min_pu"
    return component != "StorageUnit" and bool((n.get_switchable_as_dense(component, column)[name] > 0).any())


def _energy(run: ProcurementRun, component: str, name: str, hours: np.ndarray) -> float:
    """What it gave in these hours [MWh]; storage: what it discharged."""
    n = run.n
    frame = {"Generator": n.generators_t.p, "StorageUnit": n.storage_units_t.p, "Store": n.stores_t.p}.get(component)
    if frame is None:
        frame, sign = n.links_t.p1, -1.0
    else:
        sign = 1.0
    return float(hours @ np.maximum(sign * frame[name].to_numpy(dtype=float), 0.0)) if name in frame.columns else 0.0


def _year(run: ProcurementRun, site: SiteRun, y: Year, costs: Costs) -> dict[str, Any]:
    """A site in one modelled year; costs of that year, not discounted."""
    n, buses, (hours, _) = run.n, run.power_buses(site), _hours(run, y)
    offers = [_offer(run, site, xs, y) for xs in run.cohorts(site)] + [_empty(x.offer, x.reason) for x in site.absent]
    lines, equipment = _lines(run, site, offers, y), _equipment(run, site, y, costs)
    demand = float(hours @ load(n, buses))
    shed = [g for g in shedding_names(n.generators) if n.generators.at[g, "bus"] in buses and g in n.generators_t.p.columns]
    unserved = float(hours @ n.generators_t.p[shed].sum(axis=1).to_numpy(dtype=float)) if shed else 0.0
    bill, own = sum(x["cost"] for x in lines), sum(x["cost"] for x in equipment)
    bought, gas = (sum(x["energyMwh"] for x in offers if x["energy"] == e) + sum(float(hours @ run.power(TARIFF + t.name)) for t in site.sold(e)) for e in ENERGIES)
    notes = []
    if unserved <= 1e-6 * max(demand, 1.0):
        unserved = 0.0  # the rounding of the solver
    else:
        notes.append(f"{unserved:,.1f} MWh of the load are not served. Their cost is not part of this bill.")
    if standing := [x["name"] for x in equipment if not x["chosen"] and x["fixedCost"]]:
        notes.append(f"Counted in the total, and no part of the choice, for it stands already: {', '.join(standing)}.")
    targets = [run.targets.result(t) for t in run.targets.all if t.site is site and t.year is y]
    if site.targets and (unsaid := [x["name"] for x in equipment if x["component"] == "Generator" and site.renewable.get(("generators", x["name"])) is None]):
        notes.append(f"Not counted in a target, for neither the row nor its carrier says whether it is renewable (column renewable, yes or no): {', '.join(unsaid)}.")
    others = run.buses(site) - buses
    heat = [{"carrier": str(c), "mwh": mwh} for c in dict.fromkeys(n.buses.at[b, "carrier"] for b in sorted(others))
            if (mwh := float(hours @ load(n, {b for b in others if n.buses.at[b, "carrier"] == c})))]
    in_force = {t.energy: t.name for t in run.in_force(site)}
    return {
        "otherDemand": heat, "gasMwh": gas, "gasTariff": in_force.get(GAS, ""), "bills": {e: sum(x["cost"] for x in lines if x["energy"] == e) for e in ENERGIES}, "emissions": _emissions(run, site, y),
        "site": site.site.name, "targets": targets, "programs": [run.programs.result(x) for x in site.programs if x.year is y], "meter": site.site.meter, "demandMwh": demand, "peakMw": _peak(run, site, y), "boughtMwh": bought, "renewableMwh": sum(x["renewableMwh"] for x in offers), "unservedMwh": unserved,
        "offers": offers, "bill": lines, "billTotal": bill, "equipment": equipment, "equipmentTotal": own, "total": bill + own,
        "tariff": in_force.get(POWER, ""), "demand": _demand(run, site, y), "averageCost": (bill + own) / demand if demand > 0 and not site.site.gas_bus else None, "notes": notes,
    }


def _peak(run: ProcurementRun, site: SiteRun, y: Year) -> float:
    """The highest power through the meter in a year [MW]: what offers deliver and what is bought under the tariff, without what is sold on."""
    names = [*(OFFER + x.label for x in site.offers if x.offer.delivered and x.offer.energy == POWER), *(TARIFF + t.name for t in site.sold(POWER))]
    return float(np.max(sum((run.power(g) for g in names), np.zeros(len(run.hours)))[y.at], initial=0.0))


def _together(by_year: list[tuple[Year, list[dict[str, Any]]]], keys: tuple[str, ...]) -> list[dict[str, Any]]:
    """Rows of several years as one each: money as present value, energy for all years of the periods, the size that is there. Rows are the same when their ``keys`` are."""
    if len(by_year) == 1:
        return by_year[0][1]
    out: dict[tuple[Any, ...], dict[str, Any]] = {}
    for y, rows in by_year:
        for row in rows:
            key = tuple(row[k] for k in keys)
            if key not in out:
                out[key] = {**row, **{k: None if row[k] is None else 0.0 for k in (*_MONEY, *_ENERGY) if k in row}}
            found = out[key]
            for names, weight in ((_MONEY, y.weight), (_ENERGY, y.stands)):
                for k in names:
                    if row.get(k) is not None:
                        found[k] = (found[k] or 0.0) + weight * row[k]
            for k in ("mw", "size"):
                if row.get(k) is not None:
                    found[k] = max(found[k] or 0.0, row[k])
            found |= {"inForce": found["inForce"] or row["inForce"]} if "inForce" in row else {}
    return list(out.values())


def _over_years(run: ProcurementRun, site: SiteRun, by_year: list[tuple[Year, dict[str, Any]]]) -> dict[str, Any]:
    """The sum of the years of a site."""
    def all_of(key: str) -> list[dict[str, Any]]:
        return [{"year": y.number, **row} for y, block in by_year for row in block[key]]

    def present(of: Callable[[dict[str, Any]], float]) -> float:
        return sum(y.weight * of(block) for y, block in by_year)

    def over_all(of: Callable[[dict[str, Any]], float]) -> float:
        return sum(y.stands * of(block) for y, block in by_year)

    first = by_year[0][1]
    lines = _together([(y, b["bill"]) for y, b in by_year], ("source", "energy", "name", "line", "note"))
    said: dict[str, list[str]] = {}
    for y, block in by_year:
        for note in block["notes"]:
            said.setdefault(note, []).append(str(y.number))
    weighed = present(lambda b: b["demandMwh"])
    tonnes = [b["emissions"]["tonnes"] for _, b in by_year if b["emissions"]]
    return {
        **first, "otherDemand": _together([(y, b["otherDemand"]) for y, b in by_year], ("carrier",)), "bills": {e: present(lambda b, e=e: b["bills"][e]) for e in ENERGIES},
        **{k: over_all(lambda b, k=k: b[k]) for k in ("gasMwh", "demandMwh", "boughtMwh", "renewableMwh", "unservedMwh")}, **{k: present(lambda b, k=k: b[k]) for k in ("billTotal", "equipmentTotal", "total")},
        "emissions": first["emissions"] and {"tonnes": None if None in tonnes else over_all(lambda b: b["emissions"]["tonnes"]), "missing": list(dict.fromkeys(c for _, b in by_year for c in b["emissions"]["missing"]))},
        "offers": _together([(y, b["offers"]) for y, b in by_year], ("offer",)), "bill": lines, "equipment": _together([(y, b["equipment"]) for y, b in by_year], ("component", "name")),
        "targets": all_of("targets"), "programs": all_of("programs"), "demand": all_of("demand"), "averageCost": present(lambda b: b["total"]) / weighed if weighed > 0 and not site.site.gas_bus else None,
        "peakMw": max(b["peakMw"] for _, b in by_year), "undiscounted": over_all(lambda b: b["total"]), "notes": [note if len(years) == len(by_year) else f"{', '.join(years)}: {note}" for note, years in said.items()] + _terms(run, site),
        "years": [{"year": y.number, "to": y.last, "weight": y.weight, "stands": y.stands, "share": y.share,
                   **{k: block[k] for k in ("offers", "bill", "billTotal", "equipment", "equipmentTotal", "total", "demandMwh", "boughtMwh", "gasMwh", "renewableMwh", "unservedMwh", "targets")}} for y, block in by_year],
    }


def _terms(run: ProcurementRun, site: SiteRun) -> list[str]:
    """Where the years a contract counts for are not those of its term."""
    out = []
    for xs in run.cohorts(site):
        x = next((v for v in xs if v.offer.certificate or run.size(v) > 0), None)
        if x is None or x.start is None:
            continue
        first, last = x.years[0].number, x.years[-1].last
        if x.start > run.axis.numbers[0] and first != x.start:
            out.append(f"{x.offer.name} begins in {x.start}, inside an investment period, and counts from {first}, the next one that begins.")
        if x.end is not None and last > x.end:
            out.append(f"{x.offer.name} ends after {x.end:g}, inside an investment period, and counts to the end of it, {last}.")
    return out


def _site(run: ProcurementRun, site: SiteRun) -> dict[str, Any]:
    costs = _costs_by_year(run)
    by_year = [(y, _year(run, site, y, costs)) for y in run.axis.years]
    found = {**by_year[0][1], "undiscounted": by_year[0][1]["total"], "years": []} if not run.axis.several else _over_years(run, site, by_year)
    return {**found, "tariffs": _tariffs(run, site, found["total"])}


def _emissions(run: ProcurementRun, site: SiteRun, y: Year) -> dict[str, Any] | None:
    """CO2 of what the site buys and burns [t], from ``co2_emissions`` of the carriers sheet: gas and power bought, and own generators. For a site without gas only where every factor is stated.

    ``tonnes`` is ``None`` while a carrier that matters has no factor; ``missing`` names it. Offers and equipment that are renewable count as 0.
    """
    if not site.site.gas_bus and not site.co2:
        return None
    n, (hours, _) = run.n, _hours(run, y)
    bought = {n.buses.at[site.site.gas_bus, "carrier"]: sum(float(hours @ run.power(g)) for g in _gas(run, site))} if site.site.gas_bus else {}
    power = [*(OFFER + x.label for x in site.offers if x.offer.delivered and x.offer.energy == POWER and not x.offer.renewable), *(TARIFF + t.name for t in run.in_force(site) if t.energy == POWER)]
    meter = n.buses.at[site.site.meter, "carrier"] or "AC"
    bought[meter] = sum(float(hours @ run.power(g)) for g in power)
    for g in run.own_generators(site):
        if not site.renewable.get(("generators", g)):
            row = n.generators.loc[g]
            bought[row["carrier"]] = bought.get(row["carrier"], 0.0) + float(hours @ run.power(g)) / (float(row["efficiency"]) or 1.0)
    missing = [str(c) for c in bought if str(c) not in site.co2]
    if missing and not site.site.gas_bus:
        return None  # a site without gas is not asked for factors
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
    times = run.axis.times
    step = float((times[1] - times[0]).total_seconds() / 3600) if len(times) > 1 and hasattr(times[0], "timestamp") else None
    sites = [{**_site(run, s), "compared": _change(run, s)} for s in run.sites]
    lines = [x for t in run.chosen.values() for x in t.part(DEMAND_PART)]
    notes = [f"The demand charge {', '.join(f'{x.tariff} {x.name}' for x in lines if x.demand_of == of)} {said}" for of, said in DEMAND_COUNTS.items() if any(x.demand_of == of for x in lines)]
    notes += [*(DEMAND if lines else (NO_DEMAND_CHARGE,)), PRICES_OF_GRID.format(run=run.grid[0]) if run.grid else PRICES_GIVEN]
    tiered = [t for s in run.sites for t in s.tariffs if t.tiered]
    if tiered:
        notes.append(FALLING if any(t.falling() for t in tiered) else RISING)
    if any(x.demand_basis == LAST_MONTHS for x in lines):
        notes.append(AFTER_THE_RUN)
    if any(x.demand_basis == CONTRACTED for x in lines):
        notes.append("The contracted power is chosen by the run: the lowest that no hour of the year exceeds.")
    if any(x["sameCostUpToMw"] for s in sites for x in s["offers"]) or any(x["sameCostAbove"] for s in sites for x in s["equipment"]):
        notes.append(LEAST[0])
    if unpaid := list(dict.fromkeys(x.program.name for _, x in run.programs.all if x.payment == 0 and run.programs.promised(x) > 0)):
        notes.append(LEAST[1].format(names=", ".join(unpaid)))
    notes += [f"The target {t.name} is for {t.year} and does not count in this run, which models {run.axis.said()}." for s in run.sites for t in s.other_targets]
    notes += [f"{t.name} {x.name} holds {x.years_said()} and does not count in this run, which models {run.axis.said()}." for s in run.sites for t in s.tariffs for x in t.idle]
    if run.off:
        notes.append(f"Left out, for active is no: {', '.join(run.off)}.")
    if run.axis.several:
        notes += [*YEARS[:2], *(YEARS[2:] if any(x.demand_basis == LAST_MONTHS for x in lines) else ())]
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
    block = {
        "definition": DEFINITION + (SEVERAL if run.axis.several else ""), "sites": sites, "total": sum(s["total"] for s in sites), "undiscounted": sum(s["undiscounted"] for s in sites),
        "periods": [{"year": y.number, "to": y.last, "weight": y.weight, "stands": y.stands} for y in run.axis.years] if run.axis.several else [],
        "hours": float(steps.sum()), "years": sum(y.share for y in run.axis.years), "stepHours": step,
        "wholeNumbers": run.whole_numbers, "notes": notes, "risk": run.risk_found,
    }
    if run.grid:
        block["market"] = grid.market(run, *run.grid)
        block["notes"] = [*notes, *block["market"].pop("notes")]
    return {**block, "table": figures.table(block)}
