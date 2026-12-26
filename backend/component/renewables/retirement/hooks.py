"""Renewables register with the retirement calculation: the generators of wind and solar carriers."""
from __future__ import annotations

from backend.app.hook_registry.table import use

Part = use("retirement_app.Part")
register = use("retirement_app.register")
is_variable_renewable = use("utils.is_variable_renewable")

register(Part(
    id="renewables", label="Renewables", components=("generators",), owns=lambda _, row: is_variable_renewable(row.get("carrier")), order=2,
    carriers="generators whose carrier names solar, pv or wind",
))
