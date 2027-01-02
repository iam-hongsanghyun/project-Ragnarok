r"""Write what a solved network planned as ``RAGNAROK_ChainPaths`` rows (read by :mod:`.paths`).

Rows are at the start, once a day (at midnight, or the first instant after it when a time step crosses midnight) and at the
end. The plan is linear in between. No method or band is written: the settings apply.
"""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from backend.app.hook_registry.table import use as from_table

LIMIT = from_table("engine.LIMIT")
STORAGE = from_table("engine.plan_paths_STORAGE")
end_instants = from_table("engine.plan_paths_end_instants")


def daily(start: pd.Timestamp, ends: pd.DatetimeIndex) -> np.ndarray:
    """Which of ``ends`` get a row: the first instant of every new day, and the last one."""
    days = ends.normalize()
    keep = np.asarray(days != days.insert(0, start.normalize())[:-1])
    keep[-1] = True
    return keep


def _rows(
    kind: str, name: str, unit: str, start: pd.Timestamp, ends: pd.DatetimeIndex, first: tuple[float, float], values: np.ndarray, prices: np.ndarray,
) -> list[dict[str, Any]]:
    """``first``: value and price at ``start``; the rest hold at ``ends``."""
    keep = daily(start, ends)
    points = [(start, *first), *zip(ends[keep], values[keep], prices[keep], strict=True)]
    return [{"kind": kind, "name": name, "time": t.isoformat(), "value": float(v), "unit": unit, "price": float(p)} for t, v, p in points]


def _bounds(n: Any, start: pd.Timestamp | None, end: pd.Timestamp | None) -> tuple[pd.Timestamp, pd.DatetimeIndex, pd.Timestamp]:
    ends = end_instants(n.snapshots)
    if len(ends) == 1 and end is not None:
        ends = pd.DatetimeIndex([end])  # one block does not say how long it is
    end = ends[-1] if end is None else end
    return (n.snapshots[0] if start is None else start), ends.where(ends <= end, end), end


def limit_path_rows(
    n: Any, name: str, use_per_mwh: pd.Series, total: float, dual: float, *, sense: str = "<=", component: str = "Generator",
    unit: str = "MWh", start: pd.Timestamp | None = None, end: pd.Timestamp | None = None, unused: str = "hours",
) -> list[dict[str, Any]]:
    r"""The plan of one limit over ``start`` .. ``end``.

    $$ \hat A(t) = A(t) + (B - A(T))\,\frac{H(t)}{H(T)} \ (\le), \qquad \hat A(t) = A(t)\,\frac{B}{A(T)} \ (\ge), \qquad
       A(t) = \sum_{t' \le t} w_{t'} \sum_g a_g p_{g,t'} $$
    ASCII: A(t) = cumulative use up to t. <=: A + (B - A(T)) * H(t)/H(T), so what the plan leaves unused is spread evenly.
    >=: A * B / A(T), so use beyond the floor is not asked for. ==: A.

    With ``unused`` = ``use`` a ``<=`` limit is spread in proportion to the use instead (evenly when nothing is used):

    $$ \hat A(t) = A(t)\,\frac{B}{A(T)} \ (\le) $$
    ASCII: <=: A * B / A(T)

    Args:
        n: a solved network.
        name: the limit's name.
        use_per_mwh: ``a`` by generator or storage unit (1 for energy, tCO2/MWh for emissions).
        total: ``B``.
        dual: the limit's dual in currency per unit, d cost / d B (``<= 0`` for ``<=``, ``>= 0`` for ``>=``).
        sense: ``<=``, ``>=`` or ``==``. The price of an ``==`` limit is negative when more use would be welcome.
        component: ``Generator``, or ``StorageUnit`` for storage dispatch.
        unit: ``MWh`` or ``tCO2``.
        start: first instant of the limit; ``None`` = start of the run.
        end: last instant of the limit; ``None`` = end of the run. A time step that goes past it counts up to it.
        unused: ``hours`` or ``use`` (setting ``unusedLimit``).
    """
    p = (n.storage_units_t.p_dispatch if component == "StorageUnit" else n.generators_t.p).reindex(columns=use_per_mwh.index).fillna(0.0)
    return use_path_rows(n, name, p.to_numpy(dtype=float) @ use_per_mwh.to_numpy(dtype=float), total, dual, sense=sense, unit=unit, start=start, end=end, unused=unused)


def use_path_rows(
    n: Any, name: str, per_hour: np.ndarray, total: float, dual: float, *, sense: str, unit: str, start: pd.Timestamp | None = None, end: pd.Timestamp | None = None,
    unused: str = "hours",
) -> list[dict[str, Any]]:
    """:func:`limit_path_rows` for a use given per snapshot (``unit`` per hour), whatever it is made of."""
    begins = pd.DatetimeIndex(n.snapshots)
    start, ends, end = _bounds(n, start, end)
    inside = np.asarray((begins >= start) & (begins < end))
    inside[0] |= bool(begins[0] < start < ends[0])  # a coarse first step can begin before the run does
    w = n.snapshot_weightings["generators"].to_numpy(dtype=float)[inside]
    use = (per_hour[inside] * w).cumsum()
    if sense == "<=" and unused == "use" and use[-1] > 0:
        values = np.minimum(use * (total / use[-1]), total)
    elif sense == "<=":
        values = np.minimum(use + max(total - use[-1], 0.0) * w.cumsum() / w.sum(), total)
    elif sense == ">=":
        values = use * (total / use[-1] if use[-1] > 0 else 0.0)
    else:
        values = use
    values[-1] = total
    price = -dual if sense in ("==", "<=") else dual
    price = price if sense == "==" else max(price, 0.0)
    return _rows(LIMIT, name, unit, start, ends[inside], (0.0, price), values, np.full(len(values), float(price)))


def storage_path_rows(
    n: Any, name: str, *, start: pd.Timestamp | None = None, end: pd.Timestamp | None = None, unit: str = "MWh", negative: str = "zero",
) -> list[dict[str, Any]]:
    """The level of one storage unit or store and the value of a stored MWh (water value).

    ``unit``: what the storage counts in; the value is per this unit. ``negative``: ``zero`` plans a value below 0 as 0, ``keep`` keeps it
    (setting ``negativeWaterValues``; :func:`below_zero` says how low it goes).

    The value at an instant is the dual of the energy balance of the snapshot that FOLLOWS: what the energy is worth
    to the rest of the run (positive = the cost one more stored MWh saves). At the end of the run it is 0, or for a
    cyclic storage the value at the start. Needs a solve with ``assign_all_duals=True``.
    """
    is_unit = name in n.storage_units.index
    static, dynamic = (n.storage_units, n.storage_units_t) if is_unit else (n.stores, n.stores_t)
    level = np.maximum((dynamic.state_of_charge if is_unit else dynamic.e)[name].to_numpy(dtype=float), 0.0)
    dual = dynamic.mu_energy_balance[name].to_numpy(dtype=float)
    dual = dual if negative == "keep" else np.maximum(dual, 0.0)
    cyclic = bool(static.at[name, "cyclic_state_of_charge" if is_unit else "e_cyclic"])
    worth = np.append(dual[1:], dual[0] if cyclic else 0.0)
    initial = level[-1] if cyclic else float(static.at[name, "state_of_charge_initial" if is_unit else "e_initial"])
    start, ends, _ = _bounds(n, start, end)
    return _rows(STORAGE, name, unit, start, ends, (initial, dual[0]), level, worth)


def below_zero(n: Any, name: str) -> float:
    """The lowest value of a stored unit in the solved run (currency per unit); 0 when none is below 0 by more than solver noise."""
    frame = (n.storage_units_t if name in n.storage_units.index else n.stores_t).mu_energy_balance
    lowest = float(np.nanmin(frame[name].to_numpy(dtype=float))) if name in frame and len(frame) else 0.0
    return lowest if lowest < -1e-6 else 0.0
