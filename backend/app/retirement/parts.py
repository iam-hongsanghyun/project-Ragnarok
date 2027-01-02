"""The parts of the program that have assets which can retire, and which of them owns a row.

The calculation stands once, in this folder. Generation, renewables and storage each register here from their ``retirement/hooks.py``: the sheets they
read, which rows are theirs, and what else keeps one of their assets at its size. A row belongs to one part; a row that no part owns cannot retire.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from backend.app.hook_registry.table import use

module_hooks = use("hook_registry.module_hooks")


@dataclass(frozen=True)
class Part:
    """One part.

    Attributes:
        id: as in ``retirementConfig.parts`` and in the results.
        label: shown on the screen.
        components: sheets with its assets.
        owns: ``(component, row) -> bool``: whether a row of those sheets is an asset of this part.
        carriers: what tells its assets apart, in words.
        fixed_sizes: ``(model) -> {(component, name): reason}``: assets whose size a run cannot choose, for a reason only this part knows.
        order: position in a list of parts.
    """

    id: str
    label: str
    components: tuple[str, ...]
    owns: Callable[[str, dict[str, Any]], bool]
    carriers: str
    fixed_sizes: Callable[[dict[str, Any]], dict[tuple[str, str], str]] | None = None
    order: int = 100


def register(part: Part) -> None:
    """Add a part, as a hook of the kind ``retirement_part``. The same id twice is an error."""
    module = f"{part.id}/retirement"
    module_hooks.register("retirement_part", part.id, lambda: part, module=module, order=part.order)
    module_hooks.register("inputs", module, lambda: [_inputs(part)], module=module, order=part.order)


def _inputs(part: Part) -> Any:
    from .closings import RULE_COLUMN
    from .fixed_cost import COST_COLUMN, FOM_COLUMN
    from .rule import FLAG_COLUMN

    columns = (FLAG_COLUMN, RULE_COLUMN, FOM_COLUMN, COST_COLUMN)
    return use("hook_registry.Inputs")("retirement", function=f"{part.id}/retirement", columns=dict.fromkeys(part.components, columns))


def parts() -> list[Part]:
    """Every registered part, in order."""
    return [h.fn() for h in module_hooks.hooks("retirement_part")]


def get(part_id: str) -> Part:
    """The part with this id; a ``ValueError`` names the ones there are."""
    found = next((p for p in parts() if p.id == part_id), None)
    if found is None:
        raise ValueError(f"part must be one of {', '.join(p.id for p in parts())}, got {part_id!r}.")
    return found


def part_of(component: str, row: dict[str, Any]) -> Part | None:
    """The part a row belongs to; ``None`` when no part has it. Two parts that claim one row are an error of the program."""
    found = [p for p in parts() if component in p.components and p.owns(component, row)]
    if len(found) > 1:
        raise ValueError(f"{component} {row.get('name')} belongs to more than one part: {', '.join(p.id for p in found)}.")
    return found[0] if found else None
