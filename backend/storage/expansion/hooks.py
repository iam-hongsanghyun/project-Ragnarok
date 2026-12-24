"""Storage registers with the expansion calculation: the storage units (MW) and the stores (MWh)."""
from __future__ import annotations

from backend.app.expansion.parts import Part, register

register(Part(
    id="storage", label="Storage", components={"storage_units": "p_nom", "stores": "e_nom"}, owns=lambda _component, _row, _grid: True,
    electric=lambda _component, _row, _grid: 1.0, order=3, carriers="storage units and stores of every carrier",
))
