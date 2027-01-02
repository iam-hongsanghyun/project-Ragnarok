from __future__ import annotations

import asyncio
import logging

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.app.hook_registry.table import TABLE, use

mh = use("hook_registry.module_hooks")
_install_log_capture = use("server.install")
_export_sweeper = use("history._export_sweeper")
_cors_kwargs = use("app.cors_kwargs")
_install_auth_middleware = use("app.install_auth_middleware")
run_queue = use("queue.queue")
_network_to_model_json = use("network_engine.network_to_model")  # (docs/plugin.md names it here)

# Attach the in-process log handler at import time so the entire uvicorn
# startup sequence and all subsequent records flow into the ring buffer.
# Surfaced via GET /api/log (backend/app/server/routes.py).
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


# ── FastAPI app ───────────────────────────────────────────────────────────────

from contextlib import asynccontextmanager  # noqa: E402

startup_status = use("server.startup_status")


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    """Warm the config bundle in the background as soon as the server is up.

    Kicking the build off as a task (rather than awaiting it here) means
    the server starts accepting requests immediately, so the frontend's
    ``GET /api/status`` poll sees live progress instead of a hung
    connection. See ``startup_status.warm``.
    """
    run_queue._load_queue_from_disk()
    # Announce this backend so a browser on another one can find it (Settings -> Sessions).
    _backends_registry = use("server.running_backends")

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
        for hook in mh.hooks("shutdown"):
            hook.fn()


# Every route: one that belongs to an experimental function is refused while the switch of the project is off, and a page in a case of a Flow reaches only the copy it edits.
app = FastAPI(title="Ragnarok Backend", version="0.1.0", lifespan=_lifespan, dependencies=[Depends(use("session.refuse_outside")), Depends(use("options.refuse_route"))])


# Actor context (who is editing: user / mcp / agent) + the mutation journal.
# The middleware stamps each request; wrap_model_store() installs the journal
# on the store facade so every session mutation is recorded and published as a
# session.version event (see backend/app/journal/journal.py). Order matters: wrap
# before any request can reach a mutating endpoint.
_journal = use("journal.journal")
ActorContextMiddleware = use("events.ActorContextMiddleware")
ChangeEventsMiddleware = use("events.ChangeEventsMiddleware")

# Middleware stack (added innermost -> outermost):
# ChangeEvents -> ActorContext -> BearerAuth -> CORS.
# Putting CORS outermost ensures preflight OPTIONS and 401 auth responses carry
# the appropriate CORS headers, and unauthorized requests never reach inner hooks.
app.add_middleware(ChangeEventsMiddleware)
app.add_middleware(ActorContextMiddleware)
_install_auth_middleware(app)
app.add_middleware(CORSMiddleware, **_cors_kwargs())
use("log_app.store")  # hands itself to the journal
_journal.wrap_model_store()

# The server itself: health, start-up status, log, identity.
_server_routes = use("server.routes")
app.include_router(_server_routes.router)

# Shared-config bundle (PyPSA schema, standard types, capabilities,
# simulation defaults, …) is served by the dedicated config router so
# the frontend can fetch everything it needs to agree with the backend
# in one boot call.
_config_router = use("settings.routes")
app.include_router(_config_router.router)
_module_register_routes = use("hook_registry.routes")
app.include_router(_module_register_routes.router)
_project_file_router = use("project_file.routes")
app.include_router(_project_file_router.router)

# Build helpers and the single fragment merge, and server-side results (comparison, KPIs, asset details):
# one implementation shared by the GUI and the MCP server (WA7 / WA8).
_build_routes = use("build.routes")
_model_check_routes = use("check.routes")
_workbook_routes = use("session.routes_fragment")
_analysis_routes = use("analysis_analytics.routes")
_asset_result_routes = use("assets.routes")
_comparison_routes = use("comparison.routes")
_kpi_routes = use("kpis.routes")
_pivot_routes = use("pivot.routes")
_statistics_routes = use("statistics.routes")
_stored_run_routes = use("stored_run.routes")
app.include_router(_build_routes.snap_router)
app.include_router(_model_check_routes.repair_router)
app.include_router(_build_routes.router)
app.include_router(_workbook_routes.router)
app.include_router(_comparison_routes.router)
app.include_router(_kpi_routes.router)
app.include_router(_stored_run_routes.period_router)
app.include_router(_asset_result_routes.router)
app.include_router(_analysis_routes.router)
app.include_router(_pivot_routes.router)

# Server-side working model ("session"). The backend is the source of truth for
# the model; the frontend imports once and then fetches pages/windows on demand.
_session_routes = use("session.routes")
_project_settings_routes = use("settings.routes_project")
_run_settings_routes = use("scenarios.routes_run_settings")
_backends_routes = use("server.routes_backends")
_series_transform_routes = use("series_transform.routes")
_snapshots_routes = use("time.routes_snapshots")
app.include_router(_session_routes.router)
app.include_router(_project_settings_routes.router)
app.include_router(_run_settings_routes.router)
app.include_router(_session_routes.sheets_router)
app.include_router(_series_transform_routes.router)
app.include_router(_snapshots_routes.router)
app.include_router(_session_routes.clear_router)
app.include_router(_backends_routes.router)
app.include_router(_session_routes.sessions_router)

# Mutation journal (timeline / diffs / undo) + the live SSE event stream that
# replaces model polling in the GUI. Both are what lets an AGENT edit the model
# safely: every mutation is attributed, diffable and undoable, and any client
# watching the stream sees the change without polling.
_events_router = use("events.routes")
_journal_router = use("journal.routes")
app.include_router(_journal_router.router)
app.include_router(_events_router.router)

# Bundled starter projects ("Start with Examples" on the welcome screen).
_examples_router = use("project_file.routes_examples")
app.include_router(_examples_router.router)

_piecewise_router = use("piecewise.routes")
app.include_router(_piecewise_router.router)

# PyPSA-native Excel/CSV/MATPOWER/pandapower I/O (P18, P41-P43).
_pypsa_io_routes = use("pypsa_io.routes")
app.include_router(_pypsa_io_routes.router)

# The composite plant builder (one endpoint per action); generation, storage and demand register their plant types in their hooks.
_plants_router = use("composites.routes")
_stepping_options = use("options.stepping")  # (registers options.rollingConfig and samplingConfig)
_temporal_routes = use("time.routes")
app.include_router(_temporal_routes.router)
try:  # Run > Flow is the one router here that a program can be without
    _flow_routes = use("flow.routes")
except ModuleNotFoundError as exc:
    if exc.name != TABLE["flow.routes"].rpartition(".")[0]:
        raise
else:
    app.include_router(_flow_routes.router)
_outages_routes = use("server.routes_outages")  # (outages and maintenance by part of the system)
app.include_router(_outages_routes.router)
_retirement_routes = use("retirement_view.routes")
app.include_router(_retirement_routes.router)
_expansion_room_routes = use("expansion_view.routes")
app.include_router(_expansion_room_routes.router)
app.include_router(_plants_router.router)

# Optimisation-adjacent PyPSA 1.4 endpoints — solver/option catalogue, LP export,
# consistency check, network analysis (PTDF/BODF), parametrised statistics,
# temporal clustering, merge.
_run_options_routes = use("options.routes")
app.include_router(_run_options_routes.router)
app.include_router(_model_check_routes.analysis_router)
app.include_router(_statistics_routes.router)
_merge_routes = use("build.routes_merge")
_temporal_cluster_routes = use("time.routes_cluster")
app.include_router(_temporal_cluster_routes.router)
app.include_router(_merge_routes.router)

# Scenario presets / carbon library / DSL sheet resolved server-side (WA6), so a
# client other than the browser can run a saved scenario.
_scenarios_router = use("scenarios.routes")
app.include_router(_scenarios_router.router)
app.include_router(_run_options_routes.reference_router)

# Log, identity and the checks before a run.
app.include_router(_server_routes.log_router)
app.include_router(_model_check_routes.validate_router)
app.include_router(_server_routes.identity_router)
app.include_router(_model_check_routes.model_check_router)

# The run queue: submit, follow, cancel, rerun.
_queue_router = use("queue.routes")
app.include_router(_queue_router.router)

# Stored runs: History, results, exports and imports.
_run_store_routes = use("history.routes")
app.include_router(_run_store_routes.router)
app.include_router(_stored_run_routes.analytics_router)
app.include_router(_run_store_routes.series_router)
app.include_router(_stored_run_routes.derived_metric_router)
app.include_router(_run_store_routes.manage_router)

# Project workbook, and runs and networks as files.
_project_workbook_routes = use("project_file.routes_workbook")
app.include_router(_project_workbook_routes.router)
app.include_router(_run_store_routes.files_router)
app.include_router(_pypsa_io_routes.network_files_router)

# What is applied to the model, by function, and taking it out again.
_function_log_routes = use("log_app.routes")
app.include_router(_function_log_routes.router)

# Every other function brings its own routes (hook kind ``routes``), so one whose folder is gone has none.
for _router in mh.routers():
    app.include_router(_router)

# ── Serve the built client (server mode) ─────────────────────────────────────
# Server mode: ONE process serves both the API and the SPA, so a browser on
# another machine just opens http://<this-host>:8000 — same-origin, which makes
# the client's relative API calls hit this backend with zero configuration.
# The mount is registered LAST so every /api/* route above wins. Which folder
# it serves: backend/app/server/client_dist.py.
from fastapi.staticfiles import StaticFiles  # noqa: E402

_FRONTEND_DIST = use("server._FRONTEND_DIST")

if _FRONTEND_DIST.is_dir():
    app.mount("/", StaticFiles(directory=str(_FRONTEND_DIST), html=True), name="spa")
    logging.getLogger("pypsa_gui").info("Serving client from %s", _FRONTEND_DIST)
else:
    logging.getLogger("pypsa_gui").info(
        "No client build at %s — API-only mode (run `npm run build` or set RAGNAROK_FRONTEND_DIST)",
        _FRONTEND_DIST,
    )
