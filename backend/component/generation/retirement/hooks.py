"""Generation registers with the retirement calculation: every generator that is not wind or solar, and the links and processes (plants that burn or convert a fuel)."""
from __future__ import annotations

from typing import Any

from backend.app.hook_registry.table import use

Part = use("retirement_app.Part")
register = use("retirement_app.register")
is_variable_renewable = use("utils.is_variable_renewable")


def _owns(component: str, row: dict[str, Any]) -> bool:
    return component != "generators" or not is_variable_renewable(row.get("carrier"))


def _fixed_sizes(model: dict[str, Any]) -> dict[tuple[str, str], str]:
    resolve_plans = use("plants_generation.resolve_plans")

    return {("links", str(p.link)): "a plant with operating configurations needs a fixed size" for p in resolve_plans(model)}


register(Part(
    id="generation", label="Generation", components=("generators", "links", "processes"), owns=_owns, fixed_sizes=_fixed_sizes, order=1,
    carriers="generators of every carrier but wind and solar, links and processes",
))
