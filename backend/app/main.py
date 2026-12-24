from __future__ import annotations

import asyncio
import logging


from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .server.log_capture import (
    install as _install_log_capture,
)
from backend.results.history.export_jobs import _export_sweeper
from backend.run.queue import queue as run_queue
from backend.run.engine.network.serialize import network_to_model as _network_to_model_json  # noqa: F401  (docs/plugin.md names it here)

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
from .server import startup_status  # noqa: E402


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
    from .server import running_backends as _backends_registry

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
        from backend.analysis.climate_risk import store as _physical_risk_store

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
# session.version event (see backend/app/journal/journal.py). Order matters: wrap
# before any request can reach a mutating endpoint.
from .journal import journal as _journal  # noqa: E402
from .events.actor_context import ActorContextMiddleware  # noqa: E402
from .events.change_events import ChangeEventsMiddleware  # noqa: E402

# Inside the actor middleware (added first = inner), so it can read who made the change.
app.add_middleware(ChangeEventsMiddleware)
app.add_middleware(ActorContextMiddleware)
_journal.wrap_model_store()


# The server itself: health, start-up status, log, identity.
from .server import routes as _server_routes  # noqa: E402
app.include_router(_server_routes.router)

# Shared-config bundle (PyPSA schema, standard types, capabilities,
# simulation defaults, …) is served by the dedicated config router so
# the frontend can fetch everything it needs to agree with the backend
# in one boot call.
from backend.settings import routes as _config_router  # noqa: E402
app.include_router(_config_router.router)
from backend.model.files.project_file import routes as _project_file_router  # noqa: E402
app.include_router(_project_file_router.router)

# External-data importer subsystem (Data view). The browser POSTs a
# filter blob to /api/import/run; fetch + convert run server-side.
from backend.tools.data import routes as _importers_router  # noqa: E402
app.include_router(_importers_router.router)
from backend.tools.data import routes_demand_db as _demand_db_router  # noqa: E402  (D2: self-hosted hourly demand snapshot)
app.include_router(_demand_db_router.router)
from backend.network.reduction import routes as _reduction_routes  # noqa: E402
app.include_router(_reduction_routes.router)
from backend.tools.forge import routes_capacity as _capacity_routes  # noqa: E402
app.include_router(_capacity_routes.router)
from backend.tools.data import routes_profiles as _profiles_routes  # noqa: E402
app.include_router(_profiles_routes.router)

# Forge "Query & Edit" — database-query-like bulk edits (filters + one-hop joins,
# static or temporal attributes). Pure resolver in tools/forge/resolver.py.
from backend.tools.forge import routes_query as _forge_query_router  # noqa: E402
app.include_router(_forge_query_router.router)

# Forge/Build helpers (snap, adjust, conversions) + the single fragment merge, and
# server-side results (comparison, KPIs, companies, asset details) — one
# implementation shared by the GUI and the MCP server (WA7 / WA8).
from backend.tools.forge import routes as _forge_routes  # noqa: E402
from backend.model.build import routes as _build_routes  # noqa: E402
from backend.model.check import routes as _model_check_routes  # noqa: E402
from .session import routes_fragment as _workbook_routes  # noqa: E402
from backend.policy.limits.annual_budgets import routes_run as _annual_budgets_run_routes  # noqa: E402
from backend.analysis.company import routes as _company_routes  # noqa: E402
from backend.results.analytics.analysis import routes as _analysis_routes  # noqa: E402
from backend.results.analytics.assets import routes as _asset_result_routes  # noqa: E402
from backend.results.analytics.comparison import routes as _comparison_routes  # noqa: E402
from backend.results.analytics.kpis import routes as _kpi_routes  # noqa: E402
from backend.results.analytics.pivot import routes as _pivot_routes  # noqa: E402
from backend.results.analytics.statistics import routes as _statistics_routes  # noqa: E402
from backend.results.analytics.stored_run import routes as _stored_run_routes  # noqa: E402
app.include_router(_build_routes.snap_router)
app.include_router(_model_check_routes.repair_router)
app.include_router(_forge_routes.router)
app.include_router(_build_routes.router)
app.include_router(_workbook_routes.router)
app.include_router(_comparison_routes.router)
app.include_router(_kpi_routes.router)
app.include_router(_company_routes.router)
app.include_router(_stored_run_routes.period_router)
app.include_router(_annual_budgets_run_routes.router)
app.include_router(_asset_result_routes.router)
app.include_router(_analysis_routes.router)
app.include_router(_pivot_routes.router)

# Server-side working model ("session"). The backend is the source of truth for
# the model; the frontend imports once and then fetches pages/windows on demand.
from .session import routes as _session_routes  # noqa: E402
from backend.settings import routes_project as _project_settings_routes  # noqa: E402
from backend.run.scenarios import routes_run_settings as _run_settings_routes  # noqa: E402
from backend.plugins import routes_frontend_plugins as _frontend_plugins_routes  # noqa: E402
from .server import routes_backends as _backends_routes  # noqa: E402
from backend.model.editor.series_transform import routes as _series_transform_routes  # noqa: E402
from backend.model.time import routes_snapshots as _snapshots_routes  # noqa: E402
from backend.demand.forecast import routes as _demand_forecast_routes  # noqa: E402
from backend.demand.ev import routes_demand as _ev_demand_routes  # noqa: E402
app.include_router(_session_routes.router)
app.include_router(_project_settings_routes.router)
app.include_router(_run_settings_routes.router)
app.include_router(_session_routes.sheets_router)
app.include_router(_series_transform_routes.router)
app.include_router(_snapshots_routes.router)
app.include_router(_ev_demand_routes.router)
app.include_router(_demand_forecast_routes.router)
app.include_router(_session_routes.clear_router)
app.include_router(_frontend_plugins_routes.router)
app.include_router(_backends_routes.router)
app.include_router(_session_routes.sessions_router)

# Mutation journal (timeline / diffs / undo) + the live SSE event stream that
# replaces model polling in the GUI. Both are what lets an AGENT edit the model
# safely: every mutation is attributed, diffable and undoable, and any client
# watching the stream sees the change without polling.
from .events import routes as _events_router  # noqa: E402
from .journal import routes as _journal_router  # noqa: E402
app.include_router(_journal_router.router)
app.include_router(_events_router.router)

# Master model + derive-by-filter: a multi-year model imported once, from which
# year/attribute-filtered working models are carved (Model view → Master…).
from backend.tools.master import routes as _master_router  # noqa: E402
app.include_router(_master_router.router)

# Bundled starter projects ("Start with Examples" on the welcome screen).
from backend.model.files.project_file import routes_examples as _examples_router  # noqa: E402
app.include_router(_examples_router.router)

# Backend (server-side) plugins. Discovered from disk and run in-process — they
# import the bundled PyPSA source directly (no separate server / plugins.env).
from backend.plugins import routes_plugins as _plugins_router  # noqa: E402
app.include_router(_plugins_router.router)

# Third-party TAB-MODULES (a whole tab, not a plugin). Installed under
# backend/data/modules/ so a module belongs to the project and survives a
# browser cache clear or an app update — see docs/module.md.
from backend.plugins import routes_tab_modules as _tab_modules_router  # noqa: E402
app.include_router(_tab_modules_router.router)

# PyPSA-Earth network builder (I9) — an async, queued build job (own conda env +
# CDS key). Gated behind RAGNAROK_PYPSA_EARTH_DIR; reports availability so the UI
# can guide setup.
from backend.tools.data import routes_pypsa_earth as _pypsa_earth_router  # noqa: E402
app.include_router(_pypsa_earth_router.router)

# Power procurement portfolio optimizer (PP2) — CVaR-constrained instrument mix
# over a price series. A decision surface on top of prices, not a solve option.
from backend.analysis.contracts.procurement import routes as _procurement_router  # noqa: E402
app.include_router(_procurement_router.router)
from backend.demand.flexible import routes_value as _flexibility_value_router  # noqa: E402
app.include_router(_flexibility_value_router.router)
from backend.market.rules import routes as _market_studies_router  # noqa: E402  (sheets of the auction)
app.include_router(_market_studies_router.router)
# Market simulation: finance of candidate projects and the effect of policies on it.
from backend.market.companies.project_finance import routes as _project_finance_router  # noqa: E402
app.include_router(_project_finance_router.router)
# Market simulation: one day of dispatch and its price.
from backend.structure.stages.market_dispatch import routes as _market_dispatch_router  # noqa: E402
app.include_router(_market_dispatch_router.router)
# Market simulation: the price a yearly decision can expect when no daily market has run.
from backend.market.companies.build_limits import routes as _market_capacity_limits_router  # noqa: E402
app.include_router(_market_capacity_limits_router.router)
from backend.structure.stages.market_price_outlook import routes as _market_price_outlook_router  # noqa: E402
app.include_router(_market_price_outlook_router.router)
# Market simulation: optimisation in the place of the actors, and the three ways side by side.
from backend.structure.stages.market_baseline import routes as _market_baseline_router  # noqa: E402
app.include_router(_market_baseline_router.router)
# Market simulation: the clock with its runs, and the ledger.
from backend.structure.stages.market_clock import routes as _market_clock_router  # noqa: E402
app.include_router(_market_clock_router.router)
from backend.structure.stages.market_game import routes as _market_game_router  # noqa: E402
app.include_router(_market_game_router.router)
from backend.market.companies.market_ledger import routes as _market_ledger_router  # noqa: E402
app.include_router(_market_ledger_router.router)
from backend.market.rules import market_routes as _market_rules_router  # noqa: E402
app.include_router(_market_rules_router.router)
from backend.market.companies import rules_routes as _company_rules_router  # noqa: E402
app.include_router(_company_rules_router.router)
from backend.policy.support.market_policies import routes as _market_policies_router  # noqa: E402
app.include_router(_market_policies_router.router)
from backend.market.contracts.market_contracts import routes as _market_contracts_router  # noqa: E402
app.include_router(_market_contracts_router.router)
from backend.market.contracts.market_tariffs import routes as _market_tariffs_router  # noqa: E402
app.include_router(_market_tariffs_router.router)
from backend.model.editor.piecewise import routes as _piecewise_router  # noqa: E402
app.include_router(_piecewise_router.router)

# PyPSA-native Excel/CSV/MATPOWER/pandapower I/O + seasonal-rating transform (P18, P41-P43).
from backend.model.files.pypsa_io import routes as _pypsa_io_routes  # noqa: E402
app.include_router(_pypsa_io_routes.router)
from backend.network.line_rating import routes as _line_rating_routes  # noqa: E402
app.include_router(_line_rating_routes.router)

# Native physical-climate-risk capability: portfolio seeded from the model,
# evaluated by the CLIMADA worker (a separate conda env).
from backend.analysis.climate_risk import routes as _physical_risk_router  # noqa: E402
app.include_router(_physical_risk_router.router)

# Siting: shares an uploaded renewable potential among the buses and adds it to
# the model as plants or as projects of the market simulation.
from backend.renewables.siting import routes as _siting_router  # noqa: E402
app.include_router(_siting_router.router)

# P2X use-case surface (technologies, chain builder, RFNBO checks, results) - builds into the core model.
from backend.demand.p2x import routes as _p2x_router  # noqa: E402
app.include_router(_p2x_router.router)
# The composite plant builder (one endpoint per action); generation, storage and demand register their plant types in their hooks.
from .composites import routes as _plants_router  # noqa: E402
from backend.generation.plants import options as _cofiring_options  # noqa: E402, F401  (registers options.cofiringConfig)
from backend.policy.carbon.carbon_pricing import routes as _carbon_pricing_routes  # noqa: E402
app.include_router(_carbon_pricing_routes.router)
from backend.policy.limits.annual_budgets import routes as _annual_budgets_routes  # noqa: E402
app.include_router(_annual_budgets_routes.router)
from backend.policy.carbon.emissions import routes as _pollutants_routes  # noqa: E402  (SOx, NOx, dust: factors, prices, limits, abatement)
app.include_router(_pollutants_routes.router)
from backend.market.fuel import routes as _fuel_costs_router  # noqa: E402
app.include_router(_fuel_costs_router.router)
from backend.run.queue.options import stepping as _stepping_options  # noqa: E402, F401  (registers options.rollingConfig and samplingConfig)
from backend.model.time import routes as _temporal_routes  # noqa: E402
app.include_router(_temporal_routes.router)
from .server import routes_outages as _outages_routes  # noqa: E402  (outages and maintenance by part of the system)
app.include_router(_outages_routes.router)
from backend.generation.outages import routes as _planned_outages_routes  # noqa: E402
app.include_router(_planned_outages_routes.router)
from .retirement_view import routes as _retirement_routes  # noqa: E402
app.include_router(_retirement_routes.router)
from .expansion_view import routes as _expansion_room_routes  # noqa: E402
app.include_router(_expansion_room_routes.router)
from backend.demand.flexible import routes as _demand_response_routes  # noqa: E402
app.include_router(_demand_response_routes.router)
from backend.demand.flexible import routes_flex as _flex_demand_routes  # noqa: E402
app.include_router(_flex_demand_routes.router)
from backend.demand.ev import routes as _ev_fleet_router  # noqa: E402  (EV fleets: smart charging and V2G rows)
app.include_router(_ev_fleet_router.router)
from backend.policy.constraints.control_panel import routes as _control_panel_router  # noqa: E402
app.include_router(_control_panel_router.router)
from backend.structure.stages.chain import routes as _chain_router  # noqa: E402
app.include_router(_chain_router.router)
app.include_router(_plants_router.router)
from backend.renewables.siting.screening import routes as _screening_router  # noqa: E402  (a part of Siting; its place keeps the order of the routes)
app.include_router(_screening_router.router)

# Reports — perspective-based report documents (policy maker, investor, PPA
# buyer, …) assembled from stored run analytics. Pure selection and framing of
# what the run already carries; deterministic given the run, no AI involved.
from backend.results.reporting import routes as _reports_router  # noqa: E402
app.include_router(_reports_router.router)

# Optimisation-adjacent PyPSA 1.4 endpoints — solver/option catalogue, LP export,
# consistency check, network analysis (PTDF/BODF), parametrised statistics,
# temporal clustering, slice/merge.
from backend.run.queue.options import routes as _run_options_routes  # noqa: E402
app.include_router(_run_options_routes.router)
app.include_router(_model_check_routes.analysis_router)
app.include_router(_statistics_routes.router)
from backend.model.build import routes_merge as _merge_routes  # noqa: E402
from backend.model.time import routes_cluster as _temporal_cluster_routes  # noqa: E402
app.include_router(_temporal_cluster_routes.router)
app.include_router(_reduction_routes.slice_router)
app.include_router(_merge_routes.router)

# Scenario presets / carbon library / DSL sheet resolved server-side (WA6), so a
# client other than the browser can run a saved scenario.
from backend.run.scenarios import routes as _scenarios_router  # noqa: E402
app.include_router(_scenarios_router.router)
app.include_router(_run_options_routes.reference_router)

# Log, identity and the checks before a run.
app.include_router(_server_routes.log_router)
app.include_router(_model_check_routes.validate_router)
app.include_router(_server_routes.identity_router)
app.include_router(_model_check_routes.model_check_router)

# The run queue: submit, follow, cancel, rerun.
from backend.run.queue import routes as _queue_router  # noqa: E402
app.include_router(_queue_router.router)

# Stored runs: History, results, exports and imports.
from backend.results.history import routes as _run_store_routes  # noqa: E402
app.include_router(_run_store_routes.router)
app.include_router(_stored_run_routes.analytics_router)
app.include_router(_run_store_routes.series_router)
app.include_router(_stored_run_routes.derived_metric_router)
app.include_router(_run_store_routes.manage_router)

# Project workbook, and runs and networks as files.
from backend.model.files.project_file import routes_workbook as _project_workbook_routes  # noqa: E402
app.include_router(_project_workbook_routes.router)
app.include_router(_run_store_routes.files_router)
app.include_router(_pypsa_io_routes.network_files_router)

# What is applied to the model, by function, and taking it out again.
from .log import routes as _function_log_routes  # noqa: E402
app.include_router(_function_log_routes.router)

# ── Serve the built client (server mode) ─────────────────────────────────────
# Server mode: ONE process serves both the API and the SPA, so a browser on
# another machine just opens http://<this-host>:8000 — same-origin, which makes
# the client's relative API calls hit this backend with zero configuration.
# The mount is registered LAST so every /api/* route above wins. Which folder
# it serves: backend/app/server/client_dist.py.
from fastapi.staticfiles import StaticFiles  # noqa: E402

from .server.client_dist import _FRONTEND_DIST  # noqa: E402

if _FRONTEND_DIST.is_dir():
    app.mount("/", StaticFiles(directory=str(_FRONTEND_DIST), html=True), name="spa")
    logging.getLogger("pypsa_gui").info("Serving client from %s", _FRONTEND_DIST)
else:
    logging.getLogger("pypsa_gui").info(
        "No client build at %s — API-only mode (run `npm run build` or set RAGNAROK_FRONTEND_DIST)",
        _FRONTEND_DIST,
    )
