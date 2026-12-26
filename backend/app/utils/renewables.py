"""Carrier renewable classification (explicit ``carriers.renewable`` attribute, plus variable-renewable helper)."""
from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

_MARKERS = ("solar", "pv", "wind")
_TRUE_STRINGS = frozenset({"true", "yes", "1", "renewable"})
_FALSE_STRINGS = frozenset({"false", "no", "0", "non-renewable", "non_renewable"})


def is_variable_renewable(carrier: Any) -> bool:
    """Whether the carrier's name holds ``solar``, ``pv`` or ``wind``."""
    key = str(carrier).strip().lower()
    return any(marker in key for marker in _MARKERS)


def carrier_renewable_class(row: Mapping[str, Any] | None) -> bool | None:
    """Read the explicit ``renewable`` flag from a ``carriers`` sheet row.

    Returns:
        ``True`` for renewable, ``False`` for non-renewable, or ``None`` when blank/absent
        (``Not classified``). Never guesses from ``co2_emissions`` or the carrier's name.
    """
    if not row:
        return None
    raw = row.get("renewable")
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, (int, float)):
        if math.isnan(raw):
            return None
        if raw == 1:
            return True
        if raw == 0:
            return False
        return None
    key = str(raw).strip().lower()
    if key in _TRUE_STRINGS:
        return True
    if key in _FALSE_STRINGS:
        return False
    return None
