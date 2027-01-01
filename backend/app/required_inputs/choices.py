"""The words and the numbers an option may hold: a word that is none of them, a text where a number stands and a number outside its range are refused,
never replaced by another choice, by zero or by the nearest number.

The words are ``allowed`` of the rows that the modules hand over as hooks of the kind ``option_choices``; the queue hands over the whole reference of the
run options, so an option that is documented is checked, and a new one needs no line here. The type of a row says whether it holds a number, a whole number
or a switch; ``least``, ``above`` and ``most`` are the range outside which the reader could not use the number as it is stated.

The names are the paths of the same rows (:func:`unknown_names`): a name that a block does not have is refused, for nothing would read it.
"""
from __future__ import annotations

import contextlib
import contextvars
import math
from collections.abc import Callable, Iterator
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

_held: contextvars.ContextVar[dict[tuple[str, int], tuple[Any, Any]] | None] = contextvars.ContextVar("read_once", default=None)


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


@contextlib.contextmanager
def read_once() -> Iterator[None]:
    """For a caller that asks the same checks of one unchanged model many times: inside, :func:`once` works out each thing once."""
    token = _held.set({})
    try:
        yield
    finally:
        _held.reset(token)


def once(name: str, of: Any, make: Callable[[], Any]) -> Any:
    """``make()``; inside :func:`read_once` the answer kept for ``name`` and the object ``of``. The answer is not to be changed."""
    held = _held.get()
    if held is None:
        return make()
    key = (name, id(of))
    if key not in held:
        held[key] = (of, make())  # `of` is held, so its id stays its own
    return held[key][1]


def documented() -> list[dict[str, Any]]:
    """The documented options, each once."""
    return once("documented", None, lambda: list({row["path"]: row for hook in module_hooks.hooks("option_choices") for row in hook.fn()}.values()))


def choice_refusal(field: str, label: str, value: Any, allowed: list[Any]) -> str:
    """The sentence that refuses ``value``. ``field``: the path in the reference; ``label``: the cell in the words of the caller (``constraints[0].metric``)."""
    from .inputs import input_at

    about = input_at(field.removeprefix("options."))
    what, where = (about.what, f" in {about.where}") if about else (label, "")
    return f"{what} is {value!r}, which is not one of {', '.join(map(str, allowed))}. Choose one{where}."


def _value_fault(kind: str, value: Any) -> str | None:
    """Why ``value`` cannot be read as an option of the type ``kind``; ``None`` when it can, or when the type is not one of a single value."""
    kind = kind.removesuffix(" | null")
    if kind == "boolean":
        return None if isinstance(value, bool) or (isinstance(value, int) and value in (0, 1)) else "is neither true nor false"
    if kind not in ("number", "integer"):
        return None
    try:
        read = math.nan if isinstance(value, bool) else float(value)
    except (TypeError, ValueError):
        read = math.nan
    if math.isnan(read):
        return "is no number"
    return "is no whole number" if kind == "integer" and not read.is_integer() else None


def _range_fault(row: dict[str, Any], value: Any) -> str | None:
    """The range of ``row`` that the number ``value`` is not in."""
    least, above, most = row.get("least"), row.get("above"), row.get("most")
    read = float(value) if least is not None or above is not None or most is not None else 0.0
    if least is not None and read < least:
        return f"is below {least:g}, the least it can be"
    if above is not None and read <= above:
        return f"is not above {above:g}"
    return f"is above {most:g}, the most it can be" if most is not None and read > most else None


def value_refusal(field: str, label: str, value: Any, fault: str) -> str:
    """The sentence that refuses a value which is no choice of words (see :func:`choice_refusal`)."""
    from .inputs import input_at

    about = input_at(field.removeprefix("options."))
    name = field if field.startswith("scenario.") else label
    what, where = (about.what, about.where) if about else (name, name)
    return f"{what} is {value!r}, which {fault}. Correct it in {where}."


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


def _problems(root: str, at: dict[str, Any], below: str = "", words_only: bool = False) -> list[str]:
    """What is wrong with the words and, unless ``words_only``, the numbers and the switches in ``at`` (see :func:`stated`)."""
    out = []
    for row, label, value in stated(root, at, below):
        field, allowed = row["path"], row.get("allowed")
        if field in ELSEWHERE:
            continue
        if not allowed:
            if not words_only and (fault := _value_fault(str(row.get("type")), value) or _range_fault(row, value)):
                out.append(value_refusal(field, label, value, fault))
            continue
        word = str(value).strip().lower() if field in ANY_CASE else str(value)
        if word not in (*allowed, *ALSO.get(field, ())):
            out.append(choice_refusal(field, label, value, allowed))
    return out


def _names() -> dict[str, dict[str, bool]]:
    """Path of a block, without the marks of its lists -> the names it has, each with whether it is one to enter (not an older spelling, nor one that
    nothing reads)."""
    out: dict[str, dict[str, bool]] = {}
    for row in documented():
        parts = row["path"].replace("[]", "").split(".")
        for i in range(1, len(parts)):
            names = out.setdefault(".".join(parts[:i]), {})
            whole = i == len(parts) - 1
            names[parts[i]] = names.get(parts[i], False) or not whole or row.get("source") not in ("unread", "alias")
    return out


def _unknown_below(at: Any, path: str, label: str, names: dict[str, dict[str, bool]]) -> Iterator[str]:
    """One sentence for each block and row from ``at`` down that holds a name it does not have. A block whose names are not documented has names of the
    user's own (a carrier, a unit, an option of the solver) and is not looked into."""
    known = names.get(path)
    if known is None:
        return
    if isinstance(at, list):
        for i, row in enumerate(at):
            yield from _unknown_below(row, path, f"{label}[{i}]", names)
    elif isinstance(at, dict):
        if strange := sorted(str(name) for name in at if name not in known):
            yield f"{label} has no field {', '.join(strange)}. Its fields: {', '.join(sorted(name for name, entered in known.items() if entered))}."
        for name, value in at.items():
            yield from _unknown_below(value, f"{path}.{name}", f"{label}.{name}", names)


def unknown_names(options: dict[str, Any] | None, scenario: dict[str, Any] | None = None) -> list[str]:
    """One sentence for each block of a run's options, and of its scenario, that holds a name it does not have: nested blocks and the rows of lists too,
    and also where the block is switched off, for the misspelt name can be the switch. The names of the options themselves are checked by the reference
    (``options.validate_options_patch``). Only where the whole reference is loaded, which is before a run and not in its worker."""
    names = _names()
    out = [said for block, cfg in (options or {}).items() for said in _unknown_below(cfg, f"options.{block}", block, names)]
    return [*out, *_unknown_below(scenario or {}, "scenario", "scenario", names)]


def unknown_choices(options: dict[str, Any] | None, scenario: dict[str, Any] | None = None, words_only: bool = False) -> list[str]:
    """One sentence for each word in a run's options and scenario that is none of the allowed ones, and for each value that cannot be read or used as
    stated (``words_only``: for each word alone); a block that is switched off is not read."""
    return [*_problems("options", options or {}, words_only=words_only), *_problems("scenario", scenario or {}, words_only=words_only)]


def unknown_in(block: str, cfg: dict[str, Any]) -> list[str]:
    """The same for one block of the options, which the caller knows to be in use."""
    return _problems("options", cfg, block)


def unknown_names_in(block: str, cfg: Any) -> list[str]:
    """:func:`unknown_names` of one block of the options."""
    return list(_unknown_below(cfg, f"options.{block}", block, _names()))
