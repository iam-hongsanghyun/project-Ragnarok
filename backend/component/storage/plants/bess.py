"""The battery (``bess``): a StorageUnit with power, duration and round-trip efficiency; the cost comes from the technology data.

The builder is :mod:`backend.app.composites`; ``hooks.py`` registers the type with it.
"""
from __future__ import annotations

from typing import Any

from backend.app.composites.registry import Ctx
from backend.app.hook_registry.table import use

from . import results

tech = use("composites.technologies")
bound = use("composites.bound")
common_fields = use("composites.common_fields")
field = use("composites.field")
num = use("composites.num")
opt = use("composites.opt")
PlantError = use("composites.types_PlantError")
PlantType = use("composites.PlantType")
capital_recovery_factor = use("discounting.capital_recovery_factor")


def _build_bess(spec: dict[str, Any], ctx: Ctx, bus: str, r: float) -> dict[str, Any]:
    over = dict(spec.get("params") or {})
    if spec.get("efficiency") not in (None, ""):
        over["bess.efficiency_one_way"] = spec["efficiency"]
    if spec.get("maxHours") not in (None, ""):
        if opt(spec["maxHours"]) is None:
            raise PlantError("The duration (maxHours) must be above 0 h; blank takes the data-file default.")
        over["bess.max_hours"] = spec["maxHours"]
    P = tech.resolve_parameters(over)["bess"]
    if not 0.0 < P["efficiency_one_way"] <= 1.0:
        raise PlantError("BESS efficiency must be in (0, 1].")
    hours = P["max_hours"]
    # One lifetime per row: the storage lifetime. The inverter (shorter life) is expressed as the overnight cost that has the same annual
    # charge over that lifetime, K_inv a(r, L_inv) / a(r, L_st), at the plant's discount rate (the only place a rate enters a template).
    # This is a module-side data conversion with the shared capital recovery factor, equal to PyPSA's annuity.
    # A stated lifetime is that of the whole battery, inverter included, so nothing is restated then.
    life = opt(spec.get("lifetime"))
    a_i, a_s = (1.0, 1.0) if life else (capital_recovery_factor(r, P["inverter_lifetime"]), capital_recovery_factor(r, P["storage_lifetime"]))
    overnight = P["inverter_capex"] * 1000.0 * a_i / a_s + P["storage_capex"] * 1000.0 * hours
    fom = P["inverter_capex"] * 1000.0 * P["inverter_fom"] / 100.0  # per MW and year; a run multiplies it by its own length
    fom += P["storage_capex"] * 1000.0 * hours * num(spec.get("storageFom")) / 100.0

    ext = bool(spec.get("extendable"))
    cyclic = bool(spec.get("cyclicSoc", True))
    loss, soc0 = num(spec.get("standingLoss")), opt(spec.get("initialSoc"))
    if not 0.0 <= loss < 1.0:
        raise PlantError("standingLoss is a share per hour in [0, 1).")
    if soc0 is not None and not 0.0 <= soc0 <= 1.0:
        raise PlantError("initialSoc is a share of the energy capacity in [0, 1].")
    ctx.carrier("battery")
    row: dict[str, Any] = {
        "name": ctx.nm(), "bus": bus, "carrier": "battery", "max_hours": hours, "efficiency_store": round(P["efficiency_one_way"], 6),
        "efficiency_dispatch": round(P["efficiency_one_way"], 6), "cyclic_state_of_charge": cyclic, "lifetime": P["storage_lifetime"],
        "overnight_cost": round(overnight, 6), "fom_cost": round(fom, 6), "discount_rate": r,
    }
    if ext:
        row.update({"p_nom_extendable": True, "p_nom": 0.0})
        if bound(spec.get("pNomMax")) is not None:
            row["p_nom_max"] = bound(spec["pNomMax"])
    else:
        row["p_nom"] = num(spec.get("pNom"))
    if loss > 0:
        row["standing_loss"] = loss
    if soc0 is not None and not cyclic:
        if ext:
            ctx.warnings.append("initialSoc needs a fixed size (the initial charge is in MWh): it is not written for a solver-sized battery.")
        else:
            row["state_of_charge_initial"] = round(soc0 * hours * num(spec.get("pNom")), 6)
    elif soc0 is not None and cyclic:
        ctx.warnings.append("initialSoc is ignored while the state of charge is cyclic.")
    ctx.add("storage_units", row, "battery")
    return {"main": {"sheet": "storage_units", "name": row["name"]}, "parameters": P, "capacityMwEl": None if ext else num(spec.get("pNom")),
            "feeders": None, "powerSeries": ["storage_units", "p"], "fuelSeries": None, "technologies": ["bess"]}


BESS = PlantType(
    id="bess", part="storage", order=20, label="BESS (battery storage)", technology="bess",
    description="Battery energy storage as a StorageUnit: power, duration, round-trip efficiency; cost from technology-data.",
    fields=[
        *common_fields("Electricity bus (charge and discharge)", "The electricity bus the battery charges from and discharges to. Blank = the first electricity bus."),
        field("maxHours", "Duration", "number", None, unit="h", help="Energy = capacity x duration (blank = the data-file default)."),
        field("efficiency", "One-way efficiency", "number", None, unit="per unit", minimum=0,
           help="Charge and discharge each (round trip = its square); blank = the data-file value."),
        field("cyclicSoc", "Cyclic state of charge", "bool", True,
           help="The battery ends the horizon with the charge it started with (PyPSA cyclic_state_of_charge). Untick to give a starting charge."),
        field("initialSoc", "Initial state of charge", "number", None, unit="share of energy capacity", minimum=0,
           help="Only when not cyclic, and for a fixed size: written as state_of_charge_initial = share x power x duration (MWh). Blank = empty."),
        field("standingLoss", "Standing loss", "number", None, unit="per hour", minimum=0,
           help="PyPSA standing_loss: the share of the stored energy lost every hour. Blank = none."),
        field("storageFom", "Fixed O&M of the storage part", "number", None, unit="% of its cost per year", advanced=True,
           help="The technology data has a fixed O&M for the inverter only. Blank = none for the storage part."),
        field("params", "Parameter overrides", "json", {}, advanced=True),
    ],
    build=_build_bess,
    read=results.read_storage_unit,
)
