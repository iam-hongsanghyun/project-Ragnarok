"""Server-side results the web UI used to compute only in the browser (WA7).

* ``GET /api/results/compare``       cross-run comparison matrix data
* ``GET /api/runs/{name}/kpis``      the KPI strip (nine headline metrics)
* ``GET /api/runs/{name}/companies`` company comparison (F1 + F2 + P&L joined)
* ``GET /api/runs/{name}/assets``    per-asset details (list, or full series for named assets)
* ``GET /api/runs/{name}/metrics``   chart metrics of a per-asset focus (the chart card's options)
* ``POST /api/runs/{name}/pivot``    pivot table of any component attribute (the pivot card's configuration)
* ``GET /api/runs/{name}/period/{period}``  the result payload of ONE investment period of a pathway run
* ``GET /api/runs/{name}/derived``   weighted per-asset totals and the snapshot weights, from ``n.statistics``
* ``GET /api/runs/{name}/annual-budgets``  each annual budget the run applied against the value it achieved and its dual

``kpis``, ``companies``, ``assets`` and ``metrics`` all take ``period`` (a pathway
run's investment period); omitted = the whole horizon. KPIs and companies read the
period payload, assets and metrics slice the stored series to the period.

The maths lives in :mod:`backend.app.studies.results.derived` (a port of the TS the
cards still use); these routes only load the stored run and call it.
"""

from __future__ import annotations

import threading
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from ..core.settings import limits
from ..studies.results import derived as rd
from ..studies.results import collection as run_collection
from ..studies.results import time_window
from ..run.store import run_store

router = APIRouter(tags=["results-derived"])

_BUNDLE_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_BUNDLE_CACHE_SIZE = 2  # whole runs held in memory; a dashboard's cards share one load
# One whole-run load at a time: a dashboard asks several cards at once, and parallel loads of one large
# run each held a full copy (a 2.7 GB run file took the server down on an 8 GB machine).
_BUNDLE_LOCK = threading.Lock()
_PERIOD_CACHE: dict[tuple[str, float, int, str], dict[str, Any]] = {}
_PERIOD_CACHE_SIZE = 8  # derived period payloads (each re-extraction takes about a second)
_STATS_CACHE: dict[tuple[str, float, int | None], dict[str, Any]] = {}
_STATS_CACHE_SIZE = 8  # run statistics (each needs the run's network rebuilt)


def _analytics(name: str) -> dict[str, Any]:
    analytics = run_store.get_run_analytics(name)
    if analytics is None:
        raise HTTPException(status_code=404, detail="Stored run not found.")
    return analytics


def _bundle(name: str) -> dict[str, Any]:
    """The full stored run, re-read only when its db file changed (every chart card asks)."""
    path = run_store._db_path(name) if run_store._is_safe_name(name) else None
    stamp = path.stat().st_mtime if path is not None and path.exists() else None
    hit = _BUNDLE_CACHE.get(name)
    if stamp is not None and hit is not None and hit[0] == stamp:
        return hit[1]
    size = path.stat().st_size if path is not None and path.exists() else 0
    # A run's JSON rows take several times their file size in memory. The user can refuse large ones
    # (Settings > Limits); the granular readers still work then.
    cap_mb = limits.of_request("limitRunFileMb")
    if cap_mb is not None and size > cap_mb * 1e6:
        raise HTTPException(
            status_code=413,
            detail=(f"Run {name!r} is {size / 1e6:.1f} MB on disk; {limits.name_of('limitRunFileMb')} is {cap_mb} MB. "
                    "This card needs the whole run. Series and analytics still load."),
        )
    with _BUNDLE_LOCK:
        hit = _BUNDLE_CACHE.get(name)  # a card that waited on the lock finds the load the first one made
        if stamp is not None and hit is not None and hit[0] == stamp:
            return hit[1]
        bundle = run_store.get_run(name)
        if bundle is None:
            raise HTTPException(status_code=404, detail="Stored run not found.")
        if stamp is not None:
            _BUNDLE_CACHE.pop(name, None)
            while len(_BUNDLE_CACHE) >= _BUNDLE_CACHE_SIZE:
                _BUNDLE_CACHE.pop(next(iter(_BUNDLE_CACHE)))
            _BUNDLE_CACHE[name] = (stamp, bundle)
        return bundle


def _period_result(name: str, period: int, currency: str | None = None) -> dict[str, Any]:
    """The result payload of one investment period of stored pathway run ``name``.

    Rebuilds the run's network from its stored model and outputs and extracts
    the payload from the period's slice of ``n.statistics`` (see
    :func:`backend.pypsa.results.derive_outputs.period_view_network`), so a
    period view uses the same definitions as the whole-horizon payload: inactive
    assets masked, money x the period's objective weight, energy summed.

    The result is the stored run's own payload with the period-specific blocks
    replaced; ``pathway`` keeps every period (the selector needs them) with
    ``selectedPeriod`` set, and ``outputs`` is dropped (the series are read
    windowed from ``/api/runs/{name}/series/{sheet}``).

    Raises:
        HTTPException: 404 missing run; 400 not a pathway run / unknown period.
    """
    from ...pypsa.results.derive_outputs import derive_results_from_outputs

    bundle = _bundle(name)
    path = run_store._db_path(name)
    stamp = path.stat().st_mtime if path.exists() else 0.0
    key = (name, stamp, int(period), currency or "")
    hit = _PERIOD_CACHE.get(key)
    if hit is not None:
        return hit
    stored = bundle.get("result") or {}
    pathway = stored.get("pathway") or {}
    periods = [int(p) for p in (pathway.get("periods") or [])]
    if not pathway.get("enabled") or not periods:
        raise HTTPException(status_code=400, detail="Run is not a multi-period (pathway) run.")
    if int(period) not in periods:
        raise HTTPException(status_code=400, detail=f"Period {period} is not one of {periods}.")
    options = dict(bundle.get("options") or {})
    if currency:
        options["currencySymbol"] = currency
    try:
        derived = derive_results_from_outputs(
            bundle.get("model") or {}, stored.get("outputs") or {}, bundle.get("scenario") or {},
            options, period=int(period),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    derived.pop("outputs", None)
    derived["pathway"] = {**pathway, "selectedPeriod": int(period)}
    derived["runMeta"] = {
        **(derived.get("runMeta") or {}),
        "planningMode": "pathway",
        "investmentPeriods": periods,
    }
    while len(_PERIOD_CACHE) >= _PERIOD_CACHE_SIZE:
        _PERIOD_CACHE.pop(next(iter(_PERIOD_CACHE)))
    _PERIOD_CACHE[key] = derived
    return derived


def run_stats(name: str, period: int | None = None) -> dict[str, Any] | None:
    """Weighted totals of stored run ``name`` (one investment period with ``period``), from ``n.statistics``.

    Rebuilds the run's network from its stored model and outputs (``network_from_outputs``; the period is
    its ``period_view_network`` slice) and asks PyPSA: see
    :func:`backend.pypsa.results.run_statistics.run_statistics`. ``None`` when the run stores no outputs
    (nothing to ask PyPSA about). Cached per run file mtime.
    """
    from ...pypsa.results.derive_outputs import period_view_network
    from ...pypsa.results.run_statistics import run_statistics
    from ...pypsa.results.statistics_query import network_from_outputs

    bundle = _bundle(name)
    path = run_store._db_path(name)
    stamp = path.stat().st_mtime if path.exists() else 0.0
    key = (name, stamp, period)
    hit = _STATS_CACHE.get(key)
    if hit is not None:
        return hit
    outputs = (bundle.get("result") or {}).get("outputs") or {}
    if not outputs.get("series"):
        return None
    network = network_from_outputs(bundle.get("model") or {}, bundle.get("scenario") or {}, bundle.get("options") or {}, outputs)
    if period is not None:
        try:
            network = period_view_network(network, int(period))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    stats = run_statistics(network)
    while len(_STATS_CACHE) >= _STATS_CACHE_SIZE:
        _STATS_CACHE.pop(next(iter(_STATS_CACHE)))
    _STATS_CACHE[key] = stats
    return stats


def _csv(raw: str | None) -> list[str]:
    return [p.strip() for p in (raw or "").split(",") if p.strip()]


@router.get("/api/results/compare")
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
    items = [rd.run_comparison_entry(n, _analytics(n), chosen) for n in names]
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


@router.get("/api/runs/{name}/kpis")
def get_run_kpis(name: str, currency: str = "$", period: int | None = None) -> dict[str, Any]:
    """The nine KPI-strip metrics for a stored run (one investment period with ``period``)."""
    analytics = _analytics(name)
    model_static = analytics.get("modelStatic") or {}
    result = _period_result(name, period, currency) if period is not None else (analytics.get("result") or {})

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
        stats = run_stats(name)
        if stats is not None:
            result = {**result, "runMeta": {**(result.get("runMeta") or {}), "modeledHours": stats["modeledHours"]}}
    kpis = rd.compute_kpis(
        result, model_static.get("carriers") or [], rd._storage_carriers(model_static), currency, load_fallback,
        converted_carriers=rd._converted_carriers(model_static),
    )
    return {"run": name, "period": period, "kpis": kpis}


@router.get("/api/runs/{name}/companies")
def get_run_companies(name: str, sort_by: str | None = None, period: int | None = None) -> dict[str, Any]:
    """Company comparison: capacity / energy / revenue / emissions / NPV / IRR / net margin per owner."""
    result = _period_result(name, period) if period is not None else (_analytics(name).get("result") or {})
    out = rd.compare_companies(result, sort_by)
    return {"run": name, "period": period, "items": out["companies"], "total": len(out["companies"]), **{k: out[k] for k in ("currency", "sortedBy", "metrics")}}


@router.get("/api/runs/{name}/period/{period}")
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
    _analytics(name)  # 404 before any work
    result = _period_result(name, period, currency)
    wanted = _csv(fields)
    if wanted:
        unknown = [f for f in wanted if f not in result]
        if unknown:
            raise HTTPException(status_code=400, detail=f"Unknown fields {unknown}. Options: {sorted(result)}.")
        result = {k: result[k] for k in wanted}
    return {"run": name, "period": period, "result": result}


@router.get("/api/runs/{name}/derived")
def get_run_derived(name: str, period: int | None = Query(None, description="Pathway investment period; default the whole horizon.")) -> dict[str, Any]:
    """Weighted totals of a stored run, read from ``n.statistics`` under the run's own snapshot weightings.

    ``weights`` is PyPSA's ``snapshot_weightings["generators"]`` per snapshot (hours, in snapshot order of the
    period); a browser window sum multiplies each snapshot by ITS weight (a sampled run's snapshots stand for
    different numbers of hours, so one uniform weight is wrong). ``generators`` / ``buses`` / ``processes`` carry
    the per-asset totals (energy, operating cost incl. the carbon term, emissions, curtailment, load energy, mean
    load-weighted price, carrier mix). 404 when the run stores no outputs.
    """
    _analytics(name)  # 404 before any work
    stats = run_stats(name, period)
    if stats is None:
        raise HTTPException(status_code=404, detail="This run stores no outputs to derive statistics from.")
    return {"run": name, "period": period, **stats}


@router.get("/api/runs/{name}/annual-budgets")
def get_run_annual_budgets(name: str) -> dict[str, Any]:
    """The annual budgets a stored run applied (``result.annualBudgets``) against what the solve achieved.

    Per row: ``annual`` (the per-year figure typed), ``value`` (the horizon total written into PyPSA), ``achieved`` (read
    back from the network: ``n.statistics.supply`` for a generator ``e_sum``, the ``primary_energy`` left-hand side for a
    CO2 constraint; ``None`` where PyPSA has no such statistic), ``dual`` (``global_constraints.mu``) and ``binding``.
    ``items`` is empty for a run without budgets, or a run that stores no outputs to read back from.
    """
    from ..modules.annual_budgets.report import budget_report
    from ...pypsa.results.statistics_query import network_from_outputs

    _analytics(name)  # 404 before any work
    bundle = _bundle(name)
    result = bundle.get("result") or {}
    table = [t for t in (result.get("annualBudgets") or []) if isinstance(t, dict)]
    outputs = result.get("outputs") or {}
    if not table or not outputs.get("series"):
        return {"run": name, "items": [], "total": 0}
    network = network_from_outputs(bundle.get("model") or {}, bundle.get("scenario") or {}, bundle.get("options") or {}, outputs)
    items = budget_report(network, table)
    return {"run": name, "items": items, "total": len(items)}


@router.get("/api/runs/{name}/assets")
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
    bundle = _bundle(name)
    result = bundle.get("result") or {}
    meta = result.get("runMeta") or {}
    outputs = result.get("outputs")
    if end is not None and outputs and outputs.get("series"):
        # Same windowing as /metrics: keep the period, then the first `end` snapshots.
        outputs = {**outputs, "series": {
            k: v[:end] for k, v in rd.filter_series_by_period(outputs["series"], period).items()
        }}
        period = None
    stats = run_stats(name, period)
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


@router.get("/api/runs/{name}/metrics")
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
    bundle = _bundle(name)
    model = bundle.get("model") or {}
    result = bundle.get("result") or {}
    meta = result.get("runMeta") or {}
    outputs = result.get("outputs") or {}
    series = rd.filter_series_by_period(
        {k: v for k, v in (outputs.get("series") or {}).items() if k in rd.FOCUS_SHEETS[focus]}, period,
    )
    if end is not None:
        series = {k: v[:end] for k, v in series.items()}
    stats = run_stats(name, period)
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


@router.get("/api/runs/{name}/analysis/{topic}")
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
        stored = _analytics(name).get("result") or {}
        if source == "price":
            # The same series the system price chart plots (the load-weighted system price), so the
            # curve and the chart agree; a pathway period reads that period's payload.
            result = _period_result(name, period, currency) if period is not None else stored
            values = [rd._num(p.get("value")) for p in result.get("systemPriceSeries") or []]
        else:
            values = _system_load_values(name, period)
        values = rd.duration_curve(values, drop_non_positive=source == "load")
        return {"run": name, "topic": topic, "period": period, "source": source, "values": values, "total": len(values)}
    analytics = _analytics(name)
    if topic == "setpoint-duals":
        found = run_store.run_series_sheets(name, lambda s: bool(rd._DUAL_SHEET.match(s)))  # the dual sheets alone
        if found is None:
            raise HTTPException(status_code=404, detail="Stored run not found.")
        series = rd.filter_series_by_period(found, period)
        # the whole horizon's snapshot weights are stored with the run (runMeta.snapshotWeights, n.snapshot_weightings
        # as run_stats gives them); a pathway period's slice still needs the rebuilt network
        weights = ((analytics.get("result") or {}).get("runMeta") or {}).get("snapshotWeights") if period is None else None
        if weights is None:
            weights = (run_stats(name, period) or {}).get("weights") or []
        body = rd.setpoint_duals(series, weights)
        return {"run": name, "topic": topic, "period": period, **body}
    result = _period_result(name, period, currency) if period is not None else (analytics.get("result") or {})
    if topic == "load-analysis":
        bundle = _bundle(name)
        stored = bundle.get("result") or {}
        meta = stored.get("runMeta") or {}
        stats = run_stats(name, period)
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


@router.post("/api/runs/{name}/pivot")
def post_run_pivot(name: str, body: PivotBody) -> dict[str, Any]:
    """Pivot table of a stored run: any attribute of a component, grouped, filtered and aggregated, as the pivot card shows it.

    ``startIndex`` / ``endIndex`` (inclusive) cut the snapshots of the period; without them the whole run is used.
    The reply's table depends on ``chartType``: ``rows`` + ``series`` (line, area, bar, daily-profile), ``items``
    (donut), ``labels`` + ``series`` (grouped-bar, hbar), ``points`` (scatter), ``series`` with ranked ``values``
    (duration). 400 names an unknown component, attribute or option; 404 a run without the needed output.
    """
    from ..studies.results import pivot

    bundle = _bundle(name)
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
