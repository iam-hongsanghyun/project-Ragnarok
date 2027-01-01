"""Registers the storage plants with the composite builder."""
from __future__ import annotations

from backend.app.hook_registry.table import use

from .bess import BESS
from .pumped_hydro import PUMPED_HYDRO

Inputs = use("hook_registry.Inputs")
mh = use("hook_registry.module_hooks")
types = use("composites.types")

types.register(BESS, PUMPED_HYDRO)
mh.register("inputs", "storage-plants", lambda: [
    Inputs("forge:hydroInflow", shared_series=("storage_units-inflow",)),
], module="storage/plants")
