"""A stored run read as a whole: its analytics, one derived series, one investment period, its weighted totals.

* ``GET /api/runs/{name}/analytics``        the analytics bundle, without model and output series
* ``GET /api/runs/{name}/derived/{metric}`` one derived chart series
* ``GET /api/runs/{name}/period/{period}``  the result payload of ONE investment period of a pathway run
* ``GET /api/runs/{name}/derived``          weighted per-asset totals and the snapshot weights, from ``n.statistics``

One router per place in the list of routes in ``main.py``.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from backend.app.hook_registry.table import use

from . import stored_run

run_store = use("history.run_store")

analytics_router = APIRouter()
derived_metric_router = APIRouter()
period_router = APIRouter(tags=["results-derived"])


def _csv(raw: str | None) -> list[str]:
    return [p.strip() for p in (raw or "").split(",") if p.strip()]


@analytics_router.get("/api/runs/{name}/analytics")
def get_backend_run_analytics(name: str) -> dict[str, Any]:
    """Lightweight analytics bundle (no input model, no output series).

    What "View Result" loads first: summary, KPIs, carrier mix, cost, merit
    order, narrative, and the ``seriesSheets`` name list. Renders instantly; the
    series themselves load per-sheet on demand from ``/series/{sheet}``.
    """
    analytics = run_store.get_run_analytics(name)
    if analytics is None:
        raise HTTPException(status_code=404, detail="Stored run not found.")
    return analytics


@derived_metric_router.get("/api/runs/{name}/derived/{metric}")
def get_backend_run_derived(
    name: str,
    metric: str,
    start: int = 0,
    end: int | None = None,
    max_points: int | None = Query(None, alias="maxPoints", ge=1),
) -> dict[str, Any]:
    """Server-side derived chart-series for a stored run (X1).

    Aggregates the raw per-asset output series into a system chart series
    (``dispatch_by_carrier`` / ``load`` / ``system_price``) on the backend, so
    the browser fetches ready-to-plot data instead of crunching thousands of
    per-asset columns for a large network.
    """
    METRIC_SHEET = use("results_engine.METRIC_SHEET")
    carrier_map = use("results_engine.carrier_map")
    derive_series = use("results_engine.derive_series")

    sheet = METRIC_SHEET.get(metric)
    if sheet is None:
        raise HTTPException(status_code=400, detail=f"Unknown metric {metric!r}. Options: {sorted(METRIC_SHEET)}.")
    try:
        window = run_store.run_series_window(name, sheet, start=start, end=end, max_points=max_points, agg="mean")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if window is None:
        raise HTTPException(status_code=404, detail=f"Run has no {sheet!r} series.")
    carriers = carrier_map(run_store.get_run_model(name)) if metric == "dispatch_by_carrier" else {}
    derived = derive_series(
        window["columns"], window["rows"], window["indexCol"],
        metric=metric, carriers=carriers,
    )
    derived["window"] = window["window"]
    derived["total"] = window["total"]
    return derived


@period_router.get("/api/runs/{name}/period/{period}")
def get_run_period(
    name: str,
    period: int,
    fields: str | None = Query(None, description="Comma-separated top-level `result` keys to return; default all."),
) -> dict[str, Any]:
    """The full result payload of one investment period of a pathway run.

    Same shape as ``result`` in ``GET /api/runs/{name}/analytics`` (summary, carrier
    mix, dispatch / price / emissions series, cost breakdown, expansion, emissions
    breakdown, generator economics, companies, ...) but evaluated on the period's
    slice of the run. ``pathway`` lists every period with ``selectedPeriod`` set;
    ``outputs`` is omitted. ``fields`` narrows ``result`` to the named top-level keys
    (the per-snapshot series are the bulk of the payload). 400 when the run is
    single-period, ``period`` is not one of its investment periods, or a field is
    not a ``result`` key.
    """
    stored_run._analytics(name)  # 404 before any work
    result = stored_run._period_result(name, period)
    wanted = _csv(fields)
    if wanted:
        unknown = [f for f in wanted if f not in result]
        if unknown:
            raise HTTPException(status_code=400, detail=f"Unknown fields {unknown}. Options: {sorted(result)}.")
        result = {k: result[k] for k in wanted}
    return {"run": name, "period": period, "result": result}


@period_router.get("/api/runs/{name}/derived")
def get_run_derived(name: str, period: int | None = Query(None, description="Pathway investment period; default the whole horizon.")) -> dict[str, Any]:
    """Weighted totals of a stored run, read from ``n.statistics`` under the run's own snapshot weightings.

    ``weights`` is PyPSA's ``snapshot_weightings["generators"]`` per snapshot (hours, in snapshot order of the
    period); a browser window sum multiplies each snapshot by ITS weight (a sampled run's snapshots stand for
    different numbers of hours, so one uniform weight is wrong). ``generators`` / ``buses`` / ``processes`` carry
    the per-asset totals (energy, operating cost incl. the carbon term, emissions, curtailment, load energy, mean
    load-weighted price, carrier mix). 404 when the run stores no outputs.
    """
    stored_run._analytics(name)  # 404 before any work
    stats = stored_run.run_stats(name, period)
    if stats is None:
        raise HTTPException(status_code=404, detail="This run stores no outputs to derive statistics from.")
    return {"run": name, "period": period, **stats}
