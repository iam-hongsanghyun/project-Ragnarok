"""``GET /api/runs/{name}/analysis/{topic}``: one analysis of a stored run, by topic."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from backend.app.hook_registry.table import use

from ..assets import details as rd
from ..stored_run import stored_run
from . import analysis as card_analysis

run_currency = use("utils.currency")
run_store = use("history.run_store")
number = use("utils.number")

router = APIRouter(tags=["results-derived"])


def _series_rows(name: str, sheet: str, period: int | None) -> tuple[list[str], list[dict[str, Any]], str]:
    """``(columns, rows, index_col)`` of one stored output sheet, one period when given."""
    timeseries = use("session.timeseries")

    found = run_store.run_series_sheets(name, lambda s: s == sheet)  # that sheet alone, not the whole run
    if found is None:
        raise HTTPException(status_code=404, detail="Stored run not found.")
    rows = rd.filter_series_by_period({sheet: found.get(sheet) or []}, period)[sheet]
    columns = [str(c) for c in (rows[0].keys() if rows else [])]
    return columns, rows, timeseries.series_index_col(columns) if columns else "snapshot"


def _system_load_values(name: str, period: int | None) -> list[float]:
    """Per-snapshot system load (sum over the ``loads-p`` columns) of a stored run, one period when given."""
    METRIC_SHEET = use("results_engine.METRIC_SHEET")
    derive_series = use("results_engine.derive_series")

    columns, rows, index_col = _series_rows(name, METRIC_SHEET["load"], period)
    if not rows:
        return []
    return list(derive_series(columns, rows, index_col, metric="load", carriers={})["series"][0]["values"])


@router.get("/api/runs/{name}/analysis/{topic}")
def get_run_analysis(
    name: str,
    topic: str,
    period: int | None = Query(None, description="Pathway investment period; default the whole horizon."),
    source: str = Query("load", description="duration-curve: 'price' or 'load'."),
    base_year: int | None = Query(None, alias="baseYear", description="transition-risk (required there): first year of the trajectory."),
    years: int | None = Query(None, ge=1, description="transition-risk (required there): horizon length in years."),
    base_price: float | None = Query(None, alias="basePrice", description="transition-risk (required there): carbon price in the base year (currency/tCO2)."),
    escalation_pct: float = Query(0.0, alias="escalationPct", description="transition-risk: annual carbon-price escalation (%/yr)."),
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
    if topic not in card_analysis.ANALYSIS_TOPICS:
        raise HTTPException(status_code=400, detail=f"Unknown topic {topic!r}. Options: {list(card_analysis.ANALYSIS_TOPICS)}.")
    stored_run.check_period(name, period)
    if topic == "duration-curve":
        if source not in ("price", "load"):
            raise HTTPException(status_code=400, detail="source must be 'price' or 'load'.")
        stored = stored_run._analytics(name).get("result") or {}
        if source == "price":
            # The same series the system price chart plots (the load-weighted system price), so the
            # curve and the chart agree; a pathway period reads that period's payload.
            result = stored_run._period_result(name, period) if period is not None else stored
            values = [card_analysis._num(p.get("value")) for p in result.get("systemPriceSeries") or []]
        else:
            values = _system_load_values(name, period)
        values = card_analysis.duration_curve(values, drop_non_positive=source == "load")
        return {"run": name, "topic": topic, "period": period, "source": source, "values": values, "total": len(values)}
    analytics = stored_run._analytics(name)
    if topic == "setpoint-duals":
        found = run_store.run_series_sheets(name, lambda s: bool(card_analysis._DUAL_SHEET.match(s)))  # the dual sheets alone
        if found is None:
            raise HTTPException(status_code=404, detail="Stored run not found.")
        series = rd.filter_series_by_period(found, period)
        # the whole horizon's snapshot weights are stored with the run (runMeta.snapshotWeights, n.snapshot_weightings
        # as run_stats gives them); a pathway period's slice still needs the rebuilt network
        weights = ((analytics.get("result") or {}).get("runMeta") or {}).get("snapshotWeights") if period is None else None
        if weights is None:
            weights = (stored_run.run_stats(name, period) or {}).get("weights") or []
        body = card_analysis.setpoint_duals(
            series, weights, number(((analytics.get("options") or {}).get("lmpDecompositionConfig") or {}).get("priceTolerance"), card_analysis.DEFAULT_DUAL_TOLERANCE),
        )
        return {"run": name, "topic": topic, "period": period, **body}
    result = stored_run._period_result(name, period) if period is not None else (analytics.get("result") or {})
    if topic == "load-analysis":
        bundle = stored_run._bundle(name)
        stored = bundle.get("result") or {}
        meta = stored.get("runMeta") or {}
        stats = stored_run.run_stats(name, period)
        details = rd.derive_asset_details(
            bundle.get("model") or {}, stored.get("outputs"), run_currency.of_run(bundle.get("options")), stats, meta.get("sampling"),
            kinds=["buses"], period=period,
        )["buses"]
        body = card_analysis.load_analysis(
            details,
            {b: v["loadMwh"] for b, v in ((stats or {}).get("buses") or {}).items()},
            (stats or {}).get("modeledHours"),
        )
    elif topic == "carrier-performance":
        body = card_analysis.carrier_performance(
            result, analytics.get("modelStatic"), ((analytics.get("result") or {}).get("outputs") or {}).get("static"), period,
        )
    elif topic == "transition-risk":
        statement = result.get("companyStatement")
        if not statement:
            raise HTTPException(status_code=404, detail="This run has no company P&L (needs owner tags and an LP run).")
        lacking = [label for label, v in (("the first year (baseYear)", base_year), ("the horizon in years (years)", years), ("the carbon price of the first year (basePrice)", base_price)) if v is None]
        if lacking or base_year is None or years is None or base_price is None:
            raise HTTPException(status_code=400, detail=f"Not given: {', '.join(lacking)}. Enter it on the transition-risk card.")
        body = card_analysis.transition_risk(
            statement, base_year=base_year, years=years, base_price=base_price, escalation_pct=escalation_pct,
            stranded_threshold=stranded_threshold, demand_growth_pct=demand_growth_pct, fuel_growth_pct=fuel_growth_pct,
        )
    else:
        peak = None
        if result.get("meritOrder"):
            loads = card_analysis.duration_curve(_system_load_values(name, period), drop_non_positive=True)
            peak = loads[0] if loads else None
        body = card_analysis.result_totals(result, peak)
    return {"run": name, "topic": topic, "period": period, **body}
