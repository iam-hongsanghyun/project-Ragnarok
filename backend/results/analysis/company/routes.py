"""``GET /api/runs/{name}/companies``: company comparison of a stored run (F1 + F2 + P&L joined)."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from backend.app.hook_registry.table import use

from . import comparison as company_comparison

stored_run = use("stored_run.stored_run")

router = APIRouter(tags=["results-derived"])


@router.get("/api/runs/{name}/companies")
def get_run_companies(name: str, sort_by: str | None = None, period: int | None = None) -> dict[str, Any]:
    """Company comparison: capacity / energy / revenue / emissions / NPV / IRR / net margin per owner."""
    result = stored_run._period_result(name, period) if period is not None else (stored_run._analytics(name).get("result") or {})
    try:
        out = company_comparison.compare_companies(result, sort_by)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"run": name, "period": period, "items": out["companies"], "total": len(out["companies"]), **{k: out[k] for k in ("currency", "sortedBy", "metrics")}}
