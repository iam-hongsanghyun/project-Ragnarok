"""The closest convex quadratic cost to points of marginal cost against output.

Algorithm:
    PyPSA's cost of output is quadratic, so the marginal cost is a straight line:

    $$C(p) = c_1 p + c_2 p^2, \\qquad MC(p) = c_1 + 2 c_2 p$$

    ASCII: C(p) = c1*p + c2*p^2, MC(p) = c1 + 2*c2*p

    A line $MC = a + b p$ is fitted by least squares; then $c_1 = a$ and $c_2 = b/2$. $c_2$ must not be negative (the problem
    would not be convex): a falling line gives the mean marginal cost and $c_2 = 0$, with a warning.

    Symbols: $p$ output (MW), $MC$ marginal cost (currency/MWh), $c_1$ ``marginal_cost`` (currency/MWh),
    $c_2$ ``marginal_cost_quadratic`` (currency/MWh per MW).

Port of the screen's fit (frontend ``model/editor/piecewise/logic/costcurve.ts``), which runs while a point is dragged.
"""
from __future__ import annotations

from typing import Any


def fit_quadratic_cost(points: list[tuple[float, float]]) -> dict[str, Any]:
    """Fit ``marginal_cost`` and ``marginal_cost_quadratic`` to ``points`` of (output in MW, marginal cost in currency/MWh).

    Returns:
        ``{marginal_cost, marginal_cost_quadratic, r2, warning}``; ``r2`` (0-1) is of the line before a falling one is made flat.
    """
    if not points:
        raise ValueError("give at least one point.")
    n = len(points)
    p_mean = sum(p for p, _ in points) / n
    mc_mean = sum(mc for _, mc in points) / n
    s_pp = sum((p - p_mean) ** 2 for p, _ in points)
    s_pm = sum((p - p_mean) * (mc - mc_mean) for p, mc in points)
    s_mm = sum((mc - mc_mean) ** 2 for _, mc in points)
    if s_pp == 0:
        warning = "All points have the same output: a flat marginal cost was fitted." if n > 1 else None
        return {"marginal_cost": mc_mean, "marginal_cost_quadratic": 0.0, "r2": 0.0, "warning": warning}
    b = s_pm / s_pp
    r2 = min(1.0, s_pm**2 / (s_pp * s_mm)) if s_mm > 0 else 1.0
    if b < 0:
        return {"marginal_cost": mc_mean, "marginal_cost_quadratic": 0.0, "r2": r2,
                "warning": "The marginal cost falls with output, which is not convex: the mean was taken as a flat cost."}
    return {"marginal_cost": mc_mean - b * p_mean, "marginal_cost_quadratic": b / 2, "r2": r2, "warning": None}
