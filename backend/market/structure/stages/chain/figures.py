r"""The numbers of one run, and their mean and range over the outage samples of a chain.

Algorithm:
    $$ \bar X = \frac1K \sum_{k=1}^{K} X_k, \qquad SE = \frac{1}{\sqrt K}\sqrt{\frac{1}{K-1}\sum_{k=1}^{K} (X_k - \bar X)^2} $$
    ASCII: mean = sum(X_k)/K; SE = std(X, ddof=1) / sqrt(K)

    :math:`X_k`: a figure of sample ``k`` (cost in currency, load shed in MWh, price in currency per MWh), :math:`K`: number of samples.
"""
from __future__ import annotations

import math
from typing import Any

import numpy as np

from backend.app.hook_registry.table import use

shed_carrier = use("utils.shed_carrier")
total_cost = use("results_engine.total_cost")

#: Shed energy below this share of the energy supplied is solver noise.
NOISE = 1e-6
KEYS = ("cost", "sheddingCost", "shedMwh", "emissionsTco2", "averagePrice", "reserveShortMwh")


def of_result(result: dict[str, Any]) -> dict[str, Any]:
    """Cost, shed load, emissions, average price and missing reserve of a run result (or of its light analytics bundle).

    ``cost`` is ``None`` when the result holds none, never 0. ``shedMwh`` is 0 below :data:`NOISE` of the energy supplied.
    ``reserveShortMwh`` is ``None`` when the run had no reserve, or one without a shortfall price: nothing can be missing then."""
    supply = {"shed": 0.0, "all": 0.0}
    for row in (result.get("statistics") or {}).get("rows") or []:
        if row.get("component") == "Generator":
            energy = float((row.get("values") or {}).get("Supply") or 0.0)
            supply["all"] += energy
            supply["shed"] += energy if row.get("carrier") == shed_carrier() else 0.0
    costs = {str(c.get("label")): float(c.get("value") or 0.0) for c in result.get("costBreakdown") or []}
    return {
        "cost": total_cost(result)[0], "sheddingCost": costs.get("Load shedding", 0.0),
        "shedMwh": supply["shed"] if supply["shed"] > NOISE * supply["all"] else 0.0,
        "emissionsTco2": (result.get("emissionsBreakdown") or {}).get("totalTco2"),
        "averagePrice": (result.get("runMeta") or {}).get("averageSystemPrice"),
        "reserveShortMwh": _reserve_short(result.get("reserve") or {}),
    }


def _reserve_short(reserve: dict[str, Any]) -> float | None:
    """Missing reserve (MWh) of all products; ``None`` when none of them could be missing."""
    missing = [b["shortfallMwh"] for b in (reserve, *(reserve.get("products") or [])) if b.get("shortfallMwh") is not None]
    return sum(missing) if missing else None


def failed_window(result: dict[str, Any]) -> tuple[int, int] | None:
    """``(window, number of windows)`` at which a rolling run stopped, or ``None``."""
    windows = (result.get("rolling") or {}).get("windows") or []
    at = next((i for i, w in enumerate(windows, start=1) if w.get("status") == "failed"), None)
    return None if at is None else (at, len(windows))


def shown(solved: list[dict[str, Any]], rule: str = "mean") -> int:
    r"""The number of the outage sample whose result is kept in full (setting ``outageShown``).

    Algorithm:
        $$ k^{*} = \operatorname*{arg\,min}_k |C_k - \bar C| \ (\text{mean}), \qquad C_{k^{*}} = C_{(\lceil K/2 \rceil)} \ (\text{median}), \qquad
           k^{*} = \operatorname*{arg\,max}_k C_k,\ \operatorname*{arg\,min}_k C_k \ (\text{highest, lowest}) $$
        ASCII: mean: least |C[k] - mean(C)|; median: the ceil(K/2)-th smallest cost; highest: max C; lowest: min C. A tie goes to the first sample.

        :math:`C_k`: cost of sample ``k`` (currency), :math:`K`: number of samples.

    A sample whose result has no cost cannot be ranked; when none has one, the first sample is shown.
    """
    costs = [s for s in solved if s["cost"] is not None]
    if not costs:
        return int(solved[0]["sample"])
    if rule == "median":
        return int(sorted(costs, key=lambda s: s["cost"])[(len(costs) + 1) // 2 - 1]["sample"])
    if rule in ("highest", "lowest"):
        return int((max if rule == "highest" else min)(costs, key=lambda s: s["cost"])["sample"])
    mean = math.fsum(s["cost"] for s in costs) / len(costs)
    return int(min(costs, key=lambda s: abs(s["cost"] - mean))["sample"])


def spread(samples: list[dict[str, Any]]) -> dict[str, dict[str, float | None] | None]:
    """Per figure ``{mean, standardError, lowest, highest}``; the error is ``None`` for one sample, the figure when a sample lacks it."""
    out: dict[str, dict[str, float | None] | None] = {}
    for key in KEYS:
        values = [s.get(key) for s in samples]
        if not values or any(v is None for v in values):
            out[key] = None
            continue
        x = np.asarray(values, dtype=float)
        out[key] = {
            "mean": float(x.mean()), "standardError": float(x.std(ddof=1) / math.sqrt(len(x))) if len(x) > 1 else None,
            "lowest": float(x.min()), "highest": float(x.max()),
        }
    return out
