"""A stored run as the result routes read it: loaded once, with its period payloads and statistics kept for the next card."""
from __future__ import annotations

import threading
from typing import Any

from fastapi import HTTPException

from backend.app.hook_registry.table import use

limits = use("project_settings.limits")
run_store = use("history.run_store")

_BUNDLE_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_BUNDLE_CACHE_SIZE = 2  # whole runs held in memory; a dashboard's cards share one load

# One whole-run load at a time: a dashboard asks several cards at once, and parallel loads of one large
# run each held a full copy (a 2.7 GB run file took the server down on an 8 GB machine).
_BUNDLE_LOCK = threading.Lock()
_PERIOD_CACHE: dict[tuple[str, float, int], dict[str, Any]] = {}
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


def check_period(name: str, period: int | None) -> list[int]:
    """The investment periods of stored run ``name``; empty for the whole horizon (``period`` None).

    Raises:
        HTTPException: 404 missing run; 400 not a pathway run / unknown period.
    """
    if period is None:
        return []
    pathway = (_analytics(name).get("result") or {}).get("pathway") or {}
    periods = [int(p) for p in (pathway.get("periods") or [])]
    if not pathway.get("enabled") or not periods:
        raise HTTPException(status_code=400, detail="Run is not a multi-period (pathway) run.")
    if int(period) not in periods:
        raise HTTPException(status_code=400, detail=f"Period {period} is not one of {periods}.")
    return periods


def _period_result(name: str, period: int) -> dict[str, Any]:
    """The result payload of one investment period of stored pathway run ``name``.

    Rebuilds the run's network from its stored model and outputs and extracts
    the payload from the period's slice of ``n.statistics`` (see
    :func:`backend.run.engine.results.derive_outputs.period_view_network`), so a
    period view uses the same definitions as the whole-horizon payload: inactive
    assets masked, money x the period's objective weight, energy summed.

    The result is the stored run's own payload with the period-specific blocks
    replaced; ``pathway`` keeps every period (the selector needs them) with
    ``selectedPeriod`` set, and ``outputs`` is dropped (the series are read
    windowed from ``/api/runs/{name}/series/{sheet}``).

    Raises:
        HTTPException: 404 missing run; 400 not a pathway run / unknown period.
    """
    derive_results_from_outputs = use("results_engine.derive_results_from_outputs")

    periods = check_period(name, period)
    bundle = _bundle(name)
    path = run_store._db_path(name)
    stamp = path.stat().st_mtime if path.exists() else 0.0
    key = (name, stamp, int(period))
    hit = _PERIOD_CACHE.get(key)
    if hit is not None:
        return hit
    stored = bundle.get("result") or {}
    pathway = stored.get("pathway") or {}
    options = dict(bundle.get("options") or {})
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
    :func:`backend.run.engine.results.run_statistics.run_statistics`. ``None`` when the run stores no outputs
    (nothing to ask PyPSA about). Cached per run file mtime.
    """
    period_view_network = use("results_engine.period_view_network")
    run_statistics = use("results_engine.run_statistics")
    network_from_outputs = use("results_engine.network_from_outputs")

    check_period(name, period)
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
        network = period_view_network(network, int(period))
    stats = run_statistics(network)
    while len(_STATS_CACHE) >= _STATS_CACHE_SIZE:
        _STATS_CACHE.pop(next(iter(_STATS_CACHE)))
    _STATS_CACHE[key] = stats
    return stats
