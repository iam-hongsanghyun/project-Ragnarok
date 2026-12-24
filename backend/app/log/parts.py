"""Whose log an entry stands in: the part of the system that owns the row it changes.

An asset that can be expanded belongs to the part that :func:`backend.app.expansion.parts.part_of` names, the one rule of the program for it. The parts register
the other sheets (loads, buses, carriers, ...) in ``backend/<part>/log/hooks.py``. What no part claims is of the model as a whole.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from backend.app.hook_registry.table import use

expansion = use("expansion_app.parts")
module_hooks = use("hook_registry.module_hooks")
is_series_sheet_name = use("session.is_series_sheet_name")
electric_names = use("utils.electric_names")


@dataclass(frozen=True)
class Part:
    """A part with a log.

    Attributes:
        id: of the part, as the name of its folder.
        label: shown on the screen.
        owns: ``(sheet, row) -> bool`` for rows that are no asset which can be expanded.
        order: position in a list of logs.
    """

    id: str
    label: str
    owns: Callable[[str, Mapping[str, Any]], bool]
    order: int = 100


def register(part: Part) -> None:
    """Add a part, as a hook of the kind ``log_part``. The same id twice is an error."""
    module_hooks.register("log_part", part.id, lambda: part, module=f"{part.id}/log", order=part.order)


def parts() -> list[Part]:
    """Every part with a log, in order."""
    return [h.fn() for h in module_hooks.hooks("log_part")]


def check(function: str) -> str:
    """The id itself; a ``ValueError`` names the logs there are."""
    ids = [p.id for p in parts()]
    if function not in ids:
        raise ValueError(f"function must be one of {', '.join(ids)}, got {function!r}.")
    return function


#: The log of what no part claims.
REST = "model"


def owner_of(read: Callable[[str], list[dict[str, Any]] | None]) -> Callable[[str, Mapping[str, Any]], str]:
    """``(sheet, row) -> part id`` over the sheets of ``read``; a series sheet is asked for with the row of its asset."""
    grid = electric_names({str(b.get("name")): str(b.get("carrier") or "") for b in read("buses") or []})
    registered = parts()
    logs = {p.id for p in registered}

    def owner(sheet: str, row: Mapping[str, Any]) -> str:
        component = component_of(sheet)
        if any(component in p.components for p in expansion.parts()):
            try:
                found = expansion.part_of(component, row, grid).id
            except ValueError:  # no part can expand it: load shedding, a link of an unfinished model
                found = REST
            return found if found in logs else REST
        return next((p.id for p in registered if p.owns(component, row)), REST)

    return owner


def component_of(sheet: str) -> str:
    """The sheet with the assets of a series sheet: ``loads`` for ``loads-p_set``."""
    return sheet.split("-", 1)[0] if is_series_sheet_name(sheet) else sheet
