"""What a stored run says: its analytics, and the results computed from it on the server (WA7).

* ``GET /api/runs/{name}/analytics``, ``GET /api/runs/{name}/derived/{metric}`` and ``POST /api/statistics/query``
* ``GET /api/results/compare``       cross-run comparison matrix data
* ``GET /api/runs/{name}/kpis``      the KPI strip (nine headline metrics)
* ``GET /api/runs/{name}/assets``    per-asset details (list, or full series for named assets)
* ``GET /api/runs/{name}/metrics``   chart metrics of a per-asset focus (the chart card's options)
* ``GET /api/runs/{name}/period/{period}``  the result payload of ONE investment period of a pathway run
* ``GET /api/runs/{name}/derived``   weighted per-asset totals and the snapshot weights, from ``n.statistics``

``kpis``, ``companies``, ``assets`` and ``metrics`` all take ``period`` (a pathway
run's investment period); omitted = the whole horizon. KPIs and companies read the
period payload, assets and metrics slice the stored series to the period.

The maths lives in :mod:`backend.app.results.assets.details` (a port of the TS the
cards still use); these routes only load the stored run (:mod:`.stored_run`) and call it.
The companies are in ``studies/company``, the annual budgets in ``modules/annual_budgets``.

One router per place in the list of routes in ``main.py``.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from ..core.settings import limits
from ..run.store import run_store
from . import collection as run_collection
from .assets import details as rd
from .stored_run import stored_run


comparison_router = APIRouter(tags=["results-derived"])
asset_router = APIRouter(tags=["results-derived"])


def _csv(raw: str | None) -> list[str]:
    return [p.strip() for p in (raw or "").split(",") if p.strip()]


@comparison_router.get("/api/results/compare")
def compare_runs(
    runs: str = Query(..., description="Comma-separated run names (at least 2)."),
    topics: str | None = Query(None, description=f"Comma-separated subset of {list(rd.COMPARISON_TOPICS)}; default kpi,generation-mix."),
    metrics: str | None = Query(None, description=f"For topic 'statistics': comma-separated subset of {list(run_collection.COMPARISON_METRICS)}; default {list(run_collection.DEFAULT_METRICS)}."),
    groupby: str = Query("carrier", description="For topic 'statistics': PyPSA grouper (carrier, bus_carrier, bus, ...)."),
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
    unknown = [t for t in chosen if t not in rd.COMPARISON_TOPICS]
    if unknown:
        raise HTTPException(status_code=400, detail=f"Unknown topics {unknown}. Options: {list(rd.COMPARISON_TOPICS)}.")
    items = [rd.run_comparison_entry(n, stored_run._analytics(n), chosen) for n in names]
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
        out["statistics"] = {k: stats[k] for k in ("mode", "metrics", "groupby", "units")}
    return out


@comparison_router.get("/api/runs/{name}/kpis")
def get_run_kpis(name: str, currency: str = "$", period: int | None = None) -> dict[str, Any]:
    """The nine KPI-strip metrics for a stored run (one investment period with ``period``)."""
    analytics = stored_run._analytics(name)
    model_static = analytics.get("modelStatic") or {}
    result = stored_run._period_result(name, period, currency) if period is not None else (analytics.get("result") or {})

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
        return rd.system_load_series(buses)

    if period is None and not (result.get("runMeta") or {}).get("modeledHours"):
        # A run stored before runMeta.modeledHours (the sum of the snapshot weightings): read it from PyPSA.
        stats = stored_run.run_stats(name)
        if stats is not None:
            result = {**result, "runMeta": {**(result.get("runMeta") or {}), "modeledHours": stats["modeledHours"]}}
    kpis = rd.compute_kpis(
        result, model_static.get("carriers") or [], rd._storage_carriers(model_static), currency, load_fallback,
        converted_carriers=rd._converted_carriers(model_static),
    )
    return {"run": name, "period": period, "kpis": kpis}


def _series_rows(name: str, sheet: str, period: int | None) -> tuple[list[str], list[dict[str, Any]], str]:
    """``(columns, rows, index_col)`` of one stored output sheet, one period when given."""
    from ..core.session import timeseries

    found = run_store.run_series_sheets(name, lambda s: s == sheet)  # that sheet alone, not the whole run
    if found is None:
        raise HTTPException(status_code=404, detail="Stored run not found.")
    rows = rd.filter_series_by_period({sheet: found.get(sheet) or []}, period)[sheet]
    columns = [str(c) for c in (rows[0].keys() if rows else [])]
    return columns, rows, timeseries.series_index_col(columns) if columns else "snapshot"


def _system_load_values(name: str, period: int | None) -> list[float]:
    """Per-snapshot system load (sum over the ``loads-p`` columns) of a stored run, one period when given."""
    from ...pypsa.results.derived_series import METRIC_SHEET, derive_series

    columns, rows, index_col = _series_rows(name, METRIC_SHEET["load"], period)
    if not rows:
        return []
    return list(derive_series(columns, rows, index_col, metric="load", carriers={})["series"][0]["values"])


@asset_router.get("/api/runs/{name}/analysis/{topic}")
def get_run_analysis(
    name: str,
    topic: str,
    period: int | None = Query(None, description="Pathway investment period; default the whole horizon."),
    currency: str = "$",
    source: str = Query("load", description="duration-curve: 'price' or 'load'."),
    base_year: int = Query(2030, alias="baseYear", description="transition-risk: first year of the trajectory."),
    years: int = Query(20, ge=1, description="transition-risk: horizon length in years."),
    base_price: float = Query(50.0, ge=0, alias="basePrice", description="transition-risk: carbon price in the base year (currency/tCO2)."),
    escalation_pct: float = Query(5.0, ge=0, alias="escalationPct", description="transition-risk: annual carbon-price escalation (%/yr)."),
    stranded_threshold: float = Query(0.0, alias="strandedThreshold", description="transition-risk: net margin at or below this (currency/yr) is stranded."),
    demand_growth_pct: float = Query(0.0, alias="demandGrowthPct", description="transition-risk: annual demand growth (%/yr)."),
    fuel_growth_pct: float = Query(0.0, alias="fuelGrowthPct", description="transition-risk: annual fuel-price change (%/yr)."),
) -> dict[str, Any]:
    """Card analytics the browser used to compute from result series (P28), by ``topic``.

    * ``load-analysis``       system peak / energy / load factor / coincidence + per-bus shares.
    * ``carrier-performance`` the Carrier performance table with totals.
    * ``transition-risk``     the company net-margin trajectory under a rising carbon price.
    * ``duration-curve``      ``source`` (price | load) ranked descending, per snapshot of the period.
    * ``setpoint-duals``      which ramp-limit / set-point constraints bind, when, at what shadow price.
    * ``totals``              sums over result rows (expansion, emissions, companies, merit order,
                              stochastic expectation, maintenance hours).

    ``period`` selects one investment period of a pathway run for every topic.
    """
    if topic not in rd.ANALYSIS_TOPICS:
        raise HTTPException(status_code=400, detail=f"Unknown topic {topic!r}. Options: {list(rd.ANALYSIS_TOPICS)}.")
    if topic == "duration-curve":
        if source not in ("price", "load"):
            raise HTTPException(status_code=400, detail="source must be 'price' or 'load'.")
        stored = stored_run._analytics(name).get("result") or {}
        if source == "price":
            # The same series the system price chart plots (the load-weighted system price), so the
            # curve and the chart agree; a pathway period reads that period's payload.
            result = stored_run._period_result(name, period, currency) if period is not None else stored
            values = [rd._num(p.get("value")) for p in result.get("systemPriceSeries") or []]
        else:
            values = _system_load_values(name, period)
        values = rd.duration_curve(values, drop_non_positive=source == "load")
        return {"run": name, "topic": topic, "period": period, "source": source, "values": values, "total": len(values)}
    analytics = stored_run._analytics(name)
    if topic == "setpoint-duals":
        found = run_store.run_series_sheets(name, lambda s: bool(rd._DUAL_SHEET.match(s)))  # the dual sheets alone
        if found is None:
            raise HTTPException(status_code=404, detail="Stored run not found.")
        series = rd.filter_series_by_period(found, period)
        # the whole horizon's snapshot weights are stored with the run (runMeta.snapshotWeights, n.snapshot_weightings
        # as run_stats gives them); a pathway period's slice still needs the rebuilt network
        weights = ((analytics.get("result") or {}).get("runMeta") or {}).get("snapshotWeights") if period is None else None
        if weights is None:
            weights = (stored_run.run_stats(name, period) or {}).get("weights") or []
        body = rd.setpoint_duals(series, weights)
        return {"run": name, "topic": topic, "period": period, **body}
    result = stored_run._period_result(name, period, currency) if period is not None else (analytics.get("result") or {})
    if topic == "load-analysis":
        bundle = stored_run._bundle(name)
        stored = bundle.get("result") or {}
        meta = stored.get("runMeta") or {}
        stats = stored_run.run_stats(name, period)
        details = rd.derive_asset_details(
            bundle.get("model") or {}, stored.get("outputs"), currency, stats, meta.get("sampling"),
            kinds=["buses"], period=period,
        )["buses"]
        body = rd.load_analysis(
            details,
            {b: v["loadMwh"] for b, v in ((stats or {}).get("buses") or {}).items()},
            (stats or {}).get("modeledHours"),
        )
    elif topic == "carrier-performance":
        body = rd.carrier_performance(
            result, analytics.get("modelStatic"), ((analytics.get("result") or {}).get("outputs") or {}).get("static"), period,
        )
    elif topic == "transition-risk":
        statement = result.get("companyStatement")
        if not statement:
            raise HTTPException(status_code=404, detail="This run has no company P&L (needs owner tags and an LP run).")
        body = rd.transition_risk(
            statement, base_year=base_year, years=years, base_price=base_price, escalation_pct=escalation_pct,
            stranded_threshold=stranded_threshold, demand_growth_pct=demand_growth_pct, fuel_growth_pct=fuel_growth_pct,
        )
    else:
        peak = None
        if result.get("meritOrder"):
            loads = rd.duration_curve(_system_load_values(name, period), drop_non_positive=True)
            peak = loads[0] if loads else None
        body = rd.result_totals(result, peak)
    return {"run": name, "topic": topic, "period": period, **body}
