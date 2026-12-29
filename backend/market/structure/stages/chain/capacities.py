r"""What LT hands on: the capacities it chose, fixed for every later stage (docs/optimisation-chain.md §1.2).

$$ P_i = \hat P_i, \qquad \text{not extendable} \qquad \forall i \text{ that LT could size} $$
ASCII: nom[i] = nom_opt[i] of the LT run; *_nom_extendable = false.

:math:`\hat P_i`: the capacity of asset ``i`` in LT (MW; MWh for stores, MVA for lines and transformers). Limits that only guide
investment are dropped with it: with every capacity fixed they have nothing left to decide.
"""
from __future__ import annotations

from typing import Any

from fastapi import HTTPException

from backend.app.hook_registry import module_hooks as mh
from backend.app.hook_registry.table import use
from backend.market.structure.stages.chain.periods import NOMINAL

from . import pathway

is_on = use("utils.is_on")
expansion_results_and_cost = use("results_engine.expansion_results_and_cost")
is_pathway = use("results_engine.is_pathway")

PAYLOAD_KEY = "chainCapacities"
_INVESTMENT_ONLY = ("tech_capacity_expansion_limit", "transmission_expansion_cost_limit", "transmission_volume_expansion_limit")


def free(model: dict[str, Any]) -> list[tuple[str, str]]:
    """``(sheet, name)`` of every asset whose capacity is still to be decided."""
    return [
        (sheet, str(r.get("name"))) for sheet, attr in NOMINAL.items() for r in model.get(sheet) or []
        if isinstance(r, dict) and is_on(r.get(f"{attr}_extendable"))
    ]


def read(ctx: mh.RunContext) -> dict[str, Any]:
    """Post-solve hook of an LT run: ``{rows: [{component, name, before, value, unit}], investment}``. ``investment``: yearly cost of the
    assets LT could size, for the run window (currency). Over investment periods also ``periods`` (:func:`.pathway.hand_off`), and ``investment`` is the sum
    weighted as in the objective."""
    from .stages import invests

    n = ctx.network
    if not invests(ctx.options) or n is None:
        return {}
    rows = []
    for sheet, attr in NOMINAL.items():
        static = n.components[sheet].static
        if static.empty or f"{attr}_extendable" not in static.columns:
            continue
        for name, row in static[static[f"{attr}_extendable"].astype(bool)].iterrows():
            chosen = row[f"{attr}_opt"] if bool(row.get("active", True)) else row[attr]
            rows.append({
                "component": sheet, "name": str(name), "carrier": str(row.get("carrier") or ""), "before": float(row[attr]), "value": max(0.0, float(chosen)),
                "unit": {"p_nom": "MW", "e_nom": "MWh", "s_nom": "MVA"}[attr],
            })
    given = pathway.hand_off(ctx, rows) if is_pathway(n) else []
    if given:
        cost = sum(g["weight"] * g["investment"] for g in given)
    else:
        sized = expansion_results_and_cost(n)[1]
        cost = sized.capex + sized.fom
    ctx.notes.extend((ctx.options.get("chainStage") or {}).get("said") or [])
    ctx.notes.append(f"LT: capacities chosen for {len(rows)} asset(s). They are stored with the run.")
    return {PAYLOAD_KEY: {"rows": rows, "investment": cost, **({"periods": given} if given else {})}}


def fix(model: dict[str, Any], rows: list[dict[str, Any]]) -> dict[str, Any]:
    """A copy of ``model`` with the capacities of ``rows`` fixed. A row without an asset is a 400: the two do not belong together."""
    chosen = {(r["component"], r["name"]): float(r["value"]) for r in rows}
    out = dict(model)
    for sheet in {r["component"] for r in rows}:
        attr = NOMINAL[sheet]
        out[sheet] = [
            {**r, attr: chosen.pop((sheet, str(r.get("name")))), f"{attr}_extendable": False} if (sheet, str(r.get("name"))) in chosen else r
            for r in model.get(sheet) or []
        ]
    refuse_missing(list(chosen))
    return out


def refuse_missing(gone: list[tuple[str, str]]) -> None:
    """A 400 that names the ``(sheet, name)`` the model does not have, if there are any."""
    if gone:
        missing = [f"{s} {name}" for s, name in gone]
        raise HTTPException(status_code=400, detail=f"Capacities: the model has no {', '.join(missing[:4])}{' ...' if len(missing) > 4 else ''}.")


def drop_investment_limits(model: dict[str, Any]) -> dict[str, Any]:
    """``model`` without the global constraints that only limit investment."""
    rows = model.get("global_constraints")
    if not rows:
        return model
    return {**model, "global_constraints": [r for r in rows if str(r.get("type") or "").strip() not in _INVESTMENT_ONLY]}


mh.register("post_solve", "chain-lt-capacities", read, module="chain", order=92, payload_keys=(PAYLOAD_KEY,))
