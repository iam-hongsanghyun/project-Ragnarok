"""Renewables register with the expansion calculation: the generators of wind and solar carriers."""
from __future__ import annotations

from backend.app.hook_registry.table import use

Part = use("expansion_app.Part")
register = use("expansion_app.register")
is_variable_renewable = use("utils.is_variable_renewable")

register(Part(
    id="renewables", label="Renewables", components={"generators": "p_nom"}, owns=lambda _component, row, _grid: is_variable_renewable(row.get("carrier")),
    electric=lambda _component, _row, _grid: 1.0, order=2, carriers="generators whose carrier names solar, pv or wind",
))
