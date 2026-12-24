"""The server itself: ``/api/health``, ``/api/status``, ``/api/log`` and ``/api/identity``.

One router per place in the list of routes in ``main.py``.
"""
from __future__ import annotations

import os
import shutil
import sys
import time
from typing import Any

from fastapi import APIRouter, Request

from backend.paths import REPO_ROOT
from backend.run.queue import queue as run_queue
from backend.results.history import run_store
from ..session import model_store
from ..project_settings.data_root import data_root
from . import startup_status
from .client_dist import _FRONTEND_DIST
from .log_capture import clear_buffer as _log_clear, get_snapshot as _log_snapshot

router = APIRouter()
log_router = APIRouter()
identity_router = APIRouter()


@router.get("/api/health")
def health(request: Request) -> dict[str, Any]:
    """Comprehensive health report — every subsystem in one structured probe.

    ``status`` stays "ok"/"degraded" (back-compat for simple monitors); the
    ``checks`` block carries per-subsystem detail: storage engine + live
    session, runs store, queue (incl. a pump heartbeat), loaded plugins,
    solver availability and disk headroom.
    """
    import importlib.util as _ilu

    from backend.plugins import plugins as _plugins

    checks: dict[str, Any] = {}
    problems: list[str] = []

    # Storage: engine + the working session.
    try:
        checks["store"] = {
            "engine": "sqlite" if model_store.USE_SQLITE else "legacy",
            "sessionLoaded": model_store.has_model("default"),
        }
    except Exception as exc:  # noqa: BLE001
        checks["store"] = {"error": str(exc)}
        problems.append("store")

    # Stored runs: count + the dir is writable.
    try:
        run_store.RUNS_DIR.mkdir(parents=True, exist_ok=True)
        writable = os.access(run_store.RUNS_DIR, os.W_OK)
        checks["runs"] = {"count": len(run_store.list_runs()), "dirWritable": writable}
        if not writable:
            problems.append("runs")
    except Exception as exc:  # noqa: BLE001
        checks["runs"] = {"error": str(exc)}
        problems.append("runs")

    # Queue: job counts + pump liveness. The pump keeps ticking while solves run
    # (they're fire-and-forget tasks), so the heartbeat alone is authoritative;
    # "running > 0" is kept as a harmless extra signal.
    running = sum(1 for it in run_queue._run_queue if it.status == "running")
    pump_fresh = run_queue._PUMP_HEARTBEAT is not None and (time.monotonic() - run_queue._PUMP_HEARTBEAT) < 10.0
    pump_alive = pump_fresh or running > 0
    checks["queue"] = {
        "jobs": len(run_queue._run_queue),
        "running": running,
        "queued": sum(1 for it in run_queue._run_queue if it.status == "queued"),
        "pumpAlive": pump_alive,
    }
    if not pump_alive:
        problems.append("queue")

    # Plugins (3rd-party, installed at runtime — zero is healthy).
    try:
        checks["plugins"] = {"ids": sorted(_plugins.registry())}
    except Exception as exc:  # noqa: BLE001
        checks["plugins"] = {"error": str(exc)}

    # Solver + disk headroom.
    checks["solver"] = {"highs": _ilu.find_spec("highspy") is not None}
    try:
        du = shutil.disk_usage(REPO_ROOT)
        free_gb = round(du.free / 1e9, 1)
        checks["disk"] = {"freeGb": free_gb, "totalGb": round(du.total / 1e9, 1)}
        if free_gb < 2.0:  # a solve writing results can fail well before zero
            problems.append("disk")
    except Exception as exc:  # noqa: BLE001
        checks["disk"] = {"error": str(exc)}

    checks["version"] = {"app": request.app.version, "python": sys.version.split()[0]}
    return {"status": "degraded" if problems else "ok", "problems": problems, "checks": checks}


@router.get("/api/status")
def status() -> dict[str, Any]:
    """Startup progress — polled by the frontend's boot progress screen.

    Returns ``{phase, detail, ready, error, progress, steps, build_id}``.
    ``ready`` flips true once the config bundle is built; until then the
    frontend shows the progress bar + per-step checklist.
    """
    return startup_status.snapshot()


@log_router.get("/api/log")
def get_log() -> dict[str, Any]:
    """Snapshot of the in-process log ring buffer.

    Fetched by the frontend Analytics → Log sub-tab on mount, on run
    completion, and on the Refresh button. Covers:
      • uvicorn HTTP access logs (with /api/run/{id} and /api/log polls
        already filtered out at INFO and dropped from the buffer);
      • uvicorn errors / startup;
      • anything emitted via ``logging.getLogger(...)`` in backend code.

    Solver C-stdout (HiGHS) and the linopy / PyPSA solve logs are NOT
    mirrored here — they stream live to the terminal that launched the
    backend (the run worker no longer redirects file descriptors). Watch
    that terminal for verbose solver progress.
    """
    entries, cursor, capacity = _log_snapshot()
    return {
        "entries": [
            {"ts": e.ts, "logger": e.logger, "level": e.level, "message": e.message}
            for e in entries
        ],
        "cursor": cursor,
        "capacity": capacity,
    }


@log_router.delete("/api/log")
def clear_log() -> dict[str, Any]:
    """Empty the in-process log ring buffer.

    Called by the Analytics → Log tab's Clear button. The monotonic
    cursor is preserved so the client can still see how many entries
    accumulated since the server started.
    """
    _log_clear()
    _, cursor, capacity = _log_snapshot()
    return {"entries": [], "cursor": cursor, "capacity": capacity}


@identity_router.get("/api/identity")
def identity() -> dict[str, Any]:
    """Which Ragnarok checkout is this, so a client can refuse the wrong one.

    A host that finds *something* answering on the conventional port cannot tell
    whether it is the checkout it was configured for. Bifrost adopted a second
    clone of this repo that way — same API, different code, different data
    directory — and the mismatch surfaced as "my model is not there" rather than
    as a connection error. Reporting the served root makes that checkable.
    """
    return {
        "app": "ragnarok",
        "root": str(REPO_ROOT),
        "dataDir": str(data_root()),
        "frontendDist": str(_FRONTEND_DIST),
    }
