"""Annual budgets: the budget sheet read, previewed, edited and applied.

* ``GET  /api/annual-budgets`` - the RAGNAROK_AnnualBudgets rows of the session.
* ``POST /api/annual-budgets/preview`` - the horizon values the module would write for the workbook's own horizon.
* ``POST /api/annual-budgets/set`` - add / replace one row (annual value).
* ``POST /api/annual-budgets/apply`` - write the horizon values into the component rows (visible in the workbook).
* ``GET  /api/runs/{name}/annual-budgets`` - each annual budget a stored run applied against the value it achieved and its dual.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ....pypsa.network import build_components
from ...core.session import model_store
from ...run.options.reference import RunOption, register_options
from ...studies.results import stored_run
from .. import annual_budgets

router = APIRouter(tags=["policy-modules"])

register_options([
    RunOption("options.annualBudgets", "object", "Annual-budgets module switch. The annual values live in the model sheet RAGNAROK_AnnualBudgets "
              "(component, name, attribute, annual); the module writes annual x sum(w)/8760 into e_sum_min/e_sum_max and the GlobalConstraint constant.", None,
              None, None, "backend/app/modules/annual_budgets", "api", "annualBudgets"),
    RunOption("options.annualBudgets.enabled", "boolean", "false leaves e_sum / constant as the workbook states them (no horizon value written).", True,
              None, None, "backend/pypsa/network/__init__.py (build_network)", "api", "annualBudgets"),
])


def _model(session_id: str) -> dict[str, Any]:
    model = model_store.load_full_model(session_id)
    if not model:
        raise HTTPException(status_code=400, detail=f"No model loaded in session {session_id!r}.")
    return model


@router.get("/api/annual-budgets")
def budgets_get(session_id: str = "default") -> dict[str, Any]:
    model = _model(session_id)
    try:
        rows = annual_budgets.read_rows(model)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"sheet": annual_budgets.SHEET, "rows": [r.__dict__ for r in rows]}


class BudgetPreview(BaseModel):
    sessionId: str = "default"
    pathwayConfig: dict[str, Any] | None = None


def _table(model: dict[str, Any], pathway: dict[str, Any] | None) -> tuple[list[dict[str, Any]], list[str]]:
    net, _ = build_components(model, {"pathwayConfig": pathway} if pathway else {})
    notes: list[str] = []
    try:
        table = annual_budgets.apply_to_network(net, model, notes)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return table, notes


@router.post("/api/annual-budgets/preview")
def budgets_preview(body: BudgetPreview) -> dict[str, Any]:
    table, notes = _table(_model(body.sessionId), body.pathwayConfig)
    return {"table": table, "notes": notes}


class BudgetSet(BaseModel):
    sessionId: str = "default"
    component: str
    name: str
    attribute: str
    annual: float


@router.post("/api/annual-budgets/set")
def budgets_set(body: BudgetSet) -> dict[str, Any]:
    model = _model(body.sessionId)
    rows = [dict(r) for r in model.get(annual_budgets.SHEET) or [] if isinstance(r, dict)]
    key = (body.component, body.name, body.attribute)
    rows = [r for r in rows if (r.get("component"), r.get("name"), r.get("attribute")) != key]
    rows.append({"component": body.component, "name": body.name, "attribute": body.attribute, "annual": body.annual})
    try:
        annual_budgets.read_rows({annual_budgets.SHEET: rows})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    model_store.merge_static_model(body.sessionId, {annual_budgets.SHEET: rows})
    return {"rows": rows}


@router.post("/api/annual-budgets/apply")
def budgets_apply(body: BudgetPreview) -> dict[str, Any]:
    model = _model(body.sessionId)
    table, notes = _table(model, body.pathwayConfig)
    out = annual_budgets.apply_to_workbook(model, table)
    changed = {t["component"]: out[t["component"]] for t in table}
    if changed:
        model_store.merge_static_model(body.sessionId, changed)
    return {"table": table, "notes": notes, "sheetsWritten": sorted(changed)}


run_router = APIRouter(tags=["results-derived"])


@run_router.get("/api/runs/{name}/annual-budgets")
def get_run_annual_budgets(name: str) -> dict[str, Any]:
    """The annual budgets a stored run applied (``result.annualBudgets``) against what the solve achieved.

    Per row: ``annual`` (the per-year figure typed), ``value`` (the horizon total written into PyPSA), ``achieved`` (read
    back from the network: ``n.statistics.supply`` for a generator ``e_sum``, the ``primary_energy`` left-hand side for a
    CO2 constraint; ``None`` where PyPSA has no such statistic), ``dual`` (``global_constraints.mu``) and ``binding``.
    ``items`` is empty for a run without budgets, or a run that stores no outputs to read back from.
    """
    from ....pypsa.results.statistics_query import network_from_outputs
    from .report import budget_report

    stored_run._analytics(name)  # 404 before any work
    bundle = stored_run._bundle(name)
    result = bundle.get("result") or {}
    table = [t for t in (result.get("annualBudgets") or []) if isinstance(t, dict)]
    outputs = result.get("outputs") or {}
    if not table or not outputs.get("series"):
        return {"run": name, "items": [], "total": 0}
    network = network_from_outputs(bundle.get("model") or {}, bundle.get("scenario") or {}, bundle.get("options") or {}, outputs)
    items = budget_report(network, table)
    return {"run": name, "items": items, "total": len(items)}
