"""The server itself: ``/api/health``, ``/api/status``, ``/api/log`` and ``/api/identity``.

One router per place in the list of routes in ``main.py``.
"""
from __future__ import annotations

import shutil
import sys
from typing import Any

from fastapi import APIRouter, Request

from backend.app.hook_registry.table import use

from . import startup_status
from .client_dist import _FRONTEND_DIST
from .log_capture import clear_buffer as _log_clear
from .log_capture import get_snapshot as _log_snapshot

REPO_ROOT = use("paths.REPO_ROOT")
mh = use("hook_registry.module_hooks")
model_store = use("session.model_store")
data_root = use("project_settings.data_root")

router = APIRouter()
log_router = APIRouter()
identity_router = APIRouter()


@router.get("/api/health")
def health(request: Request) -> dict[str, Any]:
    """Comprehensive health report — every subsystem in one structured probe.

    ``status`` stays "ok"/"degraded" (back-compat for simple monitors); the
    ``checks`` block carries per-subsystem detail: storage engine + live
    session, what each part registered as a ``health`` hook, solver availability
    and disk headroom.
    """
    import importlib.util as _ilu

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

    # What the parts say of themselves: stored runs, queue, plugins.
    for hook in mh.hooks("health"):
        name, block, is_problem = hook.fn()
        checks[name] = block
        if is_problem:
            problems.append(name)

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
