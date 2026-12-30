"""A model in which nothing costs anything in PyPSA's own terms.

A cost that is not entered is 0. PyPSA stops when every cost is 0 ("Objective function could not be created"), before the
charges of the modules (a carbon price, a reserve price, a contract) are added to the objective. Here the objective starts at 0 instead.
"""
from __future__ import annotations

import functools
from typing import Any

from pypsa.optimization import optimize

_REFUSAL = "Objective function could not be created"


def start_objective_at_zero() -> None:
    r"""Make PyPSA's ``define_objective`` write an objective of 0 where no component has a cost.

    Algorithm:
        $$\min 0 \cdot x$$
        ASCII: min 0 * x, x the first variable of the problem (its unit, MW or MWh, does not matter: the coefficient is 0).

    A run with a risk preference keeps PyPSA's error: the risk is that of the costs, and there are none. Idempotent.
    """
    original = optimize.define_objective
    if getattr(original, "_ragnarok_costless", False):
        return

    @functools.wraps(original)
    def define_objective(n: Any, *args: Any, **kwargs: Any) -> None:
        try:
            original(n, *args, **kwargs)
        except ValueError as exc:
            if _REFUSAL not in str(exc) or n.has_risk_preference:
                raise
            n.model.objective = 0 * n.model.variables[next(iter(n.model.variables))].sum()

    define_objective._ragnarok_costless = True  # type: ignore[attr-defined]
    optimize.define_objective = define_objective


start_objective_at_zero()
