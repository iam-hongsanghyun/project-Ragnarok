"""Whether the optimised dispatch also holds in a non-linear power flow, checked on a copy of the network (P25)."""
from __future__ import annotations

import logging
from typing import Any

import pandas as pd
import pypsa

_log = logging.getLogger("pypsa.solver")


def _detach_model(network: pypsa.Network) -> None:
    """``network.copy()`` refuses while a solver model is attached; release it."""
    try:
        if network.model is not None:
            network.model.solver_model = None
    except Exception:  # noqa: BLE001 - copy() reports if this was not enough
        pass


def run_ac_feasibility(
    network: pypsa.Network, cfg: dict[str, Any], solve_kwargs: dict[str, Any] | None = None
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

    Returns:
        ``{converged, iterations, maxMismatch, voltageMin, voltageMax,
        peakLineLoadingPct, lossesMwh, slackShiftMwh, distributeSlack}``, or
        ``{converged: False, error}`` if PyPSA raised or the copy did not solve.
    """
    _detach_model(network)
    work = network.copy()
    try:
        res = work.optimize.optimize_and_run_non_linear_powerflow(
            skip_pre=bool(cfg.get("skipPre", False)),
            x_tol=float(cfg.get("xTol", 1e-6)),
            use_seed=bool(cfg.get("useSeed", False)),
            distribute_slack=bool(cfg.get("distributeSlack", False)),
            slack_weights=str(cfg.get("slackWeights", "p_set")),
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
    peak = 0.0
    for comp, t in (("lines", work.lines_t), ("transformers", work.transformers_t)):
        if not t.p0.empty:
            loss = loss + (t.p0 + t.p1).sum(axis=1)
            s_nom = getattr(work, comp)["s_nom"].clip(lower=1.0)
            peak = max(peak, float((t.p0.abs() / s_nom).max().max() * 100.0))
    gen_lopf = network.generators_t.p.mul(weights, axis=0).sum().sum() if not network.generators_t.p.empty else 0.0
    gen_pf = work.generators_t.p.mul(weights, axis=0).sum().sum() if not work.generators_t.p.empty else 0.0
    return {
        "converged": converged,
        "iterations": int(res["n_iter"].to_numpy().max()),
        "maxMismatch": float(res["error"].to_numpy().max()),
        "voltageMin": round(float(vmag.min().min()), 4) if not vmag.empty else None,
        "voltageMax": round(float(vmag.max().max()), 4) if not vmag.empty else None,
        "peakLineLoadingPct": round(peak, 1),
        "lossesMwh": round(float((loss * weights).sum()), 3),
        "slackShiftMwh": round(float(gen_pf - gen_lopf), 3),
        "distributeSlack": bool(cfg.get("distributeSlack", False)),
    }
