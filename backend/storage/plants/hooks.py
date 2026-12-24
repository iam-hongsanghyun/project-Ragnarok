"""Registers the storage plants with the composite builder."""
from __future__ import annotations

from backend.app.hook_registry.table import use

from .bess import BESS
from .pumped_hydro import PUMPED_HYDRO

types = use("composites.types")

types.register(BESS, PUMPED_HYDRO)
