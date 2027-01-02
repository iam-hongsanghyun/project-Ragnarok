"""The parts of the program that have assets which can be expanded, and which of them owns a row.

The rules stand once, in this folder. Generation, renewables, storage and the network each register here from their ``expansion/hooks.py``: the sheets
they read with the column of the size, which rows are theirs, and what a MW of an asset is on the electric buses. A row belongs to one part.
The market simulation registers its projects and limits here too (:class:`MarketRoom`). This folder imports no part.
"""
from __future__ import annotations

from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from typing import Any

from backend.app.exchange import Tables
from backend.app.hook_registry.table import use

name_of = use("exchange.name_of")
module_hooks = use("hook_registry.module_hooks")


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
    module = f"{part.id}/expansion"
    module_hooks.register("expansion_part", part.id, lambda: part, module=module, order=part.order)
    module_hooks.register("inputs", module, lambda: [use("hook_registry.Inputs")(
        f"{part.id}Expansion",
        columns={**{sheet: tuple(f"{size}{end}" for end in ("", "_extendable", "_min", "_max")) for sheet, size in part.components.items()},
                 "carriers": ("max_growth", "max_relative_growth")},
    )], module=module, order=part.order)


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


# ── what the market simulation gives ─────────────────────────────────────────

@dataclass(frozen=True)
class MarketRoom:
    """What the market simulation says about the room of the parts, read from its own tables.

    Attributes:
        first_year: ``app state -> year | None``: the first year of the stored run settings.
        projects: ``(sheets, year, electric buses) -> (projects, lines that may be widened, notes)``, each row with its ``part``.
        carriers: ``(sheets, electric buses) -> [(carrier, part)]`` of the projects.
        limits: ``(sheets, year) -> {rows, notes, carriers, ...}``: the limits on new capacity and the carriers a new one can name.
    """

    first_year: Callable[[dict[str, Any]], int | None]
    projects: Callable[[Tables, int | None, Collection[str]], tuple[list[dict[str, Any]], list[dict[str, Any]], list[str]]]
    carriers: Callable[[Tables, Collection[str]], list[tuple[str, str]]]
    limits: Callable[[Tables, int | None], dict[str, Any]]


#: Without the market simulation: no first year, no project and no limit.
NO_MARKET = MarketRoom(lambda _state: None, lambda _sheets, _year, _grid: ([], [], []), lambda _sheets, _grid: [], lambda _sheets, _year: {"rows": [], "notes": [], "carriers": []})
_market = NO_MARKET


def register_market(room: MarketRoom) -> None:
    """The market simulation, from ``backend/market/market/companies/build_limits/hooks.py``."""
    global _market
    _market = room


def market() -> MarketRoom:
    """What the market simulation registered; :data:`NO_MARKET` where it is absent."""
    module_hooks.load_modules()
    return _market
