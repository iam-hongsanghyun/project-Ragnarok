"""Results per asset of a stored run.

* ``GET /api/runs/{name}/assets``    per-asset details (list, or full series for named assets)
* ``GET /api/runs/{name}/metrics``   chart metrics of a per-asset focus (the chart card's options)

Both take ``period`` (a pathway run's investment period) and slice the stored series to it.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from backend.app.hook_registry.table import use

from ..stored_run import stored_run
from . import details as rd
from . import metric_options, time_window

run_currency = use("utils.currency")

router = APIRouter(tags=["results-derived"])


def _csv(raw: str | None) -> list[str]:
    return [p.strip() for p in (raw or "").split(",") if p.strip()]


def _absent(what: str, asked: list[str] | set[str] | None, held: set[str]) -> list[str]:
    """The names asked for that the run does not hold.

    Raises:
        HTTPException: 400 when it holds none of them: the answer would be empty without a reason.
    """
    absent = sorted(n for n in asked or () if n not in held)
    if absent and len(absent) == len(set(asked or ())):
        raise HTTPException(status_code=400, detail=f"This run has no {what} {', '.join(repr(n) for n in absent)}.")
    return absent


@router.get("/api/runs/{name}/assets")
def get_run_assets(
    name: str,
    kind: str | None = Query(None, description=f"One of {list(rd.ASSET_KINDS)}; default all."),
    names: str | None = Query(None, description="Comma-separated asset names; with these, full series are returned."),
    series: bool = Query(False, description="Include the per-snapshot series (always on when `names` is given)."),
    period: int | None = Query(None, description="Pathway investment period; default all rows."),
    end: int | None = Query(None, ge=1, description="Derive from only the first `end` snapshots (of the period)."),
    offset: int = Query(0, ge=0),
    limit: int = Query(200, ge=1),
) -> dict[str, Any]:
    """Per-asset details of a stored run: summaries by default, series for named assets.

    ``notInRun`` lists the ``names`` the run does not hold; 400 when it holds none of them. The totals are those of the whole
    run (of ``period``), whatever ``end`` is."""
    if kind is not None and kind not in rd.ASSET_KINDS:
        raise HTTPException(status_code=400, detail=f"Unknown kind {kind!r}. Options: {list(rd.ASSET_KINDS)}.")
    wanted = set(_csv(names)) or None
    bundle = stored_run._bundle(name)
    stats = stored_run.run_stats(name, period)
    result = bundle.get("result") or {}
    meta = result.get("runMeta") or {}
    outputs = result.get("outputs")
    if end is not None and outputs and outputs.get("series"):
        # Same windowing as /metrics: keep the period, then the first `end` snapshots.
        outputs = {**outputs, "series": {
            k: v[:end] for k, v in rd.filter_series_by_period(outputs["series"], period).items()
        }}
        period = None
    details = rd.derive_asset_details(
        bundle.get("model") or {}, outputs, run_currency.of_run(bundle.get("options")), stats, meta.get("sampling"),
        kinds=[kind] if kind else None, names=wanted, period=period,
    )
    absent = _absent(kind or "asset", wanted, {n for group in details.values() for n in group}) if outputs and outputs.get("series") else []
    with_series = series or wanted is not None
    items: list[dict[str, Any]] = []
    for k, group in details.items():
        for _asset_name, detail in group.items():
            row = {"kind": k, **detail}
            if not with_series:
                row = {key: v for key, v in row.items() if not key.endswith("Series")}
            items.append(row)
    total = len(items)
    return {"run": name, "items": items[offset : offset + limit], "total": total, "offset": offset, "limit": limit, "notInRun": absent}


@router.get("/api/runs/{name}/metrics")
def get_run_metrics(
    name: str,
    focus: str = Query(..., description=f"Asset type: one of {list(metric_options.FOCUS_KINDS)}."),
    keys: str | None = Query(None, description="Comma-separated asset names; one = that asset, none = every asset of the type."),
    group_by: str = Query("carrier", alias="groupBy", description=f"Multi-generator grouping, one of {list(metric_options.GROUP_BYS)}."),
    bus_filter: str | None = Query(None, alias="busFilter", description="Narrow generators / storage units / stores to these buses."),
    carrier_filter: str | None = Query(None, alias="carrierFilter", description="Narrow generators to these carriers."),
    period: int | None = Query(None, description="Pathway investment period; default all rows."),
    end: int | None = Query(None, ge=1, description="Return only the first `end` snapshots (of the period)."),
    start: int | None = Query(None, ge=0, description="Leave out the first `start` snapshots (of the period)."),
    timeframe: str | None = Query(None, description=f"Time step of the rows, one of {list(time_window.TIMEFRAMES)}; default one row per snapshot."),
) -> dict[str, Any]:
    """Chart-ready metrics (rows + series + colours) of a per-asset focus of a stored run.

    The server twin of ``useMetricOptions`` for ``focus != system``: the browser plots
    ``items`` instead of hydrating output series and deriving them. Only the sheets
    the focus reads are touched, and only the first ``end`` snapshots are derived.
    ``start`` and ``timeframe`` then cut and reduce the rows as the chart card does: a sum counts each snapshot
    with its own hours, a mean and a last value do not. ``notInRun`` lists the ``keys`` and filter values the run does not
    hold (a chart card may be used on another run than the one it was made on); 400 when it holds none of those given.
    """
    if timeframe is not None and timeframe not in time_window.TIMEFRAMES:
        raise HTTPException(status_code=400, detail=f"Unknown timeframe {timeframe!r}. Options: {list(time_window.TIMEFRAMES)}.")
    if focus not in metric_options.FOCUS_KINDS:
        raise HTTPException(status_code=400, detail=f"Unknown focus {focus!r}. Options: {list(metric_options.FOCUS_KINDS)}.")
    if group_by not in metric_options.GROUP_BYS:
        raise HTTPException(status_code=400, detail=f"Unknown groupBy {group_by!r}. Options: {list(metric_options.GROUP_BYS)}.")
    asset_keys = _csv(keys)
    stored_run.check_period(name, period)
    bundle = stored_run._bundle(name)
    currency = run_currency.of_run(bundle.get("options"))
    model = bundle.get("model") or {}
    result = bundle.get("result") or {}
    meta = result.get("runMeta") or {}
    outputs = result.get("outputs") or {}
    series = rd.filter_series_by_period(
        {k: v for k, v in (outputs.get("series") or {}).items() if metric_options.reads(focus, k)}, period,
    )
    if end is not None:
        series = {k: v[:end] for k, v in series.items()}
    stats = stored_run.run_stats(name, period)
    sliced = {**outputs, "series": series, "reserveProducts": {p["series"]: p["name"] for p in (result.get("reserve") or {}).get("products") or []}}
    wanted: set[str] | None = set(asset_keys) if asset_keys else None

    def derive(kind: str, names: set[str] | None) -> dict[str, Any]:
        return rd.derive_asset_details(model, sliced, currency, stats, meta.get("sampling"), kinds=[kind], names=names)

    details = derive(metric_options.FOCUS_KINDS[focus], wanted)
    buses, carriers = _csv(bus_filter), _csv(carrier_filter)
    absent = _absent(focus, wanted, set(details[metric_options.FOCUS_KINDS[focus]])) if series else []
    absent += _absent("bus", buses, {rd.string_value(r.get("name")) for r in model.get("buses") or []})
    absent += _absent("carrier", carriers, {rd.string_value(r.get("name")) for r in model.get("carriers") or []} | {
        d.get("carrier") or "" for d in derive("generators", None)["generators"].values()} if carriers else set())
    if focus == "bus" and len(asset_keys) != 1:
        # Several buses also chart the generators attached to them.
        attached = {rd.string_value(g.get("name")) for g in model.get("generators") or []
                    if wanted is None or rd.string_value(g.get("bus")) in wanted}
        details["generators"] = derive("generators", attached)["generators"]
    items = metric_options.build_metric_options(
        details, model, focus, asset_keys, group_by, currency, buses, carriers,
    )
    if start is not None or timeframe is not None:
        sheet = max(((outputs.get("series") or {}).get(k) or [] for k in metric_options.FOCUS_SHEETS[focus]), key=len, default=[])
        hours = [h for _, h in time_window.rows_with_hours(
            sheet, meta.get("snapshotWeights"), rd.number_value(meta.get("snapshotWeight")) or 1.0, period)][:end]
        if start is not None and start >= len(hours):
            raise HTTPException(status_code=400, detail=f"start {start} is past the last snapshot ({len(hours) - 1}).")
        items = [{**item, "rows": time_window.window_metric_rows(
            item["rows"], item["series"], item["reducer"], hours, start or 0, timeframe or "hourly")} for item in items]
    return {"run": name, "focus": focus, "items": items, "total": len(items), "notInRun": absent}
