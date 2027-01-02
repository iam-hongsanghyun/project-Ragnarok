r"""Water values from several inflow scenarios: the mean of what MT plans in each of them.

Algorithm:
    MT is solved once for each inflow scenario :math:`k` with probability :math:`\pi_k`. The value of water in storage :math:`s` at instant :math:`t` is
    the dual of its energy balance, and ST gets the mean:

    $$ \lambda_{s,k}(t) = \max\Big(0, -\frac{\partial C_k}{\partial E_{s,k}(t)}\Big), \qquad
       \bar\lambda_s(t) = \sum_k \pi_k\,\lambda_{s,k}(t), \qquad \sum_k \pi_k = 1 $$
    ASCII: value[s,k,t] = max(0, -dC[k]/dE[s,k,t]);  mean[s,t] = sum_k p[k] * value[s,k,t]

    Spread at an instant, over the scenarios:

    $$ \sigma_s(t) = \sqrt{\sum_k \pi_k\,\big(\lambda_{s,k}(t) - \bar\lambda_s(t)\big)^2} $$
    ASCII: sd[s,t] = sqrt(sum_k p[k] * (value[s,k,t] - mean[s,t])^2)

    :math:`C_k`: cost of the rest of the run in scenario :math:`k` (currency), :math:`E`: stored energy (MWh; thousand m3 in a reservoir of a cascade),
    :math:`\lambda`: value of one more stored unit (currency per MWh or per thousand m3), :math:`\pi`: probability (share).

    Levels, the use of a limit and the prices of limits are averaged in the same way: :math:`\hat A(t) = \sum_k \pi_k \hat A_k(t)`.

A scenario in which the storage spills counts with value 0. So does one with a value of 0 for another reason.
Each scenario knows its own future from the first hour, so no scenario holds water back because the future is unknown.
"""
from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from backend.app.hook_registry.table import use

STORAGE = use("engine.plan_paths_STORAGE")

Rows = list[dict[str, Any]]
Key = tuple[str, str]


@dataclass
class Solved:
    """What MT planned with one inflow. ``spare``: rows of storages that get no plan, with their level and value."""

    probability: float
    rows: Rows
    spare: Rows = field(default_factory=list)


def by_plan(rows: Rows) -> dict[Key, Rows]:
    """Rows of each ``(kind, name)``, in the order they come."""
    out: dict[Key, Rows] = {}
    for r in rows:
        out.setdefault((r["kind"], r["name"]), []).append(r)
    return out


def _mean(parts: list[tuple[float, Rows]]) -> Rows:
    """The mean of the same plan in several scenarios; the weights are divided by their sum."""
    total = math.fsum(p for p, _ in parts)
    times = [r["time"] for r in parts[0][1]]
    if any([r["time"] for r in rows] != times for _, rows in parts):
        raise ValueError(f"The plans of {parts[0][1][0]['name']} have other times in another scenario.")
    values, prices = (np.array([[float(r[c]) for r in rows] for _, rows in parts]) for c in ("value", "price"))
    share = np.array([p / total for p, _ in parts])
    return [{**r, "value": float(v), "price": float(c)} for r, v, c in zip(parts[0][1], share @ values, share @ prices, strict=True)]


def expected(solved: list[Solved]) -> Rows:
    """The plans ST gets: the mean over the scenarios. The equations are in the module docstring.

    A storage that has a plan in one scenario has one in all of them: whether it is long enough for a plan can depend on its dispatch. A limit that has a
    plan in some scenarios only gets the mean of those.
    """
    planned = [by_plan(s.rows) for s in solved]
    spare = [by_plan(s.spare) for s in solved]
    out: Rows = []
    for key in dict.fromkeys(k for plans in planned for k in plans):
        found = [(s.probability, plans.get(key) or (more.get(key) if key[0] == STORAGE else None)) for s, plans, more in zip(solved, planned, spare, strict=True)]
        out += _mean([(p, rows) for p, rows in found if rows and p > 0])
    return out


def over_time(times: list[str], values: list[float], *, level: bool = False) -> float:
    r"""Mean of a line over the run, each point weighted by the time it covers.

    Args:
        times: the instants, in order (ISO 8601).
        values: a value per stored unit (currency per MWh or per thousand m3), or a level (MWh or thousand m3) with ``level``.
        level: a level runs straight from one point to the next. A value holds from its instant until the next one.

    Algorithm:
        $$ \bar\lambda = \frac{\sum_{i<n} (t_{i+1} - t_i)\,\lambda(t_i)}{t_n - t_1}, \qquad
           \bar E = \frac{\sum_{i<n} (t_{i+1} - t_i)\,\tfrac12\,(E(t_i) + E(t_{i+1}))}{t_n - t_1} $$
        ASCII: mean value = sum_i (t[i+1]-t[i])*value[i] / (t[n]-t[1]); mean level = sum_i (t[i+1]-t[i])*(level[i]+level[i+1])/2 / (t[n]-t[1])

        :math:`t`: instants (h), :math:`\lambda`: value (currency per unit), :math:`E`: level (unit). The value at the end of the run, 0 because nothing comes after
        it, covers no time and does not count.
    """
    line = np.asarray(values, dtype=float)
    if len(line) < 2:
        return float(line.mean())
    hours = np.diff(np.array(times, dtype="datetime64[ns]")).astype(float)
    return float(np.average((line[:-1] + line[1:]) / 2 if level else line[:-1], weights=hours))


def means(storage: dict[str, Any]) -> dict[str, Any]:
    """One storage of :func:`table` without its points: the mean of each figure over the run (:func:`over_time`), and the largest deviation."""
    def mean(values: list[float]) -> float:
        return over_time(storage["times"], values)

    return {
        **{k: storage[k] for k in ("name", "unit", "reason")}, **{k: mean(storage[k]) for k in ("mean", "low", "high", "deviation")},
        "largestDeviation": max(storage["deviation"]), "scenarios": [mean(v) for v in storage["scenarios"]],
    }


def table(solved: list[Solved], names: Iterable[str]) -> list[dict[str, Any]]:
    """Value of water per storage: ``{name, unit, times, mean, low, high, deviation, scenarios: [values of each of solved]}``, also of storages without a plan.

    Args:
        solved: the scenarios that count, in order.
        names: storages in the order to show.
    """
    seen = [by_plan([*s.rows, *s.spare]) for s in solved]
    share = np.array([s.probability for s in solved])
    share = share / math.fsum(share)
    out = []
    for name in names:
        rows = [plans.get((STORAGE, name)) for plans in seen]
        if any(r is None for r in rows):
            continue
        values = np.array([[r["price"] for r in found or []] for found in rows])
        mean = share @ values
        out.append({
            "name": name, "unit": (rows[0] or [])[0]["unit"], "times": [r["time"] for r in rows[0] or []], "mean": mean.tolist(),
            "low": values.min(axis=0).tolist(), "high": values.max(axis=0).tolist(), "deviation": np.sqrt(share @ (values - mean) ** 2).tolist(),
            "scenarios": values.tolist(), "levels": [[r["value"] for r in found or []] for found in rows],
        })
    return out
