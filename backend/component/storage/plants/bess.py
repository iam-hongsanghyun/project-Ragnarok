"""The battery (``bess``): a StorageUnit with power, duration and round-trip efficiency.

Every value is the user's: the duration and whether the state of charge is cyclic must be stated, and the costs where the solver sizes the battery. A blank
efficiency is 1, a blank lifetime has no end.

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
fields = use("composites.fields")
num = use("composites.num")
opt = use("composites.opt")
PlantError = use("composites.types_PlantError")
PlantType = use("composites.PlantType")
capital_recovery_factor = use("discounting.capital_recovery_factor")


def _charge(r: float, lifetime: float | None) -> float:
    """The capital recovery factor (1/a); without an end of life it is the discount rate."""
    return r if lifetime is None else capital_recovery_factor(r, lifetime)


def _costs(P: dict[str, Any], hours: float, storage_fom: float, whole_life: float | None, r: float | None, *, ext: bool) -> dict[str, float]:
    """The cost columns of the battery per MW, or none when no cost is stated.

    Algorithm:
        One row has one lifetime, that of the storage $L_s$. The inverter, whose life $L_i$ may differ, is written as the overnight cost with the same annual charge
        over $L_s$, with $a$ the capital recovery factor at the discount rate $r$:
        $$K = K_i \\frac{a(r, L_i)}{a(r, L_s)} + K_s h$$
        ASCII: overnight_cost = inverter * a(r, L_i) / a(r, L_s) + storage * hours
        A lifetime stated for the whole battery holds for the inverter too, so nothing is restated then.
    """
    given = {"bess.inverter_capex (currency/kW)": P["inverter_capex"], "bess.storage_capex (currency/kWh)": P["storage_capex"]}
    missing = [name for name, value in given.items() if value is None]
    if len(missing) == 2 and not ext:
        if P["inverter_fom"] or storage_fom:
            raise PlantError(f"The fixed O&M is a share of the overnight cost, and none is stated. State {' and '.join(missing)} under Technology values.")
        return {}
    if missing:
        why = "The solver sizes the battery by its cost" if ext else "The cost of the battery has two parts"
        raise PlantError(f"{why}: state {' and '.join(missing)} under Technology values; 0 if it costs nothing.")
    r = fields.rate(r)
    ratio = 1.0
    if whole_life is None and P["inverter_lifetime"] != P["storage_lifetime"]:
        over = _charge(r, P["storage_lifetime"])
        if over <= 0:
            raise PlantError("With a discount rate of 0 the inverter cannot be spread over a storage without end of life: state bess.storage_lifetime.")
        ratio = _charge(r, P["inverter_lifetime"]) / over
    inverter, storage = P["inverter_capex"] * 1000.0, P["storage_capex"] * 1000.0 * hours
    out = {"overnight_cost": round(inverter * ratio + storage, 6), "discount_rate": r}
    if P["inverter_fom"] is not None or storage_fom:
        out["fom_cost"] = round(inverter * (P["inverter_fom"] or 0.0) / 100.0 + storage * storage_fom / 100.0, 6)     # per MW and year; a run multiplies it by its own length
    return out


def _build_bess(spec: dict[str, Any], ctx: Ctx, bus: str, r: float | None) -> dict[str, Any]:
    over = dict(spec.get("params") or {})
    if spec.get("efficiency") not in (None, ""):
        over["bess.efficiency_one_way"] = spec["efficiency"]
    if spec.get("maxHours") not in (None, ""):
        if opt(spec["maxHours"]) is None:
            raise PlantError("The duration (maxHours) must be above 0 h.")
        over["bess.max_hours"] = spec["maxHours"]
    P = tech.resolve_parameters(over)["bess"]
    if not 0.0 < P["efficiency_one_way"] <= 1.0:
        raise PlantError("BESS efficiency must be in (0, 1].")
    hours = P["max_hours"]
    if hours is None:
        raise PlantError("State the duration of the battery (maxHours, h): its energy is capacity x duration. There is no default.")
    if spec.get("cyclicSoc") is None:
        raise PlantError("State whether the battery ends the run with the charge it started with (cyclicSoc: true or false). There is no default.")
    if not fields.stated(over.get("bess.efficiency_one_way")):
        ctx.warnings.append("No efficiency is stated, so it is 1: the battery gives back all it takes.")
    ext = bool(spec.get("extendable"))
    cyclic = bool(spec["cyclicSoc"])
    loss, soc0 = num(spec.get("standingLoss")), opt(spec.get("initialSoc"))
    if not 0.0 <= loss < 1.0:
        raise PlantError("standingLoss is a share per hour in [0, 1).")
    if soc0 is not None and not 0.0 <= soc0 <= 1.0:
        raise PlantError("initialSoc is a share of the energy capacity in [0, 1].")
    ctx.carrier("battery")
    row: dict[str, Any] = {
        "name": ctx.nm(), "bus": bus, "carrier": "battery", "max_hours": hours, "efficiency_store": round(P["efficiency_one_way"], 6),
        "efficiency_dispatch": round(P["efficiency_one_way"], 6), "cyclic_state_of_charge": cyclic,
        **_costs(P, hours, num(spec.get("storageFom")), opt(spec.get("lifetime")), r, ext=ext),
    }
    if P["storage_lifetime"] is not None:
        row["lifetime"] = P["storage_lifetime"]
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
            "feeders": None, "powerSeries": ["storage_units", "p"], "fuelSeries": None}


def _load(_: dict[str, Any], rate: float) -> dict[str, Any]:
    return tech.load_values(["bess"], rate)


def _upgrade(reg: dict[str, Any], _: dict[str, Any]) -> dict[str, Any]:
    """What a battery of version 1 took from the technology data, as values of its spec."""
    P = {k: v for k, v in (reg.get("parameters") or {}).items() if v is not None}
    return {"params": {f"bess.{k}": v for k, v in P.items() if k in tech.PARAMETERS["bess"] and k not in tech.OWN_FIELDS},
            **{tech.OWN_FIELDS[k]: P[k] for k in ("efficiency_one_way", "max_hours") if k in P}}


BESS = PlantType(
    id="bess", part="storage", order=20, label="BESS (battery storage)",
    description="Battery energy storage as a StorageUnit: power, duration, round-trip efficiency.",
    fields=[
        *common_fields("Electricity bus (charge and discharge)", "The electricity bus the battery charges from and discharges to. Blank = the first electricity bus."),
        field("maxHours", "Duration", "number", None, unit="h", minimum=0, blank="must be stated", help="Energy = capacity x duration."),
        field("efficiency", "One-way efficiency", "number", None, unit="per unit", minimum=0, blank="1: no loss",
           help="Charge and discharge each (round trip = its square)."),
        field("cyclicSoc", "Cyclic state of charge", "bool", None,
           help="Must be chosen. Yes: the battery ends the horizon with the charge it started with (PyPSA cyclic_state_of_charge). No: it starts with the charge below."),
        field("initialSoc", "Initial state of charge", "number", None, unit="share of energy capacity", minimum=0,
           help="Only when not cyclic, and for a fixed size: written as state_of_charge_initial = share x power x duration (MWh). Blank = empty."),
        field("standingLoss", "Standing loss", "number", None, unit="per hour", minimum=0,
           help="PyPSA standing_loss: the share of the stored energy lost every hour. Blank = none."),
        field("storageFom", "Fixed O&M of the storage part", "number", None, unit="% of its cost per year", advanced=True,
           blank="none"),
        field("params", "Technology values", "params", {}, entries=tech.form_entries("bess"),
           help="Costs and lifetimes of the two parts. State what you know, or load the technology data and edit it."),
    ],
    build=_build_bess,
    load=_load,
    upgrade=_upgrade,
    read=results.read_storage_unit,
)
