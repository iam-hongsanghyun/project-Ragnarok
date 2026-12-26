"""Results of the pollutant rules: per pollutant the emission, its cost, the limits with their shadow price, and what is not counted."""
from __future__ import annotations

from collections import defaultdict
from typing import Any

import pandas as pd

from backend.app.hook_registry.table import use as from_table

from . import limits

emission_charges = from_table("emission_charges.package")
pollutants = from_table("emission_charges.pollutants")
accounting_weights = from_table("emission_charges.accounting_weights")
primary_energy_emissions = from_table("emission_charges.accounting_primary_energy_emissions")
shedding_names = from_table("utils.shedding_names")

CO2 = "CO2"
DEFINITION = (
    "Emission (t) = sum over the snapshots of weight (h) x output (MW) x rate (t per MWh of electricity), in a run over investment periods times the "
    "years of each period. Generators only: links, storage units and stores are not counted for pollutants other than CO2, so state the factor at the "
    "generator that supplies the fuel. A generator without a factor is listed as not counted; its emission is unknown, not 0. Cost in the money of "
    "the objective. Shadow price: what one more tonne of the limit would save (currency per t); empty when the run has none, for example with unit "
    "commitment or when it is read back from stored outputs."
)


def _tonnes(network: Any, rate: pd.DataFrame) -> pd.Series:
    if rate.empty:
        return pd.Series(dtype=float)
    hours, years = accounting_weights(network)
    power = network.generators_t.p.reindex(index=network.snapshots, columns=rate.columns).fillna(0.0)
    return (power * rate).mul(hours * years, axis=0).sum(axis=0)


def _energy(network: Any) -> pd.Series:
    hours, years = accounting_weights(network)
    return network.generators_t.p.reindex(index=network.snapshots).mul(hours * years, axis=0).sum(axis=0)


def _entry(network: Any, name: str, tonnes: pd.Series, cost: pd.Series, removed: pd.Series, **more: Any) -> dict[str, Any]:
    gens, energy = network.generators, _energy(network)
    units, carriers = [], defaultdict(lambda: {"tonnes": 0.0, "removed": 0.0, "cost": 0.0, "energyMwh": 0.0})
    for g in tonnes.index:
        carrier = str(gens.at[g, "carrier"])
        one = {"tonnes": float(tonnes[g]), "removed": float(removed.get(g, 0.0)), "cost": float(cost.get(g, 0.0)), "energyMwh": float(energy.get(g, 0.0))}
        units.append({"name": str(g), "carrier": carrier, "bus": str(gens.at[g, "bus"]), **one,
                      "kgPerMwh": one["tonnes"] / one["energyMwh"] * 1000.0 if one["energyMwh"] > 0 else None})
        for k, v in one.items():
            carriers[carrier][k] += v
    units.sort(key=lambda r: -r["tonnes"])
    return {
        "name": name, "tonnes": float(tonnes.sum()), "removed": float(removed.sum()), "cost": float(cost.sum()), "byGenerator": units,
        "byCarrier": sorted(({"carrier": c, **v} for c, v in carriers.items()), key=lambda r: -r["tonnes"]), **more,
    }


def _co2_limits(network: Any, state: dict[str, Any], prices: limits.LimitPrices | None, factors: dict[str, float]) -> list[dict[str, Any]]:
    """CO2 limits of the run: PyPSA's own ``primary_energy`` rows, and those a rolling run tracks as budgets."""
    out = limits.rows(network, state, prices, None)
    gc = network.global_constraints
    own = gc[(gc["type"] == "primary_energy") & (gc["carrier_attribute"] == "co2_emissions") & (gc["sense"] != ">=")] if len(gc) else gc
    if not len(own):
        return out
    pe, (hours, years) = primary_energy_emissions(network, factors), accounting_weights(network)
    for name, r in own.iterrows():
        period = pd.to_numeric(r.get("investment_period"), errors="coerce")
        year = None if pd.isna(period) else int(period)
        use = pe.total
        if year is not None:
            inside = network.snapshots.get_level_values(0) == year
            use = float(pe.generator_rate_tph.mul(hours * years, axis=0)[inside].to_numpy().sum())
        solved = bool(getattr(network, "is_solved", False)) and prices is not None and prices.has_duals
        from backend.app.utils.date_text import iso_text

        windows = [{"start": iso_text(network.snapshots[0]), "end": iso_text(network.snapshots[-1]), "price": -float(r.get("mu", 0.0))}] if solved else []
        out.append(limits.row(str(name), year, float(r["constant"]), use, windows))
    return out


def build(network: Any, factors: dict[str, float], state: dict[str, Any], prices: limits.LimitPrices | None) -> dict[str, Any] | None:
    """The result block ``pollutants``; ``None`` without pollutant rules. ``factors``: carrier -> tCO2 per MWh of fuel. CO2 comes first."""
    plan = pollutants.plan_of(network)
    if plan is None:
        return None
    gens = network.generators
    shed = set(shedding_names(gens))
    costs = emission_charges.pollutant_costs(network)
    nothing = pd.Series(dtype=float)
    pe = primary_energy_emissions(network, factors)
    entries = [_entry(network, CO2, pe.generators.drop(index=[g for g in pe.generators.index if g in shed]), emission_charges.carbon_cost_by_generator(network),
                      nothing, limits=_co2_limits(network, state, prices, factors), notCounted=None)]
    entries[0]["tonnes"] = pe.total  # storage and stores included, as in the CO2 constraint
    for p in plan["pollutants"]:
        rate = pollutants.rate_frame(network, p)
        tonnes = _tonnes(network, rate)
        known = [g for g in gens.index if g in p["fuel"] or g in p["electric"]]
        entries.append(_entry(
            network, p["name"], tonnes.reindex(known).fillna(0.0), costs.get(p["name"], nothing),
            _tonnes(network, pollutants.rate_frame(network, p, part="removed")), limits=limits.rows(network, state, prices, p["name"]),
            notCounted=[{"name": g, "carrier": str(gens.at[g, "carrier"])} for g in p["notCounted"] if g in gens.index],
        ))
    energy = _energy(network)
    equipment = []
    for e in plan["abatement"]:
        used = float(energy.reindex(e["generators"]).fillna(0.0).sum())
        cost = emission_charges.equipment_cost(network, e)
        equipment.append({**e, "energyMwh": used, "cost": cost})
    return {"definition": DEFINITION, "pollutants": entries, "abatement": equipment}


def objective_terms(network: Any) -> list[dict[str, Any]]:
    """The lines of the cost breakdown: one per priced pollutant, and one for the equipment."""
    return [
        {"label": "Abatement variable cost" if name == emission_charges.ABATEMENT else f"{name} cost", "value": float(cost.sum())}
        for name, cost in emission_charges.pollutant_costs(network).items()
    ]


def notes_of(plan: dict[str, Any], currency: str) -> list[str]:
    """What a build says about the rules."""
    out = []
    for p in plan["pollutants"]:
        counted = len({*p["fuel"], *p["electric"]})
        missing = p["notCounted"]
        said = [f"{p['name']}: counted for {counted} generator(s)"]
        if p["prices"]:
            said.append("price " + ", ".join(f"{v:g}{f' from {y}' if y else ''}" for y, v in p["prices"]) + f" {currency}/t")
        if p["limits"]:
            said.append("limit " + ", ".join(f"{v:g}{f' from {y}' if y else ''}" for y, v in p["limits"]) + " t per year")
        text = "; ".join(said) + "."
        if missing:
            text += f" Not counted, no factor given: {', '.join(missing[:6])}{f' and {len(missing) - 6} more' if len(missing) > 6 else ''}."
        if any(v < 0 for _, v in p["prices"]):
            text += " Negative price is counted with its sign."
        if any(v < 0 for v in (*p["fuel"].values(), *p["electric"].values())):
            text += " Negative emission factor is counted with its sign."
        if not counted and (p["prices"] or p["limits"]):
            text += " No generator has a factor, so its price and limit change nothing."
        out.append(text)
    lossy = [e["equipment"] for e in plan["abatement"] if e["efficiencyLoss"]]
    if lossy:
        out.append(
            f"Abatement: the efficiency of {len(plan['loss'])} generator(s) is lowered for {', '.join(dict.fromkeys(lossy))}. CO2 and the fuel cost of the Fuel "
            "costs module follow. A marginal_cost typed in the workbook does not: raise it for the extra fuel."
        )
    if unpriced := [e["equipment"] for e in plan["abatement"] if e["variableCost"] is None]:
        out.append(f"Abatement: no variable cost is stated for {', '.join(dict.fromkeys(unpriced))}, so none is charged.")
    if neg_var := [e["equipment"] for e in plan["abatement"] if e["variableCost"] is not None and e["variableCost"] < 0]:
        out.append(f"Abatement: negative variable cost is counted with its sign for {', '.join(dict.fromkeys(neg_var))}.")
    if idle := [f"{e['equipment']} ({e.get('carrier') or e.get('generator')})" for e in plan["abatement"] if not e["generators"]]:
        out.append(f"Abatement: no generator has {', '.join(idle)}.")
    return out
