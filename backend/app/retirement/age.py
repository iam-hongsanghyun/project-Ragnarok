r"""Whether a unit is there in a year, by its age or by a stated year of closing.

Algorithm:
    $$ \text{there}(y) \iff b \le y < b + L $$
    ASCII: b <= y < b + L

    :math:`b`: ``build_year`` (calendar year; blank = 0), :math:`L`: ``lifetime`` (years; blank = no end), :math:`y`: calendar year.

This is what PyPSA itself does in a run with investment periods (``get_active_assets``), so a table never shows a unit that the solve left out. A blank
``build_year`` is therefore the year 0, as PyPSA reads it: with a stated ``lifetime`` such a unit is gone long before any year of a model.
:func:`forgotten` names these units, so that a screen or a note can say so. It imports nothing of the program, so the engine may use it.
"""
from __future__ import annotations

import math
from typing import Any

from .fixed_cost import number


def exists_in(build_year: Any, lifetime: Any, year: float) -> bool:
    """Whether a unit with these two cells is there in ``year``."""
    built, life = number(build_year) or 0.0, number(lifetime)
    return built <= year < built + (math.inf if life is None else life)


def row_exists_in(row: dict[str, Any], year: float) -> bool:
    """:func:`exists_in` for a row of a component sheet."""
    return exists_in(row.get("build_year"), row.get("lifetime"), year)


def end_year(row: dict[str, Any]) -> float | None:
    """The first year in which a unit is gone by its age; ``None`` when no lifetime ends it."""
    life = number(row.get("lifetime"))
    return None if life is None or math.isinf(life) else (number(row.get("build_year")) or 0.0) + life


def forgotten(row: dict[str, Any], year: float) -> bool:
    """Whether a unit is gone in ``year`` only because its ``build_year`` is blank (or 0) while it states a ``lifetime``."""
    return not number(row.get("build_year")) and not row_exists_in(row, year)


def closed_in(retire_year: Any, year: float) -> bool:
    """Whether a unit with a stated year of closing is closed in ``year``. It closes on the first day of that year; blank = never."""
    closes = number(retire_year)
    return closes is not None and closes <= year
