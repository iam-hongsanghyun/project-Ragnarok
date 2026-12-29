"""EV fleet module: electric vehicles at a fixed bus as energy storage, one-way smart charging or vehicle-to-grid.

PyPSA has no electric-vehicle component. This module writes each fleet as one ``StorageUnit`` row, like a BESS
(chargers as ``p_nom``, the plugged-in share as the charge / discharge limits, driving as a negative ``inflow``, the
V2G degradation cost as ``marginal_cost``), through an explicit apply step (:mod:`.fleet`;
``POST /api/ev-fleet/apply``, MCP ``apply_ev_fleets``). A run (single solve, rolling horizon or pathway) then builds
what the workbook holds; the storage analytics see the fleet like any storage unit, and the ``evFleets`` result block
(:mod:`.results`) reports it as a fleet.

The older :mod:`backend.component.demand.ev.ev_movement` only adds an uncontrolled charging load onto ``loads-p_set``; it has no battery
and nothing the optimisation can move.
"""
from __future__ import annotations

from .fleet import (
    compute_rows,
    example_fleet,
    fleet_names,
    normalise_fleet,
    remove_rows,
    workbook_rows,
)
from .results import build_ev_fleets

__all__ = ["build_ev_fleets", "compute_rows", "example_fleet", "fleet_names", "normalise_fleet", "remove_rows", "workbook_rows"]
