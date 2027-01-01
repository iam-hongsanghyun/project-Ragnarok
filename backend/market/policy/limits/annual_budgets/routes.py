"""Annual budgets: the budget sheet read, previewed, edited and applied.

* ``GET  /api/annual-budgets`` - the RAGNAROK_AnnualBudgets rows of the session.
* ``POST /api/annual-budgets/preview`` - the horizon values the module would write for the workbook's own horizon.
* ``POST /api/annual-budgets/set`` - add / replace one row (annual value).
* ``POST /api/annual-budgets/apply`` - write the horizon values into the component rows (visible in the workbook), through the log.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from backend.app.hook_registry.table import use

from .. import annual_budgets
from . import on_log

build_components = use("network_engine.build_components")
store = use("log_app.store")
model_store = use("session.model_store")
RunOption = use("options.RunOption")
register_options = use("options.register_options")

router = APIRouter(tags=["policy-modules"])

register_options([
    RunOption("options.annualBudgets", "object", "Annual-budgets module switch. The annual values live in the model sheet RAGNAROK_AnnualBudgets "
              "(component, name, attribute, annual, year_hours); the module writes annual x sum(w)/8760 (or the row's year_hours: a number or 'calendar') into e_sum_min/e_sum_max and the GlobalConstraint constant.", None,
              None, None, "backend/market/policy/limits/annual_budgets", "api", "annualBudgets"),
    RunOption("options.annualBudgets.enabled", "boolean", "false leaves e_sum / constant as the workbook states them (no horizon value written).", True,
              None, None, "backend/run/engine/network/__init__.py (build_network)", "api", "annualBudgets"),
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
    #: Hours of the year the value is for: a number, "calendar", or "" for 8760. Not given: what the row states stays.
    yearHours: float | str | None = None


@router.post("/api/annual-budgets/set")
def budgets_set(body: BudgetSet) -> dict[str, Any]:
    model = _model(body.sessionId)
    rows = [dict(r) for r in model.get(annual_budgets.SHEET) or [] if isinstance(r, dict)]
    key = (body.component, body.name, body.attribute)
    before = next((r for r in rows if (r.get("component"), r.get("name"), r.get("attribute")) == key), {})
    year_hours = before.get("year_hours") if body.yearHours is None else body.yearHours
    rows = [r for r in rows if (r.get("component"), r.get("name"), r.get("attribute")) != key]
    rows.append({"component": body.component, "name": body.name, "attribute": body.attribute, "annual": body.annual,
                 **({} if year_hours in (None, "") else {"year_hours": year_hours})})
    try:
        annual_budgets.read_rows({annual_budgets.SHEET: rows})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    there = [str(r.get("name")) for r in model.get(body.component) or [] if isinstance(r, dict)]
    if body.name not in there:
        raise HTTPException(status_code=400, detail=f"{annual_budgets.SHEET}: the model has no row {body.name!r} in {body.component}. It has {', '.join(there) or 'none'}.")
    model_store.merge_static_model(body.sessionId, {annual_budgets.SHEET: rows})
    return {"rows": rows}


@router.post("/api/annual-budgets/apply")
def budgets_apply(body: BudgetPreview) -> dict[str, Any]:
    """Through the log: the values of before are kept, and applying again replaces what was applied."""
    table, notes = _table(_model(body.sessionId), body.pathwayConfig)
    if table:
        store.change(body.sessionId, "Annual budgets", lambda book: on_log.write(book, table))
    return {"table": table, "notes": notes, "sheetsWritten": sorted({t["component"] for t in table})}
