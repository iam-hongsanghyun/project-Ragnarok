"""Pumped hydro (``pumped_hydro``): a StorageUnit whose pump may be smaller than its turbine. Every number is the user's.

The type reads no technology data and fills in no value: a number it needs and does not get is refused by name. A blank efficiency is 1, a blank lifetime has no end.
"""
from __future__ import annotations

from typing import Any

from backend.app.composites.registry import Ctx
from backend.app.hook_registry.table import use

from . import results

bound = use("composites.bound")
common_fields = use("composites.common_fields")
field = use("composites.field")
fields = use("composites.fields")
num = use("composites.num")
opt = use("composites.opt")
PlantError = use("composites.types_PlantError")
PlantType = use("composites.PlantType")

CARRIER = "PHS"
_NEEDED = {
    "pumpPower": "the pump power per unit of the turbine power (pumpPower)",
    "maxHours": "the hours the full upper reservoir lasts at full turbine output (maxHours)",
}


def _build_pumped_hydro(spec: dict[str, Any], ctx: Ctx, bus: str, r: float | None) -> dict[str, Any]:
    """One StorageUnit: ``p_min_pu = -pump / turbine``, ``max_hours`` counted in stored energy as PyPSA does.

    Algorithm:
        $$E = P h / \\eta_t$$ with $E$ the stored energy when full (MWh), $P$ the turbine power (MW, at the bus), $h$ the hours at full output and
        $\\eta_t$ the turbine efficiency; PyPSA's ``max_hours`` is $E / P = h / \\eta_t$.
        ASCII: max_hours = hours / eta_turbine
    """
    ext = bool(spec.get("extendable"))
    missing = [text for key, text in _NEEDED.items() if opt(spec.get(key)) is None]
    cost = {key: spec.get(key) not in (None, "") for key in ("overnightCost", "fixedCost")}
    if ext and not cost["overnightCost"]:
        missing.append("the overnight cost (overnightCost; the solver sizes the plant by it)")
    if spec.get("cyclicSoc") is None:
        missing.append("whether the reservoir ends the run at the level it started with (cyclicSoc: true or false)")
    if missing:
        raise PlantError(f"Pumped hydro has no default for these values. State {'; '.join(missing)}.")
    blank = [name for key, name in (("pumpEfficiency", "pump"), ("turbineEfficiency", "turbine")) if not fields.stated(spec.get(key))]
    if blank:
        ctx.warnings.append(f"No efficiency is stated for the {' and the '.join(blank)}, so it is 1: no loss.")
    pump, store, dispatch = num(spec["pumpPower"]), num(spec.get("pumpEfficiency"), 1.0), num(spec.get("turbineEfficiency"), 1.0)
    if not 0.0 < store <= 1.0 or not 0.0 < dispatch <= 1.0:
        raise PlantError("The efficiencies of pumped hydro are in (0, 1].")
    ctx.carrier(CARRIER)
    hours = num(spec["maxHours"]) / dispatch
    row: dict[str, Any] = {
        "name": ctx.nm(), "bus": bus, "carrier": CARRIER, "p_min_pu": -pump, "max_hours": round(hours, 6), "efficiency_store": store,
        "efficiency_dispatch": dispatch, "cyclic_state_of_charge": bool(spec["cyclicSoc"]),
    }
    if cost["overnightCost"]:
        row.update({"overnight_cost": num(spec["overnightCost"]), "discount_rate": fields.rate(r)})
    if cost["fixedCost"]:
        row["fom_cost"] = round(num(spec["fixedCost"]), 6)   # per MW and year, as typed; a run multiplies it by its own length
    if spec.get("variableCost") not in (None, ""):
        row["marginal_cost"] = num(spec["variableCost"])
    if ext:
        row.update({"p_nom_extendable": True, "p_nom": 0.0})
        if bound(spec.get("pNomMax")) is not None:
            row["p_nom_max"] = bound(spec["pNomMax"])
    else:
        row["p_nom"] = num(spec.get("pNom"))
    ctx.add("storage_units", row, "pumped hydro")
    return {"main": {"sheet": "storage_units", "name": row["name"]}, "parameters": {}, "capacityMwEl": None if ext else row["p_nom"],
            "feeders": None, "powerSeries": ["storage_units", "p"], "fuelSeries": None}


_OWN_WORDS = {
    "pNom": {"default": None, "label": "Turbine capacity", "help": "Fixed size: the output at the bus. Must be stated, unless the solver sizes the plant."},
    "lifetime": {"blank": "no end of life"},
}

PUMPED_HYDRO = PlantType(
    id="pumped_hydro", part="storage", order=25, label="Pumped hydro",
    description="A closed-loop pumped storage plant as a StorageUnit: turbine, pump, hours of storage and both efficiencies. Every number is yours.",
    fields=[
        *({**f, **_OWN_WORDS.get(f["key"], {})} for f in common_fields(
            "Electricity bus (pumps from and generates to)", "The electricity bus the plant pumps from and generates to. Blank = the first electricity bus.")),
        field("pumpPower", "Pump power", "number", None, unit="per unit of turbine capacity", minimum=0, help="1 = the pump takes as much as the turbine gives. Must be stated."),
        field("maxHours", "Hours at full output", "number", None, unit="h", minimum=0, help="How long the full upper reservoir lasts at full turbine output. Must be stated."),
        field("pumpEfficiency", "Pump efficiency", "number", None, unit="per unit", minimum=0, blank="1: no loss", help="Stored energy per unit of electricity pumped."),
        field("turbineEfficiency", "Turbine efficiency", "number", None, unit="per unit", minimum=0, blank="1: no loss", help="Electricity per unit of stored energy."),
        field("overnightCost", "Overnight cost", "number", None, unit="currency/MW", minimum=0, help="Per MW of turbine. Needed when the solver sizes the plant; blank = none written."),
        field("fixedCost", "Fixed O&M", "number", None, unit="currency/MW/a", minimum=0, help="Per MW of turbine and year. Blank = none written."),
        field("variableCost", "Variable O&M", "number", None, unit="currency/MWh", minimum=0, help="Per MWh generated. Blank = none written."),
        field("cyclicSoc", "Cyclic state of charge", "bool", None, help="Must be chosen. Yes: the reservoir ends the run at the level it started with. No: it starts empty."),
    ],
    build=_build_pumped_hydro,
    read=results.read_storage_unit,
)
