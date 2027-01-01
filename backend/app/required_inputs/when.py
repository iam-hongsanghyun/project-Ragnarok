"""When a run needs an input, for the statements of the modules (``when`` of :class:`.inputs.Input`)."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from backend.app.hook_registry.table import use

number = use("utils.number")

Block = dict[str, Any]
Need = Callable[[Block, dict[str, Any]], bool]


def always(_cfg: Block, _model: dict[str, Any]) -> bool:
    """Every run with the block switched on."""
    return True


def above_zero(key: str) -> Need:
    """A number of the block is above 0."""
    return lambda cfg, _model: number(cfg.get(key)) > 0


def one_of(key: str, *words: str, blank: str = "") -> Need:
    """A choice is one of ``words``; an empty choice reads as ``blank``."""
    return lambda cfg, _model: str(cfg.get(key) or blank) in words


def on(key: str) -> Need:
    """A switch of the block is on."""
    return lambda cfg, _model: bool(cfg.get(key))
