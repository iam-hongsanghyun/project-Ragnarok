from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import shutil
import sys
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

import tempfile
from pathlib import Path
from backend.paths import REPO_ROOT

from fastapi import FastAPI, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel
from starlette.background import BackgroundTask

from .core.server.log_capture import (
    clear_buffer as _log_clear,
    get_snapshot as _log_snapshot,
    install as _install_log_capture,
)
from .core.session.payloads import ExportProjectPayload, RunPayload
from .core.session import model_store
from .run.store import run_store
from .run.queue import files as queue_files, queue as run_queue, submit
from ..pypsa.network import validate_model
from ..pypsa.network.serialize import network_to_model as _network_to_model_json
from backend.app.core.settings.data_root import data_root

# xlsx MIME used by the run export endpoint below.
_XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

# Attach the in-process log handler at import time so the entire uvicorn
# startup sequence and all subsequent records flow into the ring buffer.
# Surfaced via GET /api/log (see endpoint below).
_install_log_capture()


# ── Suppress per-poll access log noise ───────────────────────────────────────
# One route is polled continuously by the frontend and would flood the
# terminal with one INFO line per poll:
#   • GET /api/log — every 2 s while the Analytics → Log tab is open
# Drop it from the INFO access log; re-emit at DEBUG so they remain
# capturable when needed (e.g. uvicorn --log-level debug). Critically, the
# /api/log polls themselves must NOT be captured into the in-process log
# ring buffer or the buffer fills with its own poll traffic.

class _SuppressPollLogs(logging.Filter):
    _debug = logging.getLogger("pypsa_gui.poll")

    _POLL_ROUTES = ('"GET /api/log ',)

    def filter(self, record: logging.LogRecord) -> bool:  # noqa: A003
        msg = record.getMessage()
        for marker in self._POLL_ROUTES:
            if marker in msg and "HTTP" in msg:
                self._debug.debug(msg)
                return False
        return True


logging.getLogger("uvicorn.access").addFilter(_SuppressPollLogs())


_REPO_ROOT = REPO_ROOT

# ── FastAPI app ───────────────────────────────────────────────────────────────

from contextlib import asynccontextmanager  # noqa: E402
from .core.server import startup_status  # noqa: E402


@asynccontextmanager
async def _lifespan(_app: "FastAPI"):
    """Warm the config bundle in the background as soon as the server is up.

    Kicking the build off as a task (rather than awaiting it here) means
    the server starts accepting requests immediately, so the frontend's
    ``GET /api/status`` poll sees live progress instead of a hung
    connection. See ``startup_status.warm``.
    """
    run_queue._load_queue_from_disk()
    # Announce this backend so a browser on another one can find it (Settings -> Sessions).
    from .core.server import running_backends as _backends_registry

    _backends_registry.register_self()
    task = asyncio.ensure_future(startup_status.warm())
    pump = asyncio.ensure_future(run_queue._queue_pump())
    sweeper = asyncio.ensure_future(_export_sweeper())
    # Solves that survived a backend restart (status still "running"): watch
    # each orphaned worker until its on-disk outcome appears or its pid dies.
    watchers = [
        asyncio.ensure_future(run_queue._watch_orphan(it)) for it in run_queue._run_queue if it.status == "running"
    ]
    try:
        yield
    finally:
        _backends_registry.unregister_self()
        if not task.done():
            task.cancel()
        if not pump.done():
            pump.cancel()
        if not sweeper.done():
            sweeper.cancel()
        for w in watchers:
            if not w.done():
                w.cancel()
        # Stop the physical-risk run executor without waiting for an in-flight
        # CLIMADA job, so shutdown/reload during a run returns promptly.
        from .risk.physical_risk import store as _physical_risk_store

        _physical_risk_store.shutdown_executor()


app = FastAPI(title="Ragnarok Backend", version="0.1.0", lifespan=_lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# Actor context (who is editing: user / mcp / agent) + the mutation journal.
# The middleware stamps each request; wrap_model_store() installs the journal
# on the store facade so every session mutation is recorded and published as a
# session.version event (see backend/app/core/journal/journal.py). Order matters: wrap
# before any request can reach a mutating endpoint.
from .core.journal import journal as _journal  # noqa: E402
from .core.events.actor_context import ActorContextMiddleware  # noqa: E402
from .core.events.change_events import ChangeEventsMiddleware  # noqa: E402

# Inside the actor middleware (added first = inner), so it can read who made the change.
app.add_middleware(ChangeEventsMiddleware)
app.add_middleware(ActorContextMiddleware)
_journal.wrap_model_store()


@app.get("/api/health")
def health() -> dict[str, Any]:
    """Comprehensive health report — every subsystem in one structured probe.

    ``status`` stays "ok"/"degraded" (back-compat for simple monitors); the
    ``checks`` block carries per-subsystem detail: storage engine + live
    session, runs store, queue (incl. a pump heartbeat), loaded plugins,
    solver availability and disk headroom.
    """
    import importlib.util as _ilu

    from .core.extensions import plugins as _plugins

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
        du = shutil.disk_usage(_REPO_ROOT)
        free_gb = round(du.free / 1e9, 1)
        checks["disk"] = {"freeGb": free_gb, "totalGb": round(du.total / 1e9, 1)}
        if free_gb < 2.0:  # a solve writing results can fail well before zero
            problems.append("disk")
    except Exception as exc:  # noqa: BLE001
        checks["disk"] = {"error": str(exc)}

    checks["version"] = {"app": app.version, "python": sys.version.split()[0]}
    return {"status": "degraded" if problems else "ok", "problems": problems, "checks": checks}


@app.get("/api/status")
def status() -> dict[str, Any]:
    """Startup progress — polled by the frontend's boot progress screen.

    Returns ``{phase, detail, ready, error, progress, steps, build_id}``.
    ``ready`` flips true once the config bundle is built; until then the
    frontend shows the progress bar + per-step checklist.
    """
    return startup_status.snapshot()


# Shared-config bundle (PyPSA schema, standard types, capabilities,
# simulation defaults, …) is served by the dedicated config router so
# the frontend can fetch everything it needs to agree with the backend
# in one boot call.
from .core.settings import routes as _config_router  # noqa: E402
app.include_router(_config_router.router)
from .model.project_file import routes as _project_file_router  # noqa: E402
app.include_router(_project_file_router.router)

# External-data importer subsystem (Data view). The browser POSTs a
# filter blob to /api/import/run; fetch + convert run server-side.
from .model.importers import routes as _importers_router  # noqa: E402
app.include_router(_importers_router.router)
from .model.importers import routes_demand_db as _demand_db_router  # noqa: E402  (D2: self-hosted hourly demand snapshot)
app.include_router(_demand_db_router.router)
from .routers import transforms as _transforms_router  # noqa: E402
app.include_router(_transforms_router.router)

# Forge "Query & Edit" — database-query-like bulk edits (filters + one-hop joins,
# static or temporal attributes). Pure resolver in app/model/forge/resolver.py.
from .model.forge import routes_query as _forge_query_router  # noqa: E402
app.include_router(_forge_query_router.router)

# Forge/Build helpers (snap, adjust, conversions) + the single fragment merge, and
# server-side results (comparison, KPIs, companies, asset details) — one
# implementation shared by the GUI and the MCP server (WA7 / WA8).
from .routers import forge_build as _forge_build_router  # noqa: E402
from .routers import results_derived as _results_derived_router  # noqa: E402
app.include_router(_forge_build_router.router)
app.include_router(_results_derived_router.router)

# Server-side working model ("session"). The backend is the source of truth for
# the model; the frontend imports once and then fetches pages/windows on demand.
from .routers import session as _session_router  # noqa: E402
app.include_router(_session_router.router)
app.include_router(_session_router.sessions_router)

# Mutation journal (timeline / diffs / undo) + the live SSE event stream that
# replaces model polling in the GUI. Both are what lets an AGENT edit the model
# safely: every mutation is attributed, diffable and undoable, and any client
# watching the stream sees the change without polling.
from .core.events import routes as _events_router  # noqa: E402
from .core.journal import routes as _journal_router  # noqa: E402
app.include_router(_journal_router.router)
app.include_router(_events_router.router)

# Master model + derive-by-filter: a multi-year model imported once, from which
# year/attribute-filtered working models are carved (Model view → Master…).
from .model.master import routes as _master_router  # noqa: E402
app.include_router(_master_router.router)

# Bundled starter projects ("Start with Examples" on the welcome screen).
from .model.project_file import routes_examples as _examples_router  # noqa: E402
app.include_router(_examples_router.router)

# Backend (server-side) plugins. Discovered from disk and run in-process — they
# import the bundled PyPSA source directly (no separate server / plugins.env).
from .core.extensions import routes_plugins as _plugins_router  # noqa: E402
app.include_router(_plugins_router.router)

# Third-party TAB-MODULES (a whole tab, not a plugin). Installed under
# backend/data/modules/ so a module belongs to the project and survives a
# browser cache clear or an app update — see docs/module.md.
from .core.extensions import routes_tab_modules as _tab_modules_router  # noqa: E402
app.include_router(_tab_modules_router.router)

# PyPSA-Earth network builder (I9) — an async, queued build job (own conda env +
# CDS key). Gated behind RAGNAROK_PYPSA_EARTH_DIR; reports availability so the UI
# can guide setup.
from .model.importers import routes_pypsa_earth as _pypsa_earth_router  # noqa: E402
app.include_router(_pypsa_earth_router.router)

# Power procurement portfolio optimizer (PP2) — CVaR-constrained instrument mix
# over a price series. A decision surface on top of prices, not a solve option.
from .studies.procurement import routes as _procurement_router  # noqa: E402
app.include_router(_procurement_router.router)
from .model.piecewise import routes as _piecewise_router  # noqa: E402
app.include_router(_piecewise_router.router)

# PyPSA-native Excel/CSV/MATPOWER/pandapower I/O + seasonal-rating transform (P18, P41-P43).
from .routers import pypsa_io as _pypsa_io_router  # noqa: E402
app.include_router(_pypsa_io_router.router)

# Native physical-climate-risk capability: portfolio seeded from the model,
# evaluated by the CLIMADA worker (a separate conda env).
from .risk.physical_risk import routes as _physical_risk_router  # noqa: E402
app.include_router(_physical_risk_router.router)

# Siting (location optimisation) — samples a candidate grid over a bounding
# box, fetches keyless weather per point, and returns extendable candidate
# assets for the ordinary capacity-expansion solve to pick winners from.
from .risk.siting import routes as _siting_router  # noqa: E402
app.include_router(_siting_router.router)

# P2X use-case surface (technologies, chain builder, RFNBO checks, results) - builds into the core model.
from .model.p2x import routes as _p2x_router  # noqa: E402
app.include_router(_p2x_router.router)
# Build plants (picker: generator, BESS, CCGT, OCGT, gas + H2 co-firing, P2X chain): one endpoint per action.
from .model.plants import routes as _plants_router  # noqa: E402
from .routers import policy_modules as _policy_modules_router  # noqa: E402
app.include_router(_policy_modules_router.router)
from .modules.fuel_costs import routes as _fuel_costs_router  # noqa: E402
app.include_router(_fuel_costs_router.router)
from .routers import operations_modules as _operations_modules_router  # noqa: E402
app.include_router(_operations_modules_router.router)
from .modules.ev_fleet import routes as _ev_fleet_router  # noqa: E402  (EV fleets: smart charging and V2G rows)
app.include_router(_ev_fleet_router.router)
from .modules.control_panel import routes as _control_panel_router  # noqa: E402
app.include_router(_control_panel_router.router)
from .run.chain import routes as _chain_router  # noqa: E402
app.include_router(_chain_router.router)
app.include_router(_plants_router.router)
from .routers import screening as _screening_router  # noqa: E402  (statistical site pre-screen)
app.include_router(_screening_router.router)

# Reports — perspective-based report documents (policy maker, investor, PPA
# buyer, …) assembled from stored run analytics. Pure selection and framing of
# what the run already carries; deterministic given the run, no AI involved.
from .studies.reporting import routes as _reports_router  # noqa: E402
app.include_router(_reports_router.router)

# Optimisation-adjacent PyPSA 1.4 endpoints — solver/option catalogue, LP export,
# consistency check, network analysis (PTDF/BODF), parametrised statistics,
# temporal clustering, slice/merge.
from .routers import optimise as _optimise_router  # noqa: E402
app.include_router(_optimise_router.router)

# Scenario presets / carbon library / DSL sheet resolved server-side (WA6), so a
# client other than the browser can run a saved scenario.
from .routers import scenarios as _scenarios_router  # noqa: E402
app.include_router(_scenarios_router.router)
app.include_router(_scenarios_router.options_router)


@app.get("/api/log")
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


@app.delete("/api/log")
def clear_log() -> dict[str, Any]:
    """Empty the in-process log ring buffer.

    Called by the Analytics → Log tab's Clear button. The monotonic
    cursor is preserved so the client can still see how many entries
    accumulated since the server started.
    """
    _log_clear()
    _, cursor, capacity = _log_snapshot()
    return {"entries": [], "cursor": cursor, "capacity": capacity}


@app.post("/api/validate")
def validate_case(payload: RunPayload) -> dict[str, Any]:
    resolved = submit._resolve_payload_model(payload)
    report = validate_model(resolved)
    # The same pre-run guards a run is refused for (WA4), so validating first
    # tells an MCP client what submit would reject.
    from .run.options import guards as run_guards
    problems = run_guards.run_input_problems(resolved.model, resolved.scenario, resolved.options)
    if problems:
        report = {**report, "valid": False, "errors": [*(report.get("errors") or []), *problems]}
    return report


@app.get("/api/identity")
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
        "root": str(_REPO_ROOT),
        "dataDir": str(data_root()),
        "frontendDist": str(_FRONTEND_DIST),
    }


@app.post("/api/model-check")
def model_check_case(payload: RunPayload) -> dict[str, Any]:
    """Back-brief + trap findings, read from the model. Changes nothing.

    Answers "did I build what I meant?" from the workbook rather than from anyone's
    account of it — see :mod:`backend.app.model.model_check.checks`.
    """
    from backend.app.model.model_check.checks import check_model

    # The resolved payload, not the payload itself: check_model reads the workbook's sheets.
    model = submit._resolve_payload_model(payload).model
    if not isinstance(model, dict):
        raise HTTPException(status_code=400, detail="The model to check is not a workbook of sheets.")
    return check_model(model)


# The run queue: submit, follow, cancel, rerun.
from .run.queue import routes as _queue_router  # noqa: E402
app.include_router(_queue_router.router)


# ── Backend-stored runs ─────────────────────────────────────────────────────
#
# Every successful solve is persisted by the worker: the full bundle (model +
# result) is written to backend/data/runs via run_store. The backend is the
# single source of truth for run history. These endpoints surface those runs in
# the History tab: list lightweight metas, reopen a full bundle, download a
# human-readable xlsx on demand, or delete. Storing server-side avoids the
# browser-tab OOM that a full-year xlsx export triggers client-side.


@app.get("/api/runs")
def list_backend_runs() -> dict[str, Any]:
    """List every backend-stored run's lightweight meta, newest first."""
    return {"runs": run_store.list_runs()}


@app.get("/api/runs/{name}")
def get_backend_run(name: str) -> dict[str, Any]:
    """Return the full stored bundle for ``name`` (404 if missing).

    Heavy (model + every output series). Prefer the granular endpoints below —
    ``/analytics`` then ``/series/{sheet}`` on demand — to avoid freezing the tab.
    Kept for back-compat and as the lossless export source.
    """
    bundle = run_store.get_run(name)
    if bundle is None:
        raise HTTPException(status_code=404, detail="Stored run not found.")
    return bundle


@app.get("/api/runs/{name}/analytics")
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


@app.get("/api/runs/{name}/series/{sheet}")
def get_backend_run_series(
    name: str,
    sheet: str,
    start: int = 0,
    end: int | None = None,
    columns: str | None = None,
    max_points: int | None = Query(None, alias="maxPoints", ge=1),
    agg: str = "mean",
) -> dict[str, Any]:
    """Windowed + downsampled slice of a stored run's output time-series sheet."""
    cols = [c.strip() for c in columns.split(",") if c.strip()] if columns else None
    window = run_store.run_series_window(
        name, sheet, start=start, end=end, columns=cols, max_points=max_points, agg=agg
    )
    if window is None:
        raise HTTPException(status_code=404, detail="Run series not found.")
    return window


@app.get("/api/runs/{name}/derived/{metric}")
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
    from ..pypsa.results.derived_series import METRIC_SHEET, carrier_map, derive_series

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


@app.get("/api/runs/{name}/model/sheet/{sheet}")
def get_backend_run_model_sheet(
    name: str, sheet: str, offset: int = 0, limit: int = 200
) -> dict[str, Any]:
    """One page of a stored run's INPUT model sheet (re-edit / import-project)."""
    page = run_store.run_model_sheet_page(name, sheet, offset=offset, limit=limit)
    if page is None:
        raise HTTPException(status_code=404, detail="Run model sheet not found.")
    return page


@app.delete("/api/runs/{name}")
def delete_backend_run(name: str) -> dict[str, Any]:
    """Delete the bundle + meta sidecar for ``name``."""
    return {"deleted": run_store.delete_run(name)}


class RenameRunRequest(BaseModel):
    """Body for ``POST /api/runs/{name}/rename``."""

    newName: str = ""


@app.post("/api/runs/{name}/rename")
def rename_backend_run(name: str, body: RenameRunRequest) -> dict[str, Any]:
    """Rename a stored run (file, identity, and display labels together).

    Guarded: unsafe names → 400, missing run → 404, name collision → 409.
    Returns the updated meta so the client can patch its list in place.
    """
    meta, err = run_store.rename_run(name, body.newName)
    if err == "unsafe":
        raise HTTPException(status_code=400, detail="Invalid run name.")
    if err == "not_found":
        raise HTTPException(status_code=404, detail="Stored run not found.")
    if err == "exists":
        raise HTTPException(status_code=409, detail="A run with that name already exists.")
    if err or meta is None:
        raise HTTPException(status_code=500, detail="Rename failed — see server logs.")
    return meta


class PromoteRunRequest(BaseModel):
    """Body for ``POST /api/runs/{name}/promote``."""

    sessionId: str = "default"


@app.post("/api/runs/{name}/promote")
def promote_run_to_session(name: str, body: PromoteRunRequest) -> dict[str, Any]:
    """Make a stored run the editable working model — SERVER-SIDE.

    The History "Import project" fast path. Copies the run's input model
    (static sheets + input time-series) straight from the run db into the
    session, so a full year of series never travels DB → browser → session (the
    old path fetched the whole bundle, cloned it, then re-pushed it — doubled).
    The editor rehydrates static-only and pages the series on demand. Returns
    the session meta plus the run's scenario / window so the client can restore
    constraints + run controls without a second heavy fetch.
    """
    data = run_store.get_run_model(name)
    if data is None:
        raise HTTPException(status_code=404, detail="Stored run not found.")
    model = data.get("model") or {}
    scenario = data.get("scenario") or {}
    options = data.get("options") or {}
    filename = str(options.get("filename") or data.get("filename") or f"{name}.xlsx")
    from ..pypsa.network.cost_basis import build_version_of

    try:
        # A run stored before the cost basis was stamped holds an OVERNIGHT capital_cost: migrate it once, at
        # the run's own discount rate, as it becomes the editable working model (the notice is in meta).
        raw_rate = scenario.get("discountRate")
        meta = model_store.save_model(
            body.sessionId, model, filename=filename, scenario_name=str(scenario.get("label") or ""),
            legacy_origin=build_version_of(model, options) is None,
            discount_rate=float(raw_rate) if isinstance(raw_rate, (int, float)) else None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "meta": meta,
        "scenario": scenario,
        "snapshotStart": data.get("snapshotStart") if data.get("snapshotStart") is not None else options.get("snapshotStart"),
        "snapshotEnd": data.get("snapshotEnd") if data.get("snapshotEnd") is not None else options.get("snapshotEnd"),
        "snapshotWeight": data.get("snapshotWeight") if data.get("snapshotWeight") is not None else options.get("snapshotWeight"),
        "filename": filename,
    }


_ZIP_MEDIA_TYPE = "application/zip"


# ── Async export jobs ─────────────────────────────────────────────────────────
# Building a full-year workbook is CPU-bound and can take minutes. Doing it
# inside the download request blocks the event loop and leaves the browser
# hanging on a pending download with no feedback (and risks proxy timeouts).
#
# Instead: POST /api/exports kicks off a background build (run off-thread so the
# loop keeps serving), the client polls GET /api/exports/{id} for status, and
# GET /api/exports/{id}/download streams the finished file from disk and deletes
# it afterwards. A TTL sweeper reaps artefacts the client never collected.
_export_logger = logging.getLogger("pypsa_gui.exports")
_EXPORTS_DIR = data_root() / "exports"
_EXPORT_TTL_SECONDS = 30 * 60  # reap built-but-uncollected artefacts after 30 min
_EXPORT_PARTS = ("metadata", "model", "result")


@dataclass
class _ExportJob:
    id: str
    run_name: str
    kind: str  # 'xlsx' | 'package'
    parts: tuple[str, ...]  # for xlsx; ignored for package
    filename: str
    status: str = "pending"  # pending | running | ready | error
    error: str | None = None
    size: int = 0
    created_at: str = ""
    created_mono: float = 0.0
    file_path: Path | None = field(default=None, repr=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "runName": self.run_name,
            "kind": self.kind,
            "parts": list(self.parts),
            "filename": self.filename,
            "status": self.status,
            "error": self.error,
            "size": self.size,
            "createdAt": self.created_at,
        }


_export_jobs: dict[str, _ExportJob] = {}


def _build_export_artifact(job: _ExportJob) -> None:
    """Build the export bytes and write them under the job's dir (off-thread)."""
    if job.kind == "package":
        data = run_store.run_to_package(job.run_name)
    else:
        data = run_store.run_to_xlsx(
            job.run_name,
            include_meta="metadata" in job.parts,
            include_model="model" in job.parts,
            include_result="result" in job.parts,
        )
    if data is None:
        raise RuntimeError("Stored run not found or produced no data.")
    out_dir = _EXPORTS_DIR / job.id
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / job.filename
    path.write_bytes(data)
    job.file_path = path
    job.size = len(data)


async def _run_export_job(job: _ExportJob) -> None:
    """Drive one export build to completion without blocking the event loop."""
    job.status = "running"
    try:
        await asyncio.to_thread(_build_export_artifact, job)
        job.status = "ready"
        _export_logger.info("Export %s ready: %s (%d bytes)", job.id, job.filename, job.size)
    except Exception as exc:  # noqa: BLE001 — surfaced to the client as a failed job
        job.status = "error"
        job.error = str(exc)
        _export_logger.exception("Export %s failed", job.id)


def _discard_export_job(job_id: str) -> None:
    """Remove a job from the registry and delete its on-disk artefact."""
    _export_jobs.pop(job_id, None)
    shutil.rmtree(_EXPORTS_DIR / job_id, ignore_errors=True)


async def _export_sweeper() -> None:
    """Reap export artefacts the client never downloaded (older than the TTL)."""
    # Clear anything left on disk from a previous backend process at startup.
    shutil.rmtree(_EXPORTS_DIR, ignore_errors=True)
    while True:
        try:
            now = time.monotonic()
            stale = [
                jid for jid, job in _export_jobs.items()
                if now - job.created_mono > _EXPORT_TTL_SECONDS
            ]
            for jid in stale:
                _export_logger.info("Reaping stale export %s", jid)
                _discard_export_job(jid)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            _export_logger.exception("Export sweeper iteration failed")
        await asyncio.sleep(300)


@app.post("/api/exports")
async def create_export_job(payload: dict[str, Any]) -> dict[str, Any]:
    """Start a background export build; returns ``{jobId}`` for status polling.

    Body: ``{name, kind: 'xlsx'|'package', parts?: [...]}``. ``parts`` (a subset
    of metadata/model/result) applies to xlsx; the package always ships all
    three artefacts.
    """
    name = str(payload.get("name") or "")
    kind = str(payload.get("kind") or "xlsx").lower()
    if kind not in ("xlsx", "package"):
        raise HTTPException(status_code=400, detail="kind must be 'xlsx' or 'package'.")
    if not run_store.run_exists(name):
        raise HTTPException(status_code=404, detail="Stored run not found.")

    if kind == "package":
        parts: tuple[str, ...] = _EXPORT_PARTS
        filename = f"{name}.zip"
    else:
        raw = payload.get("parts")
        chosen = (
            {str(p).strip().lower() for p in raw if str(p).strip()}
            if isinstance(raw, list) and raw
            else set(_EXPORT_PARTS)
        )
        if not chosen <= set(_EXPORT_PARTS):
            raise HTTPException(status_code=400, detail=f"parts must be a subset of {list(_EXPORT_PARTS)}.")
        parts = tuple(p for p in _EXPORT_PARTS if p in chosen)
        filename = f"{name}.xlsx"

    job = _ExportJob(
        id=str(uuid.uuid4()),
        run_name=name,
        kind=kind,
        parts=parts,
        filename=filename,
        created_at=queue_files._now_iso(),
        created_mono=time.monotonic(),
    )
    _export_jobs[job.id] = job
    asyncio.ensure_future(_run_export_job(job))
    return {"jobId": job.id, **job.to_dict()}


@app.get("/api/exports/{job_id}")
def get_export_job(job_id: str) -> dict[str, Any]:
    """Poll an export job's status (pending / running / ready / error)."""
    job = _export_jobs.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Export job not found (it may have expired).")
    return job.to_dict()


@app.get("/api/exports/{job_id}/download")
def download_export_job(job_id: str) -> Response:
    """Stream a ready export, then delete its artefact + registry entry."""
    job = _export_jobs.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Export job not found (it may have expired).")
    if job.status == "error":
        raise HTTPException(status_code=500, detail=job.error or "Export failed.")
    if job.status != "ready" or job.file_path is None or not job.file_path.exists():
        raise HTTPException(status_code=409, detail="Export is not ready yet.")
    media_type = _ZIP_MEDIA_TYPE if job.kind == "package" else _XLSX_MEDIA_TYPE
    return FileResponse(
        path=job.file_path,
        media_type=media_type,
        filename=job.filename,
        # Delete the artefact (and forget the job) only after the bytes are
        # flushed to the client.
        background=BackgroundTask(_discard_export_job, job_id),
    )


@app.post("/api/export/project")
def export_project(payload: ExportProjectPayload) -> Response:
    """Build a Ragnarok Project package (.zip of canonical JSON + readable xlsx).

    For an *unsaved* live model with no stored run. The frontend POSTs
    ``{model, result, scenario, options, sessionId, conversation?}``; the server re-attaches the
    session's time-series sheets (the browser holds none), packs the lot into a
    lossless project zip (re-importable) and streams it back. (Stored runs use
    the richer ``GET /api/runs/{name}/package``, which has the full bundle.)
    """
    from .model.project_file import workbook as project_workbook

    try:
        bundle = {
            "model": submit._model_with_session_series(payload.model, payload.sessionId),
            "scenario": payload.scenario or {},
            "options": payload.options or {},
            "result": payload.result or {},
        }
        meta = run_store.build_run_meta("ragnarok_project", bundle)
        data = project_workbook.bundle_to_package(
            bundle, "ragnarok_project", meta=meta, conversation=payload.conversation,
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"Project export failed: {exc}") from exc
    return Response(
        content=data,
        media_type=_ZIP_MEDIA_TYPE,
        headers={"Content-Disposition": 'attachment; filename="ragnarok_project.zip"'},
    )


@app.post("/api/export/workbook")
def export_workbook(payload: ExportProjectPayload) -> Response:
    """Build the INPUT workbook (.xlsx) for Save / Save As — server-side.

    Same reason the project zip is built here: the browser holds only the static
    sheets, so a client-side SheetJS build would write a workbook with every
    time-series sheet missing. The session supplies the series and
    ``bundle_to_workbook`` writes the input sheets plus the Ragnarok config
    sheets, with no result sheets.
    """
    from .model.project_file import workbook as project_workbook

    try:
        bundle = {
            "model": submit._model_with_session_series(payload.model, payload.sessionId),
            "scenario": payload.scenario or {},
            "options": payload.options or {},
            "result": {},
        }
        data = project_workbook.bundle_to_workbook(bundle, include_result=False)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"Workbook export failed: {exc}") from exc
    return Response(
        content=data,
        media_type=_XLSX_MEDIA_TYPE,
        headers={"Content-Disposition": 'attachment; filename="ragnarok_case.xlsx"'},
    )


def _content_hash(raw: bytes) -> str:
    """SHA-256 of an uploaded file: importing the same bytes again returns the existing run."""
    return hashlib.sha256(raw).hexdigest()


def _store_bundle_as_run(
    bundle: dict[str, Any], filename: str, origin: str = "xlsx_import", content_hash: str | None = None
) -> dict[str, Any] | None:
    """Persist an imported bundle (model + results) as a stored run; return its meta.

    The one place an imported result becomes a run, so every server route (KPIs,
    companies, assets, metrics, period views, statistics, comparison) and History
    work on it exactly as on a solved run and the browser never derives a metric.

    * A Ragnarok project package already carries the derived analytics (summary,
      carrierMix, ...): kept verbatim.
    * A bare results workbook / network arrives with raw outputs only; the analytics
      are DERIVED from them (network rebuilt, outputs injected, the same extraction
      helpers a solve uses). Best-effort: on failure the raw outputs are still
      stored (openable, just sparser).

    ``content_hash`` (SHA-256 of the uploaded file) de-duplicates: a file already
    imported returns its existing run's meta and stores nothing.
    """
    if content_hash:
        existing = run_store.find_run_by_content_hash(content_hash)
        if existing is not None:
            return existing
    model = bundle.get("model") or {}
    scenario = bundle.get("scenario") or {}
    options = bundle.get("options") or {}
    options.setdefault("filename", filename)
    result = bundle.get("result") or {}
    outputs = result.get("outputs") or bundle.get("outputs") or {}
    has_derived = isinstance(result.get("summary"), list) and bool(result.get("summary"))
    if not has_derived and (outputs.get("series") or outputs.get("static")):
        from ..pypsa.results.derive_outputs import derive_results_from_outputs
        from ..pypsa.results.from_outputs import derive_imported_result

        log = logging.getLogger("pypsa_gui.import")
        # The full re-extraction first (pathway-capable, identical to a solve's
        # payload); the older injection-based derivation next (it also supplies a
        # default discount rate for extendable assets of a rate-less file).
        for derive in (
            lambda: derive_results_from_outputs(model, outputs, scenario, options),
            lambda: derive_imported_result(model, scenario, options, outputs),
        ):
            try:
                derived = derive()
                result = {**result, **derived, "outputs": outputs}
                break
            except Exception:  # noqa: BLE001
                log.exception("Analytics derivation failed for imported result %s", filename)
        else:
            log.error("Could not derive analytics for imported result %s; storing raw outputs", filename)
            result = {**result, "outputs": outputs}
    return run_store.store_run(model, scenario, options, result, origin=origin, content_hash=content_hash)


def _bundle_has_results(bundle: dict[str, Any]) -> bool:
    """Whether an imported bundle carries solved results (outputs or a derived summary)."""
    result = bundle.get("result") or {}
    outputs = result.get("outputs") or {}
    return bool(result.get("summary")) or bool(outputs.get("series") or outputs.get("static"))


@app.post("/api/import/project/load")
async def import_project_load(file: UploadFile) -> dict[str, Any]:
    """Parse an uploaded project file; store its results as a run; return the model side.

    Importing a project opens a file: the browser loads the returned model,
    scenario and options into the editor. When the file carries SOLVED RESULTS they
    are stored as a run (see :func:`_store_bundle_as_run`) and ``runName`` names it:
    the browser then reads every result from the run routes. Design choice for
    results with no run behind them: a stored run rather than a stateless
    "derive this upload" endpoint, because (a) one code path serves solved and
    imported results - KPIs, companies, assets, metrics, period views, statistics,
    comparison, exports and the Bifrost / MCP tools all take a run name, (b) the
    upload is parsed and derived once instead of on every request, (c) the result
    survives a refresh, appears in History and can be compared, and (d) the
    browser holds no raw output series, so it cannot (and does not) compute a
    metric. The cost is one History entry per imported results file.

    An inputs-only file stores nothing (``runName`` is ``null``, ``result`` is ``{}``).
    Accepts a Ragnarok Project ``.zip`` (canonical JSON + readable xlsx) or a bare
    ``.xlsx``; returns ``{model, scenario, options, result, runName, conversation,
    filename}``. ``result`` is ``{}`` whenever ``runName`` is set (read the run).
    """
    from .model.project_file import workbook as project_workbook

    raw = await file.read()
    filename = file.filename or "imported_project.zip"

    def _parse_and_store() -> tuple[dict[str, Any], dict[str, Any] | None]:
        bundle = project_workbook.import_bundle_from_upload(raw, filename)
        meta = (
            _store_bundle_as_run(bundle, filename, content_hash=_content_hash(raw))
            if _bundle_has_results(bundle) else None
        )
        return bundle, meta

    # Parsing the workbook is heavy, synchronous CPU work - run it off the event
    # loop so a large import never blocks other requests (incl. the boot poll).
    try:
        bundle, meta = await asyncio.to_thread(_parse_and_store)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"Project import failed: {exc}") from exc

    options = bundle.get("options") or {}
    options.setdefault("filename", filename)
    stored = meta is not None
    model = bundle.get("model") or {}
    migration: dict[str, Any] | None = None
    scenario_in = bundle.get("scenario") or {}
    from ..pypsa.network import cost_basis as _cb

    # An inputs-only project written before the cost basis was stamped: its capital_cost is an OVERNIGHT price.
    # Migrate it once, here, at the project's own discount rate (the browser then loads an already-converted,
    # stamped model and shows the report). A zip package, or an xlsx with the Ragnarok settings sheet, is a
    # Ragnarok project; a plain PyPSA workbook is not routed through here.
    if (
        not stored and model
        and (_cb.build_version_of(model, options) or 0) < _cb.CURRENT_SCHEMA_VERSION
        and (filename.lower().endswith(".zip") or scenario_in.get("discountRate") is not None
             or (_cb.build_version_of(model, options) or 0) >= _cb.COST_SCHEMA_VERSION)
    ):
        rate = scenario_in.get("discountRate")
        model, report = _cb.migrate_cost_basis(
            model, discount_rate=float(rate) if isinstance(rate, (int, float)) else None
        )
        if report.noteworthy:
            migration = report.as_dict()
    return {
        "costBasisMigration": migration,
        "model": model,
        "scenario": bundle.get("scenario") or {},
        "options": options,
        "result": {} if stored else (bundle.get("result") or {}),
        "runName": meta.get("name") if meta else None,
        # The package's Bifrost chat sidecar (``<stem>.conversation.json``), or None.
        "conversation": bundle.get("conversation"),
        "filename": filename,
    }


@app.post("/api/import/project")
async def import_project(file: UploadFile) -> dict[str, Any]:
    """Parse an uploaded project file into a run bundle and store it in History.

    The explicit-persist variant: it converts the upload to the canonical
    bundle (verbatim from the package JSON when present) and persists it with
    ``run_store.store_run``, so the imported project becomes a History entry
    openable with full analytics like any solved run. Returns the new run's meta
    (its ``name`` lets the frontend open it immediately).

    The default "Import Project" button uses :func:`import_project_load`
    instead — opening a file should NOT create a History entry. This endpoint
    remains for API clients that *want* the imported project persisted.
    """
    from .model.project_file import workbook as project_workbook

    raw = await file.read()
    filename = file.filename or "imported_project.zip"

    def _parse_and_store() -> dict[str, Any] | None:
        bundle = project_workbook.import_bundle_from_upload(raw, filename)
        return run_store.store_run(
            bundle.get("model") or {},
            bundle.get("scenario") or {},
            bundle.get("options") or {},
            bundle.get("result") or {},
        )

    # Parsing the workbook and (re)building the stored xlsx are heavy, synchronous
    # CPU work. Run them in a worker thread so they never block the event loop —
    # otherwise a large import freezes EVERY request, including the boot screen's
    # /api/status poll (which is why a mid-import browser reload hung on startup).
    try:
        meta = await asyncio.to_thread(_parse_and_store)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"Project import failed: {exc}") from exc
    if meta is None:
        raise HTTPException(status_code=500, detail="Imported project could not be stored.")
    return {"meta": meta, "name": meta.get("name")}


@app.post("/api/import/result")
async def import_result(file: UploadFile) -> dict[str, Any]:
    """Import a RESULT-bearing file as a persistent History entry (model + results).

    Accepts:

    * a **Ragnarok project ``.zip``** (or an ``.xlsx`` carrying the embedded
      bundle) — the full model **and** its solved results round-trip verbatim
      from the canonical bundle, so summary / carrier mix / dispatch are
      preserved exactly as they were exported (no re-derivation);
    * a **solved PyPSA network** (``.nc`` / ``.h5``): the model and the stored solution
      (``p_nom_opt``, ``generators_t.p``, prices ...) become a run, single- or
      multi-period;
    * a **bare results ``.xlsx``** (third-party model, plugin output,
      hand-assembled table) — sheets are mapped to the canonical result schema
      (``outputs.static`` / ``outputs.series``) and the analytics the Result
      view renders are DERIVED from the stored outputs (network rebuilt + the
      outputs injected + the same extraction helpers a solve uses).

    Either way it persists via ``run_store.store_run(origin="xlsx_import")`` —
    so the result lands in History, opens with full analytics, is comparable
    like any solved run, and survives refresh / restart. Returns the new run's
    name. Distinct from :func:`import_project_load`, which only loads a project
    into the editor without persisting.
    """
    from .model.project_file import workbook as project_workbook

    raw = await file.read()
    filename = file.filename or "imported_result.xlsx"
    if not filename.lower().endswith((".xlsx", ".xls", ".zip", ".nc", ".h5", ".hdf5")):
        raise HTTPException(
            status_code=400, detail="Result import expects an .xlsx / .xls / .zip / .nc / .h5 file."
        )

    def _parse_and_store() -> dict[str, Any] | None:
        digest = _content_hash(raw)
        existing = run_store.find_run_by_content_hash(digest)
        if existing is not None:  # same file again: return its run, store nothing
            return existing
        if filename.lower().endswith((".nc", ".h5", ".hdf5")):
            return _store_network_file(raw, filename)
        # Handles both a project package (.zip / embedded-bundle .xlsx -> full
        # model+results verbatim) and a bare workbook (reconstruct outputs).
        return _store_bundle_as_run(
            project_workbook.import_bundle_from_upload(raw, filename), filename, content_hash=digest
        )

    try:
        meta = await asyncio.to_thread(_parse_and_store)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"Result import failed: {exc}") from exc
    if meta is None:
        raise HTTPException(status_code=500, detail="Imported result could not be stored.")
    return {"meta": meta, "name": meta.get("name")}


@app.get("/api/runs/{name}/xlsx")
def download_backend_run_xlsx(name: str, parts: str = "metadata,model,result") -> Response:
    """Build and return the export xlsx for stored run ``name`` (explicit export).

    Excel is never auto-written — this endpoint derives the workbook from the
    canonical bundle ON each download. ``parts`` selects the sheet groups
    (comma-separated subset of ``metadata``/``model``/``result``; default all),
    mirroring the Export dialog's checkboxes. The full default selection stays
    PyPSA-import-ready.
    """
    chosen = {p.strip().lower() for p in parts.split(",") if p.strip()}
    valid = {"metadata", "model", "result"}
    if not chosen or not chosen <= valid:
        raise HTTPException(status_code=400, detail=f"parts must be a subset of {sorted(valid)}.")
    data = run_store.run_to_xlsx(
        name,
        include_meta="metadata" in chosen,
        include_model="model" in chosen,
        include_result="result" in chosen,
    )
    if data is None:
        raise HTTPException(status_code=404, detail="Stored run not found.")
    return Response(
        content=data,
        media_type=_XLSX_MEDIA_TYPE,
        headers={"Content-Disposition": f'attachment; filename="{name}.xlsx"'},
    )


@app.get("/api/runs/{name}/package")
def download_backend_run_package(name: str) -> Response:
    """Return a Ragnarok Project ``.zip`` for stored run ``name``.

    Packs ALL THREE artefacts — ``<name>.json`` (canonical bundle),
    ``<name>.meta.json`` (sidecar), ``<name>.xlsx`` (readable workbook) — from
    the files on disk. This is the export to share / re-import; the bare
    ``/xlsx`` endpoint is only for quick viewing in Excel.
    """
    data = run_store.run_to_package(name)
    if data is None:
        raise HTTPException(status_code=404, detail="Stored run not found.")
    return Response(
        content=data,
        media_type=_ZIP_MEDIA_TYPE,
        headers={"Content-Disposition": f'attachment; filename="{name}.zip"'},
    )


# ── PyPSA-native binary formats (netCDF / HDF5) ──────────────────────────────
#
# Browsers cannot read/write netCDF or HDF5 reliably (the only mature readers
# are Python-side: xarray for netCDF, pytables for HDF5). Ragnarok solves this
# by hosting the conversion on the backend: the frontend POSTs the in-memory
# workbook model, the backend builds a `pypsa.Network` with the existing
# schema-driven import path, calls `network.export_to_<format>(...)`, and
# returns the bytes. Import is the inverse — receive a file upload, parse with
# PyPSA, and return the in-memory model JSON. No solve happens here; these are
# pure format converters.


def _model_payload_to_network(payload: RunPayload):
    """Build the AUTHORED `pypsa.Network` from a RunPayload, without solving.

    Uses :func:`build_components` - the 1:1 hand-over to PyPSA with none of the run-time
    steps (snapshot window, carbon adder, load shedding, e_sum scaling, Force-LP, ...). So
    ``capital_cost`` / ``overnight_cost`` / ``fom_cost`` / ``discount_rate`` / ``lifetime``
    land in the file exactly as the workbook holds them, and a downstream PyPSA tool reads the
    same costs Ragnarok solves.

    The model's time-series sheets are re-attached from the session first - the
    editor posts static sheets only, so without this the exported .nc / .h5
    carries the topology and no profiles at all.
    """
    from ..pypsa.network import build_components

    model = submit._session_series_only(payload.model, payload.sessionId)  # a PyPSA file carries no app settings
    network, _notes = build_components(model, payload.options or {})
    return network


@app.post("/api/export/netcdf")
async def export_netcdf(payload: RunPayload) -> Response:
    """Return the model as a PyPSA-native netCDF file."""
    try:
        network = _model_payload_to_network(payload)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"netCDF build failed: {exc}") from exc
    with tempfile.NamedTemporaryFile(suffix=".nc", delete=False) as tmp:
        path = Path(tmp.name)
    try:
        from ..pypsa.network.pypsa_io import netcdf_export_kwargs

        network.export_to_netcdf(str(path), **netcdf_export_kwargs(payload.options))
        data = path.read_bytes()
    finally:
        path.unlink(missing_ok=True)
    return Response(
        content=data,
        media_type="application/x-netcdf",
        headers={"Content-Disposition": 'attachment; filename="ragnarok_network.nc"'},
    )


@app.post("/api/export/hdf5")
async def export_hdf5(payload: RunPayload) -> Response:
    """Return the model as a PyPSA-native HDF5 file."""
    try:
        network = _model_payload_to_network(payload)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"HDF5 build failed: {exc}") from exc
    with tempfile.NamedTemporaryFile(suffix=".h5", delete=False) as tmp:
        path = Path(tmp.name)
    try:
        network.export_to_hdf5(str(path), export_standard_types=bool((payload.options or {}).get("exportStandardTypes")))
        data = path.read_bytes()
    finally:
        path.unlink(missing_ok=True)
    return Response(
        content=data,
        media_type="application/x-hdf5",
        headers={"Content-Disposition": 'attachment; filename="ragnarok_network.h5"'},
    )


# `_network_to_model_json` (network → workbook-model JSON) now lives in
# `backend/pypsa/network/serialize.py` and is imported above — it's shared with
# the clustering transform. Imported under the old name to keep call sites stable.


def _read_network_file(raw: bytes, filename: str) -> Any:
    """Read an uploaded PyPSA netCDF / HDF5 file into a ``pypsa.Network``."""
    import pypsa

    suffix = ".h5" if filename.lower().endswith((".h5", ".hdf5")) else ".nc"
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
        tmp.write(raw)
        path = Path(tmp.name)
    try:
        network = pypsa.Network()
        if suffix == ".h5":
            network.import_from_hdf5(str(path))
        else:
            network.import_from_netcdf(str(path))
        return network
    finally:
        path.unlink(missing_ok=True)


def _store_network_file(raw: bytes, filename: str) -> dict[str, Any] | None:
    """Store a SOLVED PyPSA network file as a run (see :func:`_store_bundle_as_run`)."""
    return _store_network(_read_network_file(raw, filename), filename, _content_hash(raw))


def _store_network(network: Any, filename: str, content_hash: str | None = None) -> dict[str, Any] | None:
    """Store a solved ``pypsa.Network`` as a run; ``ValueError`` when it has no solution."""
    from ..pypsa.results.derive_outputs import solved_network_to_bundle

    bundle = solved_network_to_bundle(network, filename)
    return _store_bundle_as_run(
        {k: bundle[k] for k in ("model", "scenario", "options")} | {"result": {"outputs": bundle["outputs"]}},
        filename,
        origin="netcdf_import",
        content_hash=content_hash,
    )


async def _import_network(file: UploadFile, kind: str) -> dict[str, Any]:
    raw = await file.read()
    filename = file.filename or f"imported_network.{kind}"

    def _load() -> tuple[dict[str, Any], dict[str, Any] | None]:
        network = _read_network_file(raw, filename)
        model = _network_to_model_json(network)
        # A network written after a solve carries its solution: store it as a run so
        # the results are served by the run routes (see `_store_bundle_as_run`).
        # One without a solution is an input-only case and stores nothing.
        try:
            meta = _store_network(network, filename, _content_hash(raw))
        except ValueError:
            meta = None
        return model, meta

    label = "netCDF" if kind == "nc" else "HDF5"
    try:
        model, meta = await asyncio.to_thread(_load)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"{label} import failed: {exc}") from exc
    return {"model": model, "runName": meta.get("name") if meta else None}


@app.post("/api/import/netcdf")
async def import_netcdf(file: UploadFile) -> dict[str, Any]:
    """Accept a PyPSA-native netCDF upload; return the model JSON (+ ``runName`` if solved).

    A file written after ``optimize`` carries its solution; that is stored as a run
    (``origin="netcdf_import"``) and ``runName`` names it - the browser reads the
    results from the run routes. An unsolved file returns ``runName: null``.
    """
    return await _import_network(file, "nc")


@app.post("/api/import/hdf5")
async def import_hdf5(file: UploadFile) -> dict[str, Any]:
    """Accept a PyPSA-native HDF5 upload; same contract as :func:`import_netcdf`."""
    return await _import_network(file, "h5")


# Note: the external-data importer subsystem (Data view) lives in the
# browser under ``frontend/Ragnarok_default/src/features/data/databases/``.
# Fetch + convert run client-side; the backend no longer exposes
# ``/api/import/databases``, ``/api/import/countries``,
# ``/api/import/boundaries/countries.geojson``, or ``/api/import/run``.
#
# The two endpoints retained above — ``POST /api/import/netcdf`` and
# ``POST /api/import/hdf5`` — accept a user-uploaded PyPSA-native file and
# convert it to the in-memory model JSON; they are not part of the external-
# data registry.


# ── Serve the built client (server mode) ─────────────────────────────────────
# Server mode: ONE process serves both the API and the SPA, so a browser on
# another machine just opens http://<this-host>:8000 — same-origin, which makes
# the client's relative API calls hit this backend with zero configuration.
# The mount is registered LAST so every /api/* route above wins. Dist lookup:
# RAGNAROK_FRONTEND_DIST if set; else ./build at the repo root (a deployment
# wrapper's committed copy); else the frontend package's own CRA output.
from fastapi.staticfiles import StaticFiles  # noqa: E402

_DIST_CANDIDATES = (
    _REPO_ROOT / "build",
    _REPO_ROOT / "frontend" / "Ragnarok_default" / "build",
)
_env_dist = os.environ.get("RAGNAROK_FRONTEND_DIST")
_FRONTEND_DIST = (
    Path(_env_dist)
    if _env_dist
    else next((p for p in _DIST_CANDIDATES if p.is_dir()), _DIST_CANDIDATES[0])
)
if _FRONTEND_DIST.is_dir():
    app.mount("/", StaticFiles(directory=str(_FRONTEND_DIST), html=True), name="spa")
    logging.getLogger("pypsa_gui").info("Serving client from %s", _FRONTEND_DIST)
else:
    logging.getLogger("pypsa_gui").info(
        "No client build at %s — API-only mode (run `npm run build` or set RAGNAROK_FRONTEND_DIST)",
        _FRONTEND_DIST,
    )
