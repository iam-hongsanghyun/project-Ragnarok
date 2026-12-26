"""The one call between the user's constraints and the limits over a period.

``policy/limits`` reads the constraint language, so the constraints do not import it: it registers itself here (``market/policy/limits/hooks.py``), and
``market/policy/constraints/hooks.py`` asks once for each run. Without it every constraint stays what the user wrote.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from backend.app.hook_registry import module_hooks as mh


@dataclass(frozen=True)
class Handed:
    """What the limits over a period leave to the user's constraints."""

    scenario: dict[str, Any]  # whose constraints this run applies: those of its own year in a chain over investment periods
    #: Positions in ``scenario["constraints"]`` that are period budgets now and are not applied again; ``None`` when the run does not follow limits over
    #: windows, so that a constraint may become a limit of PyPSA's own.
    taken: frozenset[int] | None = None


_take_over: Callable[[mh.RunContext], Handed] | None = None


def register(take_over: Callable[[mh.RunContext], Handed]) -> None:
    global _take_over
    _take_over = take_over


def hand_over(ctx: mh.RunContext) -> Handed:
    """Let the limits over a period take what is theirs from the constraints of a run."""
    return Handed(ctx.scenario or {}) if _take_over is None else _take_over(ctx)
