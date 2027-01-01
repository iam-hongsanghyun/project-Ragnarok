"""N-1 contingency analysis — branch loading under every single outage.

Distinct from SCLOPF: SCLOPF *constrains the dispatch* so it stays feasible
under any single outage; this reports, for the **given** operating point, which
single passive-branch outages overload a remaining branch.

Built on PyPSA's ``network.lpf_contingency()`` (linear power flow + Line Outage
Distribution Factors): one linear solve plus an algebraic post-contingency flow
for each outage. Evaluated at the peak-demand snapshot (the stress case), since
``lpf_contingency`` runs on a single snapshot.
"""

from __future__ import annotations

from typing import Any

import pandas as pd
import pypsa
from fastapi import HTTPException

from backend.app.hook_registry.table import use

from .power_flow import EMPTY_OPTIMISE_FIELDS, ratings, unrated_note

build_full_outputs = use("results_engine.build_full_outputs")
read_time = use("utils.read_time")
number = use("utils.number")


NO_RATING = "no line or transformer has a rating (s_nom, MVA), so no overload can be found"


def refuse_unrated(model: dict[str, list[dict[str, Any]]]) -> None:
    """Refuse the study of a model whose branches have no rating at all, before it is built. ``ValueError`` says where to enter it."""
    rated = [_above_zero(row.get("s_nom")) for sheet in ("lines", "transformers") for row in model.get(sheet) or []]
    if rated and not any(rated):
        raise ValueError(f"N-1 contingency analysis: {NO_RATING}. Enter s_nom on the lines and transformers sheet.")


def refuse_unusable(config: dict[str, Any], model: dict[str, list[dict[str, Any]]], options: dict[str, Any]) -> None:
    """Refuse, before the model is built, a study without a branch to take out, or whose rating, branches or snapshot the model does not have."""
    _rating_factor(config)
    refuse_no_branch("N-1 contingency analysis", config.get("branchOutages"), model)
    if config.get("snapshot") not in (None, "", "peak"):
        try:
            times = use("network_engine.run_times")(model, options)
        except ValueError:
            return  # snapshots without dates: the run looks the position up itself
        _snapshot(config["snapshot"], times)


def refuse_no_branch(what: str, outages: Any, model: dict[str, list[dict[str, Any]]]) -> None:
    """Refuse ``what`` on a model without a line or transformer to take out, or with ``outages`` that the model does not have."""
    branches = {(cls, str(r["name"])) for cls, sheet in (("Line", "lines"), ("Transformer", "transformers")) for r in model.get(sheet) or [] if r.get("name")}
    if not branches:
        raise HTTPException(status_code=400, detail=f"{what}: the model has no line or transformer, so there is nothing to take out. Add one in the lines or transformers sheet.")
    if outages:
        use("engine.refuse_unknown_branches")(use("engine.parse_branch_outages")(outages) or (), branches)


def _rating_factor(config: dict[str, Any]) -> float:
    factor = 1.0 if config.get("ratingFactor") in (None, "") else number(config["ratingFactor"], None)
    if factor is None or factor <= 0:
        raise HTTPException(status_code=400, detail=f"contingencyConfig.ratingFactor {config['ratingFactor']!r} is not a number above 0 (1.2 = 120 % of s_nom).")
    return factor


def _snapshot(requested: Any, snapshots: pd.Index) -> Any:
    """The snapshot that ``contingencyConfig.snapshot`` names, by its position in the window or by its date."""
    if isinstance(requested, int) or (isinstance(requested, str) and requested.isdigit()):
        if not 0 <= int(requested) < len(snapshots):
            raise HTTPException(status_code=400, detail=f"contingencyConfig.snapshot is {requested}, and the run has the positions 0 to {len(snapshots) - 1}.")
        return snapshots[int(requested)]
    found = read_time(requested, "contingencyConfig.snapshot")
    if found not in snapshots:
        raise HTTPException(status_code=400, detail=f"contingencyConfig.snapshot {requested!r} is not a snapshot.")
    return found


def _above_zero(value: Any) -> bool:
    try:
        return float(value) > 0
    except (TypeError, ValueError):
        return False


def run_contingency(
    network: pypsa.Network,
    *,
    currency: str,
    snapshot_count: int,
    snapshot_weight: float,
    notes: list[str],
    model: dict[str, list[dict[str, Any]]] | None = None,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run N-1 contingency analysis and return the focused result payload.

    ``config`` (``contingencyConfig``, P38) may carry ``snapshot`` - an ISO label or
    integer position to evaluate instead of the peak-demand snapshot (PyPSA's
    ``lpf_contingency`` handles one snapshot per call) - and ``branchOutages``, a
    list of branch names (or ``"Transformer:name"``) to test instead of every
    passive branch. ``ratingFactor`` is the rating after an outage as a share of ``s_nom`` (an emergency or seasonal
    rating); a branch is overloaded above it. Loading stays in per cent of ``s_nom``.
    """
    config = config or {}
    factor = _rating_factor(config)
    if factor != 1.0:
        notes.append(f"N-1: a branch counts as overloaded above {factor * 100:g} % of its s_nom.")
    rating = {(comp, name): mva for comp, frame in (("Line", network.lines), ("Transformer", network.transformers)) for name, mva in ratings(frame).dropna().items()}
    unrated = [str(x) for frame in (network.lines, network.transformers) for x in frame.index[ratings(frame).isna()]]
    if unrated:
        notes.append(f"N-1: {unrated_note(unrated)}")
    requested = config.get("snapshot")
    outage_subset = None
    if config.get("branchOutages"):
        parse_branch_outages = use("engine.parse_branch_outages")
        refuse_unknown_branches = use("engine.refuse_unknown_branches")

        outage_subset = parse_branch_outages(config["branchOutages"])
        refuse_unknown_branches(outage_subset or (), set(network.passive_branches().index))
    # Evaluate at peak demand — the snapshot most likely to expose an overload.
    if requested not in (None, "", "peak"):
        peak_snap = _snapshot(requested, network.snapshots)
    elif len(network.loads):
        load_dense = network.get_switchable_as_dense("Load", "p_set")
        peak_snap = (
            load_dense.sum(axis=1).idxmax()
            if not load_dense.empty
            else network.snapshots[0]
        )
    else:
        peak_snap = network.snapshots[0]

    error_msg: str | None = None
    contingencies: list[dict[str, Any]] = []
    line_loading: list[dict[str, Any]] = []
    insecure = 0
    n_outages = 0
    base_max = 0.0

    try:
        if unrated and not rating:
            raise ValueError(NO_RATING)
        df = network.lpf_contingency(
            snapshots=peak_snap,
            branch_outages=pd.MultiIndex.from_tuples(list(outage_subset)) if outage_subset else None,
        )
        base = df["base"]
        outage_cols = [c for c in df.columns if c != "base"]
        n_outages = len(outage_cols)

        for idx, flow in base.items():
            _comp, name = idx
            s_nom = rating.get(idx)
            if s_nom is None:
                continue
            line_loading.append(
                {
                    "label": str(name),
                    "value": round(abs(float(flow)) / s_nom * 100.0, 1),
                }
            )
        line_loading.sort(key=lambda r: r["value"], reverse=True)
        base_max = line_loading[0]["value"] if line_loading else 0.0

        for col in outage_cols:
            _out_comp, out_name = col
            series = df[col]
            worst_pct = 0.0
            worst_branch: str | None = None
            overloads = 0
            for idx, flow in series.items():
                if idx == col or idx not in rating:  # the outaged branch itself carries no flow
                    continue
                _comp, name = idx
                pct = abs(float(flow)) / rating[idx] * 100.0
                if pct > 100.0 * factor + 1e-6:
                    overloads += 1
                if pct > worst_pct:
                    worst_pct = pct
                    worst_branch = str(name)
            if overloads > 0:
                insecure += 1
            contingencies.append(
                {
                    "outage": str(out_name),
                    "worstLoadingPct": round(worst_pct, 1),
                    "worstBranch": worst_branch,
                    "overloadCount": overloads,
                }
            )
        contingencies.sort(key=lambda r: r["worstLoadingPct"], reverse=True)
    except Exception as exc:  # noqa: BLE001 — surface failure as a result, not a 500
        error_msg = str(exc)

    secure = error_msg is None and insecure == 0

    # ── Narrative ─────────────────────────────────────────────────────────────
    if error_msg is not None:
        notes.append(
            f"N-1 contingency analysis did not run: {error_msg}. It needs branch "
            "reactance (x > 0) and a meshed network (a radial branch outage islands load)."
        )
    elif n_outages == 0:
        notes.append(
            "No N-1 contingencies to test — the network has no passive branches whose "
            "outage leaves it connected."
        )
    else:
        notes.append(
            f"N-1 contingency analysis (linear) at peak-demand snapshot {peak_snap}: "
            f"tested {n_outages} single-branch outage(s) — "
            + (
                "N-1 secure (no overloads)."
                if secure
                else f"{insecure} cause an overload."
            )
        )
    notes.append(
        "Contingency analysis reports network physics only — no costs, prices, or emissions."
    )

    # ── Summary KPI cards ─────────────────────────────────────────────────────
    worst = contingencies[0] if contingencies else None
    summary: list[dict[str, Any]] = [
        {
            "label": "N-1 security",
            "value": (
                "n/a"
                if error_msg or n_outages == 0
                else ("Secure" if secure else "Insecure")
            ),
            "detail": (
                error_msg
                or (
                    f"{insecure} of {n_outages} outages overload a branch"
                    if n_outages
                    else "no testable outages"
                )
            ),
        },
    ]
    if worst is not None:
        summary.append(
            {
                "label": "Worst contingency",
                "value": f"{worst['worstLoadingPct']:.0f}%",
                "detail": (
                    f"{worst['worstBranch']} after {worst['outage']} out"
                    if worst["worstBranch"]
                    else f"after {worst['outage']} out"
                ),
            }
        )
    summary.append(
        {
            "label": "Base-case peak loading",
            "value": f"{base_max:.0f}%",
            "detail": "highest branch loading, no outage",
        }
    )
    summary.append(
        {
            "label": "Outages tested",
            "value": f"{n_outages}",
            "detail": "single passive branch (N-1)",
        }
    )

    return {
        **EMPTY_OPTIMISE_FIELDS,
        "summary": summary,
        "lineLoading": line_loading,
        "contingency": {
            "snapshot": str(peak_snap),
            "secure": secure,
            "baseMaxLoadingPct": base_max,
            "outagesTested": n_outages,
            "insecureCount": insecure,
            "contingencies": contingencies,
            "error": error_msg,
            "currency": currency,
        },
        "narrative": notes,
        "runMeta": {
            "snapshotCount": snapshot_count,
            "snapshotWeight": snapshot_weight,
            "modeledHours": snapshot_count * snapshot_weight,
            "studyMode": "contingency",
        },
        "outputs": build_full_outputs(network, model),
    }
