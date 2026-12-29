"""Power-flow study mode — run PyPSA's ``pf()`` / ``lpf()`` instead of an LP.

This is *not* an optimisation: nothing is minimised. Given fixed injections
(generator ``p_set`` / dispatch and load ``p_set``) it solves the network
physics for branch flows and bus voltages.

  • ``n.pf()``  — full AC power flow (Newton-Raphson per sub-network, per
    snapshot). Populates ``buses_t.v_mag_pu`` / ``v_ang`` and active+reactive
    branch flows; reports per-snapshot convergence.
  • ``n.lpf()`` — linearised (DC) power flow. Direct solve, always "converges",
    lossless, and leaves voltage magnitudes at 1.0 pu.

The optimise pipeline in :mod:`pypsa.results` assumes a solved LP (objective,
locational marginal prices, costs); none of those exist after a power flow, so
this path produces its own focused payload — convergence, branch loading, the
voltage profile, losses, and the per-bus injection balance — rather than
falling through code that would emit meaningless zeros.
"""

from __future__ import annotations

from typing import Any

import pandas as pd
import pypsa

from backend.app.hook_registry.table import use

from .phase_shift import optimised_phase_shifters

weighted_sum = use("utils.weighted_sum")
build_full_outputs = use("results_engine.build_full_outputs")

# Empty optimise-only result fields, kept so the stored payload is the same
# shape the frontend expects for any run (the charts simply render empty).
EMPTY_OPTIMISE_FIELDS: dict[str, Any] = {
    "dispatchSeries": [],
    "curtailmentSeries": [],
    "generatorDispatchSeries": [],
    "systemPriceSeries": [],
    "systemEmissionsSeries": [],
    "storageSeries": [],
    "storageSocSeries": [],
    "nodalPriceSeries": [],
    "carrierMix": [],
    "generatorEnergy": [],
    "dispatchByUnit": [],
    "costBreakdown": [],
    "expansionResults": [],
    "meritOrder": [],
    "co2Shadow": None,
    "appliedConstraints": [],
    "generatorEconomics": None,
    "emissionsBreakdown": None,
    "pathway": None,
    "rolling": None,
    "stochastic": None,
    "securityConstrained": None,
}


def _loss_str(value: float) -> str:
    """Format a loss figure without rounding a real one away to zero.

    Losses on a small or lightly-loaded network are a fraction of a MWh, and
    whole-number rounding turned every one of them into "0 MWh" — indistinguishable
    from the linear method, which genuinely has none.
    """
    if value and abs(value) < 10.0:
        return f"{value:,.1f}"
    return f"{round(value):,}"


def ratings(frame: pd.DataFrame, attr: str = "s_nom") -> pd.Series:
    """Rating of each branch (MVA, or MW for links): what is stated, else what the run chose; ``NaN`` for a branch without one."""
    stated = frame[attr].astype(float)
    if f"{attr}_opt" in frame:
        stated = stated.where(stated > 0, frame[f"{attr}_opt"].astype(float))
    return stated.where(stated > 0)


def unrated_note(names: list[str]) -> str:
    """The sentence for branches whose loading cannot be stated."""
    return (f"No loading for {', '.join(names[:5])}{f' and {len(names) - 5} more' if len(names) > 5 else ''}: no rating above 0. "
            "Enter s_nom (MVA) on the lines and transformers sheet, p_nom (MW) on the links sheet.")


def _branch_loading(network: pypsa.Network) -> tuple[list[dict[str, Any]], list[str]]:
    """Peak |flow| / rating (%) for every passive branch and link, post-flow, and the branches without a rating."""
    out: list[dict[str, Any]] = []
    unrated: list[str] = []
    if not network.lines_t.p0.empty:
        for line, s_nom in ratings(network.lines).items():
            if pd.isna(s_nom):
                unrated.append(str(line))
                continue
            peak = float((network.lines_t.p0[line].abs() / s_nom * 100.0).max())
            out.append({"label": str(line), "value": round(peak, 1)})
    if not network.transformers.empty and not network.transformers_t.p0.empty:
        for tr, s_nom in ratings(network.transformers).items():
            if pd.isna(s_nom):
                unrated.append(str(tr))
                continue
            peak = float((network.transformers_t.p0[tr].abs() / s_nom * 100.0).max())
            out.append({"label": str(tr), "value": round(peak, 1)})
    if not network.links.empty and not network.links_t.p0.empty:
        for link, p_nom in ratings(network.links, "p_nom").items():
            if pd.isna(p_nom):
                unrated.append(str(link))
                continue
            peak = float((network.links_t.p0[link].abs() / p_nom * 100.0).max())
            out.append({"label": str(link), "value": round(peak, 1)})
    out.sort(key=lambda r: r["value"], reverse=True)
    return out, unrated


def _voltage_profile(network: pypsa.Network) -> list[dict[str, Any]]:
    """Per-bus voltage magnitude (pu) across snapshots: min / mean / max.

    Meaningful for AC ``pf()``; for ``lpf()`` the magnitudes stay at 1.0 pu (or
    the frame is empty), so the caller flags that in the narrative.
    """
    vmag = getattr(network.buses_t, "v_mag_pu", pd.DataFrame())
    if vmag is None or vmag.empty:
        return []
    out: list[dict[str, Any]] = []
    for bus in network.buses.index:
        if bus not in vmag.columns:
            continue
        col = vmag[bus].astype(float)
        out.append(
            {
                "bus": str(bus),
                "min": round(float(col.min()), 4),
                "mean": round(float(col.mean()), 4),
                "max": round(float(col.max()), 4),
            }
        )
    return out


def _nodal_balance(network: pypsa.Network) -> list[dict[str, Any]]:
    """Mean generation vs load (MW) per bus — both populated by the flow solve."""
    load_dense = (
        network.get_switchable_as_dense("Load", "p_set")
        if len(network.loads)
        else pd.DataFrame(index=network.snapshots)
    )
    gen_p = network.generators_t.p
    out: list[dict[str, Any]] = []
    for bus in network.buses.index:
        bus_loads = list(network.loads.index[network.loads.bus == bus])
        load_val = (
            float(
                load_dense.reindex(columns=bus_loads, fill_value=0.0).sum(axis=1).mean()
            )
            if bus_loads
            else 0.0
        )
        gen_names = list(network.generators.index[network.generators.bus == bus])
        gen_val = (
            float(gen_p.reindex(columns=gen_names, fill_value=0.0).sum(axis=1).mean())
            if (gen_names and not gen_p.empty)
            else 0.0
        )
        out.append({"label": str(bus), "load": load_val, "generation": gen_val})
    out.sort(key=lambda x: x["load"], reverse=True)
    return out


def pf_kwargs_from_config(cfg: dict[str, Any] | None, numbers: dict[str, Any] | None = None) -> dict[str, Any]:
    """Translate ``powerFlowConfig`` camelCase keys into ``n.pf()`` keyword arguments.

    ``numbers``: the project's ``networkConfig``, for ``xTol`` and ``slackWeights`` that ``cfg`` does not state.

    Raises:
        HTTPException: 400 on a non-positive ``xTol`` or an unknown ``slackWeights``.
    """
    from fastapi import HTTPException

    numbers = numbers or use("project_settings.module_configs").default("networkConfig")
    cfg = {**{k: numbers[k] for k in ("xTol", "slackWeights")}, **{k: v for k, v in (cfg or {}).items() if v is not None}}
    x_tol = float(cfg["xTol"])
    if not x_tol > 0:
        raise HTTPException(status_code=400, detail="powerFlowConfig.xTol must be > 0.")
    weights = str(cfg["slackWeights"])
    if weights not in ("p_set", "p_nom", "p_nom_opt"):
        raise HTTPException(
            status_code=400,
            detail="powerFlowConfig.slackWeights must be 'p_set', 'p_nom' or 'p_nom_opt'.",
        )
    return {
        "skip_pre": bool(cfg.get("skipPre", False)),
        "x_tol": x_tol,
        "use_seed": bool(cfg.get("useSeed", False)),
        "distribute_slack": bool(cfg.get("distributeSlack", False)),
        "slack_weights": weights,
    }


def run_power_flow(
    network: pypsa.Network,
    *,
    linear: bool,
    currency: str,
    snapshot_count: int,
    snapshot_weight: float,
    notes: list[str],
    model: dict[str, list[dict[str, Any]]] | None = None,
    pf_options: dict[str, Any] | None = None,
    numbers: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run a power-flow study and return the focused result payload.

    Args:
        network: the built (un-optimised) PyPSA network.
        linear: ``True`` → ``lpf()`` (DC); ``False`` → ``pf()`` (AC).
        currency: symbol for formatted summary strings.
        snapshot_count / snapshot_weight: modelled-window meta for ``runMeta``.
        notes: the build-phase narrative to append flow notes to.
        model: sheets the network was built from, to name what the run added.
        pf_options: ``powerFlowConfig`` extras (P34) - ``xTol`` (Newton tolerance),
            ``useSeed`` (start from the previous solution), ``distributeSlack`` +
            ``slackWeights`` (``p_set`` | ``p_nom`` | ``p_nom_opt``-style weighting of
            the slack over all generators) and ``skipPre`` (skip topology
            determination; used by both ``pf`` and ``lpf``).
        numbers: the project's ``networkConfig``, for what ``pf_options`` does not state.
    """
    pf_kwargs = pf_kwargs_from_config(pf_options, numbers)
    weights = (
        network.snapshot_weightings["generators"].reindex(network.snapshots).fillna(1.0)
    )

    # A network that carries an optimised phase shift (solved by n.optimize()) must
    # be re-run at those angles; pf()/lpf() otherwise use the static setpoint and
    # silently ignore phase_shift_opt / the [min, max] range.
    opt_ps = getattr(network.transformers_t, "phase_shift_opt", None)
    if opt_ps is not None and not getattr(opt_ps, "empty", True):
        network.transformers_t.phase_shift = opt_ps.copy()
        notes.append(
            f"Power flow uses the optimised phase shift of {opt_ps.shape[1]} phase-shifting transformer(s)."
        )
    else:
        pst = optimised_phase_shifters(network)
        if pst:
            notes.append(
                f"{len(pst)} transformer(s) have phase_shift_min < phase_shift_max, but power flow "
                "uses the fixed 'phase_shift' setpoint (the range is only optimised by n.optimize())."
            )

    converged = True
    n_iter_max = 0
    max_error = 0.0
    error_msg: str | None = None
    try:
        if linear:
            network.lpf(skip_pre=pf_kwargs["skip_pre"])
        else:
            res = network.pf(**pf_kwargs)
            conv = getattr(res, "converged", None)
            if conv is not None and getattr(conv, "size", 0):
                converged = bool(conv.to_numpy().all())
            n_iter = getattr(res, "n_iter", None)
            if n_iter is not None and getattr(n_iter, "size", 0):
                n_iter_max = int(n_iter.to_numpy().max())
            err = getattr(res, "error", None)
            if err is not None and getattr(err, "size", 0):
                max_error = float(err.to_numpy().max())
    except Exception as exc:  # noqa: BLE001 — surface failure as a result, not a 500
        converged = False
        error_msg = str(exc)

    method = "Linear (DC) power flow" if linear else "AC power flow (Newton-Raphson)"

    # ── Derived readouts ──────────────────────────────────────────────────────
    line_loading, unrated = _branch_loading(network) if error_msg is None else ([], [])
    voltage_profile = (
        _voltage_profile(network) if (not linear and error_msg is None) else []
    )
    nodal_balance = _nodal_balance(network) if error_msg is None else []

    losses_mwh = 0.0
    peak_loss_mw = 0.0
    if not linear and error_msg is None and not network.lines_t.p0.empty:
        # For a lossy AC branch, p0 (into bus0) + p1 (into bus1) = I²R losses ≥ 0.
        loss = (network.lines_t.p0 + network.lines_t.p1).sum(axis=1)
        if not network.transformers.empty and not network.transformers_t.p0.empty:
            loss = loss + (network.transformers_t.p0 + network.transformers_t.p1).sum(
                axis=1
            )
        losses_mwh = weighted_sum(loss, weights)
        peak_loss_mw = float(loss.max()) if len(loss) else 0.0

    peak_line = line_loading[0] if line_loading else None
    vmins = [v["min"] for v in voltage_profile]
    vmaxs = [v["max"] for v in voltage_profile]

    # ── Narrative ─────────────────────────────────────────────────────────────
    if error_msg is not None:
        notes.append(
            f"{method} did not run: {error_msg}. Power flow needs branch reactance "
            "(x > 0) and a generator in every connected sub-network (slack)."
        )
    else:
        notes.append(
            f"{method} solved over {snapshot_count} snapshot(s)"
            + (
                f" — converged in ≤{n_iter_max} iterations (max mismatch {max_error:.2e})."
                if not linear
                else " — direct linear solve, lossless, |V| = 1.0 pu."
            )
        )
        if not linear and not converged:
            notes.append(
                "One or more snapshots did NOT converge — results are unreliable."
            )
        if unrated:
            notes.append(unrated_note(unrated))
    notes.append(
        "Power-flow mode reports network physics only — no costs, prices, or emissions "
        "(those come from an optimisation run)."
    )

    # ── Summary KPI cards ─────────────────────────────────────────────────────
    n_branches = len(network.lines) + len(network.transformers) + len(network.links)
    summary: list[dict[str, Any]] = [
        {
            "label": "Method",
            "value": "Linear (DC)" if linear else "AC (NR)",
            "detail": method,
        },
        {
            "label": "Convergence",
            "value": (
                "n/a" if linear else ("Converged" if converged else "Did not converge")
            ),
            "detail": (
                error_msg
                or (
                    "direct solve"
                    if linear
                    else f"≤{n_iter_max} iterations, max mismatch {max_error:.1e}"
                )
            ),
        },
        {
            "label": "Buses",
            "value": f"{len(network.buses):,}",
            "detail": f"{n_branches:,} branches",
        },
    ]
    if peak_line is not None:
        summary.append(
            {
                "label": "Peak line loading",
                "value": f"{peak_line['value']:.0f}%",
                "detail": f"on {peak_line['label']}",
            }
        )
    if voltage_profile:
        summary.append(
            {
                "label": "Voltage range",
                "value": f"{min(vmins):.3f}–{max(vmaxs):.3f} pu",
                "detail": "per-unit bus magnitude",
            }
        )
    if not linear and error_msg is None:
        summary.append(
            {
                "label": "Losses",
                # Rounding to whole MWh reported "0 MWh" for every small or
                # lightly-loaded network — which reads as "the AC flow found no
                # losses" when it found some, the one thing this study mode
                # exists to show. Keep a decimal until the figure is big enough
                # not to need one.
                "value": f"{_loss_str(losses_mwh)} MWh",
                "detail": f"peak {_loss_str(peak_loss_mw)} MW",
            }
        )

    return {
        **EMPTY_OPTIMISE_FIELDS,
        "summary": summary,
        "lineLoading": line_loading,
        "nodalBalance": nodal_balance,
        "powerFlow": {
            "linear": linear,
            "method": method,
            "converged": converged,
            "iterations": n_iter_max,
            "maxError": round(max_error, 8),
            "error": error_msg,
            "voltageProfile": voltage_profile,
            "lossesMwh": round(losses_mwh, 1),
            "peakLossMw": round(peak_loss_mw, 1),
            "currency": currency,
        },
        "narrative": notes,
        "runMeta": {
            "snapshotCount": snapshot_count,
            "snapshotWeight": snapshot_weight,
            "modeledHours": snapshot_count * snapshot_weight,
            "studyMode": "lpf" if linear else "pf",
        },
        "outputs": build_full_outputs(network, model),
    }
