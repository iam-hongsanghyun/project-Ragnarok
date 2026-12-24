"""The parts of the program that have assets which can be expanded, and which of them owns a row.

The calculation stands once, in this folder. Generation, renewables, storage and the network each register here from their ``expansion/hooks.py``: the sheets
they read with the column of the size, which rows are theirs, and what a MW of an asset is on the electric buses. A row belongs to one part.
"""
from __future__ import annotations

from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from typing import Any

from backend.app.hook_registry import module_hooks
from backend.policy.support.policy_reach import name_of


@dataclass(frozen=True)
class Part:
    """One part.

    Attributes:
        id: of the part, as the name of its folder.
        label: shown on the screen.
        components: sheet -> the column of the size (``p_nom`` and ``s_nom``: MW, ``e_nom``: MWh).
        owns: ``(component, row, electric buses) -> bool``: whether a row of those sheets is an asset of this part.
        electric: ``(component, row, electric buses) -> float | None``: MW of electric output per unit of size, as the totals count it. ``None``: no total counts it.
        carriers: what tells its assets apart, in words.
        order: position in a list of parts.
    """

    id: str
    label: str
    components: Mapping[str, str]
    owns: Callable[[str, Mapping[str, Any], Collection[str]], bool]
    electric: Callable[[str, Mapping[str, Any], Collection[str]], float | None]
    carriers: str
    order: int = 100


def register(part: Part) -> None:
    """Add a part, as a hook of the kind ``expansion_part``. The same id twice is an error."""
    module_hooks.register("expansion_part", part.id, lambda: part, module=f"{part.id}/expansion", order=part.order)


def parts() -> list[Part]:
    """Every registered part, in order."""
    return [h.fn() for h in module_hooks.hooks("expansion_part")]


def get(part_id: str) -> Part:
    """The part with this id; a ``ValueError`` names the ones there are."""
    found = next((p for p in parts() if p.id == part_id), None)
    if found is None:
        raise ValueError(f"part must be one of {', '.join(p.id for p in parts())}, got {part_id!r}.")
    return found


def part_of(component: str, row: Mapping[str, Any], grid: Collection[str]) -> Part:
    """The part a row belongs to. ``grid``: the electric buses. No part, or two parts, is an error of the program: nothing is left out unseen."""
    found = [p for p in parts() if component in p.components and p.owns(component, row, grid)]
    if len(found) != 1:
        raise ValueError(f"{component} {row.get('name')} belongs to {'no part' if not found else 'more than one part: ' + ', '.join(p.id for p in found)}.")
    return found[0]


def between_electric(row: Mapping[str, Any], grid: Collection[str]) -> bool:
    """Whether a link moves power between two electric buses: it is a line then, not a plant."""
    return name_of(row.get("bus0")) in grid and name_of(row.get("bus1")) in grid


def makes_electricity(row: Mapping[str, Any], grid: Collection[str]) -> bool:
    """Whether a link gives power to an electric bus from one that is not."""
    return name_of(row.get("bus1")) in grid and name_of(row.get("bus0")) not in grid
