"""``GET /api/runs/{name}/kpis``: the KPI strip of a stored run (nine headline metrics)."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from backend.app.hook_registry.table import use

from ..assets import details as rd
from ..assets.time_window import rows_with_hours
from ..stored_run import stored_run
from . import kpis as kpi_strip

run_currency = use("utils.currency")
run_store = use("history.run_store")

router = APIRouter(tags=["results-derived"])


@router.get("/api/runs/{name}/kpis")
def get_run_kpis(name: str, period: int | None = None) -> dict[str, Any]:
    """The nine KPI-strip metrics for a stored run (one investment period with ``period``)."""
    analytics = stored_run._analytics(name)
    currency = run_currency.of_run(analytics.get("options"))
    model_static = analytics.get("modelStatic") or {}
    result = stored_run._period_result(name, period) if period is not None else (analytics.get("result") or {})

    def load_fallback() -> list[float]:
        # Only reached when the summary has no 'Peak demand' (rare): derive the
        # system load from the per-bus nets of the full run.
        bundle = run_store.get_run(name)
        if bundle is None:
            return []
        buses = rd.derive_asset_details(
            bundle.get("model") or {}, (bundle.get("result") or {}).get("outputs"), currency,
            None, (result.get("runMeta") or {}).get("sampling"), kinds=["buses"], period=period,
        )["buses"]
        return kpi_strip.system_load_series(buses)

    if period is None and not (result.get("runMeta") or {}).get("modeledHours"):
        # A run stored before runMeta.modeledHours (the sum of the snapshot weightings): read it from PyPSA.
        stats = stored_run.run_stats(name)
        if stats is not None:
            result = {**result, "runMeta": {**(result.get("runMeta") or {}), "modeledHours": stats["modeledHours"]}}
    whole = (analytics.get("result") or {}).get("runMeta") or {}
    loads = (run_store.run_series_sheets(name, lambda sheet: sheet == "loads-p") or {}).get("loads-p") or []
    rows = rows_with_hours(loads, whole.get("snapshotWeights"), rd.number_value(whole.get("snapshotWeight")) or 1.0, period)
    kpis = kpi_strip.compute_kpis(
        result, model_static.get("carriers") or [], kpi_strip._storage_carriers(model_static), currency, load_fallback,
        converted_carriers=kpi_strip._converted_carriers(model_static),
        electricity_load=kpi_strip.electricity_load_mw(rows, model_static),
    )
    return {"run": name, "period": period, "kpis": kpis}
