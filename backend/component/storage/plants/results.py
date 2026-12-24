"""Results of a storage plant (battery, pumped hydro): charge, discharge and cycles."""
from __future__ import annotations

from backend.app.composites.results import PlantRead
from backend.app.hook_registry.table import use

energy = use("composites.energy")
series = use("composites.series")
to_float = use("composites.to_float")


def read_storage_unit(plant: PlantRead) -> None:
    """The figures of a plant on the electricity side, with the discharge as its generation."""
    plant.electricity_figures()
    if not plant.main:
        return
    run, name, out = plant.run, plant.main["name"], plant.out
    charge, discharge = energy(run, series(run, "storage_units", "p_store", name)), energy(run, series(run, "storage_units", "p_dispatch", name))
    capacity_mwh = plant.capacity * to_float(run.row("storage_units", name).get("max_hours"), 1.0)
    out["storage"] = {"chargeMwh": charge, "dischargeMwh": discharge, "energyCapacityMwh": capacity_mwh,
                      "equivalentCycles": discharge / capacity_mwh if capacity_mwh > 0 else 0.0}
    out["generationMwh"] = discharge
    out["capacityFactor"] = discharge / (plant.capacity_el * plant.hours) if plant.capacity_el > 0 and plant.hours > 0 else 0.0
