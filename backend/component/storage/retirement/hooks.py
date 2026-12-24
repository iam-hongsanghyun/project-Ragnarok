"""Storage registers with the retirement calculation: the storage units."""
from __future__ import annotations

from backend.app.hook_registry.table import use

Part = use("retirement_app.Part")
register = use("retirement_app.register")

register(Part(id="storage", label="Storage", components=("storage_units",), owns=lambda _component, _row: True, order=3, carriers="storage units of every carrier"))
