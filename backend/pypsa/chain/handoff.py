r"""Write what a solved network planned as ``RAGNAROK_ChainPaths`` rows (read by :mod:`.paths`).

Rows are at midnight of every day and at the end of the run. The plan is linear in between.
"""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from .paths import LIMIT, STORAGE, end_instants


def _rows(
    kind: str, name: str, unit: str, ends: pd.DatetimeIndex, values: np.ndarray, prices: np.ndarray, method: str, band: float | None,
) -> list[dict[str, Any]]:
    keep = (ends == ends.normalize()) | (ends == ends[-1])
    extra = {"method": method, **({} if band is None else {"band": band})}
    return [
        {"kind": kind, "name": name, "time": t.isoformat(), "value": float(v), "unit": unit, "price": float(p), **extra}
        for t, v, p in zip(ends[keep], values[keep], prices[keep], strict=True)
    ]


def limit_path_rows(
    n: Any, name: str, use_per_mwh: pd.Series, total: float, price: float, *, unit: str = "MWh", method: str = "target", band: float | None = None,
) -> list[dict[str, Any]]:
    r"""The plan of one whole-run ``<=`` limit.

    $$ \hat A(t) = \sum_{t' \le t} w_{t'} \sum_g a_g p_{g,t'} + (B - A_{tot})\,H(t)/H(T) $$
    ASCII: A(t) = cumulative use up to t + (B - total use) * H(t)/H(T), so what the plan leaves unused is spread evenly.

    Args:
        n: a solved network.
        name: the limit's name.
        use_per_mwh: ``a`` by generator (1 for energy, tCO2/MWh for emissions).
        total: ``B``.
        price: shadow price of the limit, in currency per unit (its sign is dropped).
        unit: ``MWh`` or ``tCO2``.
        method: how the next stage follows the plan.
        band: price band of ``target``; ``None`` = the default.
    """
    w = n.snapshot_weightings["generators"].astype(float)
    use = (n.generators_t.p[use_per_mwh.index].mul(use_per_mwh, axis=1).sum(axis=1) * w).cumsum().to_numpy()
    hours = w.cumsum().to_numpy()
    values = np.clip(use + (total - use[-1]) * hours / hours[-1], 0.0, total)
    return _rows(LIMIT, name, unit, end_instants(n.snapshots), values, np.full(len(values), abs(float(price))), method, band)


def storage_path_rows(n: Any, name: str, *, method: str = "target", band: float | None = None) -> list[dict[str, Any]]:
    """The level of one storage unit or store and the value of a stored MWh (water value).

    The value at an instant is the dual of the energy balance of the snapshot that FOLLOWS: what the energy is worth
    to the rest of the run (positive = the cost one more stored MWh saves). At the end of the run it is 0, or for a
    cyclic storage the value at the start. Needs a solve with ``assign_all_duals=True``.
    """
    unit = name in n.storage_units.index
    static, dynamic = (n.storage_units, n.storage_units_t) if unit else (n.stores, n.stores_t)
    level = (dynamic.state_of_charge if unit else dynamic.e)[name].to_numpy(dtype=float)
    dual = dynamic.mu_energy_balance[name].to_numpy(dtype=float)
    cyclic = bool(static.at[name, "cyclic_state_of_charge" if unit else "e_cyclic"])
    worth = np.append(dual[1:], dual[0] if cyclic else 0.0)
    return _rows(STORAGE, name, "MWh", end_instants(n.snapshots), np.maximum(level, 0.0), np.maximum(worth, 0.0), method, band)
