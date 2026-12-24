"""Storage registers with the retirement calculation: the storage units."""
from __future__ import annotations

from backend.app.retirement.parts import Part, register

register(Part(id="storage", label="Storage", components=("storage_units",), owns=lambda _component, _row: True, order=3, carriers="storage units of every carrier"))
