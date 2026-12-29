"""Adjust a carrier's total capacity to a target."""
from __future__ import annotations

from typing import Any

from fastapi import HTTPException

# ── Adjust a carrier's total capacity to a target ────────────────────────────
_SCALE_METHODS = ("proportional", "equal", "custom")
_SCALE_MODES = ("cap", "fix")
#: component sheet -> its capacity column (MW; MWh for stores, MVA for lines and transformers).
NOMINAL = {"generators": "p_nom", "storage_units": "p_nom", "links": "p_nom", "stores": "e_nom", "lines": "s_nom", "transformers": "s_nom"}


def nominal_of(component: str) -> str:
    """The capacity column of a component sheet."""
    if component not in NOMINAL:
        raise HTTPException(status_code=400, detail=f"{component!r} has no capacity to set. Components with one: {', '.join(NOMINAL)}.")
    return NOMINAL[component]


def scale_carrier_capacity(
    model: dict[str, list[dict[str, Any]]],
    *,
    carrier: str,
    target_mw: float,
    method: str,
    mode: str,
    shares: dict[str, float] | None = None,
    component: str,
) -> dict[str, Any]:
    """Distribute a carrier's total capacity to ``target_mw`` across its units.

    Pure (no I/O) so it is unit-testable; the endpoint is a thin session wrapper.
    Only rows in the ``component`` sheet whose ``carrier`` matches are touched;
    every other sheet is returned unchanged. ``p_nom`` below stands for the capacity
    column of the component (:data:`NOMINAL`: ``s_nom`` of a line, ``e_nom`` of a store).

    Distribution ``method``:
      * ``proportional`` — each generator keeps its share of the current total,
        ``p_nom_i · target / Σ p_nom``. Refused where the carrier currently sums to
        zero, as there are no shares.
      * ``equal`` — ``target / n`` to each of the carrier's ``n`` generators.
      * ``custom`` — explicit per-generator MW from ``shares`` (keyed by
        generator name); the values must sum to ``target_mw``.

    Target ``mode`` (how the per-unit value is written):
      * ``cap`` — write ``p_nom_max`` and set ``p_nom_extendable=True``; the
        optimiser may build each unit *up to* its share, so the carrier's built
        capacity is bounded **at** the target.
      * ``fix`` — write ``p_nom`` and set ``p_nom_extendable=False``; the
        carrier's installed capacity **equals** the target exactly.

    Algorithm (proportional):
        $$p^{\\mathrm{new}}_i = p^{nom}_i \\cdot \\frac{T}{\\sum_j p^{nom}_j}$$
        ASCII: p_new[i] = p_nom[i] * T / sum(p_nom)   (T = target_mw, MW)

    Returns ``{model, carrier, targetMw, method, mode, before, after, perUnit,
    notes}``.
    """
    if method not in _SCALE_METHODS:
        raise HTTPException(status_code=400, detail=f"method must be one of {', '.join(_SCALE_METHODS)}")
    if mode not in _SCALE_MODES:
        raise HTTPException(status_code=400, detail=f"mode must be one of {', '.join(_SCALE_MODES)}")
    if target_mw < 0:
        raise HTTPException(status_code=400, detail="targetMw must be ≥ 0: a capacity below zero cannot be built.")
    size = nominal_of(component)

    gens = model.get(component) or []
    cgens = [g for g in gens if str(g.get("carrier", "")) == carrier]
    if not cgens:
        raise HTTPException(status_code=400, detail=f"No {component} with carrier '{carrier}'.")

    def _p(g: dict[str, Any]) -> float:
        try:
            return float(g.get(size) or 0.0)
        except (TypeError, ValueError):
            return 0.0

    current_total = sum(_p(g) for g in cgens)
    notes: list[str] = []

    # Resolve each generator's new MW.
    values: list[float] = [0.0] * len(cgens)
    if method == "custom":
        provided = {str(k): float(v) for k, v in (shares or {}).items()}
        names = {str(g.get("name")) for g in cgens}
        unknown = [k for k in provided if k not in names]
        if unknown:
            raise HTTPException(status_code=400, detail=f"shares reference unknown {component}: {', '.join(unknown)}")
        missing = [n for n in names if n not in provided]
        if missing:
            raise HTTPException(status_code=400, detail=f"shares missing {component}: {', '.join(missing)}")
        s = sum(provided.values())
        if target_mw > 0 and abs(s - target_mw) > 1e-6 * max(1.0, target_mw):
            raise HTTPException(status_code=400, detail=f"shares sum to {s:g} MW but target is {target_mw:g} MW.")
        values = [provided[str(g.get("name"))] for g in cgens]
    elif method == "equal":
        share = target_mw / len(cgens)
        values = [share] * len(cgens)
    elif current_total <= 0:
        raise HTTPException(status_code=400, detail=f"The {component} with carrier '{carrier}' have no capacity, so there are no shares to scale. Choose equal or custom.")
    else:  # proportional
        values = [_p(g) * target_mw / current_total for g in cgens]

    per_unit: list[dict[str, Any]] = []
    lowered: list[str] = []
    above: list[str] = []
    for g, new_i in zip(cgens, values):
        before_i = _p(g)
        if mode == "cap":
            g[f"{size}_max"] = new_i
            g[f"{size}_extendable"] = True
            if before_i > new_i:  # keep the starting capacity ≤ the new ceiling
                g[size] = new_i
                lowered.append(str(g.get("name")))
            try:
                least = float(g.get(f"{size}_min") or 0.0)
            except (TypeError, ValueError):
                least = 0.0
            if least > new_i:
                above.append(str(g.get("name")))
        else:  # fix
            g[size] = new_i
            g[f"{size}_extendable"] = False
        per_unit.append({"name": g.get("name"), "before": before_i, "after": new_i})

    if lowered:
        notes.append(f"{size} was above the new limit and is lowered to it: {', '.join(lowered)}.")
    if above:
        notes.append(f"{size}_min is above the new limit, so the run has no solution until one of them changes: {', '.join(above)}.")

    return {
        "model": model,
        "component": component,
        "carrier": carrier,
        "targetMw": target_mw,
        "method": method,
        "mode": mode,
        "before": current_total,
        "after": sum(values),
        "perUnit": per_unit,
        "notes": notes,
    }
