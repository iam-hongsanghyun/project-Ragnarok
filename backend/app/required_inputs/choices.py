"""The words an option may hold: a word that is none of them is refused, never replaced by another choice.

The words are ``allowed`` of the rows that the modules hand over as hooks of the kind ``option_choices``; the queue hands over the whole reference of the
run options, so an option that is documented is checked, and a new one needs no line here.
"""
from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from backend.app.hook_registry.table import use

from .message import is_given

module_hooks = use("hook_registry.module_hooks")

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
    for i, row in enumerate(rows if isinstance(rows, list) else []):
        if rest and not (name in OFF_UNSTATED and isinstance(row, dict) and "enabled" not in row):
            yield from _stated(row, rest, f"{label}{name}[{i}].", False)


def documented() -> list[dict[str, Any]]:
    """The documented options, each once."""
    return list({row["path"]: row for hook in module_hooks.hooks("option_choices") for row in hook.fn()}.values())


def choice_refusal(field: str, label: str, value: Any, allowed: list[Any]) -> str:
    """The sentence that refuses ``value``. ``field``: the path in the reference; ``label``: the cell in the words of the caller (``constraints[0].metric``)."""
    from .inputs import input_at

    about = input_at(field.removeprefix("options."))
    what, where = (about.what, f" in {about.where}") if about else (label, "")
    return f"{what} is {value!r}, which is not one of {', '.join(map(str, allowed))}. Choose one{where}."


def stated(root: str, at: dict[str, Any], below: str = "", rows: list[dict[str, Any]] | None = None) -> Iterator[tuple[dict[str, Any], str, Any]]:
    """``(documented option, label, value)`` of every cell in ``at`` that holds a value and is read. ``at`` is ``root`` (``options`` or ``scenario``) or, with
    ``below``, that block of it."""
    start = f"{root}.{below}." if below else f"{root}."
    rows = [r for r in (documented() if rows is None else rows) if r["path"].startswith(start)]
    off = set() if below else {r["path"][len(start):] for r in rows if isinstance(r.get("default"), dict) and r["default"].get("enabled") is False}
    for row in rows:
        if row.get("source") == "unread":
            continue
        path = row["path"][len(start):].split(".")
        block = at.get(path[0])
        if len(path) > 1 and path[0] in off and isinstance(block, dict) and "enabled" not in block:
            continue
        for label, value in _stated(at, path, f"{below}." if below else "", bool(below)):
            yield row, label, value


def _problems(root: str, at: dict[str, Any], below: str = "") -> list[str]:
    """The unknown words in ``at`` (see :func:`stated`)."""
    out = []
    for row, label, value in stated(root, at, below):
        field, allowed = row["path"], row.get("allowed")
        if not allowed or field in ELSEWHERE:
            continue
        word = str(value).strip().lower() if field in ANY_CASE else str(value)
        if word not in (*allowed, *ALSO.get(field, ())):
            out.append(choice_refusal(field, label, value, allowed))
    return out


def unknown_choices(options: dict[str, Any] | None, scenario: dict[str, Any] | None = None) -> list[str]:
    """One sentence for each word in a run's options and scenario that is none of the allowed ones; a block that is switched off is not read."""
    return [*_problems("options", options or {}), *_problems("scenario", scenario or {})]


def unknown_in(block: str, cfg: dict[str, Any]) -> list[str]:
    """The same for one block of the options, which the caller knows to be in use."""
    return _problems("options", cfg, block)
