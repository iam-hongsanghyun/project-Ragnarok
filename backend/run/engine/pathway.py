r"""The investment periods of a pathway run and their weights in the objective.

Algorithm:
    Without a social discount rate the objective weight of a period is the number typed for it (1 when blank). With a rate :math:`r` the
    weight is the value today, at the first period, of one unit of money in each year the period stands for:

    $$ \omega_p = \sum_{k=0}^{Y_p - 1} \frac{1}{(1+r)^{\,y_p - y_1 + k}} = v^{\,y_p - y_1}\,\frac{1 - v^{Y_p}}{1 - v}, \qquad v = \frac{1}{1+r} $$
    ASCII: omega[p] = v^(y[p] - y[1]) * (1 - v^Y[p]) / (1 - v), v = 1 / (1 + r); omega[p] = Y[p] at r = 0

    :math:`\omega_p`: objective weight (years), :math:`y_p`: year of the period, :math:`Y_p`: years it stands for (``yearsWeight``), :math:`r`: rate per
    year (share), :math:`v`: discount factor of one year. A year is counted at its start, so the first year of the first period has the factor 1.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from backend.app.hook_registry.table import use

number = use("utils.number")


@dataclass
class PathwayPeriod:
    period: int
    objective_weight: float
    years_weight: float


@dataclass
class PathwayConfig:
    enabled: bool
    planning_mode: str
    snapshot_mapping_mode: str
    periods: list[PathwayPeriod]
    selected_period: int | None
    #: Rate per year that sets the objective weights; ``None`` = the typed weights.
    social_discount_rate: float | None = None


def discounted_weight(rate: float, years_after_first: float, years: float) -> float:
    """Objective weight of a period of ``years`` years that begins ``years_after_first`` years after the first one (see the module docstring)."""
    if rate == 0:
        return float(years)
    v = 1.0 / (1.0 + rate)
    return float(v ** years_after_first * (1.0 - v ** years) / (1.0 - v))


def parse_pathway_config(raw: dict[str, Any] | None) -> PathwayConfig:
    raw = raw or {}
    enabled = bool(raw.get("enabled")) or str(raw.get("planningMode")) == "pathway"
    periods: list[PathwayPeriod] = []
    for item in raw.get("periods") or []:
      try:
        period = int(number(item.get("period")))
      except Exception:
        continue
      periods.append(
        PathwayPeriod(
          period=period,
          objective_weight=float(number(item.get("objectiveWeight"), 1.0)),
          years_weight=float(number(item.get("yearsWeight"), 1.0)),
        )
      )
    periods.sort(key=lambda row: row.period)
    rate = number(raw.get("socialDiscountRate"), None)
    if rate is not None and rate <= -1:
      rate = None  # a run refuses it (run_modes.option_problems)
    if rate is not None and periods:
      first = periods[0].period
      for row in periods:
        row.objective_weight = discounted_weight(float(rate), row.period - first, row.years_weight)
    selected_raw = raw.get("selectedPeriod")
    selected_period = None
    if selected_raw not in (None, ""):
      try:
        selected_period = int(number(selected_raw))
      except Exception:
        selected_period = None
    return PathwayConfig(
      enabled=enabled,
      planning_mode="pathway" if enabled else "single_period",
      snapshot_mapping_mode=str(raw.get("snapshotMappingMode") or "explicit_period_column"),
      periods=periods,
      selected_period=selected_period,
      social_discount_rate=None if rate is None else float(rate),
    )
