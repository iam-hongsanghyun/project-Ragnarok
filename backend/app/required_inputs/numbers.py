"""The numbers an option may hold: a word in the place of a number, a part of a whole number and a value that no calculation can use are refused,
never read as 0 or as the default.

Which options are numbers is in the reference of the run options, like the words of :mod:`.choices`. A module states only the limits (``limits`` of its run settings) beyond which a
value has no meaning (a share of time above 1, a count below 1); an unusual value is the user's own and stays.
"""
from __future__ import annotations

import math
from typing import Any

from backend.app.hook_registry.table import use

from .choices import _value_fault, documented, stated
from .message import is_given

statements = use("hook_registry.statements")

_CHECKED_WITH_THEIR_ROWS = ("options.carbonPriceSchedule[]", "options.pathwayConfig.", "options.samplingConfig.")

AT_LEAST_1 = ("at least 1", lambda x: x >= 1)
ABOVE_0 = ("above 0", lambda x: x > 0)
NOT_BELOW_0 = ("0 or more", lambda x: x >= 0)
BELOW_1 = ("0 or more and below 1", lambda x: 0 <= x < 1)
BETWEEN = ("above 0 and below 1", lambda x: 0 < x < 1)


def ranges() -> dict[str, tuple[str, Any]]:
    """``block.field`` -> what the number must be, in words and as a test, as the modules state it."""
    return {f"{key}.{field}": limit for key, s in statements.run_settings().items() for field, limit in s.limits.items()}


def ends() -> tuple[tuple[str, str, str], ...]:
    """The lower and the upper end of a range: ``(block, lower, upper)``."""
    return tuple((key, *pair) for key, s in statements.run_settings().items() for pair in s.ends)


def always_read() -> frozenset[str]:
    """Options that every run reads, whether their block is on or off."""
    return frozenset(f"options.{key}.{field}" for key, s in statements.run_settings().items() for field in s.always_read)


def _name(field: str, label: str) -> tuple[str, str]:
    """``(what, where)``: the option in words and the place of it, as far as either is stated."""
    from .inputs import input_at, stated_inputs

    field = field.split(".", 1)[1]
    if about := input_at(field):
        return about.what, f" in {about.where}"
    block = field.split(".")[0]
    place = next((i.place for i in stated_inputs() if i.block == block), "")
    return label, f" in {place} ({field})" if place else ""


def _as_number(value: Any) -> float | None:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def _fault(row: dict[str, Any], label: str, value: Any, limits: dict[str, tuple[str, Any]]) -> str:
    """What is wrong with one value, or nothing."""
    field, kind = row["path"], str(row["type"])
    what, where = _name(field, label)
    if kind == "number[]":
        bad = next((v for v in value if _as_number(v) is None), None) if isinstance(value, list) else value
        return f"{what} holds {bad!r}, which is no number. Correct it{where}." if bad is not None or not isinstance(value, list) else ""
    found = _as_number(value)
    if found is None:  # a text and a part of a whole number: said by choices.py, which reads the type of every option
        return "" if _value_fault(kind, value) else f"{what} is {value!r}, which is no number that can be calculated with. Correct it{where}."
    if (limit := limits.get(field.split(".", 1)[1])) and not limit[1](found):
        return f"{what} is {value!r}: it must be {limit[0]}. Correct it{where}."
    return ""


def wrong_numbers(options: dict[str, Any], scenario: dict[str, Any] | None = None) -> list[str]:
    """One sentence for each number of the options and the scenario that is none, or that nothing can be calculated with. A block that is switched off is not read, but for the fields that every run reads."""
    rows, limits, read_always = documented(), ranges(), always_read()
    out = []
    for root, at in (("options", options), ("scenario", scenario or {})):
        for row, label, value in stated(root, at, rows=rows):
            if str(row["type"]) in ("number", "integer", "number | null", "number[]") and not row["path"].startswith(_CHECKED_WITH_THEIR_ROWS):
                out.append(_fault(row, label, value, limits))
    for row in rows:
        if row["path"] in read_always:
            _, block, key = row["path"].split(".")
            cfg = options.get(block)
            if isinstance(cfg, dict) and not cfg.get("enabled") and is_given(cfg.get(key)):
                out.append(_fault(row, f"{block}.{key}", cfg[key], limits))
    for block, lower, upper in ends():
        cfg = options.get(block)
        if isinstance(cfg, dict) and cfg.get("enabled"):
            low, high = _as_number(cfg.get(lower)), _as_number(cfg.get(upper))
            if low is not None and high is not None and low > high:
                what, where = _name(f"options.{block}.{lower}", f"{block}.{lower}")
                out.append(f"{what} is {low:g}, above {block}.{upper} ({high:g}). Correct one of them{where}.")
    return list(dict.fromkeys(said for said in out if said))
