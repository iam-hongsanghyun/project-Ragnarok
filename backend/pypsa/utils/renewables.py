"""Which carriers are variable renewables (wind and solar), by name."""
from __future__ import annotations

from typing import Any

_MARKERS = ("solar", "pv", "wind")


def is_variable_renewable(carrier: Any) -> bool:
    """Whether the carrier's name holds ``solar``, ``pv`` or ``wind``."""
    key = str(carrier).strip().lower()
    return any(marker in key for marker in _MARKERS)
