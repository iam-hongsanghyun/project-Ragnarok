"""``GET /api/results/compare``: cross-run comparison matrix data."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from backend.app.hook_registry.table import use

from ..stored_run import stored_run
from . import collection as run_collection
from . import comparison as run_comparison

limits = use("project_settings.limits")
run_store = use("history.run_store")

router = APIRouter(tags=["results-derived"])


def _csv(raw: str | None) -> list[str]:
    return [p.strip() for p in (raw or "").split(",") if p.strip()]


@router.get("/api/results/compare")
def compare_runs(
    runs: str = Query(..., description="Comma-separated run names (at least 2)."),
    topics: str | None = Query(None, description=f"Comma-separated subset of {list(run_comparison.COMPARISON_TOPICS)}; default kpi,generation-mix."),
    metrics: str | None = Query(None, description=f"For topic 'statistics': comma-separated subset of {list(run_collection.COMPARISON_METRICS)}; default {list(run_collection.DEFAULT_METRICS)}."),
    groupby: str = Query("carrier", description="For topic 'statistics': PyPSA grouper (carrier, bus_carrier, bus, ...)."),
    max_points: int = Query(run_comparison.DEFAULT_TS_POINTS, alias="maxPoints", ge=0, description="For topic 'generation-time': most points of each series; every n-th snapshot is kept (dispatchStride). 0 = every snapshot."),
    session_id: str = Query("default", description="Session whose Settings > Limits apply."),
) -> dict[str, Any]:
    """Side-by-side comparison data for stored runs (the Analytics -> Comparison matrix).

    The ``statistics`` topic (P39) adds ``item["statistics"]`` per run, evaluated by
    one ``NetworkCollection.statistics`` call over the rebuilt networks - PyPSA's own
    metric definitions side by side. The response shape of every other topic is
    unchanged.
    """
    names = _csv(runs)
    if len(names) < 2:
        raise HTTPException(status_code=400, detail="Give at least 2 run names.")
    cap = limits.of_session(session_id, "limitCompareRuns")
    if cap is not None and len(names) > cap:
        raise HTTPException(status_code=400, detail=f"{len(names)} runs given; {limits.name_of('limitCompareRuns')} is {cap}.")
    chosen = _csv(topics) or ["kpi", "generation-mix"]
    unknown = [t for t in chosen if t not in run_comparison.COMPARISON_TOPICS]
    if unknown:
        raise HTTPException(status_code=400, detail=f"Unknown topics {unknown}. Options: {list(run_comparison.COMPARISON_TOPICS)}.")
    items = [run_comparison.run_comparison_entry(n, stored_run._analytics(n), chosen, max_points) for n in names]
    out: dict[str, Any] = {"items": items, "total": len(items), "topics": chosen}
    if "statistics" in chosen:
        bundles = {}
        for n in names:
            bundle = run_store.get_run(n)
            if bundle is None:
                raise HTTPException(status_code=404, detail=f"Stored run {n!r} not found.")
            bundles[n] = bundle
        try:
            stats = run_collection.collection_statistics(bundles, _csv(metrics) or None, groupby)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        for item in items:
            item["statistics"] = stats["runs"].get(item["name"], {})
        out["statistics"] = {k: stats[k] for k in ("mode", "metrics", "groupby", "units", "notes")}
    return out
