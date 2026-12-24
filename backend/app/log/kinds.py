"""What an entry of the log does to the values of a cell. A function with an operation of its own adds it with :func:`register`."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

import numpy as np

#: ``(values, amount, parameters) -> values``; a blank is NaN. A static cell is an array of one.
Effect = Callable[[np.ndarray, float, dict[str, Any]], np.ndarray]

_effects: dict[str, Effect] = {}
_words: dict[str, Callable[[dict[str, Any]], str]] = {}


def register(kind: str, effect: Effect, words: Callable[[dict[str, Any]], str]) -> None:
    """Add a kind. ``words``: its parameters as a line of the log shows them."""
    _effects[kind] = effect
    _words[kind] = words


def effect(kind: str) -> Effect:
    if kind not in _effects:
        raise ValueError(f"The log has no operation {kind!r}; it has {', '.join(_effects)}.")
    return _effects[kind]


def words(kind: str, parameters: dict[str, Any]) -> str:
    return _words[kind](parameters) if kind in _words else kind


def _not_below_zero(values: np.ndarray, before: np.ndarray) -> np.ndarray:
    """An amount that takes away more than there is, is refused, as the Forge refuses it when it is entered."""
    if values.size and np.any((values < -1e-9) & (before >= 0)):
        raise ValueError("it would take a time series below zero")
    return values


def _add(values: np.ndarray, amount: float, parameters: dict[str, Any]) -> np.ndarray:
    if not parameters.get("series"):
        return np.nan_to_num(values, nan=0.0) + amount  # an empty cell counts as 0
    if parameters.get("unit") != "mwh":
        out = values + amount
        return _not_below_zero(out, values) if amount < 0 else out
    hours, numbers = float(parameters["step_hours"]), int(np.isfinite(values).sum())
    energy = float(np.nansum(values)) * hours
    if energy > 1e-9:
        return _not_below_zero(values * ((energy + amount) / energy), values)
    if not numbers:
        return values
    return _not_below_zero(values + amount / (numbers * hours), values)


def _plain(value: Any) -> str:
    return f"{float(value):.10g}"


def _add_words(p: dict[str, Any]) -> str:
    unit = {"mw": " MW", "mwh": " MWh"}.get(str(p.get("unit")), "")
    share = {"proportional": " in all, by energy", "equal": " in all, in equal parts"}[str(p.get("split", "proportional"))] if p.get("scope") == "total" else ""
    return f"{float(p['amount']):+.10g}{unit}{share}"


register("set", lambda v, a, _p: np.full_like(v, a), lambda p: f"= {_plain(p['amount'])}")
register("multiply", lambda v, a, _p: v * a, lambda p: f"x {_plain(p['amount'])}")
register("add", _add, _add_words)
register("derive", lambda v, a, _p: np.full_like(v, a), lambda p: f"= {_plain(p['coefficient'])} x {p['source_attr']} {float(p['constant']):+.10g}")
