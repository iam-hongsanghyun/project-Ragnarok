"""What a stored run says: its analytics, and the results computed from it on the server (WA7).

* ``GET /api/runs/{name}/analytics``, ``GET /api/runs/{name}/derived/{metric}`` and ``POST /api/statistics/query``
* ``GET /api/results/compare``       cross-run comparison matrix data
* ``GET /api/runs/{name}/kpis``      the KPI strip (nine headline metrics)
* ``GET /api/runs/{name}/assets``    per-asset details (list, or full series for named assets)
* ``GET /api/runs/{name}/metrics``   chart metrics of a per-asset focus (the chart card's options)
* ``POST /api/runs/{name}/pivot``    pivot table of any component attribute (the pivot card's configuration)
* ``GET /api/runs/{name}/period/{period}``  the result payload of ONE investment period of a pathway run
* ``GET /api/runs/{name}/derived``   weighted per-asset totals and the snapshot weights, from ``n.statistics``

``kpis``, ``companies``, ``assets`` and ``metrics`` all take ``period`` (a pathway
run's investment period); omitted = the whole horizon. KPIs and companies read the
period payload, assets and metrics slice the stored series to the period.

The maths lives in :mod:`backend.app.studies.results.derived` (a port of the TS the
cards still use); these routes only load the stored run (:mod:`.stored_run`) and call it.
The companies are in ``studies/company``, the annual budgets in ``modules/annual_budgets``.

One router per place in the list of routes in ``main.py``.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from ...core.settings import limits
from ...run.store import run_store
from . import collection as run_collection
from . import derived as rd
from . import stored_run, time_window

analytics_router = APIRouter()
derived_metric_router = APIRouter()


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
    from ....pypsa.results.derived_series import (
        METRIC_SHEET,
        carrier_map,
        derive_series,
    )

    sheet = METRIC_SHEET.get(metric)
    if sheet is None:
        raise HTTPException(status_code=400, detail=f"Unknown metric {metric!r}. Options: {sorted(METRIC_SHEET)}.")
    window = run_store.run_series_window(name, sheet, start=start, end=end, max_points=max_points, agg="mean")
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


statistics_router = APIRouter(tags=["optimise"])


class StatisticsRequest(BaseModel):
    runName: str
    metric: str = "energy_balance"
    groupby: list[str] | None = None
    busCarrier: list[str] | None = None
    aggregateTime: str | bool = "sum"
    atPort: bool = False
    niceNames: bool = False
    dropZero: bool = True
    components: list[str] | None = None
    carrier: list[str] | None = None
    roundDigits: int | None = None


@statistics_router.post("/api/statistics/query")
def statistics_query(req: StatisticsRequest) -> dict[str, Any]:
    """One ``n.statistics`` metric with PyPSA's own parameters, on a stored run."""
    from ....pypsa.results.statistics_query import network_from_outputs, run_statistic

    bundle = run_store.get_run(req.runName)
    if bundle is None:
        raise HTTPException(status_code=404, detail=f"Run {req.runName!r} not found.")
    result = bundle.get("result") or {}
    try:
        network = network_from_outputs(
            bundle.get("model") or {}, bundle.get("scenario") or {}, bundle.get("options") or {},
            result.get("outputs") or {},
        )
        return run_statistic(
            network,
            req.metric,
            groupby=req.groupby,
            bus_carrier=req.busCarrier,
            aggregate_time=req.aggregateTime,
            at_port=req.atPort,
            nice_names=req.niceNames,
            drop_zero=req.dropZero,
            components=req.components,
            carrier=req.carrier,
            round_digits=req.roundDigits,
            max_times=limits.of_request("limitStatisticsTimes"),
        )
    except HTTPException:
        raise
    except (ValueError, KeyError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


comparison_router = APIRouter(tags=["results-derived"])
period_router = APIRouter(tags=["results-derived"])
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


@period_router.get("/api/runs/{name}/period/{period}")
def get_run_period(
    name: str,
    period: int,
    currency: str | None = None,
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
    result = stored_run._period_result(name, period, currency)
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


@asset_router.get("/api/runs/{name}/assets")
def get_run_assets(
    name: str,
    kind: str | None = Query(None, description=f"One of {list(rd.ASSET_KINDS)}; default all."),
    names: str | None = Query(None, description="Comma-separated asset names; with these, full series are returned."),
    series: bool = Query(False, description="Include the per-snapshot series (always on when `names` is given)."),
    period: int | None = Query(None, description="Pathway investment period; default all rows."),
    end: int | None = Query(None, ge=1, description="Derive from only the first `end` snapshots (of the period)."),
    currency: str = "$",
    offset: int = Query(0, ge=0),
    limit: int = Query(200, ge=1),
) -> dict[str, Any]:
    """Per-asset details of a stored run: summaries by default, series for named assets."""
    if kind is not None and kind not in rd.ASSET_KINDS:
        raise HTTPException(status_code=400, detail=f"Unknown kind {kind!r}. Options: {list(rd.ASSET_KINDS)}.")
    wanted = set(_csv(names)) or None
    bundle = stored_run._bundle(name)
    result = bundle.get("result") or {}
    meta = result.get("runMeta") or {}
    outputs = result.get("outputs")
    if end is not None and outputs and outputs.get("series"):
        # Same windowing as /metrics: keep the period, then the first `end` snapshots.
        outputs = {**outputs, "series": {
            k: v[:end] for k, v in rd.filter_series_by_period(outputs["series"], period).items()
        }}
        period = None
    stats = stored_run.run_stats(name, period)
    details = rd.derive_asset_details(
        bundle.get("model") or {}, outputs, currency, stats, meta.get("sampling"),
        kinds=[kind] if kind else None, names=wanted, period=period,
    )
    with_series = series or wanted is not None
    items: list[dict[str, Any]] = []
    for k, group in details.items():
        for asset_name, detail in group.items():
            row = {"kind": k, **detail}
            if not with_series:
                row = {key: v for key, v in row.items() if not key.endswith("Series")}
            items.append(row)
    total = len(items)
    return {"run": name, "items": items[offset : offset + limit], "total": total, "offset": offset, "limit": limit}


@asset_router.get("/api/runs/{name}/metrics")
def get_run_metrics(
    name: str,
    focus: str = Query(..., description=f"Asset type: one of {list(rd.FOCUS_KINDS)}."),
    keys: str | None = Query(None, description="Comma-separated asset names; one = that asset, none = every asset of the type."),
    group_by: str = Query("carrier", alias="groupBy", description=f"Multi-generator grouping, one of {list(rd.GROUP_BYS)}."),
    bus_filter: str | None = Query(None, alias="busFilter", description="Narrow generators / storage units / stores to these buses."),
    carrier_filter: str | None = Query(None, alias="carrierFilter", description="Narrow generators to these carriers."),
    period: int | None = Query(None, description="Pathway investment period; default all rows."),
    end: int | None = Query(None, ge=1, description="Return only the first `end` snapshots (of the period)."),
    start: int | None = Query(None, ge=0, description="Leave out the first `start` snapshots (of the period)."),
    timeframe: str | None = Query(None, description=f"Time step of the rows, one of {list(time_window.TIMEFRAMES)}; default one row per snapshot."),
    currency: str = "$",
) -> dict[str, Any]:
    """Chart-ready metrics (rows + series + colours) of a per-asset focus of a stored run.

    The server twin of ``useMetricOptions`` for ``focus != system``: the browser plots
    ``items`` instead of hydrating output series and deriving them. Only the sheets
    the focus reads are touched, and only the first ``end`` snapshots are derived.
    ``start`` and ``timeframe`` then cut and reduce the rows as the chart card does: a sum counts each snapshot
    with its own hours, a mean and a last value do not.
    """
    if timeframe is not None and timeframe not in time_window.TIMEFRAMES:
        raise HTTPException(status_code=400, detail=f"Unknown timeframe {timeframe!r}. Options: {list(time_window.TIMEFRAMES)}.")
    if focus not in rd.FOCUS_KINDS:
        raise HTTPException(status_code=400, detail=f"Unknown focus {focus!r}. Options: {list(rd.FOCUS_KINDS)}.")
    if group_by not in rd.GROUP_BYS:
        raise HTTPException(status_code=400, detail=f"Unknown groupBy {group_by!r}. Options: {list(rd.GROUP_BYS)}.")
    asset_keys = _csv(keys)
    bundle = stored_run._bundle(name)
    model = bundle.get("model") or {}
    result = bundle.get("result") or {}
    meta = result.get("runMeta") or {}
    outputs = result.get("outputs") or {}
    series = rd.filter_series_by_period(
        {k: v for k, v in (outputs.get("series") or {}).items() if k in rd.FOCUS_SHEETS[focus]}, period,
    )
    if end is not None:
        series = {k: v[:end] for k, v in series.items()}
    stats = stored_run.run_stats(name, period)
    sliced = {**outputs, "series": series}
    wanted: set[str] | None = set(asset_keys) if asset_keys else None

    def derive(kind: str, names: set[str] | None) -> dict[str, Any]:
        return rd.derive_asset_details(model, sliced, currency, stats, meta.get("sampling"), kinds=[kind], names=names)

    details = derive(rd.FOCUS_KINDS[focus], wanted)
    if focus == "bus" and len(asset_keys) != 1:
        # Several buses also chart the generators attached to them.
        attached = {rd.string_value(g.get("name")) for g in model.get("generators") or []
                    if wanted is None or rd.string_value(g.get("bus")) in wanted}
        details["generators"] = derive("generators", attached)["generators"]
    items = rd.build_metric_options(
        details, model, focus, asset_keys, group_by, currency, _csv(bus_filter), _csv(carrier_filter),
    )
    if start is not None or timeframe is not None:
        sheet = max(((outputs.get("series") or {}).get(k) or [] for k in rd.FOCUS_SHEETS[focus]), key=len, default=[])
        hours = [h for _, h in time_window.rows_with_hours(
            sheet, meta.get("snapshotWeights"), rd.number_value(meta.get("snapshotWeight")) or 1.0, period)][:end]
        if start is not None and start >= len(hours):
            raise HTTPException(status_code=400, detail=f"start {start} is past the last snapshot ({len(hours) - 1}).")
        items = [{**item, "rows": time_window.window_metric_rows(
            item["rows"], item["series"], item["reducer"], hours, start or 0, timeframe or "hourly")} for item in items]
    return {"run": name, "focus": focus, "items": items, "total": len(items)}


def _series_rows(name: str, sheet: str, period: int | None) -> tuple[list[str], list[dict[str, Any]], str]:
    """``(columns, rows, index_col)`` of one stored output sheet, one period when given."""
    from ...core.session import timeseries

    found = run_store.run_series_sheets(name, lambda s: s == sheet)  # that sheet alone, not the whole run
    if found is None:
        raise HTTPException(status_code=404, detail="Stored run not found.")
    rows = rd.filter_series_by_period({sheet: found.get(sheet) or []}, period)[sheet]
    columns = [str(c) for c in (rows[0].keys() if rows else [])]
    return columns, rows, timeseries.series_index_col(columns) if columns else "snapshot"


def _system_load_values(name: str, period: int | None) -> list[float]:
    """Per-snapshot system load (sum over the ``loads-p`` columns) of a stored run, one period when given."""
    from ....pypsa.results.derived_series import METRIC_SHEET, derive_series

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


class PivotFilterBody(BaseModel):
    """One filter of a pivot: ``component`` keeps components by an attribute, ``value`` keeps snapshot values by a threshold."""

    scope: str
    field: str = ""
    op: str
    values: list[str] | None = None
    value: float | None = None


class PivotBody(BaseModel):
    """Body of ``POST /api/runs/{name}/pivot``: the configuration of the screen's pivot card, under the same names."""

    sheet: str
    valueAttribute: str = ""
    valueAttributes: list[str] = []
    groupBy: list[str] = []
    filters: list[PivotFilterBody] = []
    aggregate: str = "sum"
    chartType: str = "line"
    timeframe: str = "hourly"
    scatterYAttribute: str | None = None
    startIndex: int = Field(0, ge=0)
    endIndex: int | None = Field(None, ge=0)
    period: int | None = None


@asset_router.post("/api/runs/{name}/pivot")
def post_run_pivot(name: str, body: PivotBody) -> dict[str, Any]:
    """Pivot table of a stored run: any attribute of a component, grouped, filtered and aggregated, as the pivot card shows it.

    ``startIndex`` / ``endIndex`` (inclusive) cut the snapshots of the period; without them the whole run is used.
    The reply's table depends on ``chartType``: ``rows`` + ``series`` (line, area, bar, daily-profile), ``items``
    (donut), ``labels`` + ``series`` (grouped-bar, hbar), ``points`` (scatter), ``series`` with ranked ``values``
    (duration). 400 names an unknown component, attribute or option; 404 a run without the needed output.
    """
    from . import pivot

    bundle = stored_run._bundle(name)
    spec = pivot.PivotSpec(
        sheet=body.sheet, values=body.valueAttributes or [v for v in [body.valueAttribute] if v], group_by=body.groupBy,
        filters=[f.model_dump() for f in body.filters], aggregate=body.aggregate, chart_type=body.chartType,
        timeframe=body.timeframe, scatter_y=body.scatterYAttribute, start=body.startIndex, end=body.endIndex,
    )
    try:
        table = pivot.of_run(spec, bundle, body.period)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"run": name, "sheet": body.sheet, "chartType": body.chartType, "period": body.period, **table}
