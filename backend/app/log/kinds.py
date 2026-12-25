"""What an entry of the log does. A function with an operation of its own adds it with :func:`register`, in its ``hooks.py``."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import numpy as np

if TYPE_CHECKING:
    from .book import Book, Entry

#: ``(values, amount, parameters) -> values``; a blank is NaN. A static cell is an array of one. For a series the parameters also have ``name`` (of the asset)
#: and ``stamps`` (the snapshot labels), and ``given``
#: where the entry was given a series for the asset (:meth:`Book.apply`): an array with NaN for a blank.
Effect = Callable[[np.ndarray, float, dict[str, Any]], np.ndarray]

#: Asked before a change with the book; what it returns runs after the change. For values that follow others.
Follower = Callable[["Book"], Callable[[], None] | None]


@dataclass(frozen=True)
class Kind:
    """An operation.

    Attributes:
        effect: on the values of a cell.
        words: its parameters as a line of the log shows them.
        undo: takes back what it did besides values of cells (rows, dates), after its entry was taken out.
        redo: does that again before its entry is put in, for a point of the tree (:mod:`.changes`): ``(book, entry, what .changes.kept gives)``. It may put the
            entry in itself. Without it the tree keeps the rows that the operation changed; an operation that moves or removes snapshots needs it.
        own: parameters that the program changes in an entry that stays as it is, so another value of them is no change of the entry.
        automatic: the program keeps the entry up to date, so nobody takes it out.
        switch: its values are true and false: 1 is written as ``True`` and 0 as ``False``.
        blanks: where its effect gives NaN for a number, the cell becomes blank. Without it such a cell keeps its original.
    """

    effect: Effect
    words: Callable[[dict[str, Any]], str]
    undo: Callable[[Book, Entry], None] | None = None
    redo: Callable[[Book, Entry, dict[str, Any]], None] | None = None
    own: tuple[str, ...] = ()
    automatic: bool = False
    switch: bool = False
    blanks: bool = False


_kinds: dict[str, Kind] = {}
followers: list[Follower] = []


def register(kind: str, effect: Effect, words: Callable[[dict[str, Any]], str], *, undo: Callable[[Book, Entry], None] | None = None,
             redo: Callable[[Book, Entry, dict[str, Any]], None] | None = None, own: tuple[str, ...] = (), automatic: bool = False, switch: bool = False, blanks: bool = False) -> None:
    """Add an operation (:class:`Kind`)."""
    _kinds[kind] = Kind(effect, words, undo, redo, own, automatic, switch, blanks)


def follow(follower: Follower) -> None:
    """Add a function that keeps values in step with others: it runs around every change of the log."""
    followers.append(follower)


def of(kind: str) -> Kind:
    if kind not in _kinds:
        raise ValueError(f"The log has no operation {kind!r}; it has {', '.join(_kinds)}.")
    return _kinds[kind]


def effect(kind: str) -> Effect:
    return of(kind).effect


def automatic() -> set[str]:
    return {name for name, kind in _kinds.items() if kind.automatic}


def words(kind: str, parameters: dict[str, Any]) -> str:
    return _kinds[kind].words(parameters) if kind in _kinds else kind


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
