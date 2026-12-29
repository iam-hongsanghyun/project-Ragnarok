"""Carrier renewable classification (explicit ``carriers.renewable`` attribute, plus variable-renewable helper)."""
from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Mapping
from typing import Any

_MARKERS = ("solar", "pv", "wind")
_TRUE_STRINGS = frozenset({"true", "yes", "1", "renewable"})
_FALSE_STRINGS = frozenset({"false", "no", "0", "non-renewable", "non_renewable"})


def is_variable_renewable(carrier: Any) -> bool:
    """Whether the carrier's name holds ``solar``, ``pv`` or ``wind``."""
    key = str(carrier).strip().lower()
    return any(marker in key for marker in _MARKERS)


def weather_driven(carriers: Iterable[Mapping[str, Any]] | None) -> Callable[[Any], bool]:
    """Whether a carrier's output follows the weather, so that it has a profile and not random outages.

    The column ``weather_driven`` of the ``carriers`` sheet decides (true | false); where it is blank, the name does
    (:func:`is_variable_renewable`). Run-of-river, tide and wave, and wind or solar under another name, need the column.
    """
    said = {str(r.get("name") or ""): _flag(r.get("weather_driven")) for r in carriers or [] if isinstance(r, Mapping)}

    def driven(carrier: Any) -> bool:
        stated = said.get(str(carrier))
        return is_variable_renewable(carrier) if stated is None else stated

    return driven


def carrier_renewable_class(row: Mapping[str, Any] | None) -> bool | None:
    """Read the explicit ``renewable`` flag from a ``carriers`` sheet row.

    Returns:
        ``True`` for renewable, ``False`` for non-renewable, or ``None`` when blank/absent
        (``Not classified``). Never guesses from ``co2_emissions`` or the carrier's name.
    """
    if not row:
        return None
    return _flag(row.get("renewable"))


def _flag(raw: Any) -> bool | None:
    """A yes or no cell; ``None`` where it is blank or says neither."""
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
