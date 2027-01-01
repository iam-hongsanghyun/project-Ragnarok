r"""The least size of everything whose size costs nothing.

An offer without a fixed cost and without take-or-pay costs the same at 5 MW and at 6 MW, so the cost alone does not say which, and a solver may return any of the two. A buyer
reads the number as the advice, so a second solve takes the least:

Algorithm:
    $$ \min \sum_{j \in F} a_j x_j \quad \text{s.t.} \quad C(x, q, i, \dots) \le C^* $$
    ASCII: min sum of a[j]*x[j] over the free sizes F, with the cost C not above C*, the cost of the plan

    x: size [MW; stores MWh]; a: modelled years in which an offer is in force, else 1; F: sizes whose cost in the run is 0; C*: least cost of the first solve [currency] (allowed: 1e-9 of it, for rounding). No cost is invented, so total
    and prices stay those of the first solve: its dual values are kept. Every rule of the first problem holds, so min_mw, whole lots, groups and what is promised stay; a choice
    that was made with yes or no (an offer of a group) is kept. Only the year in which an offer begins is open again: one that is signed early and used late costs the same as one that is
signed late, and a_j takes the latter.

Sizes that cost something, and those of a contract in force, are decided by the cost or given, and are not in F.
"""
from __future__ import annotations

import logging
from typing import Any

import numpy as np

from .flows import OFFER, PROGRAM

_log = logging.getLogger(__name__)
#: Part of the cost that the second solve may add, for rounding.
ROUNDING = 1e-9
_COST, _CHOICE = "procurement_least_cost", "procurement_least_choice"
FAILED = "Procurement: the least sizes were not found (the solver said {said}), so a size that costs nothing may be larger than it needs to be. The cost is not touched by this."


def free_sizes(run: Any) -> list[tuple[str, str, int]]:
    """``(variable, name, a)`` of every size that is chosen and costs nothing."""
    out = [("Generator-p_nom", OFFER + x.label, len(x.years)) for s in run.sites for x in s.offers if run.size_is_free(x)]
    out += [("Generator-p_nom", PROGRAM + x.label, 1) for _, x in run.programs.all if x.payment == 0]
    for site in run.sites:
        out += [(variable, name, 1) for variable, name, _ in run.chosen_sizes(site) if run.cost_of_size(variable.split("-")[0], name) == 0]
    return list(dict.fromkeys(out))


def take_least(run: Any, *, solver_name: str, solver_options: dict[str, Any] | None = None, io_api: str | None = None, **_: Any) -> str:
    """Solve again for the least sizes, and put that plan into the network. Without one the first plan stands.

    Returns:
        What to tell of it; blank = all is well, or there was nothing to do.
    """
    n, m = run.n, run.n.model
    sizes = [x for x in free_sizes(run) if x[0] in m.variables]
    terms = [m[variable].sel({m[variable].dims[0]: name}, drop=True) for variable, name, _ in sizes]
    if not any(float(t.solution) > 1e-6 for t in terms) or m.is_quadratic:
        return ""
    cost, least = m.objective.expression, float(m.objective.value)
    found = {name: v.solution.copy() for name, v in m.variables.items()}
    duals = {name: m.constraints[name].dual.copy() for name in m.constraints if _has_dual(m.constraints[name])}
    added = [_COST]
    m.add_constraints(cost <= least + ROUNDING * max(abs(least), 1.0), name=_COST)
    for name in (x for x in m.binaries if x not in run.choices_of_year):
        added.append(f"{_CHOICE}_{name}")
        m.add_constraints(1.0 * m.variables[name] == np.round(found[name]), name=added[-1])
    weighed = [float(a) * t for t, (_, _, a) in zip(terms, sizes, strict=True)]
    m.objective.expression = sum(weighed[1:], weighed[0])
    try:
        status, condition = m.solve(solver_name=solver_name, **({"io_api": io_api} if io_api else {}), **(solver_options or {}))
    except Exception as exc:  # noqa: BLE001 - the plan of the first solve is never lost to this step
        status, condition = "error", str(exc)
    m.remove_constraints(added)
    m.objective.expression = cost
    m.objective.set_value(least)
    good = str(status) == "ok"
    _log.info("procurement: least sizes of %d - status=%s condition=%s", len(sizes), status, condition)
    if not good:
        for name, values in found.items():
            m.variables[name].solution = values
    for name, values in duals.items():
        m.constraints[name].dual = values
    if good:
        prices = n.buses_t.marginal_price.copy()
        n.optimize.assign_solution()
        n.optimize.post_processing()  # divides the prices by the weights, which the first solve has done
        n.buses_t.marginal_price.loc[:, :] = prices
    return "" if good else FAILED.format(said=condition)


def _has_dual(constraint: Any) -> bool:
    try:
        return constraint.dual is not None
    except AttributeError:
        return False
