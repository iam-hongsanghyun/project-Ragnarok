"""Executors for the PyPSA 1.4 optimise extras (P26).

Companion to :mod:`backend.run.engine.optimise_options` (which only *parses*): these
functions act on a built ``pypsa.Network``.

* :func:`run_two_stage`             - LP sizing, ``fix_optimal_capacities``, dispatch re-solve (P26)
* :func:`export_lp_file`            - ``create_model`` + ``Model.to_file`` (P26)
* :func:`full_rating_with_losses`   - a branch keeps its rating when secants stand for its losses
"""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pandas as pd
import pypsa

from backend.app.hook_registry.table import use

from .optimise_options import OptimiseOptions

growth = use("expansion_app.growth")

# PyPSA nominal-capacity attribute per extendable component (``nominal_attrs``).
_NOM_ATTRS: dict[str, str] = {
    "generators": "p_nom",
    "links": "p_nom",
    "stores": "e_nom",
    "storage_units": "p_nom",
    "lines": "s_nom",
    "transformers": "s_nom",
    "processes": "p_nom",
}


def _capacity_state(network: pypsa.Network) -> dict[tuple[str, str], pd.DataFrame]:
    state: dict[tuple[str, str], pd.DataFrame] = {}
    for comp, attr in _NOM_ATTRS.items():
        df = getattr(network, comp, None)
        if df is None or df.empty or f"{attr}_extendable" not in df.columns:
            continue
        state[(comp, attr)] = df[[attr, f"{attr}_extendable"]].copy()
    return state


def run_two_stage(
    network: pypsa.Network,
    opts: OptimiseOptions,
    *,
    stage_kwargs: dict[str, Any],
) -> tuple[str, str, str]:
    """Two-stage solve: size capacities on the LP relaxation, then dispatch (P26).

    Stage 1 solves with ``linearized_unit_commitment=True`` (capacity sizing
    without binaries); ``fix_optimal_capacities`` pins ``*_nom = *_nom_opt``;
    stage 2 re-solves dispatch (with the user's own unit-commitment setting, so a
    committable fleet is dispatched as a MILP on fixed capacities) and refreshes
    the duals. Extendable flags and the original nominal values are restored
    afterwards so expansion reporting (``*_nom_opt`` vs ``*_nom``) stays correct.

    Returns:
        ``(status, condition, note)`` of the *second* stage.
    """
    before = _capacity_state(network)
    stage1 = dict(stage_kwargs)
    stage1["linearized_unit_commitment"] = True
    status, condition = network.optimize(**stage1)
    if str(status) != "ok":
        return str(status), str(condition), "Two-stage: stage 1 (capacity sizing) did not solve."
    network.optimize.fix_optimal_capacities()
    status, condition = network.optimize(**stage_kwargs)
    # Restore flags/nominal values; *_nom_opt keeps the stage-1 sizes.
    for (comp, attr), frame in before.items():
        df = getattr(network, comp)
        df[attr] = frame[attr]
        df[f"{attr}_extendable"] = frame[f"{attr}_extendable"]
    n_fixed = int(sum(int(f[f"{a}_extendable"].sum()) for (_, a), f in before.items()))
    note = (
        f"Two-stage solve: stage 1 sized {n_fixed} extendable asset(s) on the LP relaxation, "
        "stage 2 re-solved dispatch with capacities fixed (fix_optimal_capacities)."
    )
    return str(status), str(condition), note


def write_lp_file(m: Any, path: Path) -> dict[str, Any]:
    """Write the linopy model ``m`` to ``path`` (``.lp`` / ``.mps``): ``{path, bytes, variables, constraints}``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    m.to_file(path, io_api="lp" if path.suffix.lower() == ".lp" else None)
    return {
        "path": str(path),
        "bytes": int(path.stat().st_size),
        "variables": int(m.nvars),
        "constraints": int(m.ncons),
    }


def full_rating_with_losses(network: pypsa.Network, snapshots: Any) -> None:
    r"""Let a branch carry its full rating when its losses are approximated by secants (an ``extra_functionality`` step).

    PyPSA bounds the loss by the true loss at the rating, while the secants it writes lie above the true loss by up to ``atol``
    (1 MW by default). At the rating the two contradict each other: a line that loses less than that could carry only a part of
    its rating. The bound becomes what the secants themselves ask for at the rating.

    Algorithm:
        $$ \bar L_{l,t} = \max\big(r_l \bar p_{l,t}^2,\; \max_k (m_{l,k}\,\bar p_{l,t} + b_{l,k})\big) $$
        ASCII: bound = max(r * p_max^2, max over the secants k of m[k] * p_max + b[k]).

    Symbols: r resistance [1/MW]; p_max = s_max_pu * s_nom, the rating (``s_nom_max`` for a branch that may grow) [MW]; m [1] and b [MW] slope and
    offset of a secant. Tangents lie below the true loss and need nothing.
    """
    model = network.model
    for name in [n for n in model.constraints if n.endswith("-loss_secants-pos")]:
        component = name.removesuffix("-loss_secants-pos")
        branch, secants, bound = network.components[component].da, model.constraints[name], model.constraints[f"{component}-loss_upper"]
        rating = branch.s_max_pu.sel(snapshot=snapshots) * branch.s_nom_max.where(branch.s_nom_extendable, branch.s_nom)
        slope = abs(secants.coeffs.isel(_term=1))  # written as loss +- slope * flow >= offset, one constraint for each direction of the flow
        needed = (secants.rhs + slope * rating).max("secant")
        bound.update(rhs=bound.rhs.where(bound.rhs >= needed, needed))


def with_full_rating(extra_functionality: Callable[[Any, Any], None]) -> Callable[[Any, Any], None]:
    """``extra_functionality`` with :func:`full_rating_with_losses` before it."""

    def hook(network: Any, snapshots: Any) -> None:
        full_rating_with_losses(network, snapshots)
        extra_functionality(network, snapshots)

    return hook


def export_lp_file(
    network: pypsa.Network,
    path: Path,
    opts: OptimiseOptions,
    *,
    multi_investment_periods: bool = False,
) -> dict[str, Any]:
    """Write the LP of ``network`` to ``path`` (``.lp`` / ``.mps``) without solving.

    Uses the split API (``create_model`` then ``Model.to_file``) so the file is
    exactly the problem ``n.optimize`` would hand to the solver, including the
    parsed model-building options (losses, linearised UC, ...).

    Returns:
        ``{path, bytes, variables, constraints, nonzeros?}``.
    """
    kwargs = opts.optimize_kwargs()
    kwargs.pop("log_to_console", None)  # not a create_model argument
    m = network.optimize.create_model(
        multi_investment_periods=multi_investment_periods,
        include_objective_constant=False,
        **kwargs,
    )
    emission_charges = use("emission_charges.package")

    full_rating_with_losses(network, network.snapshots)
    growth.limit_new_capacity(network)
    emission_charges.extra_functionality(network, network.snapshots)  # the module's objective term is part of the problem
    return write_lp_file(m, path)


__all__ = [
    "export_lp_file",
    "full_rating_with_losses",
    "run_two_stage",
    "with_full_rating",
    "write_lp_file",
]
