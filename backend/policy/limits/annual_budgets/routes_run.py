"""``GET /api/runs/{name}/annual-budgets``: each annual budget a stored run applied against the value it achieved and its dual."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from backend.results.analytics.stored_run import stored_run

router = APIRouter(tags=["results-derived"])


@router.get("/api/runs/{name}/annual-budgets")
def get_run_annual_budgets(name: str) -> dict[str, Any]:
    """The annual budgets a stored run applied (``result.annualBudgets``) against what the solve achieved.

    Per row: ``annual`` (the per-year figure typed), ``value`` (the horizon total written into PyPSA), ``achieved`` (read
    back from the network: ``n.statistics.supply`` for a generator ``e_sum``, the ``primary_energy`` left-hand side for a
    CO2 constraint; ``None`` where PyPSA has no such statistic), ``dual`` (``global_constraints.mu``) and ``binding``.
    ``items`` is empty for a run without budgets, or a run that stores no outputs to read back from.
    """
    from backend.run.engine.results.statistics_query import network_from_outputs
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
