"""Whether the optimised dispatch also holds in a non-linear power flow, checked on a copy of the network (P25)."""
from __future__ import annotations

import logging
from typing import Any

import pandas as pd
import pypsa

from .power_flow import pf_kwargs_from_config, ratings

_log = logging.getLogger("pypsa.solver")


def _detach_model(network: pypsa.Network) -> None:
    """``network.copy()`` refuses while a solver model is attached; release it."""
    try:
        if network.model is not None:
            network.model.solver_model = None
    except Exception:  # noqa: BLE001 - copy() reports if this was not enough
        pass


def run_ac_feasibility(
    network: pypsa.Network, cfg: dict[str, Any], solve_kwargs: dict[str, Any] | None = None, numbers: dict[str, Any] | None = None
) -> dict[str, Any]:
    """AC feasibility check of the LOPF dispatch (P25), by PyPSA itself.

    Calls ``optimize_and_run_non_linear_powerflow`` on a *copy* of the network, so the
    reported optimum is untouched. PyPSA re-solves the copy with the run's own solve
    options (one more LP/MILP solve), turns the dispatch into ``p_set``, picks the
    slack/PV/PQ roles and runs ``n.pf()`` for every snapshot. Ragnarok only summarises
    the power-flow result.

    Args:
        network: solved network (its solver model is detached).
        cfg: ``{distributeSlack, slackWeights, xTol, useSeed, skipPre}``.
        solve_kwargs: the ``n.optimize`` keyword arguments of the main solve
            (solver, options, ``extra_functionality`` ...), so the copy solves the same
            problem.
        numbers: the project's ``networkConfig``, for ``xTol`` and ``slackWeights`` that ``cfg`` does not state.

    Returns:
        ``{converged, iterations, maxMismatch, voltageMin, voltageMax,
        peakLineLoadingPct, lossesMwh, slackShiftMwh, distributeSlack, unratedBranches (if any)}``, or
        ``{converged: False, error}`` if PyPSA raised or the copy did not solve.
    """
    pf_kwargs = pf_kwargs_from_config(cfg, numbers)
    _detach_model(network)
    work = network.copy()
    try:
        res = work.optimize.optimize_and_run_non_linear_powerflow(
            **pf_kwargs,
            **(solve_kwargs or {}),
        )
    except Exception as exc:  # noqa: BLE001 - report, do not fail the run
        _log.warning("AC feasibility check failed: %s", exc)
        return {"converged": False, "error": str(exc)}
    if "converged" not in res:  # PyPSA returned the failed-solve dict
        return {"converged": False, "error": f"re-solve on the copy ended {res.get('termination_condition')}"}

    weights = work.snapshot_weightings["generators"].reindex(work.snapshots).fillna(1.0)
    converged = bool(res["converged"].to_numpy().all())
    vmag = work.buses_t.v_mag_pu
    loss = pd.Series(0.0, index=work.snapshots)
    loadings: list[float] = []
    unrated: list[str] = []
    for comp, t in (("lines", work.lines_t), ("transformers", work.transformers_t)):
        if not t.p0.empty:
            loss = loss + (t.p0 + t.p1).sum(axis=1)
            s_nom = ratings(getattr(work, comp))
            unrated += [str(x) for x in s_nom.index[s_nom.isna()]]
            loadings += (t.p0.abs() / s_nom).max().dropna().tolist()
    gen_lopf = network.generators_t.p.mul(weights, axis=0).sum().sum() if not network.generators_t.p.empty else 0.0
    gen_pf = work.generators_t.p.mul(weights, axis=0).sum().sum() if not work.generators_t.p.empty else 0.0
    return {
        "converged": converged,
        "iterations": int(res["n_iter"].to_numpy().max()),
        "maxMismatch": float(res["error"].to_numpy().max()),
        "voltageMin": round(float(vmag.min().min()), 4) if not vmag.empty else None,
        "voltageMax": round(float(vmag.max().max()), 4) if not vmag.empty else None,
        "peakLineLoadingPct": round(max(loadings) * 100.0, 1) if loadings else None,
        "lossesMwh": round(float((loss * weights).sum()), 3),
        "slackShiftMwh": round(float(gen_pf - gen_lopf), 3),
        "distributeSlack": bool(cfg.get("distributeSlack", False)),
        **({"unratedBranches": unrated} if unrated else {}),
    }
