r"""What every limit over a period works out the same way: the part of a yearly amount that a run gets, the part of what is left that a window may use, and what was used
so far.

A limit whose unused part carries over (:mod:`backend.market.policy.limits.period_budgets`, the contracts in :mod:`backend.market.market.fuel.contract_solve`, the market simulation in
:mod:`backend.structure.stages.market_dispatch.limits`) takes :func:`window_share` of what is left. A flat share of the whole run, without carry-over, is another
rule with other results and is not here: ``ModelContext.window_fraction`` of :mod:`backend.market.policy.constraints.custom_constraints`.

Algorithm:
    $$ B = A\,\frac{H}{8760}, \qquad U = \sum_{t \in R} w_t \sum_g a_g\,p_{g,t}, \qquad B_W = (B - U)\,\frac{H_W}{H_{left}} $$
    ASCII: B = A * H / 8760;  U = sum over t in R of w[t] * sum_g a[g] * p[g,t];  Bw = (B - U) * Hw / Hleft

    :math:`A`: yearly amount (MWh or t per year), :math:`H`: hours of the run in the year or period (h), :math:`B`: the limit of the run, :math:`R`: rows that are
    solved, :math:`w_t`: hours of a row, :math:`a_g`: use per MWh (1, or t/MWh), :math:`p_{g,t}`: output (MW), :math:`U`: used so far, :math:`H_W`: hours of the limit
    in the window, :math:`H_{left}`: hours of the limit from the start of the window, :math:`B_W`: what the window may use.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

HOURS_PER_YEAR = 8760.0


def annual_to_run(value: float, hours: float) -> float:
    """The part of a yearly amount that belongs to ``hours`` hours. With ``value`` 1 it is the length of the run in years."""
    return value * hours / HOURS_PER_YEAR


def window_share(hours: np.ndarray, now: np.ndarray | slice, left: np.ndarray | slice, of: float = 1.0) -> float | None:
    """``of`` times the hours of a limit on the rows ``now`` over those on the rows ``left``; ``None`` when no hour is left.

    Args:
        hours: hours of each row that count for the limit (h), 0 or not selected outside its period.
        now: rows whose share is asked for (bool for each row, or a slice).
        left: rows from the start of the window to the end of the limit, ``now`` among them.
        of: the amount to share out; 1 gives the share itself.
    """
    rest = float(hours[left].sum())
    return None if rest <= 0 else of * float(hours[now].sum()) / rest


def use_on(power: pd.DataFrame, factors: pd.Series, hours: np.ndarray, rows: np.ndarray) -> float:
    """What the output on ``rows`` used of a limit (MWh or t).

    Args:
        power: output of the units (MW), one row for each snapshot. A unit without a column, or without a value, gave nothing.
        factors: use per MWh by unit; units that are not in it do not count.
        hours: hours of each snapshot (h).
        rows: the snapshots that count, bool.
    """
    if not rows.any() or not len(factors):
        return 0.0
    own = power.reindex(columns=factors.index).fillna(0.0).loc[rows]
    return float((own.mul(hours[rows], axis=0) * factors).to_numpy().sum())
