"""Registers the storage plants with the composite builder."""
from __future__ import annotations

from backend.app.composites import types

from .bess import BESS
from .pumped_hydro import PUMPED_HYDRO

types.register(BESS, PUMPED_HYDRO)
