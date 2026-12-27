"""Generation registers with the expansion calculation: every generator that is not wind or solar, the processes, and the links that are no lines between electric buses."""
from __future__ import annotations

from collections.abc import Collection, Mapping
from typing import Any

from backend.app.hook_registry.table import use

number = use("exchange.number")
Part = use("expansion_app.Part")
between_electric = use("expansion_app.between_electric")
makes_electricity = use("expansion_app.makes_electricity")
register = use("expansion_app.register")
is_variable_renewable = use("utils.is_variable_renewable")


def _owns(component: str, row: Mapping[str, Any], grid: Collection[str]) -> bool:
    if component == "generators":
        return not is_variable_renewable(row.get("carrier"))
    return component != "links" or not between_electric(row, grid)


def _electric(component: str, row: Mapping[str, Any], grid: Collection[str]) -> float | None:
    """1 for a generator; the ``efficiency`` of a link that gives power to an electric bus from another one (blank = 1). No total counts another link or a process."""
    if component == "generators":
        return 1.0
    return number("links", 0, dict(row), "efficiency", blank=1.0) if component == "links" and makes_electricity(row, grid) else None


register(Part(
    id="generation", label="Generation", components={"generators": "p_nom", "links": "p_nom", "processes": "p_nom"}, owns=_owns, electric=_electric, order=1,
    carriers="generators of every carrier but wind and solar, processes, and links that do not join two electric buses",
))
