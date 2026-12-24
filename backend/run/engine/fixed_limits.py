"""Limits of fixed capacity as variable bounds (``options.fixedLimitsAsBounds``, off by default).

PyPSA writes the dispatch limits of every unit that is not extendable as two constraint rows per unit and hour
(``Generator-fix-p-lower`` / ``-upper``, likewise Link, Line, Store, StorageUnit). Each holds one variable, so the
solver's first step turns them into variable bounds anyway, but by then the rows have been stored twice and their
postsolve is kept until the end. On a full-year model they were 9.95 of 12.95 million rows; handing them over as
bounds cut the peak memory of the solve from 19.2 to 10.7 GB. It does not make the solve faster.

The feasible set and the objective are the same. The rows' duals (``mu_lower`` / ``mu_upper``) come from the
variables' reduced costs. The option stays off by default because a solver may return another optimal point of a
degenerate problem when it is handed the problem in another form: on the full-year model every number was equal, but
no test can promise that for every model.
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd

logger = logging.getLogger("pypsa.solver")


@dataclass
class FixedLimits:
    """Moves the limits of one problem into bounds, and gives their duals back after the solve."""

    #: ``(component, attribute, side)`` moved, in PyPSA's order: for a storage unit, whose dispatch, charging and
    #: level limits share one ``mu_upper``, the last one is the one PyPSA keeps.
    moved: list[tuple[str, str, str]] = field(default_factory=list)
    rows: int = 0

    def wrap(self, extra_functionality: Callable[[Any, Any], None]) -> Callable[[Any, Any], None]:
        """``extra_functionality`` that moves the limits once everything else has been added."""

        def hook(n: Any, snapshots: Any) -> None:
            extra_functionality(n, snapshots)
            self.move(n)

        return hook

    def move(self, n: Any) -> None:
        """Replace the single-variable limit rows of ``n.model`` by variable bounds.

        A component stays as it is when one of its limits holds a second variable (line losses, maintenance), and the
        whole model does when it has integer variables (no duals to give back) or when a lower limit exceeds its upper
        limit: the infeasible rows are then reported as they always were.
        """
        model = n.model
        if len(model.binaries) or len(model.integers):
            return
        bounds: dict[str, dict[str, np.ndarray]] = {}
        found: list[tuple[str, str, str, str]] = []
        skipped: set[str] = set()
        for name in model.constraints:
            component, sep, rest = name.partition("-fix-")
            attr, _, side = rest.rpartition("-")
            variable = f"{component}-{attr}"
            if not sep or side not in ("lower", "upper") or variable not in model.variables:
                continue
            con, var = model.constraints[name], model.variables[variable]
            if con.nterm != 1 or not np.all(con.coeffs.values == 1) or set(con.coord_dims) != set(var.dims):
                skipped.add(component)
                continue
            limits = bounds.setdefault(variable, {
                "lower": var.lower.transpose(*var.dims).values.copy(), "upper": var.upper.transpose(*var.dims).values.copy(),
            })
            where = np.ix_(*(var.indexes[d].get_indexer(con.indexes[d]) for d in var.dims))
            active = con.labels.transpose(*var.dims).values != -1
            rhs, pick = con.rhs.transpose(*var.dims).values, np.maximum if side == "lower" else np.minimum
            limits[side][where] = np.where(active, pick(limits[side][where], rhs), limits[side][where])
            found.append((component, attr, side, name))
        found = [f for f in found if f[0] not in skipped]
        variables = {f"{component}-{attr}" for component, attr, _, _ in found}
        if any(bool((bounds[v]["lower"] > bounds[v]["upper"]).any()) for v in variables):
            return
        for v in variables:
            var = model.variables[v]
            var.lower = var.lower.transpose(*var.dims).copy(data=bounds[v]["lower"])
            var.upper = var.upper.transpose(*var.dims).copy(data=bounds[v]["upper"])
        for component, attr, side, name in found:
            self.moved.append((component, attr, side))
            self.rows += int(model.constraints[name].ncons)
            model.constraints.remove(name)
        logger.info("fixed limits as variable bounds: %d rows removed", self.rows)

    def restore_duals(self, n: Any) -> None:
        r"""Write ``mu_lower`` / ``mu_upper`` of the moved limits from the solver's reduced costs.

        Algorithm:
            $$ \mu^{lower}_{i,t} = \max(0, r_{i,t}), \qquad \mu^{upper}_{i,t} = \min(0, r_{i,t}) $$
            ASCII: mu_lower = max(0, r); mu_upper = min(0, r)

            r: reduced cost of unit i's dispatch in snapshot t, currency per MW in the LP's objective (so it carries
            the snapshot weighting, as PyPSA's duals of these rows do). A row dual of a minimisation is >= 0 for a
            lower and <= 0 for an upper limit, and the two rows of a variable add up to its reduced cost.
        """
        if not self.moved:
            return
        model = n.model
        reduced = np.asarray(model.solver_model.getSolution().col_dual, dtype=float)
        if not reduced.size:
            return
        position = model.variables.label_index.label_to_pos
        for component, attr, side in self.moved:
            var = model.variables[f"{component}-{attr}"]
            labels = var.labels.transpose("snapshot", "name").values
            r = np.where(labels == -1, 0.0, reduced[position[labels]])
            dual = pd.DataFrame(
                np.maximum(r, 0.0) if side == "lower" else np.minimum(r, 0.0),
                index=var.indexes["snapshot"], columns=var.indexes["name"],
            )
            c = n.components[component]
            fixed = dual.columns.intersection(c.fixed)
            key = f"mu_{side}"
            known = c.dynamic[key] if key in c.dynamic else pd.DataFrame(index=n.snapshots)
            frame = known.reindex(index=n.snapshots, columns=c.static.index).fillna(0.0)
            frame.loc[dual.index, fixed] = dual[fixed]
            frame.columns.name = "name"
            c.dynamic[key] = frame
