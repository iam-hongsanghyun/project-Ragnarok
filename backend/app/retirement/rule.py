r"""The economic rule of closing, in words and cells, for every solver that applies it.

Algorithm:
    $$ \text{unit } i \text{ stays} \iff m_i \ge f_i $$
    ASCII: a unit stays while m >= f

    :math:`m_i`: what a MW of the unit earns or saves in a year over its running cost, capacity income included (currency per MW and year),
    :math:`f_i`: the fixed cost that ends with it (currency per MW and year, :func:`.fixed_cost.per_year`).

Two methods apply it, and both read a row with the functions of this folder. The run option (:mod:`.units`) lets the run choose the size that stays, charged
:math:`f_i`. The market simulation (``backend/market/structure/stages/market_baseline``) closes whole plants year by year, as part of one least-cost plan of the years.
"""
from __future__ import annotations

from typing import Any

#: Whether a unit may retire (true / false; blank = as the settings say).
FLAG_COLUMN = "can_retire"


def flag(value: Any) -> bool | None:
    """A yes / no cell; ``None`` for blank. Text that is neither counts as no."""
    text = str(value if value is not None else "").strip().lower()
    return None if text in ("", "nan", "none") else text in ("true", "1", "1.0", "yes", "y", "t", "on")


def allowed(row: dict[str, Any]) -> bool | None:
    """What ``can_retire`` of a row says; ``None`` when it is blank."""
    return flag(row.get(FLAG_COLUMN))
