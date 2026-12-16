"""Forced-outage rate and repair time per generator, read once for every adequacy study.

Two optional columns of the ``generators`` sheet set them per unit; a blank cell takes the study's own default:

* ``forced_outage_rate``  - share of time the unit is on forced outage, per unit, ``0 <= f < 1`` (0.05 = 5 %).
  A stated 0 means the unit never fails.
* ``mean_time_to_repair`` - mean length of an outage, hours, ``> 0``.

PyPSA has no such attributes, so the network build drops the columns. They are therefore read from the model's own
rows, as the reserves module reads its columns; a network that carries them itself is the fallback.
"""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd
import pypsa

RATE_COLUMN = "forced_outage_rate"
REPAIR_COLUMN = "mean_time_to_repair"


def _stated(network: pypsa.Network, model: dict[str, Any] | None, column: str, names: list[str]) -> pd.Series:
    """The column's stated values by generator, NaN where blank. Raises ``ValueError`` on text that is no number."""
    raw: dict[str, Any] = {}
    if column in network.generators.columns:
        raw.update({str(k): v for k, v in network.generators[column].items()})
    for row in (model or {}).get("generators") or []:
        if isinstance(row, dict) and column in row:
            raw[str(row.get("name"))] = row[column]
    out = pd.Series(np.nan, index=names, dtype=float)
    for name in names:
        value = raw.get(name)
        if value is None or (isinstance(value, str) and not value.strip()):
            continue
        try:
            out[name] = float(value)
        except (TypeError, ValueError):
            raise ValueError(f"generators {name}: {column} = {value!r} is not a number.") from None
    return out


def unit_outage_rates(
    network: pypsa.Network,
    model: dict[str, Any] | None,
    names: list[str],
    *,
    default_rate: float,
    default_repair_hours: float,
) -> tuple[np.ndarray, np.ndarray]:
    """``(forced outage rate, mean time to repair in hours)`` of ``names``, in that order (own arrays, writable).

    Args:
        network: the (solved) network.
        model: the run's workbook rows; ``None`` reads the network only.
        names: generator names.
        default_rate: rate of a unit with a blank cell (per unit).
        default_repair_hours: repair time of a unit with a blank cell (h).

    Raises:
        ValueError: a rate outside [0, 1) or a repair time that is not positive, naming the unit.
    """
    rate = _stated(network, model, RATE_COLUMN, names)
    repair = _stated(network, model, REPAIR_COLUMN, names)
    for name, v in rate[rate.notna() & ~((rate >= 0) & (rate < 1))].items():
        raise ValueError(f"generators {name}: {RATE_COLUMN} = {v:g} must be a share of time, 0 <= rate < 1 (5 % is 0.05).")
    for name, v in repair[repair.notna() & ~((repair > 0) & np.isfinite(repair))].items():
        raise ValueError(f"generators {name}: {REPAIR_COLUMN} = {v:g} must be hours > 0.")
    return rate.fillna(default_rate).to_numpy(dtype=float, copy=True), repair.fillna(default_repair_hours).to_numpy(dtype=float, copy=True)
