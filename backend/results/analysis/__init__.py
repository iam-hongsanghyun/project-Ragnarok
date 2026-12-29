"""How an analysis reads a value that only the user can give: a missing one stops with the name of the input and where it is entered."""
from __future__ import annotations

import math
from collections.abc import Iterable
from typing import Any


def is_given(value: Any) -> bool:
    """Whether the user gave a value; blank and ``None`` are not given, 0 is."""
    return value is not None and not (isinstance(value, str) and not value.strip()) and not (isinstance(value, float) and math.isnan(value))


def missing(name: str, where: str, verb: str = "is") -> ValueError:
    """The error for an input that is not given (``verb`` "are" for a name in the plural)."""
    return ValueError(f"{name} {verb} not given. Enter {'it' if verb == 'is' else 'them'} in {where}.")


def required(value: Any, name: str, where: str, verb: str = "is") -> float:
    """The number the user gave.

    Args:
        value: what the input holds.
        name: the input in words, with its unit.
        where: the screen and the field an agent sets.
        verb: "are" for a name in the plural.

    Raises:
        ValueError: the input is blank, or is no finite number.
    """
    if not is_given(value):
        raise missing(name, where, verb)
    try:
        out = float(value)
    except (TypeError, ValueError):
        out = math.nan
    if not math.isfinite(out):
        raise ValueError(f"{name} is {value!r}, which is no number. Correct it in {where}.")
    return out


def listed(names: Iterable[str]) -> str:
    """Names for a message, in order and each once."""
    return ", ".join(sorted({str(n) for n in names}))
