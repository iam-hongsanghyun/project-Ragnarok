"""Forced-outage rate and repair time per generator, read once for every adequacy study.

Two optional columns of the ``generators`` sheet set them per unit; a blank cell takes the value that the study states for all, and is an
error where it states none:

* ``forced_outage_rate``  - share of time the unit is on forced outage, per unit, ``0 <= f < 1`` (0.05 = 5 %).
  A stated 0 means the unit never fails.
* ``mean_time_to_repair`` - mean length of an outage, hours, ``> 0``.

Three more give a unit a third state, partly out. All blank: it has none.

* ``partial_outage_rate`` - share of time in this state, per unit, ``0 <= q`` and ``f + q < 1``. 0 switches the state off.
* ``partial_outage_capacity_pu`` - share of the capacity that is left, ``0 < a < 1``. Needed when ``q > 0``.
* ``partial_outage_repair_hours`` - mean length of a partial outage, hours, ``> 0``. Blank: the repair time of the full outage.

PyPSA has no such attributes, so the network build drops the columns. They are therefore read from the model's own
rows, as the reserves module reads its columns; a network that carries them itself is the fallback.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd
import pypsa

RATE_COLUMN = "forced_outage_rate"
REPAIR_COLUMN = "mean_time_to_repair"
PARTIAL_RATE_COLUMN = "partial_outage_rate"
PARTIAL_CAPACITY_COLUMN = "partial_outage_capacity_pu"
PARTIAL_REPAIR_COLUMN = "partial_outage_repair_hours"
PARTIAL_COLUMNS = (PARTIAL_RATE_COLUMN, PARTIAL_CAPACITY_COLUMN, PARTIAL_REPAIR_COLUMN)


#: Size of one unit (MW) of a row that stands for several.
SIZE_COLUMN = "outage_unit_mw"


@dataclass(frozen=True)
class PartialOutages:
    """The partial state of units, each ``(G,)``.

    Attributes:
        rate: share of time in the state (per unit); 0 for a unit that has none.
        capacity: share of the capacity that is left (per unit).
        repair_hours: mean length of a partial outage (h).
    """

    rate: np.ndarray
    capacity: np.ndarray
    repair_hours: np.ndarray


def stated(model: dict[str, Any] | None, sheet: str, column: str, names: list[str], network: pypsa.Network | None = None) -> pd.Series:
    """The column's stated values by unit of ``sheet``, NaN where blank. Raises ``ValueError`` on text that is no number."""
    raw: dict[str, Any] = {}
    if network is not None and column in network.components[sheet].static.columns:
        raw.update({str(k): v for k, v in network.components[sheet].static[column].items()})
    for row in (model or {}).get(sheet) or []:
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
            raise ValueError(f"{sheet} {name}: {column} = {value!r} is not a number.") from None
    return out


class NotStatedError(ValueError):
    """Units that state neither a value of their own nor get one from the study."""


def blank_message(sheet: str, column: str, names: list[str]) -> str:
    """What is missing, for which units, and where it is entered."""
    what, field = {RATE_COLUMN: ("no forced outage rate (share of time; 0 = never out)", "forcedOutageRate"),
                   REPAIR_COLUMN: ("no repair time (hours)", "mttrHours")}[column]
    return (f"These {sheet} state {what}: {', '.join(names)}. Enter it per unit in the column {column} of the {sheet} sheet, "
            f"or one value for all in the settings of the study ({field}).")


def unit_outage_rates(
    network: pypsa.Network | None,
    model: dict[str, Any] | None,
    names: list[str],
    *,
    default_rate: float | None,
    default_repair_hours: float | None,
    sheet: str = "generators",
) -> tuple[np.ndarray, np.ndarray]:
    """``(forced outage rate, mean time to repair in hours)`` of ``names``, in that order (own arrays, writable).

    Args:
        network: the (solved) network; ``None`` reads the model only.
        model: the run's workbook rows; ``None`` reads the network only.
        names: unit names.
        default_rate: rate of a unit with a blank cell (per unit); ``None`` = none is stated.
        default_repair_hours: repair time of a unit with a blank cell (h); ``None`` = none is stated.
        sheet: where the units are, ``generators`` or ``links``.

    Raises:
        ValueError: a rate outside [0, 1) or a repair time that is not positive, naming the unit; units with neither a value nor a
            default. A unit that never fails (rate 0) needs no repair time.
    """
    rate = stated(model, sheet, RATE_COLUMN, names, network)
    repair = stated(model, sheet, REPAIR_COLUMN, names, network)
    for name, v in rate[rate.notna() & ~((rate >= 0) & (rate < 1))].items():
        raise ValueError(f"{sheet} {name}: {RATE_COLUMN} = {v:g} must be a share of time, 0 <= rate < 1 (5 % is 0.05).")
    for name, v in repair[repair.notna() & ~((repair > 0) & np.isfinite(repair))].items():
        raise ValueError(f"{sheet} {name}: {REPAIR_COLUMN} = {v:g} must be hours > 0.")
    if default_rate is None:
        if blank := list(rate.index[rate.isna()]):
            raise NotStatedError(blank_message(sheet, RATE_COLUMN, blank))
        default_rate = 0.0
    if default_repair_hours is None:
        if blank := list(repair.index[repair.isna() & (rate.fillna(default_rate) > 0)]):
            raise NotStatedError(blank_message(sheet, REPAIR_COLUMN, blank))
        default_repair_hours = 1.0  # never used: every unit that can fail has its own
    return rate.fillna(default_rate).to_numpy(dtype=float, copy=True), repair.fillna(default_repair_hours).to_numpy(dtype=float, copy=True)


def unit_counts(network: pypsa.Network | None, model: dict[str, Any] | None, names: list[str], capacity: np.ndarray, *, sheet: str = "generators") -> np.ndarray:
    """``(G,)`` units in each row that fail one by one: its capacity over ``outage_unit_mw``, rounded, at least 1. Blank = 1.

    Args:
        network: the (solved) network; ``None`` reads the model only.
        model: the run's workbook rows; ``None`` reads the network only.
        names: names of the rows.
        capacity: ``(G,)`` MW of each row; NaN = 1 unit.
        sheet: where the rows are, ``generators`` or ``links``.

    Raises:
        ValueError: a size that is not above 0, naming the unit.
    """
    sizes = stated(model, sheet, SIZE_COLUMN, names, network)
    for name, size in sizes.items():
        if size <= 0:
            raise ValueError(f"{sheet} {name}: {SIZE_COLUMN} = {size:g} must be above 0 MW.")
    return np.array([1 if np.isnan(c) else max(1, round(c)) for c in np.asarray(capacity, dtype=float) / sizes.to_numpy(dtype=float)], dtype=int)


def partial_outages(
    network: pypsa.Network | None, model: dict[str, Any] | None, names: list[str], rates: np.ndarray, repair_hours: np.ndarray, *, sheet: str = "generators",
) -> PartialOutages | None:
    """The partial state of ``names``, in that order; ``None`` when no unit has one.

    Args:
        network: the (solved) network; ``None`` reads the model only.
        model: the run's workbook rows; ``None`` reads the network only.
        names: unit names.
        rates: share of time each unit is out in full, from :func:`unit_outage_rates`.
        repair_hours: its mean time to repair (h), used where the partial one is blank; NaN = it states none.
        sheet: where the units are, ``generators`` or ``links``.

    Raises:
        ValueError: a value that cannot be used, or values that contradict each other, naming the unit.
    """
    rate, capacity, repair = (stated(model, sheet, column, names, network) for column in PARTIAL_COLUMNS)
    for name, f, full in zip(names, rates, repair_hours):
        q, a, hours, unit = rate[name], capacity[name], repair[name], f"{sheet} {name}"
        if not (pd.isna(q) or 0 <= q < 1):
            raise ValueError(f"{unit}: {PARTIAL_RATE_COLUMN} = {q:g} must be a share of time, 0 <= rate < 1 (5 % is 0.05).")
        if not (pd.isna(a) or 0 < a < 1):
            raise ValueError(f"{unit}: {PARTIAL_CAPACITY_COLUMN} = {a:g} must be the share of the capacity that is left, above 0 and below 1. "
                             f"An outage of the whole unit belongs in {RATE_COLUMN}.")
        if not (pd.isna(hours) or 0 < hours < np.inf):
            raise ValueError(f"{unit}: {PARTIAL_REPAIR_COLUMN} = {hours:g} must be hours > 0.")
        if pd.isna(q) and not (pd.isna(a) and pd.isna(hours)):
            raise ValueError(f"{unit}: a partial outage is described, but {PARTIAL_RATE_COLUMN} is blank. State it; 0 = no partial outages.")
        if q > 0 and pd.isna(a):
            raise ValueError(f"{unit}: {PARTIAL_RATE_COLUMN} = {q:g} needs {PARTIAL_CAPACITY_COLUMN}, the share of the capacity that is left.")
        if q > 0 and pd.isna(hours) and np.isnan(full):
            raise ValueError(f"{unit}: {PARTIAL_RATE_COLUMN} = {q:g} is stated, but {PARTIAL_REPAIR_COLUMN} and {REPAIR_COLUMN} are blank. Enter the mean length of a partial outage (h).")
        if q > 0 and f + q >= 1:
            raise ValueError(f"{unit}: {RATE_COLUMN} {f:g} and {PARTIAL_RATE_COLUMN} {q:g} add up to {f + q:g} of the time; together they must be below 1.")
    if not (rate > 0).any():
        return None
    return PartialOutages(rate.fillna(0.0).to_numpy(copy=True), capacity.fillna(1.0).to_numpy(copy=True),
                          repair.fillna(pd.Series(repair_hours, index=names)).fillna(1.0).to_numpy(dtype=float, copy=True))
