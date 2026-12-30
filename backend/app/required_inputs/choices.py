"""The words an option may hold: a word that is none of them is refused, never replaced by another choice.

The words are those of the run-options reference (``allowed`` of each entry), so an option that is documented is checked, and a new one needs no line here.
"""
from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from backend.app.hook_registry.table import use

from .message import is_given

#: Paths whose reader takes the word in capitals too.
ANY_CASE = frozenset(f"options.{path}" for path in (
    "solverType", "solveAcceptance", "crossover", "cycleBasisMethod", "rollingConfig.window", "convergenceConfig.targetMetric", "lmpDecompositionConfig.referenceMode",
    "stochasticConfig.scenarios[].overrides[].scopeType", "stochasticConfig.scenarios[].overrides[].operation", "piecewiseOptions[].method",
    "rfnboConfig.temporal", "rfnboConfig.unknownBuildYearAs",
))
#: Older spellings that a reader still takes.
ALSO = {"options.solverType": ("choose", "highs")}
#: Checked where the engines are known (``engines.engine_problem``).
ELSEWHERE = frozenset({"options.backend"})
#: Lists whose rows are off unless they say that they are on.
OFF_UNSTATED = frozenset({"constraints"})


def _stated(at: Any, path: list[str], label: str, inside: bool) -> Iterator[tuple[str, Any]]:
    """``(label, value)`` of every cell that ``path`` names below ``at``; nothing below a block or row that is switched off, but for the one the caller
    stands in (``inside``)."""
    if not isinstance(at, dict) or (not inside and "enabled" in at and not at["enabled"]):
        return
    name, rest = path[0], path[1:]
    if not name.endswith("[]"):
        found = at.get(name)
        if rest:
            yield from _stated(found, rest, f"{label}{name}.", False)
        elif is_given(found):
            yield f"{label}{name}", found
        return
    name = name[:-2]
    rows = at.get(name)
    for i, row in enumerate(rows if isinstance(rows, list) else [], start=1):
        if rest and not (name in OFF_UNSTATED and isinstance(row, dict) and "enabled" not in row):
            yield from _stated(row, rest, f"{label}{name}[{i}].", False)


def _problems(root: str, at: dict[str, Any], below: str = "") -> list[str]:
    """The unknown words in ``at``, which is ``root`` (``options`` or ``scenario``) or, with ``below``, that block of it."""
    from .inputs import input_at

    start, out = f"{root}.{below}." if below else f"{root}.", []
    entries = [e for e in use("options.reference").all_entries() if e.path.startswith(start)]
    off = set() if below else {e.path[len(start):] for e in entries if isinstance(e.default, dict) and e.default.get("enabled") is False}
    for entry in entries:
        if not entry.allowed or entry.source == "unread" or entry.path in ELSEWHERE:
            continue
        path = entry.path[len(start):].split(".")
        block = at.get(path[0])
        if len(path) > 1 and path[0] in off and isinstance(block, dict) and "enabled" not in block:
            continue
        known = [*entry.allowed, *ALSO.get(entry.path, ())]
        for label, value in _stated(at, path, f"{below}." if below else "", bool(below)):
            word = str(value).strip().lower() if entry.path in ANY_CASE else str(value)
            if word in known:
                continue
            about = input_at(entry.path.removeprefix("options."))
            what, where = (about.what, f" in {about.where}") if about else (label, "")
            out.append(f"{what} is {value!r}, which is not one of {', '.join(map(str, entry.allowed))}. Choose one{where}.")
    return out


def unknown_choices(options: dict[str, Any] | None, scenario: dict[str, Any] | None = None) -> list[str]:
    """One sentence for each word in a run's options and scenario that is none of the allowed ones; a block that is switched off is not read."""
    return [*_problems("options", options or {}), *_problems("scenario", scenario or {})]


def unknown_in(block: str, cfg: dict[str, Any]) -> list[str]:
    """The same for one block of the options, which the caller knows to be in use."""
    return _problems("options", cfg, block)
