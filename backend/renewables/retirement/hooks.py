"""Renewables register with the retirement calculation: the generators of wind and solar carriers."""
from __future__ import annotations

from backend.app.retirement.parts import Part, register
from backend.app.utils.renewables import is_variable_renewable

register(Part(
    id="renewables", label="Renewables", components=("generators",), owns=lambda _, row: is_variable_renewable(row.get("carrier")), order=2,
    carriers="generators whose carrier names solar, pv or wind",
))
