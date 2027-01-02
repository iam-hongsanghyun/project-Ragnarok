# Backend Reference

This document is the single reference for the Ragnarok backend implementation.
It covers module structure, the HTTP API, the solve pipeline, network
construction, result extraction, planning modes, constraints, utilities,
configuration, the server-side session subsystem, the run store (History),
project export/import, the external-data importers, and the boot-config
endpoint.

**Scope boundary.** This document describes what the code does — module by
module, function by function — for analysts and contributors working on or
integrating with the backend. It does not cover end-user steps (see
`user-manual.md`) or system-level architectural decisions (see
`architecture.md`). Frontend internals are in
`docs/reference/frontend-*.md`.

---

## Table of Contents

1. [Overview and directory layout](#1-overview-and-directory-layout)
2. [HTTP API](#2-http-api)
   - 2.1 [Request/response models](#21-requestresponse-models)
   - 2.2 [Endpoints](#22-endpoints)
   - 2.3 [Job lifecycle](#23-job-lifecycle)
3. [Backend registry and adapter](#3-backend-registry-and-adapter)
4. [Solve pipeline](#4-solve-pipeline)
5. [Network construction](#5-network-construction)
   - 5.1 [build_network — processing order](#51-build_network--processing-order)
   - 5.2 [components.py](#52-componentspy)
   - 5.3 [network_sheet.py](#53-network_sheetpy)
   - 5.4 [snapshots.py](#54-snapshotspy)
   - 5.5 [load_shedding.py](#55-load_sheddingpy)
   - 5.6 [validators.py](#56-validatorspy)
   - 5.7 [piecewise.py — piecewise-linear curves](#57-piecewisepy--piecewise-linear-curves)
   - 5.9 [p2x — power-to-X routes, chains, RFNBO, results](#59-p2x--power-to-x-routes-chains-rfnbo-results)
   - 5.10 [plants — Build plant picker, co-firing, results by plant](#510-plants--build-plant-picker-co-firing-results-by-plant)
   - 5.13 [Temporal and operations modules](#513-temporal-and-operations-modules-core-cleanup-steps-4-and-5)
   - 5.14 [Backend modules and the hook registry](#514-backend-modules-and-the-hook-registry-core-cleanup-step-7)
6. [Result extraction](#6-result-extraction)
   - 6.1 [run_pypsa return value](#61-run_pypsa-return-value)
   - 6.2 [dispatch.py](#62-dispatchpy)
   - 6.3 [emissions.py](#63-emissionspy)
   - 6.4 [expansion.py](#64-expansionpy)
   - 6.5 [market.py](#65-marketpy)
   - 6.6 [summaries.py](#66-summariespy)
   - 6.7 [full_outputs.py](#67-full_outputspy)
7. [Planning modes](#7-planning-modes)
   - 7.1 [Pathway (multi-investment)](#71-pathway-multi-investment)
   - 7.2 [Rolling horizon](#72-rolling-horizon)
   - 7.3 [Stochastic](#73-stochastic)
   - 7.4 [Security-constrained (SCLOPF)](#74-security-constrained-sclopf)
   - 7.5 [Carbon price](#75-carbon-price)
8. [Constraints](#8-constraints)
   - 8.1 [apply_custom_constraints — structured metrics](#81-apply_custom_constraints--structured-metrics)
   - 8.2 [apply_constraint_specs — JSON spec wire format](#82-apply_constraint_specs--json-spec-wire-format)
   - 8.3 [apply_dsl_constraints — free-text DSL](#83-apply_dsl_constraints--free-text-dsl)
   - 8.4 [DSL grammar reference](#84-dsl-grammar-reference)
9. [Utilities](#9-utilities)
10. [Configuration](#10-configuration)
11. [Session subsystem (server-side working model)](#11-session-subsystem-server-side-working-model)
    - 11.1 [model_store.py — storage facade](#111-model_storepy--storage-facade)
    - 11.2 [sqlite_store.py — SQLite session store](#112-sqlite_storepy--sqlite-session-store)
    - 11.3 [session_store.py — legacy JSON+Parquet store](#113-session_storepy--legacy-jsonparquet-store)
    - 11.4 [timeseries.py — windowing and downsampling](#114-timeseriespy--windowing-and-downsampling)
    - 11.5 [Session routes — /api/session/*](#115-session-routes--apisession)
12. [Run store (History)](#12-run-store-history)
    - 12.1 [run_store.py](#121-run_storepy)
    - 12.2 [Run and export endpoints](#122-run-and-export-endpoints)
13. [Project workbook](#13-project-workbook)
14. [External-data importers — /api/import/*](#14-external-data-importers--apiimport) (incl. [14.2 Screening](#142-screening--apiscreening), [14.1 Demand database](#141-demand-database--apidemand-db-d2))
15. [Boot config — /api/config](#15-boot-config--apiconfig)
16. [Tab-modules — /api/modules/*](#16-tab-modules--apimodules)
17. [Security guards — backend/app/security.py](#17-security-guards--backendappsecuritypy)
18. [Flow — /api/flow* (Experimental)](#18-flow--apiflow-experimental)

---

## 1. Overview and directory layout

The backend is a FastAPI application that receives a JSON workbook from the
frontend (or holds it in a server-side session), builds a `pypsa.Network`,
solves it with HiGHS via linopy, and returns a structured result dict.

Two plugin kinds exist, with different relationships to the backend:

* **Frontend plugins** run in the browser; they contribute rows and constraints
  to `model` and `scenario` *before* the payload is sent here. The **solve
  pipeline** has no plugin hooks — no plugin code executes at any solve stage.
* **Backend plugins** (`plugins/plugins.py` + `plugins/routes_plugins.py`) are
  3rd-party Python packages installed at runtime into `backend/data/plugins/`
  and run **in the backend process** via `/api/plugins/*`, writing into the
  server-side session. See [docs/plugin.md §16](plugin.md#16-backend-server-side-plugins)
  for the contract and isolation rules.

```
backend/
  app/                   What no part owns; engine-agnostic host
    main.py              FastAPI app: middleware, start-up, list of routes, web client
    run_store.py         Forwarding file: the old path of results/results/history/run_store.py, for plugins
    sqlite_store.py      Forwarding file: the old path of app/session/sqlite_store.py, for outside scripts
    session/
      payloads.py        RunPayload Pydantic model
      model_store.py     Session-storage facade (sqlite default, legacy json/parquet)
      sqlite_store.py    SQLite session store (one project.db per session)
      session_store.py   Legacy JSON+Parquet session store
      timeseries.py      Shared time-series windowing/downsampling for the thin-client API
      sheet_stats.py     Column statistics and series derivations of one sheet
    project_settings/
      config.py          Loads backend/config/system_defaults.json
      config_provider.py Config lookups for the /api/config surface
      app_state.py       Every saved setting as key and text
      limits.py, data_root.py, dates.py
    journal/journal.py   Edit history, diff and undo
    log/                 kinds.py, book.py, store.py, parts.py: originals and entries of bulk operations
    events/              events_bus.py, change_events.py, actor_context.py
    hook_registry/module_hooks.py  Hook registry and discovery (§5.14)
    server/
      log_capture.py     In-process log capture (Analytics → Log tab)
      startup_status.py  Startup progress reporting (GET /api/status)
      running_backends.py  Other Ragnarok servers on this machine
    utils/
      coerce.py          number, text
      series.py          safe_series, weighted_sum
      workbook.py        workbook_rows
    exchange/ composites/ retirement/ outages/ expansion/ finance/ discounting/ selectors/ units/ upstream/
  model/                 editor/ build/ time/ check/
    files/project_file/workbook.py  Lossless project-workbook (.xlsx) read/write for sessions
  network/               reduction/ line_rating/ security/ expansion/
  generation/            plants/ outages/
  renewables/            siting/ (with screening/)
  demand/                forecast/ flexible/ ev/ p2x/
  market/                fuel/ rules/ companies/ reserves/ capacity/ contracts/ day_ahead/
  policy/                carbon/ limits/ support/ constraints/
  structure/             horizon/ stages/ (the chain and the market simulation)
  run/                   scenarios/ (with run_settings.py) queue/ (with options/ and progress/)
    engine/
      adapter.py         PypsaBackend — wraps run_pypsa behind the Backend protocol
      engines/
        base.py          Backend Protocol + BackendError
        registry.py      register_backend / get_backend / available_backends
      pathway.py         PathwayConfig, parse_pathway_config
      rolling.py         RollingHorizonConfig, parse_rolling_config
      constants.py       Carrier/generator colour utilities
      pypsa_schema_builder.py  Component schema read from the installed PyPSA
      pypsa_schema.py    Schema accessors (runtime schema from pypsa_schema_builder.py; network_import_policy.json)
      emission_charges/  Emissions of a run and their price
      network/
        __init__.py      build_network, re-exports validate_model
        components.py    Bulk-add helpers (_ordered_component_sheets, _apply_ts_sheet, …)
        network_sheet.py _apply_network_sheet, _peak_load_per_bus
        snapshots.py     snapshots_index, _apply_pathway_config
        load_shedding.py add_load_shedding
        validators.py    validate_model
      results/
        __init__.py      run_pypsa — the complete solve-and-extract pipeline
        dispatch.py      dispatch_by_carrier, build_dispatch_series, build_storage_series
        expansion.py     build_expansion_results
        full_outputs.py  build_full_outputs
        market.py        build_merit_order, build_co2_shadow, build_applied_constraints
        summaries.py     _rolling_window_summaries, _pathway_period_summaries
  results/
    history/run_store.py Persisted solved-run results
    analytics/           A stored run read back: stored_run/ statistics/ assets/ kpis/ pivot/ comparison/ analysis/
    reporting/           Perspective-based report documents assembled from stored runs
  analysis/              reliability/ prices/ company/ bidding/ contracts/ climate_risk/
  tools/                 data/ (importers) forge/ master/
  settings/              secrets_store.py and the addresses of the app settings
  plugins/
    plugins.py           Backend-plugin framework: discovery, registry, hook runners
    tab_modules.py       Third-party TAB-MODULE store (a whole tab; see docs/module.md)
  */*/routes.py          Each function's API routes, beside its calculation; routes_<name>.py when it has several files
  pypsa/                 Forwards the old address of run/engine, for plugins
  config/
    system_defaults.json  Simulation defaults, session paging, VOLL defaults
```

**Parts.** The top folders are the parts of a power system in the order a user works; `app` holds what no part owns. A function has one folder,
`<part>/<function>/`. Its routes are in its `routes.py`; `main.py` lists them in matching order. Every folder and what it is for:
[module-map.md](./module-map.md). Below, a path such as `market/market/fuel/plan.py` is under `backend/`.

**Forwarding files.** `backend/app/run_store.py` and `backend/app/sqlite_store.py` hand out the real module under its old path, for plugins and
scripts outside this repository. Code in this repository imports the real module; `test_module_hooks.py` fails otherwise.

---

## 2. HTTP API

### 2.1 Request/response models

**`RunPayload`** (`backend/app/session/payloads.py`) — the body for every solve, validate,
and export/import endpoint.

| Field | Type | Description |
|---|---|---|
| `model` | `dict[str, list[dict[str, Any]]] \| None` | Workbook as `{sheet_name: [row_dict, ...]}`. Optional when `sessionId` is given. |
| `scenario` | `dict[str, Any]` | `carbonPrice`, `discountRate`, `constraints`, `constraintSpecs`, `customDsl`, etc. |
| `options` | `dict[str, Any] \| None` | Run-control metadata (see table below) |
| `sessionId` | `str \| None` | Server-side session to load the model from when `model` is absent |

A thin client submits only `{sessionId, scenario, options}` — the working model
lives server-side (see [Section 11](#11-session-subsystem-server-side-working-model)).
`_resolve_payload_model` (in `run/queue/submit.py`) snapshots the session model into the
payload at submit time, so a later session edit never mutates an
already-submitted or queued run. A payload with neither `model` nor `sessionId`,
or a `sessionId` with no loaded model, gets HTTP 400.

Key `options` fields. This table lists the core keys only. Every key, with its type,
default, unit and reader, is served by `GET /api/run-options` (MCP `describe_run_options`).
The PyPSA 1.4 solve options are in [§7.6](#76-other-pypsa-14-solve-options).

| Key | Type | Default | Description |
|---|---|---|---|
| `backend` | `str` | `"pypsa"` | Backend name from the registry |
| `snapshotStart` | `int` | `0` | 0-based index of the first snapshot to model |
| `snapshotCount` | `int` | all | Number of snapshots to use |
| `snapshotWeight` | `int` | `1` | **Removed as a run option (step 4):** a value above 1 refuses the run (it point-sampled every k-th row). Resolution is a visible transform (Model → Time → Temporal clustering). Read only to re-derive a stored run from before build version 4 (`run/engine/network/legacy_window.py`). |
| `forceLp` | `bool` | `false` | PyPSA's `linearized_unit_commitment` (the binaries become continuous, nothing is cleared); refused for `maintainable` units (visible step `POST /api/model/relax-maintenance`) |
| `enableLoadShedding` | `bool` | `false` | `n.optimize.add_load_shedding`: one `"<bus> load shedding"` generator per bus, carrier `LoadShedding` |
| `loadSheddingCost` | `float` | system_defaults | VOLL marginal cost (currency/MWh) |
| `currencySymbol` | `str` | the project's | Symbol for cost strings in results. Written by the server from the project's currency when a run is submitted; a run that states another one is refused (400). See `docs/project-file.md`, *Currency* |
| `solverThreads` | `int` | `0` (auto) | HiGHS thread count |
| `solverType` | `str` | `"auto"` | HiGHS LP method: `auto`, `simplex`, `ipm`, `pdlp` or `hipo` (`hipo` falls back to `ipm` where HiGHS lacks it) |
| `pathwayConfig` | `dict` | disabled | Multi-investment planning config |
| `rollingConfig` | `dict` | disabled | Rolling-horizon config |
| `stochasticConfig` | `dict` | disabled | Two-stage stochastic config |
| `securityConstrainedConfig` | `dict` | disabled | SCLOPF config |
| `solverName` | `str` | `"highs"` | linopy solver; other installed solvers are listed by `GET /api/optimise/options`. `"tz-highs"` = HiGHS from the TZ-HiGHS build (see below) |
| `piecewiseOptions` | `list[dict]` | `[]` | Formulation override per piecewise curve ([§5.7](#57-piecewisepy--piecewise-linear-curves)) |
| `riskPreference` | `dict` | disabled | CVaR for stochastic mode ([§7.3](#73-stochastic)) |
| `carbonPriceSchedule` | `list[dict]` | `None` | Year-price schedule overriding scalar |

### 2.2 Endpoints

Every endpoint is in the `routes.py` of its function, `backend/<part>/<function>/`:
the run queue in `run/queue/`, stored runs in `results/history/`, validation in
`model/check/`, network files in `file/files/pypsa_io/`, the session in
`app/session/`, plugins in `plugins/`, importers in `tools/data/`,
the boot config in `settings/`. `backend/app/main.py` includes them; the first
matching route answers, so their order there matters. A route file with addresses
at several places in that order holds several routers. Each file's
docstring carries its endpoint table, mirrored in this document: session
endpoints in [Section 11.5](#115-session-routes--apisession), stored-run and
export endpoints in [Section 12.2](#122-run-and-export-endpoints), importer
endpoints in [Section 14](#14-external-data-importers--apiimport), and the
config bundle in [Section 15](#15-boot-config--apiconfig). Backend-plugin
routes are documented in [docs/plugin.md §16.5](plugin.md#165-endpoints).

#### Liveness and configuration

| Method | Path | Description | Returns |
|---|---|---|---|
| `GET` | `/api/health` | Liveness probe | `{"status": "ok"}` |
| `GET` | `/api/config` | Full shared-config bundle (schema, capabilities, simulation defaults — see [Section 15](#15-boot-config--apiconfig)) | `ConfigBundle` JSON |
| `GET` | `/api/backends` | All registered backends and their capabilities | `{"backends": [...], "default": "pypsa"}` |

#### Validation

| Method | Path | Body | Returns |
|---|---|---|---|
| `POST` | `/api/validate` | `RunPayload` | `{valid, errors, warnings, notes, snapshotCount, networkSummary}` |

No network is built; no solve occurs.

#### Async solve job

Solves run through the run queue: `POST /api/queue` (body `RunPayload`; returns
immediately with the queue item), `GET /api/queue` (status of every item) and
the per-item cancel / rerun / delete routes. The former direct-job API
(`POST/GET/DELETE /api/run[/{job_id}]`) was removed - nothing in the UI or MCP
called it.

#### Binary format converters (no solve)

| Method | Path | Body / Upload | Returns |
|---|---|---|---|
| `POST` | `/api/export/netcdf` | `RunPayload` | `application/x-netcdf` bytes (`ragnarok_network.nc`) |
| `POST` | `/api/export/hdf5` | `RunPayload` | `application/x-hdf5` bytes (`ragnarok_network.h5`) |
| `POST` | `/api/import/netcdf` | `UploadFile` (.nc) | `{"model": {sheet: rows[]}, "runName": str \| null}` (`runName` = the run stored from a SOLVED file, `origin="netcdf_import"`) |
| `POST` | `/api/import/hdf5` | `UploadFile` (.h5) | `{"model": {sheet: rows[]}, "runName": str \| null}` |
| `POST` | `/api/import/project/load` | `UploadFile` (.zip / .xlsx) | `{model, scenario, options, result, runName, conversation, filename}`; a file with solved results is stored as a run (`runName`, then `result` is `{}`) |
| `GET` | `/api/runs/{name}/period/{period}` | query `fields` | `{run, period, result}`: one investment period of a pathway run from that period's slice of `n.statistics` (400 for a single-period run or an unknown period) |
| `GET` | `/api/runs/{name}/analysis/{topic}` | query `period`; topic `duration-curve`: `source`; topic `transition-risk`: `baseYear`, `years`, `basePrice`, `escalationPct`, `strandedThreshold`, `demandGrowthPct`, `fuelGrowthPct` | Analytics-card metrics the browser no longer computes (P28): `load-analysis`, `carrier-performance`, `transition-risk`, `duration-curve`, `setpoint-duals`, `totals` (sums over result rows). `{run, topic, period, ...}`; 400 for an unknown topic. MCP `get_run_analysis` |

Export endpoints build the network without solving, from the posted `model` with
its time-series re-attached from `sessionId` (see `_model_with_session_series` —
the browser holds no series). Import endpoints use PyPSA's native
`import_from_netcdf` / `import_from_hdf5` and convert the result back to the
workbook JSON shape via `_network_to_model_json`.

### 2.3 Job lifecycle

Each queued solve spawns a child process using Python's `multiprocessing`
`"spawn"` context. The worker function `_solve_worker` (module-level, so it can
be pickled) calls `backend.run()` and puts `("ok", result)` or `("err", msg)`
onto a `multiprocessing.Queue`; the queue runner collects it and transitions the
item to `done` or `error`. The queue is in-process memory with disk-backed
payloads; see `_QueueItem` in `backend/run/queue/queue.py`.

---

## 3. Backend registry and adapter

`backend/run/engine/engines/registry.py` maps `options["backend"]` strings to
adapter instances.

| Function | Description |
|---|---|
| `register_backend(backend)` | Registers `backend` under `backend.name.lower()`. Last writer wins. |
| `get_backend(name=None)` | Returns the backend for `name`, defaulting to `"pypsa"`. Raises `BackendError` if `name` is given but not registered. |
| `available_backends()` | Returns `[b.capabilities() for b in _BACKENDS.values()]`. |

`PypsaBackend` (in `backend/run/engine/adapter.py`) is the reference adapter.
It is the only engine. The engine is the setting `backend` of the project.

`mago` was an engine until 2026-12-23 (`REMOVED_ENGINES` in the registry). A project saved with it opens
unchanged, its sheets `RAGNAROK_MarketRules` and `RAGNAROK_MarketParameters` included.
`GET /api/session/run-settings/problems` and `/api/validate` name the setting, and `/api/queue` refuses the run
with the reason, until the user sets the engine to PyPSA (Run > Queue > Solver, or `set_run_settings`). Nothing
switches it silently. Runs it stored open like any run; the block `mago` of their result is kept in the file and
shown nowhere.

Each adapter satisfies the `Backend` protocol defined in `backend/run/engine/engines/base.py`:
`name`, `label`, `capabilities()`, and `run()`.

`PypsaBackend.capabilities()` returns:

```python
{
    "name": "pypsa",
    "label": "PyPSA",
    "solver": "HiGHS",
    "studyModes": ["optimize"],
    "features": {
        "singlePeriod": True,
        "pathway": True,
        "rollingHorizon": True,
        "stochastic": True,
        "securityConstrained": True,
        "customConstraints": True,
        "globalConstraints": True,
        "carbonPrice": True,
        "loadShedding": True,
        "unitCommitment": True,
    },
}
```

`PypsaBackend.run(model, scenario, options)` is a thin forwarding call to
`run_pypsa(model, scenario, options or {})`. All solve logic lives in
`backend/run/engine/results/__init__.py`.

To add a future backend, implement the `Backend` protocol and call
`register_backend(MyBackend())` at import time. No other file needs to change.

---

## 4. Solve pipeline

`run_pypsa(model, scenario, options)` in `backend/run/engine/results/__init__.py`
is the complete pipeline.

**Mode combinations refused with HTTP 400** (checked at the top of `run_pypsa`):
- Stochastic + rolling horizon.
- Sampled snapshot blocks + rolling horizon, or + pathway.
- Security-constrained (SCLOPF) + rolling horizon or stochastic. SCLOPF + pathway is allowed.
- Power-flow study + rolling horizon, stochastic, SCLOPF, pathway, or sampled blocks.
- N-1 contingency + rolling horizon, stochastic, SCLOPF, pathway, sampled blocks, or power flow.

MGA has its own restrictions in the same function.

**Stage 1 — Parse mode configs.**
`parse_pathway_config`, `parse_rolling_config`, `parse_stochastic_config` are
called unconditionally; their results gate the branching in stages 2 and 3.

**Stage 2 — Build network.**
`build_network(model, scenario, options)` constructs the `pypsa.Network`. See
[Section 5](#5-network-construction).

**Stage 3 — Solve.**
One of three paths:

- Rolling horizon: `rolling.optimize_windows(network, windows, ...)`, one `network.optimize` per window (§7.2).
- SCLOPF: `network.optimize.optimize_security_constrained(...)`.
- All other cases (single-period, pathway, stochastic):
  `network.optimize(multi_investment_periods=pathway.enabled, ...)`.

All paths pass `solver_name` (from `options.solverName`, default `highs`),
`extra_functionality`, and `solver_options`. For HiGHS, `solver_options` come from
`solverThreads`, `solverType` and `crossover`. `solverName = "tz-highs"` is HiGHS too, loaded from the TZ-HiGHS build in
`<venv>/tz-highs` (`backend/run/engine/tz_highs.py`): both builds import as `highspy`, so the run's worker process puts that folder
first on `sys.path` before the first solve. For another solver only its thread key is mapped, and
`options.solverOptions` is merged last (`backend/run/engine/optimise_options.py`).

**`extra_functionality(n, snapshots)`** is composed by `module_hooks.compose_constraints` from the modules' `constraints` hooks (§5.14). It is called by
PyPSA/linopy after the LP model is assembled but before it is solved, and applies, in the declared order: the carbon-pricing term (10), the annual-budgets
window share (20), the constraints module (30: `scenario.constraints`, then `constraintSpecs` and `customDsl`), operating reserves (40),
RFNBO matching (50), co-firing (60) and the hydro cascade (62).

**Stage 4 — Status check.**
Any `condition != "optimal"` raises HTTP 500 with a diagnostic message naming
likely causes (placeholder `1e12` bounds, conflicting constraints).

**Stage 5 — Stochastic post-processing** (when enabled).
`per_scenario_summaries` reads per-scenario KPIs from `n.statistics` on the multi-indexed
solved network; `collapse_to_representative_scenario` selects the
highest-weight scenario and reshapes all static and dynamic frames to a plain
`name` index so the extraction pipeline below operates without modification.

**Stage 6 — Result extraction.**
Carrier mix, cost breakdown, dispatch/price/emissions series, nodal balance,
line loading, expansion, merit order, CO2 shadow price, applied constraints,
emissions breakdown, and the full PyPSA-native output dataset. See
[Section 6](#6-result-extraction).

---

## 5. Network construction

### 5.1 `build_network` — processing order

`build_network(model, scenario, options)` in `backend/run/engine/network/__init__.py`
returns `(network, notes)`.

`notes` is a `list[str]` of human-readable narrative strings accumulated
throughout construction. The caller (`run_pypsa`) passes them through to the
final `"narrative"` key of the result dict.

Processing order:

1. Parse `pathwayConfig` from `options`.
2. Validate that `discountRate` is present in `scenario` — raises HTTP 400 if absent.
3. Apply the `network` workbook sheet (name, SRID, CRS, `now`).
4. Build the snapshot index from the `snapshots` sheet; apply pathway investment periods.
5. Bulk-add every component class in dependency-safe order (carriers and buses first) using PyPSA's `network.add()`. Only `input_static_attributes` columns are kept; others are dropped before `add()`.
6. Refuse dangling bus references (`refuse_unknown_buses`: PyPSA's own strict `check_for_unknown_buses`; rows are never dropped silently). Placeholder bounds (>= 1e9 in `*_nom_max`, `*_sum_max`, `*_sum_min`, `lifetime`) and a finite `v_ang_min` are **no longer converted**: the model check warns (`placeholder_bounds`) and `POST /api/forge/clean-placeholder-bounds` blanks them visibly (the row then takes PyPSA's `inf` default); PyPSA warns about `v_ang_min`.
7. Apply time-series sheets (`<list_name>-<attr>`), aligning each to `network.snapshots`.
8. Slice the snapshot window (`snapshotStart`, `snapshotCount`); the workbook's weightings are kept as they are. **No stride:** `snapshotWeight` above 1 is refused (resolution is the Forge temporal transform, §5.13). With `samplingConfig.enabled` the **test-run sampling module** (`backend/run/engine/sampling.py`, `apply_test_run_sampling`) writes the sampled snapshots and weightings and the run notes say so; `POST /api/transform/sample` writes the same result into the workbook. Pathway mode ignores the window (and sampling, with a note).
9. **Annual-budgets module** (§5.12): write `annual × Σw/8760` into the `e_sum_*` / GlobalConstraint `constant` of the rows in `RAGNAROK_AnnualBudgets`. Every other `e_sum` / `constant` passes through as PyPSA's total.
10. **Carbon price: recorded, not converted.** The price is stored in `network.meta` (`emission_charges.set_plan`); `marginal_cost` is untouched. The carbon-pricing module adds the term to the objective in `extra_functionality` (§7.5).
11. **Cost basis.** `capital_cost` and `overnight_cost` pass to PyPSA unchanged; `fom_cost` is per year and is multiplied by the years of the run (see §5.11); the builder only refuses an `overnight_cost` row that has no `discount_rate`. Then copy the `plant` annotation column (`serialize.ANNOTATION_COLUMNS`) onto the network frames so a PyPSA export keeps which components form a plant.
12. **Time-units module** (§5.13): convert `RAGNAROK_TimeUnits` (and the `rampConfig` default rate) to PyPSA's per-snapshot ramps and UC times with the weights now final.
12b. `forceLp`: nothing is cleared; a note says PyPSA relaxes the binaries (`linearized_unit_commitment`, set in `optimise_options`). A `maintainable` unit refuses the run with the visible workbook step that relaxes it.
13. Emit a warning note for any carrier with `co2_emissions > 5` (likely entered as kg/MWh instead of tCO2/MWh).
14. Add PyPSA's load-shedding generators if `enableLoadShedding` (§5.5).
14b. **Fuel-costs module** (§5.15, a `build_step` hook, order 20): write `fuel / efficiency + VOM` as `generators_t.marginal_cost` / `links_t.marginal_cost` from `RAGNAROK_FuelPrices`, `RAGNAROK_VariableOM` and `carriers.fuel_cost_thermal`; a no-op for a model with none of them.
15. Apply stochastic scenario expansion (`apply_scenarios`) if `stochasticConfig.enabled`.

### 5.2 `components.py`

Helper functions called by `build_network` during bulk component import.

| Function | Description |
|---|---|
| `_has_name(row)` | Returns True if `row["name"]` is present and non-blank. Used to filter template rows. |
| `_strip_blank_columns(df)` | Drops entirely null or whitespace-only columns so PyPSA applies its own defaults. |
| `_ordered_component_sheets(network)` | Returns `[(sheet_name, pypsa_class_name), ...]` in dependency-safe order. Carriers = priority 0, buses = priority 1, everything else follows PyPSA's registry order. |
| `_bus_ref_columns_for_list(network, list_name)` | Returns bus-reference column names for a component list (e.g. `["bus"]` for generators, `["bus0", "bus1"]` for lines). |
| `_drop_broken_bus_refs(df, cls, network, sheet, notes)` | Drops rows with required bus references pointing to unknown buses. Optional bus references are not checked. |
| `_ensure_carriers(network, carriers)` | Auto-adds any carrier name referenced by a component but not yet in `network.carriers`. |
| `_apply_ts_sheet(network, rows, list_name, attr)` | Assigns one time-series workbook sheet to `network.<list_name>_t.<attr>`. Detects the snapshot label column, coerces numerics, aligns to `network.snapshots`, deduplicates for single-period runs, and merges via `pd.concat`. |

### 5.3 `network_sheet.py`

| Function | Description |
|---|---|
| `_apply_network_sheet(network, model, notes)` | Reads the first non-empty row from `model["network"]` and applies fields according to `network_import_policy.json`. Supported: `name`, `srid` (EPSG integer), `crs` (any pyproj string), `now`. |
| `_override_network_crs(network, crs)` | Sets CRS on `network.c.shapes.static` and `network._crs`. |
| `_peak_load_per_bus(network)` | Returns `{bus_name: peak_mw}`. Prefers time-series `loads_t.p_set` maximum; falls back to static `loads.p_set`. Used to size VOLL generators. |

### 5.4 `snapshots.py`

| Function | Description |
|---|---|
| `snapshots_index(model, pathway)` | Builds snapshot index from the `snapshots` workbook sheet. Returns `DatetimeIndex` (single-period) or `MultiIndex` with levels `["period", "timestep"]` (pathway). Returns empty `pd.Index` when no rows are present. |
| `_apply_pathway_config(network, pathway, notes)` | Calls `network.set_investment_periods(periods)` and sets `investment_period_weightings`. No-op when `pathway.enabled` is False. |
| `_normalize_dynamic_snapshot_index_names(network)` | Sets `df.index.name = "snapshot"` on every component's dynamic frames. Called after any operation that may reset the index name. |

### 5.5 `load_shedding.py`

**`add_load_shedding(network, load_totals, notes, enable_load_shedding, load_shedding_cost, currency)`**

Calls PyPSA's `n.optimize.add_load_shedding(suffix=" load shedding", sign=1, marginal_cost=VOLL, p_nom=peak)`: one generator per bus
(value of lost load, VOLL). When `enable_load_shedding` is False this is a no-op and a note is appended
warning that supply shortfalls will surface as solver infeasibility.

`p_nom` is the system peak `max(1, max_t Σ_l p_set[l, t])` MW (`system_peak_load`): each load contributes its time series when it has one and its
static `p_set` otherwise, so a bus with both kinds counts both (audit finding 18; the old size was `max(time-series peak, static sum)`, short by the
smaller of the two). The generators carry the shedding **carrier** (`system_defaults.json` → `load_shedding.carrier`, `LoadShedding`);
`backend/app/utils/shedding.py` (`is_shedding`, `shedding_names`, `shedding_mask`) is the one place that tells them from supply, and the ~20
result paths use it (energy mix, emissions, merit order, adequacy, ELCC, convergence, reserves, custom constraints, DSL, diagnostics, run store,
derived results). The compat reader still recognises the names `load_shedding_<bus>` of runs stored before build version 4 and the price-elastic
demand blocks `load_shedding_elastic_*`.

The fallback `marginal_cost` is `system_defaults.json` → `load_shedding.marginal_cost`
(2000 currency/MWh by default).

### 5.6 `validators.py`

**`validate_model(payload: RunPayload) -> dict`**

Runs pre-build validation without constructing a network. Called by `POST /api/validate`.

Returns:

```python
{
    "valid": bool,
    "errors": list[str],      # blocking issues
    "warnings": list[str],    # non-blocking concerns
    "notes": list[str],       # informational
    "snapshotCount": int,
    "networkSummary": {sheet: row_count, ...}
}
```

**Snapshot-axis alignment.** `snapshots` is the ONE time axis every temporal sheet is
read against: `_apply_ts_sheet` reindexes each series onto it, which DROPS rows whose
label is not on the axis and leaves the uncovered snapshots undefined. The solve reports
neither — a `loads-p_set` covering 2 of 4 snapshots returns "Optimal" with the missing
hours dispatched as ZERO demand, so the run produces a plausible wrong answer. Both
conditions are therefore **errors**, not warnings. A row-count comparison cannot catch
it, because a sheet can have exactly the right number of rows and still be for the wrong
year; labels are compared as normalised timestamps, so `2030-01-01T00:00:00` and
`2030-01-01 00:00:00` are the same snapshot. Non-datetime axes (`now`, integer steps)
fall back to the row-count check.

Checks performed (non-exhaustive):

- Unrecognised or output-only sheet names.
- Snapshot count, duplicate labels.
- Pathway: at least one period, periods unique and ascending, snapshot `period` column completeness.
- Rolling horizon: positive `horizonSnapshots`, non-negative `overlapSnapshots`, overlap < horizon.
- At least one bus, one load, one generator.
- Loads with zero / missing `p_set` and no time-series data.
- Per-component: duplicate names, required fields, bus references, numeric sanity (negative `p_nom`, `*_pu` outside [0, 1], `efficiency > 5`, `co2_emissions > 5`), carrier references, output-column presence.
- Time-series sheets: snapshot label column, row count vs snapshot count, component column existence, value range.

### 5.7 `piecewise.py` — piecewise-linear curves

PyPSA >= 1.3 lets `marginal_cost`, `capital_cost`, `efficiency` and Process `rate` be a
piecewise-linear curve (`c.piecewise[attr]`) instead of a scalar. Which curve each component
accepts, on which x axis, and whether the component may be extendable is PyPSA's own table
(`pypsa/data/piecewise.csv`); `piecewise_catalog()` reads it and the schema builder publishes it as
`piecewise_attributes` on every component.

**Sheet format.** One sheet per curve, named `<list>-<attribute>-pw` (PyPSA's own file name, so a
CSV folder is interchangeable), in long form with one row per breakpoint:

| name | breakpoint | p_pu | marginal_cost |
|---|---|---|---|
| g1 | 0 | 0 | 0 |
| g1 | 1 | 0.5 | 10 |
| g1 | 2 | 1 | 40 |

`name` is the component; the two value columns are the x attribute and the curve attribute
(`breakpoint` is informational; rows are sorted by x). A multi-port curve names its port
(`links-efficiency2-pw`, `processes-rate1-pw`).

| Sheet | x axis | y |
|---|---|---|
| `generators/links/processes-marginal_cost-pw` | `p_pu` | price per unit of x on the segment ending at the breakpoint |
| `storage_units-marginal_cost-pw` | `p_dispatch_pu` | same |
| `stores-marginal_cost-pw` | `p_pu` | same |
| `<list>-capital_cost-pw` (also lines, transformers) | `p_nom` / `e_nom` / `s_nom` (absolute) | periodised price per unit of x on the segment (per modelled horizon, as `capital_cost`) |
| `generators/links-efficiency-pw`, `processes-rate<k>-pw` | `p_pu` | efficiency (rate) at the breakpoint |

Cost of operating at `x`: `C(x) = sum_i y_i * (min(x, x_i) - x_{i-1})+` (y at the first breakpoint
is ignored). A cost curve is convex, hence an LP with tangent cuts, iff `y_1 <= y_2 <= ...`;
anything else is a MIP (binaries). Efficiency / rate curves are equalities: a MIP unless a straight
line. Per-unit curves need a fixed, finite nominal capacity (`*_extendable = false`), start at
`x = 0` and end at `x = 1`; capital curves may be on extendable assets. A scalar cost on a component
that has a curve is ignored by PyPSA.

**Build** (`run/engine/network/__init__.py`): after the components exist, `apply_piecewise_sheets` parses each
`-pw` sheet (`rows_to_frame`), validates it and calls PyPSA's `_import_piecewise_from_df`; every
refusal is a 400 naming the sheet and component. Two build steps treat curves like the scalars
they replace: a `capital_cost` curve goes to PyPSA exactly as written (it must already be periodised for the horizon; PyPSA refuses a curve combined with `overnight_cost`, and the migration flags such curves for review); the carbon price is added to every segment price of an emitting
generator's `marginal_cost` curve (a price schedule that changes within the run is refused, since
a curve is time-invariant); and curves cannot be combined with stochastic scenarios (PyPSA limit).

**Run option `piecewiseOptions`** (`options.piecewiseOptions`, parsed in `parse_piecewise_options`, handed to
`n.optimize(piecewise_options=...)`): a list of `{component, attribute, method, name?, sign?}` that
overrides the formulation per curve. `method` is `auto` (default: LP for convex cost curves,
incremental binaries otherwise), `lp`, `incremental` or `sos2`. HiGHS has no SOS2, so `sos2` also
sets `reformulate_sos="auto"` and linopy rewrites it with binaries. `sign` defaults to PyPSA's own
(`>=` for cost curves, `=` for efficiency / rate).

**Round trips.** `network_to_model` emits the `-pw` sheets, so netCDF / HDF5 / CSV-folder imports keep
curves; the build's netCDF / HDF5 export carries them natively. The session store treats a `-pw`
sheet as a static table (not a snapshot series). The browser's CSV-folder zip writes and reads
PyPSA's wide layout (`name,g,g / attribute,p_pu,marginal_cost / breakpoint,,`), and also reads the
long layout; xlsx and project workbooks carry the long sheet.

**Results.** `build_piecewise_results` returns `result.piecewise`: per curve the breakpoints, its
shape (`convex` / `linear` / `nonconvex`) and the solved `marginal_cost_piecewise_opt` (realised
average cost per MWh, min / max over dispatched snapshots, operating cost) or
`capital_cost_piecewise_opt` (average annual cost per unit of optimal capacity). The raw series are
in `outputs.series["<list>-marginal_cost_piecewise_opt"]`. The generator cost breakdown, finance,
company statement and economics read the realised average (`overlay_piecewise_marginal_cost`), so
the breakdown sums to the objective.

**API / MCP.** `GET /api/piecewise/catalog`, `POST /api/piecewise/check`, `POST /api/piecewise/options/check`
(`backend/model/editor/piecewise/routes.py`); MCP tools `describe_piecewise`, `get_piecewise_curve`,
`set_piecewise_curve`, `clear_piecewise_curve`, `check_piecewise_options`.

---

### 5.8 Maintenance and phase-shifting transformers

Both are plain PyPSA attributes. The schema-driven builder passes them through, so no
sheet kind is needed. Edit them in the Generators, Links, Processes and Transformers sheets
(or with the MCP tool `set_maintenance`).

| Attribute | Sheet | Meaning |
|---|---|---|
| `maintainable` | `generators`, `links`, `processes` | `true` lets the solver schedule maintenance for that unit |
| `maintenance_duration` | same | hours per maintenance event |
| `maintenance_events` | same | number of events per horizon |
| `maintenance_pu` | same | fraction of capacity unavailable during an event (0–1) |
| `phase_shift_min`, `phase_shift_max` | `transformers` | optimisable phase-shift range, in degrees |

Checks: `_check_maintenance_attributes` (positive duration and event count for a
maintainable unit) and `_check_phase_shift_bounds` (`phase_shift_min <= phase_shift_max`) in
`backend/run/engine/network/validators.py`. Both run in the validation pass.

Results: `generators_t.maintenance` and `maintenance_start` are extracted by
`full_outputs.py`; the analytics maintenance card reads them. `transformers-phase_shift_opt`
holds the optimised angle, shown by the phase-shifter card. Adequacy uses `maintenance_pu`
(`backend/results/analysis/reliability/adequacy.py`). The power-flow study ignores the optimised angles and warns when a
phase-shifting transformer is present (`component/network/security/power_flow.py`).

Force-LP is PyPSA's `linearized_unit_commitment` and does not relax `maintainable` (PyPSA has no switch for it), so a Force-LP run with a maintainable
unit is refused with the visible workbook step that writes `maintainable = False` (`run/engine/network/force_lp.py`, `POST /api/model/relax-maintenance`).

**Fixed dates.** `backend/app/outages/maintenance_schedule.py` applies the sheet `RAGNAROK_MaintenanceSchedule` in `build_network`, before
the Force-LP check: `p_max_pu` and `p_min_pu` times the share left in each snapshot (in part for a coarse one), and `maintainable` off for the
units of the sheet. `backend/app/outages/maintenance.py` makes the dates (`POST /api/chain/maintenance/place`, `apply: false` previews;
`GET` / `POST /api/chain/maintenance` for the two sheets) with the rule and the MILP of `backend/app/outages/pasa.py`.

**Parts.** `backend/{network,generation,renewables,storage}/outages/hooks.py` say which assets are their own and which of them can fail
(`backend/app/outages/parts.py`); the calculation imports no part. `GET` / `POST /api/outages` shows and sets the outage and maintenance columns of one part
(`backend/app/outages/view.py`); the `/api/chain/maintenance` and `/api/chain/partial-outages` addresses take an optional `part`.

**Partial outages.** `backend/app/outages/partial_outages.py` checks the columns `partial_outage_*` before every run and serves `GET` / `POST
/api/chain/partial-outages`; `outage_rates.py` reads them for every sampler.

**Regions of PASA.** `backend/structure/stages/chain/pasa_network.py` puts the buses into regions and reads what the lines, transformers and links between them carry
(`POST /api/chain/pasa-regions` shows them); `backend/results/analysis/reliability/region_cuts.py` works out every cut, with storage and the operating reserve.
Equations: [ALGORITHM.md](ALGORITHM.md#transmission-limits-in-pasa).

**Water values from inflow scenarios.** `backend/structure/stages/chain/inflow_scenarios.py` reads the scenarios and makes the inflow of each; `stages.py` solves them inside the MT run
(`ctx.solve_other`, `options.chainStage.scenario`); `backend/structure/stages/chain/water_values.py` takes the mean and the spread. They are stored in `chainPlan.water` of the MT run.
`GET` / `POST /api/chain/inflow-scenarios` and `GET /api/chain/water-values` serve them. Equations: [ALGORITHM.md](ALGORITHM.md#water-values-from-inflow-scenarios).

**SDDP.** With `inflowScenarios` = `sddp`, `stages.py` reads the LP of every scenario from its solver model and gives them to `backend/structure/stages/chain/sddp_model.py`, which cuts them into stages for
`sddp.py` (forward and backward passes with HiGHS, no knowledge of PyPSA). The plan of MT then has `chainPlan.cuts` (rows of `RAGNAROK_WaterCuts`) and `chainPlan.sddp` (convergence, values and levels).
`water_cuts.py` checks the sheet before a run and adds the future cost to each window of ST. Equations:
[ALGORITHM.md](ALGORITHM.md#water-values-when-the-next-inflow-is-not-known-sddp).

### 5.9 `p2x` — power-to-X routes, chains, RFNBO, results

A use-case surface over the core model; no separate engine. Code: `backend/component/demand/p2x/`
(`technologies.py`, `chains.py`, `config_store.py`, `results.py`), the router
`backend/component/demand/p2x/routes.py` and the solve fragment `backend/component/demand/p2x/rfnbo.py` (a `constraints` hook, §5.14).

| Route | Purpose |
|---|---|
| `GET /api/p2x/chain/defaults` | the empty chain spec, the technology values a chain takes (`parameters`), the products and the model's anchor bus |
| `POST /api/p2x/chain` | build a chain from a spec; `apply=false` previews (fragment, component summary, warnings, row counts), `apply=true` merges the fragment into the session. `model` takes an inline model (UI mirror) for a preview |
| `GET` / `PUT /api/p2x/rfnbo/config` | the session's RFNBO matching settings, stored outside the workbook (`<RAGNAROK_DATA_DIR>/p2x/rfnbo_<session>.json`) |
| `POST /api/p2x/rfnbo/checks` | pre-solve additionality and geographic checks and what each candidate filter would drop |
| `GET /api/p2x/results/{run}` | LCOH, LCOA, LCOM, e-fuel cost, cost waterfall, electrolyser CF and full-load hours, H2 SoC, compliance table, checks, Art. 4 alternatives. Query: `period` (pathway investment period), `electricity_cost` (`nodal` or `ppa`), `chain_id` |

**Technology values.** No value has a default and the app ships none: sizes, choices and costs the chain needs are stated in its spec, and one that is missing is named in the error;
a blank efficiency or input ratio is 1, a blank lifetime infinite, a blank consumption or loss 0. Constants: H2 33.33, NH3 5.17, MeOH 5.54 kWh/kg LHV.

**Chain components.** The electrolyser, compressor and H2 discharge are `Link`s; the synthesis steps, the ASU and the CO2 capture are
PyPSA 1.4 `Process`es (`conversion_row` in `chains.py`; `spec.componentType` = `process` (default) or `link`). A synthesis
`Process` has `rate0 = -1` at `bus0` (H2, `p_nom` in MW_H2, LHV), `rate1 = 1/h` at the product bus and negative `rate2` (electricity) and
`rate3` (N2 or CO2); the Link form carries the same numbers as `efficiency` / `efficiency2` / `efficiency3`. Flows have the same sign
convention (`p_i = -rate_i p`, positive = drawn from the bus), so the two forms are the same LP: identical objective, series, sizes,
LCOH / LCOA / LCOM (`tests/demand/test_p2x_process_parity.py`). A Process carries the same PyPSA cost columns as a Link
(`tests/run/test_process_capex_annuitisation.py`). The registry (`RAGNAROK_P2X`, version 2) records `componentType` and each component's
`sheet`; the results read series from `processes-pN` or `links-pN` by that field, so a chain stored with Links (version 1)
reads unchanged. Costs follow PyPSA's own split: each priced component carries `overnight_cost` (EUR per MW or MWh), `fom_cost` (EUR per MW
or MWh and year), `lifetime` and `discount_rate` (the chain's rate; the UI sets it from Settings); `capital_cost` is blank. PyPSA annualises `overnight_cost` with the row's rate and lifetime and scales it by `n.nyears`. The registry row
(`RAGNAROK_P2X`) lets the results find the components. Stack replacement is a marginal cost per MWh_el (stack cost / stack life in hours).
Chains saved before this change carry a folded `capital_cost` and are still read (the split into capex and FOM uses `f / (a + f)`).

**RFNBO run option `options.rfnboConfig`** (documented by `describe_run_options`): with `enabled`, the solve adds, for
every matching period `T`, `sum_{t in T} w_t sum_e p_el[e,t] <= sum_{t in T} w_t sum_g p_gen[g,t]`
(Delegated Regulation (EU) 2023/1184 Art. 6). Hourly is one row per snapshot; monthly one row per calendar month;
`auto` is monthly before `hourlyFrom` (2030-01-01) and hourly from it. Additionality (Art. 5(a): the generator came into
operation not earlier than 36 months before the electrolyser, tested on calendar years) and geographic correlation
(Art. 7(1)(a): same bus or same `bidding_zone` / `zone` / `country`) are checks and candidate filters
(`enforceAdditionality`, `enforceGeographic`), never LP constraints; Art. 5(b), 7(1)(b)/(c) are listed as `attest`.
Art. 4 grid alternatives (zone renewable share above 90 %, emission intensity below 18 gCO2e/MJ) are reported from the
solved run only. A run with matching on and no electrolyser or no eligible designated generator is refused (400). A run
that sets no `rfnboConfig` takes the session's stored settings at submit time (`run/queue/submit.py:_resolve_payload_model`); an explicit
`rfnboConfig`, even `{"enabled": false}`, wins, and the frozen run options record what was used.

**Results.** Computed from the stored model, outputs and options (`results.py` docstring has the algorithm). The LCOH is
annualised capex plus FOM of the electrolyser, compressor and H2 store (the LP's capital charge split by `f / (a + f)`),
plus electricity (nodal price x consumption, or the designated generators' PPA cost), water and stack wear, over the H2
produced in kg. LCOA, LCOM and the e-fuel cost add the synthesis link, the hydrogen it took at the LCOH, its electricity,
its share of the N2 or CO2 supply and the product tank.

The fixed charge is read from PyPSA, not recomputed: the results rebuild the network from the stored model, scenario and options (no solve) and take
`n.components[..].capital_cost` (overnight x annuity at the row's rate x `n.nyears`; FOM is not in it) times the installed capacity, plus
`fom_cost` of the rebuilt network x capacity: the workbook holds it per year and `build_network` has multiplied it by the years of the run. A period slice takes its share of the stored window.

### 5.10 `plants` — Build plant picker, co-firing, results by plant

One plant-type picker over the core model; no separate engine. Code: the builder `backend/app/composites/` (`types.py` the register,
`catalog.py`, `registry.py`, `results.py`, `technologies.py`, `routes.py`) and the parts that register their types with it: `backend/component/generation/plants/` (`catalog.py`,
`thermal.py`, `partload.py`, `startcosts.py`, hydro and configurations), `backend/component/storage/plants/` and `backend/component/demand/p2x/plant_type.py`; the MCP tools
`backend/mcp/tools/app/composites.py` and the solve fragment `backend/component/generation/plants/cofiring.py` (a `constraints` hook, §5.14). The P2X chain is built by
`component/demand/p2x/chains.py` (not duplicated).

| Route | Purpose |
|---|---|
| `GET /api/build/plant/types` | the plant types (`generator`, `bess`, `pumped_hydro`, `ccgt`, `ocgt`, `cofiring_simple`, `cofiring_network`, `p2x`, `hydro_cascade`) with their fields (key, label, kind, unit, default, `advanced`; a `table` field lists its `columns`), `part`, `placeable` and defaults. Query `part` (`generation`, `storage`, `demand`; also on the plants, templates and results, and in the body of a build or place): only that part's types |
| `GET /api/build/plants` | the plants of the session model (cards: type, bus, capacity, components) |
| `POST /api/build/plant` | build a plant from `{type, spec}`; `apply=false` previews, `apply=true` merges into the session. `model` = inline model (UI mirror, stateless) |
| `POST /api/build/plant/edit` | re-derive a plant from its stored spec + a patch: old rows removed, new ones merged, under the same id |
| `POST /api/build/plant/delete` | delete a plant and nothing else; a bus or carrier another row references is kept and released |
| `GET /api/build/plant/results/{run}` | results grouped by plant id. Query: `plant`, `period`, `include_series` |

**Change set.** Every write returns `change = {remove: {sheet: [names]}, release: [{sheet, name}], fragment, kept}`; the browser
applies it to the model it holds (`app/composites/logic/plants.ts`), the session applies the same thing (`registry.apply_change`). A plant is the set
of rows whose `plant` column equals its id plus one `RAGNAROK_PLANTS` row (type, normalised spec, components, feeders, blend). The
`plant` column survives the session store (sheet columns are the union of the row keys), the workbook export / import and, because
`build_network` copies `ANNOTATION_COLUMNS` onto the PyPSA frames, `export_to_netcdf` / `csv` / `excel`; the registry is Ragnarok-only
(an imported plant is listed and deletable, not editable).

**Technology values.** No plant type has a default for a number and the app ships none: a needed one that is missing (size, fuel price, a cost when the solver sizes the plant) is named in the
error; a blank efficiency is 1, a blank lifetime infinite, every other blank switches its feature off. LHV per Nm3: H2 10.78, CH4 35.8 MJ.

**Formulation.** Simple co-firing generator: `mc = ((1-s) c_g + s c_h)/eta + v`, carrier `co2_emissions = (1-s) e_g` (the app divides a
generator's carrier factor by its efficiency). Turbine Link: `p_nom = P_el/eta`, `capital_cost = k_el eta`, `marginal_cost = v eta`,
`start_up_cost = u P_el`; costs are `overnight_cost = k_el eta`, `fom_cost = f k_el eta`, `lifetime`, `discount_rate` (no `capital_cost`); unit-commitment fields are written only when `committable` and the size is fixed (`p_min_pu` is a minimum load
only for a committable unit). Blend share: `vol_to_energy_share`, and per plant `(1 - s_max) h_t - s_max g_t <= 0`,
`s_min g_t - (1 - s_min) h_t <= 0` per snapshot (hourly) or summed with the snapshot weights (period), added in `extra_functionality`
beside the RFNBO hook (`cofiring_<plant>_<min|max>_<hourly|period>`).

**Unit-commitment extras (opt-in, 2026-10-29).** Spec keys of a committable, fixed-size CCGT / OCGT / co-firing plant, all blank = off (a plant
without them is byte-for-byte the legacy rows; `test_defaults_do_not_change_an_existing_plant`). Not applied (warning) for a unit that is not
committable or is extendable.

*Part-load efficiency* (`minLoadEfficiency` = eta_m, `partload.py`). With rated P, minimum load m (technology `min_load`), full-load eta_f:
$$F_f=\frac{P}{\eta_f},\; F_m=\frac{mP}{\eta_m},\; b=\frac{F_f-F_m}{(1-m)P},\; F_0=F_f-bP,\; F(P)=F_0+bP$$
ASCII: `F_f = P/eta_f; F_m = m*P/eta_m; b = (F_f-F_m)/((1-m)*P); F0 = F_f - b*P; F(P) = F0 + b*P` (MW_th; b = incremental heat rate, F0 = fuel
while committed at zero output). Requires `m*eta_f < eta_m <= eta_f` (else the build is refused). Two routes, by component: a **Link** (CCGT / OCGT,
the fuel-network turbine) gets PyPSA 1.4's own piecewise `efficiency` curve (sheet `links-efficiency-pw`, breakpoints `p_pu` = 0, `m eta_f/eta_m`,
1 with efficiency 0, eta_m, eta_f; `p_min_pu` = `m eta_f/eta_m`; PyPSA ties the curve to `status`), because then the no-load fuel is a real flow on
the gas bus: the supplier's cost, the gas flow, the CO2 and the co-firing blend rows all see it, whereas `stand_by_cost` + `marginal_cost` prices the
same line only in money. A **Generator** (simple co-firing, fuel price `c` inside `marginal_cost`) gets PyPSA's `stand_by_cost = c F0` (currency per
hour committed) and `marginal_cost = c b + v` (PyPSA's Generator piecewise efficiency only feeds primary-energy constraints, not cost); the no-load
fuel is then priced but not counted in the carrier's CO2. The curve makes the run a MIP (it already is: committable) and PyPSA refuses it with
stochastic scenarios. The VOM of a Link stays per MWh of fuel (x full-load efficiency). The derived values are in the plant preview
(`summary[].partLoad`, `registry.partLoad`) and in the plant card.

*Hot / warm / cold start costs* (`startCostHot`, `startCostWarm`, `startCostCold`, `startWarmAfterHours`, `startColdAfterHours`; EUR/MW_el per
start; hot blank = the technology `start_up_cost`; `startcosts.py`, `hooks.py` `plants-start-costs`, order 61). Rows go to the visible sheet
`RAGNAROK_StartCosts` (`component, name, attribute, value, unit`; costs absolute per start, durations in hours). **PyPSA's native `start_up_cost` is set to
the HOT cost**, so every start already pays it and the hook adds only the increments (nothing is double counted; with the hook off the unit pays the
hot cost on every start). For a unit with status u, start-up v, tiers j = 1.. (thresholds T_j hours, costs c_0 <= c_1 <= ...), K_j = ceil(T_j / w)
snapshots with w the run's step from the time-units module (`time_units.convert` / `step_hours`):
$$y^j_t\ge v_t-\sum_{k=1}^{K_j}u_{t-k},\quad y^j_t\ge 0,\qquad \text{objective} \mathrel{+}= \sum_j (c_j-c_{j-1})\sum_t y^j_t$$
ASCII: `y[j,t] >= v[t] - sum_{k=1..K_j} u[t-k]; obj += sum_j (c_j - c_(j-1)) * sum_t y[j,t]`. The y are continuous: the increments are >= 0, so the
cost pins each y to its bound (1 exactly when the unit was off for all K_j snapshots before the start). Snapshots before the horizon follow PyPSA's
`up_time_before` / `down_time_before` rule. Costs rising with the offline time are required (else the build / sheet is refused). The term is
unweighted like PyPSA's `start_up_cost` and is declared in the run notes. **Refused (400)** with stochastic scenarios, rolling horizon, sampled blocks and
a multi-period pathway (the rows look back over adjacent snapshots); **relaxed consistently** under Force-LP (`linearized_unit_commitment`): the
rows stay valid on the continuous status, the run note says a fractional status can lower the charge. Results: `startCosts` per plant (starts by
hot / warm / cold from the solved status, `startCost`, `nativeStartUpCost`, `tierIncrement`), `standByCost`, and `commitmentCost` (included in
`totalCost` only for a plant that uses these fields; the legacy total never contained start-up costs).
The term at the solution is reported as the cost-breakdown line "Start-up surcharge (warm / cold tiers)" (`startcosts.tier_increment`, a `post_solve` hook), so the reported total equals the objective.

*Start-up / shut-down time* (`startUpMinutes`, `shutDownMinutes`): PyPSA's own `ramp_limit_start_up` / `ramp_limit_shut_down`, written as
`RAGNAROK_TimeUnits` rows `p_min_pu / minutes` per minute (the rate that reaches the minimum load in that many minutes) and converted at solve time
(`min(1, rate x w)`, never below `p_min_pu`). PyPSA bounds the output of the start (shut-down) snapshot only, so it bites only when the step is longer
than the minutes stated; otherwise the bound equals the minimum load and the time-units run note says so. No constraint of Ragnarok's own.

**Hydro cascade (`hydro_cascade`).** Equations and assumptions: [ALGORITHM.md](./ALGORITHM.md). `hydro.py` writes the rows, per dam `d` of plant `P`:
buses `P_d_water` and `P_d_tail` (carrier `water`, `unit` = `1000 m3`), Store `P_d_reservoir` (none for a run-of-river dam), Generator `P_d_inflow`
(`p_set`), Links `P_d_turbine` (water to electricity, `bus2` = tail), `P_d_spill` and `P_d_river` (`delay` = travel time, `p_min_pu` / `p_nom` = release
limits); once per plant the bus `P_outlet` and the Generator `P_outflow` (`sign` -1). The inflow is a Generator and not a negative Load because other features
scale loads and find the electricity buses by them. Load shedding skips buses whose `unit` is a volume. `hydro_solve.py` (hook `plants-hydro-cascade`, order 62:
`constraints` and `post_solve`) adds the water released before the window to the right-hand side of the nodal balance, adds
`hydro_end_level_<store>`, and corrects `links_t.p1` after the solve; a cascade with neither a travel time nor an end level adds nothing.
*Series:* a change set may name `generators-p_set` columns in `remove` and carry them in `fragment`. The browser holds no series: for an inline model
the routes read the inflow column a dam refers to from the session `sessionId`, and the browser writes the changed sheet back to it.
*Editing:* `dams` in an edit is either the whole list or a mapping `{dam: {field: value}}` (`null` removes the dam). *Results:* `dams[]` per plant with
generation, inflow, arrivals, turbined, spilled, start / end volume (m3), `balanceErrorM3`, `underWayAtEndM3`, release range (m3/s) and `waterValuePerM3`.

*H2 derate:* no citable source (document + table / page + retrieval date) for a gas-turbine output or efficiency derate versus H2 volume share was
available to this build, so none is entered: `fuels.h2_derate_efficiency_per_share` and `fuels.h2_derate_capacity_per_share` stay `0` when
blank. State an OEM or peer-reviewed figure per plant.

Merge / delete: `links-efficiency-pw` rows (several breakpoints per component) are exempt from the name-dedupe in `fragment_merge`, replaced by name on
a merge and removed with their plant (`registry.delete_change`); `RAGNAROK_StartCosts` is a keyed sheet like `RAGNAROK_TimeUnits`. Tests:
`backend/tests/component/generation/test_plants_extras.py`.

**Run option `options.cofiringConfig`** (documented by `describe_run_options`): `{enabled, plants, minShare, maxShare, unit: energy|vol,
scope: hourly|period, perPlant}`. A run that sets none takes each plant's stored `blendMax` / `blendMin`; an explicit value, even
`{enabled: false}`, wins. A limit naming no fuel-network plant, or `minShare > maxShare`, is refused (400) before the solve.

**Results** (`app/composites/results.py`): per plant generation, capacity factor, full-load hours, starts (solved `start_up` for committable units,
else counted from dispatch and labelled; `startCosts` by hot / warm / cold for a tiered plant), operating / fixed (PyPSA's effective capital cost read from the rebuilt network + `fom_cost` x the years of the run) / fuel cost, revenue at the bus price; for gas plants the gas and H2 use (MWh_th),
the H2 share per hour (energy and vol), emissions and the emissions avoided against the same dispatch burnt as 100 % gas
(`e_g x H2 energy`); BESS charge / discharge and cycles; P2X LCOH. Fuel supplier rows are shared and not booked on a plant; fuel is valued
at the nodal price of the plant's fuel bus.

**MCP** (`backend/mcp/tools/app/composites.py`): `list_plant_types` (read-only), `get_plant_results` (read-only), `add_plant`, `edit_plant`, `remove_plant`
(gated by `confirm`). `add_conversion` (and Build -> Links) builds its CCGT and OCGT through the same builder with its template's numbers, sized and priced per MW of
electricity; its CHP has the same basis as a plain Link; the other templates count per MW of input (`capacityBasis`). Conversions that already stand in a project are not rewritten.

**Run list.** `GET /api/runs` entries carry `isPathway` and `pathwayPeriods` (derived from the stored pathway block for runs saved before
the flag existed); the P2X results panel offers a period picker only for a pathway run.

### 5.11 `cost_basis.py` — PyPSA cost semantics, workbook schema version and the migration

`capital_cost` is PyPSA's periodised cost per modelled horizon, `overnight_cost` is annuitised by PyPSA
(`overnight × annuity(discount_rate, lifetime) × n.nyears`, plus `fom_cost`; `pypsa/costs.py`). Ragnarok passes both
through. Schema 1 (every workbook before 2026-10-28) held an OVERNIGHT price in `capital_cost` and annuitised it itself
(× `hours / 8760` for a single period); schema 2 is the PyPSA basis; schema 5 holds `fom_cost` per year. The version is the one-row model sheet
`RAGNAROK_Schema` (`ragnarok_schema_version`), so it travels with the session store, a project xlsx / zip and a
transform's output.

**Migration (`migrate_cost_basis`)**, once, when an old workbook is loaded. A row with a nonzero `capital_cost` and no
`overnight_cost` becomes `overnight_cost = capital_cost`, `capital_cost = 0`, `discount_rate` = the project rate (the
caller's setting, else the active scenario preset, else `RAGNAROK_Settings`, else `simulation.migration_discount_rate`, 0.05, and
the report says which); extendable rows with an infinite or blank `lifetime` get 20 (`simulation.fallback_lifetime_years`)
because `annuity(r, inf) = r`. Non-extendable rows move too (their old `capital_cost` was ignored by the LP but PyPSA's
statistics report it; read as per-horizon it would overstate sunk capex by `1 / (annuity × nyears)`); their `lifetime` is left
alone because it also decides retirement in a multi-period run. Transformers were never converted by the old builder
and are left alone. Components with a piecewise `capital_cost` curve are **flagged for review** and untouched. Saved scenario presets (`RAGNAROK_Scenarios`) whose `modelOverrides` set `capital_cost` are retargeted to `overnight_cost` (the project rate is added as a `discount_rate` override for a row that has none, and reported). The solve is
unchanged because the old window factor equals `n.nyears`: an old workbook costs `overnight × annuity × nyears × size` before and after
(`tests/run/test_cost_basis.py`, on one bus and one day; the loader is checked on a pre-change project in `tests/fixtures/legacy_cost_basis`).
Multi-period models: PyPSA scales `overnight_cost` by each period's `nyears`; equal to the old figures while a period represents 8760 h.

Where it runs: `sqlite_store._ensure_cost_basis` (any session `project.db` without the sheet - a bundled or older example - is migrated on
first read; one journal entry records it, the report is kept in `_project` and returned in `GET /api/session/meta` as
`costBasisMigration` until `POST /api/session/migration/ack`), and `save_model(..., legacy_origin=True)` (the browser opening an old
Ragnarok workbook: `POST /api/session/model` with `origin: "legacy"`, `discountRate`). Any other `save_model` (an importer, a plugin, an
agent, a PyPSA file) is stamped as current and not converted.

**Stored runs.** Every new run is stamped `options.buildVersion` (and `bundle.buildVersion`). A run without it is re-derived
(`statistics_query`, `derive_outputs`, `from_outputs`, P2X / plant results: `build_stored_network`) through
`model_for_stored_run`: the stored workbook is migrated **in memory** at the run's own `scenario.discountRate`, and PyPSA then prices it
as the original solve did. No legacy code path is kept; the stored run is never rewritten.

**`build_components`** is the 1:1 builder (network sheet, snapshots, components, time series, nothing else) used by every build that is
serialised back to a workbook: Forge transforms (`backend/component/network/line_rating/routes.py`, `backend/component/network/reduction/`, `backend/tools/forge/routes_capacity.py`, and through `backend/run/engine/network/network_ops.py` `backend/model/time/temporal_cluster.py` and `backend/model/build/merge_models.py`) and the netcdf / h5 export. **Forge → Fill
discount rate** (`POST /api/forge/fill-discount-rate`) writes the Settings rate into `discount_rate` for rows with an `overnight_cost`.
It and `POST /api/forge/clean-placeholder-bounds` write through the log (`backend/model/check/on_log.py`, kinds `fill_rate` and `blank`), so the original rates and bounds can be taken back.
Modules write PyPSA columns (conversion templates, plants, P2X: `overnight_cost`, `lifetime`, `discount_rate`, `fom_cost` = yearly O&M; Siting writes the `overnight_cost`, `lifetime` and `discount_rate` the user states and refuses expansion plants without them).


### 5.12 `annual_budgets` — yearly energy and emission budgets as PyPSA horizon totals

**Module:** `backend/market/policy/limits/annual_budgets/`. PyPSA's `e_sum_min` / `e_sum_max` (generators) and the `constant` of a GlobalConstraint
(`primary_energy`, `operational_limit`) are totals over the weighted modelled snapshots and are never scaled to the horizon (Ragnarok used to scale
`e_sum` by `min(1, hours/8760)`, or the smallest period in a pathway, which under-scaled multi-year runs; it never scaled a GlobalConstraint, so an
annual CO2 cap typed for a 168 h run was non-binding; nothing else scales it: the DSL `emissions` atom and the structured MWh budgets only apportion a
whole-run literal across ROLLING windows, `window_fraction`). The yearly value now lives in the model sheet `RAGNAROK_AnnualBudgets`
(`component` generators | global_constraints, `name`, `attribute` e_sum_max | e_sum_min | constant, `annual`).

$$ V = A\,\frac{\sum_{t\in S} w_t\,y_{p(t)}}{8760} $$

ASCII: value = annual * sum_t(w[t] * y[period(t)]) / 8760. $w_t$ is the `generators` snapshot weighting (hours per snapshot: the weighting PyPSA applies in the
constraint, so a 4-hourly model with weight 4 counts real hours); $y_p$ the investment-period `years` weighting for global constraints (1 for `e_sum`, which
PyPSA does not weight by years). Single period: `annual × hours / 8760` (168 h → 168/8760; two years → 2×). Pathway: an `e_sum` is one whole-horizon total over
all periods (energy may move between periods); a global constraint with `investment_period = p` is that period's total (`annual × H_p/8760 × years_p`); without
one it covers all periods, each weighted by its years. Caps typed as totals (module 16's 10 / 4 / 0.3 Mt per period) have no row and pass through unchanged.
**Rolling horizon:** PyPSA applies the constant to every window, so the values are written as usual and the run turns them into period budgets tracked
window by window (each window gets what is left; see *Period budgets* below) - a generator `e_sum` and a GlobalConstraint budget alike.

Where it runs: `build_network` after windowing (it needs the final weightings), so it is recomputed whenever the window changes; the table is in the run notes, in
`annualBudgets` of the results and `network.meta`; `POST /api/annual-budgets/apply` writes the values into the workbook rows for the workbook's own horizon, through the log
(kind `annual_budget`; re-apply after changing snapshots, which replaces what was applied). The same step warns when the timestamp spacing disagrees with the weightings (`app/utils/weightings.py`; `model_check` code `weighting_spacing`): it only
warns, and the notes say which weighting was used. Run option `options.annualBudgets.enabled`. MCP: `get_annual_budgets` (read-only), `set_annual_budget`, `apply_annual_budgets`
(gated). Routes `/api/annual-budgets[/preview|/set|/apply]`.

**Budget against achieved (results read-back).** `GET /api/runs/{name}/annual-budgets` (`market/policy/limits/annual_budgets/routes_run.py`, `market/policy/limits/annual_budgets/report.py`
`budget_report`) rebuilds the stored run's network from its outputs and adds, to each row of `result.annualBudgets`, what the solve achieved: a
generator `e_sum` = `n.statistics.supply` of that generator (weighted by the `generators` weighting, the one `e_sum` uses); a CO2 `primary_energy`
GlobalConstraint = `primary_energy_emissions(...).total`, the constraint's left-hand side (only the period's rows when it has an `investment_period`);
`dual` = `global_constraints.mu` (none for `e_sum`: PyPSA stores no dual); `binding` = the achieved value sits on the written bound (relative
tolerance 1e-4). Any other target reports `achieved: null` with the reason in `achievedUnit`; nothing is estimated. Response `{run, items, total}`;
empty for a run without budgets or without stored outputs. Test `test_annual_budgets_report.py` (hand-checkable 4 h models: gas held to 100 MWh, a
80 t cap with dual 150 = (80 - 20) / 0.4). The Analytics card `annual-budgets` shows it.

**Migration (schema 2 → 3)** (`cost_basis.migrate_cost_basis`, `annual_budgets.migrate_e_sum`): finite generator `e_sum_*` values (annual semantics) move into the sheet and the
report lists them (`budgets`); inf / ≥1e9 placeholders and PyPSA-native files stay. `buildVersion` / `CURRENT_SCHEMA_VERSION` is 3 (carbon module + budgets). A stored run before 3 re-derives
unchanged: the carbon price is rebuilt from its `scenario` / `options`, and `legacy_e_sum_scale` applies the old build-time factor to its `e_sum` (`build_stored_network`).



### 5.13 Temporal and operations modules (core cleanup steps 4 and 5)

PyPSA 1.4 weights costs, energy, `e_sum`, `primary_energy`, `operational_limit`, storage (standing loss as `(1 - sl)^w`), maintenance duration, Link and
Process delay, load shedding, multi-period years and every statistic by the snapshot weightings, and **counts snapshots** in the ramp limits, the
unit-commitment times and the rolling-horizon window (measured, hourly model against its exact 4-hourly aggregate). Core hands those over unchanged; what
PyPSA lacks is a module that writes visible inputs.

| Module | Code | What it writes | Visible as |
|---|---|---|---|
| Resolution | `temporal_cluster` (`backend/model/time/temporal_cluster.py`), `POST /api/transform/temporal` | reduced snapshots, weightings (block-sum), block-mean series (`resample`) or point samples (`downsample`) | the workbook; the Run dialog's Resolution buttons call it |
| Weightings from the spacing | `app/utils/weightings.py` `set_weightings_from_spacing`, `POST /api/model/set-weightings-from-spacing` | `objective` / `stores` / `generators` of the snapshots sheet = the forward gap to the next stamp (irregular spacing and pathway periods handled) | offered from the `weighting_spacing` warning of `model_check` (`finding.action`), the snapshot builder, Settings → Window, MCP |
| Test-run sampling | `sampling.py` `apply_test_run_sampling`, `sample_model`, `POST /api/transform/sample` | sampled snapshots; `objective` / `generators` = `w_t · Σ_window w / Σ_kept w`, `stores` = `w_t`; `start_up_cost` / `shut_down_cost` × the same factor (`samplingConfig.scaleStartUpCosts`, default on: PyPSA charges them per event, unweighted) | run notes; the transform writes the workbook |
| Time units | `run/engine/network/time_units.py`, sheet `RAGNAROK_TimeUnits` (`component, name, attribute, value, unit`) | PyPSA's per-snapshot `ramp_limit_*` and `min_up_time` / `min_down_time` / `up_time_before` / `down_time_before` at **solve** time | run notes; `POST /api/time-units/preview`; MCP `get_time_units` / `preview_time_units` / `set_time_units`; the Build **Time units** drawer (`GET /api/time-units` also returns the vocabulary: `components`, `attributes`, `units`) |
| Rolling hours | `rolling.py` `resolve_rolling` | `horizonHours` / `overlapHours` → snapshot counts | run notes; `runMeta.rolling` |

**Time-units equations.** With the solve's time step `w` = the smallest `stores` weighting (the hours between two snapshots; test-run sampling scales `objective` /
`generators` to the represented window but leaves `stores` physical), a rate `r` in fraction of `p_nom` per hour (a per-minute rate × 60) and a duration `T` in
hours: `ramp_limit = min(1, r·w)` (blank when `r·w ≥ 1`); `time = ceil(T / w)` (a note when it rounds); `ramp_limit_start_up = ramp_limit_shut_down = min(1, max(r·w, p_min_pu))`.
PyPSA bounds the output of the snapshot where a unit starts (and of the last running snapshot before it stops) by `limit_start · p_nom` (resp. `limit_shut · p_nom`):
the convention is the fraction of `p_nom` reachable from standstill within one snapshot, the same linear ramp as `ramp_limit_up`, never below `p_min_pu` (a lower value forbids the
start altogether; the note says so). Non-uniform weights use the smallest step (no ramp above the physical rate, no minimum time short of the stated duration), with a note. A typed
number in the component column is PyPSA's per-snapshot value and passes through; a row for the same attribute replaces it (and says so). The `rampConfig` run option is only a default
rate (per hour) for generators that have neither a row nor a typed value. Ragnarok has **no ramp constraint of its own** any more (`run/engine/network/ramp.py` only reads the native one back), so the
window coupling under rolling horizon, the committable formulation and the start / shut-down limits are PyPSA's.

**Operations.** Force-LP = `linearized_unit_commitment` (nothing cleared; Module 11's relaxation reads 8,640, not 7,200, and prices 20/20/0/0/36/20). Rolling horizon refuses cyclic
storage (`rolling_cyclic_problem`) and offers the visible step `make_noncyclic` (`POST /api/model/make-noncyclic`); the terminal-SOC soft target is `rollingConfig.terminalSoc`, default **off**,
declared in the run notes when on; PyPSA carries storage, dispatch and commitment across windows. Load shedding is §5.5.

**Schema 4 / buildVersion 4.** `migrate_cost_basis` gains the 3 → 4 step (`time_units.migrate_to_time_units`): plant-template rows (committable, with a `plant` tag) had `ceil(hours/dt)` snapshots and `rate·dt` per
snapshot written with the workbook's spacing `dt`; they become `hours` and `per_hour` rows; in a workbook with a preset whose `rampConfig` is enabled, a generator's own `ramp_limit_*` was a rate per hour under the old
module and becomes a `per_hour` row. A stored run before 4 is re-derived through `build_stored_network(legacy=True)`: `run/engine/network/legacy_window.py` reproduces the stride and the sampled weights it was solved with,
and its workbook is migrated in memory. Delete both compat paths together with the version-3 one once no stored run predates 4.

### 5.14 Backend modules and the hook registry (core cleanup step 7)

The core `run_pypsa` is **build, optimise, store**. What PyPSA lacks is a module package `backend/<part>/<function>/` that either hands PyPSA a *declared*
constraint or reads the solved network back as a study. A module declares what it contributes in `<module>/hooks.py` through
`backend/app/hook_registry/module_hooks.py`; the core discovers those files by scanning the folders of `PART_FOLDERS` (`backend/paths.py`) at any depth and never imports a
module by name. A module that fails to import is listed in `module_hooks.diagnostics()`, and while that list is not empty `run_guards` refuses every run (HTTP 500 with the module and its
error): its constraints would be missing without a word. With **zero** modules a run still builds, solves and stores (no constraints, no study blocks; `test_module_hooks.py`).

**A constraint that cannot be added stops the run.** What the user turned on is either in the solve or the run fails with the reason; a run note is not enough. The reason is the exception's
text (`HTTPException` detail), which the worker writes to `outcome.json`: the Queue card, the Chain view, and MCP `get_queue` show it. So: a reserve that cannot be built,
a custom constraint with an unknown metric, an unreadable `RAGNAROK_PLANTS` or `RAGNAROK_P2X` row, and a DSL line that cannot be read (refused on the screen before the run is sent) all stop.

| Hook kind | Signature | Called | Used by |
|---|---|---|---|
| `submit` | `fn(data) -> data` | `_resolve_payload_model`, before the run is queued | `scenarios` (cell overrides), `constraints` (DSL precedence), `physical_risk` (outage uplift), `p2x` (the project's RFNBO settings) |
| `guard` | `fn(ctx)` | `run_pypsa`, before the build | `constraints` (carrier output cap, period budgets), `fuel_costs` (a priced unit without efficiency; a stochastic `marginal_cost` override of a priced unit), `market_studies` (merchant, bid strategy), `company` (asset swap, ESS): refuse modes that skip or reshape the solve (HTTP 400); `reserves` (regions that the buses do not have) |
| `build_step` | `fn(ctx)` | inside `build_network`, after load shedding | `demand_response` (rewiring), `fuel_costs` (fuel-priced marginal-cost series, order 20; per-scenario series after the broadcast, order 95), `stochastic` (scenario overrides, order 90), `constraints` (rolling: whole-run limits -> tracked period budgets, order 90), `market_studies` (bid + carbon price + piecewise refusal) |
| `constraints` | `prepare(ctx) -> fn(n, snapshots) \| None` | once before the solve (a bad plan is a 400); the returned contributions are composed into the one `extra_functionality` | `carbon_pricing`, `annual_budgets`, `constraints`, `reserves`, `p2x` (RFNBO), `plants` (co-firing, start-cost tiers) |
| `replace_solve` | `fn(ctx) -> payload \| None` | after the build; a payload ends the run | `network_security` (power flow, order 0; N-1 study, order 1000), `market_studies` (market simulation: stack or auction, order 10) |
| `post_solve` | `fn(ctx) -> {key: value}` | right after the solve, before the core reads the network; a module that added its own objective term appends `{label, value}` (the term at the solution) to `ctx.objective_terms`, which the cost breakdown lists | `stochastic` (collapse to a representative scenario, duals divided by the scenario probability), `plants` (start-cost tier surcharge), `reserves` (shortfall penalty, holding cost) |
| `diagnose` | `fn(ctx) -> {headline, text} \| None` | when a solve is unusable | `model_check` (infeasibility diagnosis) |
| `hint` | `fn(ctx) -> str \| None` | when a solve or a rolling window has no solution; every hook's sentence is shown | `reserves` (no shortfall price: the reserve may be the cause) |
| `workbook_upgrade` | `fn(model, report) -> model` | an older workbook is brought to the current schema, between the cost columns and the time units | `annual_budgets` (yearly `e_sum` values move to the sheet) |
| `model_check` | `fn(ctx, errors, warnings)` | the end of `validate_model` | `constraints` (global constraints and growth limits, order 10; PyPSA's consistency check when asked for and nothing is wrong yet, order 20) |
| `horizon_step` | `fn(ctx)` | inside `build_network`, once the snapshots and weights are final and before the time units | `annual_budgets` (yearly values to horizon totals) |
| `solve_loop` | `fn(ctx, solve_kwargs) -> (status, condition, note) \| None` | in the place of the one solve; the first answer wins | `line_expansion` |
| `after_solve` | `fn(ctx, solve_kwargs) -> {key: value}` | the solution is accepted and not read yet | `network_security` (`acFeasibility`) |
| `time_axis` | `fn(sheets, labels, index, mode)` | a transform changed the snapshots | `constraints` (output cap and floor, order 10), `fuel_costs` (price series, order 20) |
| `stored_results` | `fn(ctx) -> {key: value}` | a run imported with its solved series is read | `fuel_costs` (note on contracts, order 10), `emissions` (`pollutants`, order 20) |
| `study` | `fn(ctx) -> {key: value}` | after the core has read the network | `network_security` (`phaseShifters`), `fuel_costs` (`fuelCosts`), `market_studies`, `company`, `adequacy`, `reserves`, `emissions`, `demand_response` |
| `submit_check` | `fn(data) -> [options] \| None` | the list of run choices, before the other checks | `structure/stages/chain` (`runner.run_check`): what the chain refuses, and the options its stages are solved with |
| `run_choice` | `fn() -> [RunChoice]` | the list of run choices (`run/scenarios/run_choices.py`) | every part with something a run can solve, a condition of such a solve (way of solving, addition), or a part of the model that is in every run |
| `health` | `fn() -> (name, block, is_problem)` | `GET /api/health`, no step of a run | `results/history` (`runs`, order 10), `run/queue` (`queue`, order 20), `plugins` (order 30) |
| `routes` | `fn() -> [APIRouter]` | once, when the app starts (`module_hooks.routers()` in `main.py`) | every module with `/api` addresses; `main.py` names only the routers of the core |
| `shutdown` | `fn()` | when the app stops | `analysis/climate_risk` (its worker) |
| `run_setting`, `inputs` | `fn() -> RunSetting`, `fn() -> [Inputs]` | the settings, their reference and limits, the sheets, and the [register of the modules](./module-register.md) | every module with something to enter |
| `study_index` | `fn() -> [Study]` | the same register; MCP `describe_studies` and `get_study_result` | every module that writes a block of the result |
| `option_choices` | `fn() -> rows` | `describe_run_options` | options that are not a `RunSetting` |

The engine imports no part (`test_engine_imports_no_part.py`); the kinds from `workbook_upgrade` to `stored_results` are where it asks instead, and `app/hook_registry/engine_hooks.py` runs them.

Rules (kept in the module docstring of `module_hooks.py`): order comes from the declared `order` and the hook id, never import order; a second claim on a hook id or a
result key is an error at declaration; every declared `payload_keys` entry is present in the payload (`None` when the study did not run); a module sees only
`RunContext`. `module_hooks.registered()` returns the declared surface as data; `test_module_hooks.py` pins its hash (a change is a deliberate edit), enforces the
core-to-module import allowlist in both directions (a stale row fails), and fails any production import of a compatibility shim (none are left in `backend/run/engine`; two are kept in `backend/app` for code outside this repository, §1).
A module is also an MCP surface: `test_mcp_coverage.py` fails when a `hooks.py` of a part has no `MODULES` entry (the tools that write its inputs and read its preview / results), when a `study` hook's payload key is stated by no `study_index` hook (`describe_studies` / `get_study_result`), when a registered run option is missing from `describe_run_options`, or when a new `/api` route is reached by no tool.

| Module package | Contents | Note |
|---|---|---|
| `structure/stages/chain/` | follows a plan for yearly limits and storage levels in a rolling run (`RAGNAROK_ChainPaths`); run notes on how far the run left it | `guard`, `constraints` and `post_solve` hooks; the rule is in `backend/structure/stages/chain/` ([optimisation-chain.md](./optimisation-chain.md)) |
| `market/day_ahead/` | day-ahead plan on a forecast, then real time; makes the runner of `backend/run/engine/day_ahead.py` and the `dayAhead` block (cost of both stages, forecast error, redispatch, settlement) | `constraints` hook (after the reserves) and `post_solve` hook; [ALGORITHM.md](./ALGORITHM.md#day-ahead-and-real-time) |
| `app/retirement/` | existing units that may lose capacity which no longer pays its yearly fixed cost; the `retirement` block. The one place for the age rule (`age.py`), the fixed cost per year (`fixed_cost.py`), who may close (`rule.py`) and a stated closing (`stated.py`); the parts register their assets (`parts.py`, `backend/<part>/retirement/hooks.py`); `POST /api/retirement/units` lists the units by part (`app/retirement_view/`) | `submit`, `guard`, `build_step` and `post_solve` hooks; the workbook is not changed; [ALGORITHM.md](./ALGORITHM.md#economic-retirement-and-the-capacity-market) |
| `market/capacity/` | requirement on all credited capacity and its price, or a payment per credited MW; the `capacityMarket` block | `submit`, `guard`, `constraints`, `post_solve` and `hint` hooks; the payment is a transfer and not in the cost breakdown; [ALGORITHM.md](./ALGORITHM.md#economic-retirement-and-the-capacity-market) |
| `market/reserves/` | spinning-reserve variable, headroom and requirement constraints (a fraction of load, the largest unit with the capacity the run chooses, a fixed MW); the spinning rule (`spinning`, `minStableLoad`: only a generating unit holds reserve, `r <= (1 - m) / m x p`, a committable unit on its status); a provider selector (`column=value`); per-unit columns `reserve_min_load_pu`, `reserve_max_pu`; storage units from standstill, also those the run sizes (`includeStorageUnits`); missing reserve at a penalty (`shortfallPrice`; blank = the requirement must hold); the `reserve` block; reserve by unit and hour in the output series `generators-r`, `storage_units-r`. `products.py`: further products, up and down, that share the headroom, ramp and stored energy of the units (`products`, series `-r2`, `-r3`, ...; the block then has `products`), the response time (`responseMinutes`); flexible demand as a holder (`includeFlexDemand`; `component/demand/flexible/flex_reserve.py` registers it under `STATE_PROVIDERS`, series `generators-r_flex`, `links-r_flex`); wind and solar forecast errors in a requirement (`windError`, `solarError`). `regions.py`: a requirement and a price per region (`regionColumn`, `regions`, `regionSharing`; the block then has `regions` and `sharing`), checked against the buses by a `guard` hook. Equations: [ALGORITHM.md](./ALGORITHM.md#operating-reserve) | `options.reserveConfig` |
| `policy/constraints/`, `policy/limits/` (hooks: `hooks.py` in each; the one call between them: `market/policy/constraints/limits_link.py`) | custom constraints, the DSL, `constraintSpecs`, `constraint_checks` | kinds PyPSA's `GlobalConstraint` expresses exactly are written as native rows (`native_routing.py`, §8.5); the rest are declared linopy constraints |
| `network/security/` | power flow and N-1 study in the place of a solve, AC check of a dispatch, phase shifters | `replace_solve`, `after_solve` and `study` hooks; the calculations are in `backend/run/engine` (`component/network/security/power_flow.py`, `component/network/security/contingency.py`, `component/network/security/phase_shift.py`, `ac_feasibility.py`) |
| `network/expansion/` | the assets of the network for the expansion calculation; line expansion in rounds | `solve_loop` hook; `backend/component/network/expansion/iterative_expansion.py` |
| `structure/horizon/stochastic/` | scenario overrides, collapse to the representative scenario, duals divided by the probability, `GlobalConstraint.mu` recovery | `set_scenarios` / `set_risk_preference` stay native |
| `demand/flexible/` | shiftable and price-elastic rewiring (DR bus + Link + Store), `demandResponse` / `priceElastic` blocks; the common format for flexible demand (`flex.py`, `flex_network.py`, `flex_windows.py` for the solve of windows and periods, `flex_calls.py` for limits on calls) and its `flexDemand` block | declared, reported build steps; the old settings are read into the common format; `rows.py` writes the `dr_*` components into the workbook as visible rows (`/api/demand-response/apply`); `routes_flex.py` lists, sets, removes and previews resources (`/api/flex-demand`) ([flexible-demand.md](./flexible-demand.md)) |
| `demand/ev/` | EV fleets at a fixed bus as energy storage, one-way smart charging or vehicle-to-grid: one `StorageUnit` `ev_<f>` (carrier `EV`) per fleet, like a BESS (chargers = `p_nom`, battery / chargers = `max_hours`, `p_min_pu` = -plugged-in share, `p_max_pu` = V2G share x plugged-in share, driving = negative `inflow`, degradation cost = `marginal_cost`); the `evFleets` block | `fleet.py` writes the row and the `storage_units-p_max_pu` / `-p_min_pu` / `-inflow` columns into the workbook (`/api/ev-fleet/apply`, MCP `apply_ev_fleets`); every required value is stated per fleet; the run only reads them back (`results.py`) |
| `component/demand/p2x/rfnbo.py`, `component/generation/plants/cofiring.py`, `component/generation/plants/startcosts.py` | RFNBO matching, co-firing blend share, hot / warm / cold start-cost tiers | `constraints` hooks of the p2x and plants modules |
| `market/fuel/` | fuel price series and VOM as time-varying marginal cost (`inputs.py`, `plan.py`), the fuel / VOM / carbon breakdown and ex-post LCOE (`report.py`); the `fuelCosts` block | `options.fuelCosts.enabled`; §5.15 |
| `backend/run/engine/emission_charges/` | `thermal_basis_factor` (carrier `co2_emissions` / efficiency: the one factor function), `carrier_emission_factors`, `primary_energy_emissions`, `emissionsBreakdown` | `results/results/analytics/assets/details.py`, `results/results/analytics/analysis/analysis.py` and `run_statistics` call these |
| `market/rules/`, `analysis/bidding/`, `analysis/contracts/`, `analysis/prices/` | market simulation (merit-order stack; auction with blocks, zones, reserve and settlement: `auction*.py`, `routes.py`, equations in [ALGORITHM.md](ALGORITHM.md#auction-clearing)), strategic bidding, merchant, bid strategy, optimal bid, PPA + explorer, price formation, LMP decomposition | study and `replace_solve` hooks |
| `structure/stages/market_clock/`, `market/companies/market_ledger/` | market simulation with companies that decide: LT, PASA, MT and ST, each off, simulated or optimised (`optimised.py`, and its checks in `optimised_check.py`), in the order and at the intervals the user sets, checks of the answers, one SQLite file per run (`<data>/market_runs`), a process per run; the runs of several policy sets go one after the other (`in_turn.py`); settlement and statements ([ALGORITHM.md](ALGORITHM.md#market-clock)). What a tonne of CO2 costs whom (floor, paid share, free allowances) is one function for all parts, `market/policy/carbon/carbon.py` ([ALGORITHM.md](ALGORITHM.md#carbon-price-with-a-floor-and-free-allowances-market-simulation)) | none; own runs under `/api/market` |
| `market/rules/`, `market/companies/` | choosing the rules: the names the market's rules may have (`app/exchange/market_names.json`, the one list every part reads its names, choices and limits from), the rules of the connected pack with what each asks, which row holds for whom, and a choice as edits of its sheet; writes nothing | `/api/market/rules` |
| `policy/support/market_policies/` | policy sets: the instruments they may have (`market/policy/support/policy_instruments.json`, the one list every part reads instruments, units and limits from, with the one reading of `active`), which row holds for each candidate project and standing plant and why (by the one rule of `market/policy/support/policy_reach.py`, target, region and left-out names, which finance, dispatch, contracts and baselines use), whom a row reaches, how each policy applies, which go together and their yearly limits, what a block still needs, and a choice as edits of the sheet, for the screen and MCP alike; writes nothing | `/api/market/policies` |
| `policy/support/policy_choice/` | how companies choose among policies: the combinations a project may have with the finance of each, the yearly limits by cost, MW and MWh shared out by bids, priority or one share, the ppas of all applicants matched at once, and what goes on into later years ([ALGORITHM.md](ALGORITHM.md#choosing-among-policies-and-sharing-out-their-limits-market-simulation)); called by the clock around the yearly decisions. The rules are read by `market/policy/support/policy_rules.py`; `market/policy/support/policy_bids.py` puts what a project selected by its bid is paid in the place of the stated value, for the finance and the ledger | `/api/market/policies/options`; tables `policy_options`, `policy_requests`, `policy_years` of a run |
| `market/contracts/market_contracts/` | ppas between generators and consumers: the lowest price of the seller and the highest of the buyer for each pair, and who signs (`ranges`, `match`); the sheets of contracts, tariffs by hour, offers, obligations and certificates with what each column means (`sheets.json`), what is wrong in a row, and a choice as edits of the sheet; writes nothing ([ALGORITHM.md](ALGORITHM.md#ppas-and-the-rps-market-simulation)) | `/api/market/contracts` |
| `market/companies/build_limits/` | the limits on new capacity (`RAGNAROK_SimBuildLimits`) with the MW used and left of each total and what is wrong with a row, and a limit as edits of the sheet; MW left and room of a project, the queue and MW added to a line (`building.py`, `lines.py`), by the three rules of `app/expansion/rules.py`; the parts register their assets in `app/expansion/parts.py` (`backend/<part>/expansion/hooks.py`) and this folder its projects and limits (`hooks.py`), and `POST /api/expansion/room` lists the room by part (`app/expansion_view/`), without projects and limits when the market is absent; the rule of the totals is `total_limits.py`, which finance, both optimisations and the input check use ([ALGORITHM.md](ALGORITHM.md#finance-of-a-candidate-project-market-simulation)); writes nothing | `/api/market/capacity-limits` |
| `structure/stages/market_price_outlook/` | the price a yearly decision can expect where no simulated day and no stated price serves it: the chosen days (`RAGNAROK_SimOutlookDays`) of the start-up years dispatched at variable cost by `market_dispatch`, in the shape in which finance reads past days ([ALGORITHM.md](ALGORITHM.md#price-outlook-without-a-daily-market)) | part `outlook` of the clock; `/api/market/price-outlook` |
| `market/contracts/market_tariffs/` | the sheets of grid finance, tariffs that follow cost and refunds (`sheets.json`): what each column means, what is wrong in a row, what a run would miss, and a choice as edits of the sheet, by the helpers of `market_contracts`; writes nothing. Which lines are begun in a year in which the actors decide is in `market_baseline/line_answer.py`, called once by the yearly step of `market_clock/runner.py`; money and debt limits are in `project_finance` (`grid`, `debt`), payments in `market_ledger` (`grid`, `supply_tariff`, `refunds`) ([ALGORITHM.md](ALGORITHM.md#grid-finance-tariffs-that-follow-cost-and-refunds-market-simulation)) | `/api/market/tariffs` |
| `structure/stages/market_pasa/` | whether the yearly and monthly decisions of a market run can serve load, by region and month; uses the regions and cuts of `structure/stages/chain` ([ALGORITHM.md](ALGORITHM.md#market-pasa)) | none; called by the clock, table `pasa` of a run |
| `structure/stages/market_optimise/` | LT, PASA, MT and ST of a market run solved for least cost in the place of the simulated ones; calls `structure/stages/chain` and `market_baseline` ([ALGORITHM.md](ALGORITHM.md#optimised-stages-in-a-run-of-the-market)) | none; `lt`, `pasa`, `mt`, `st`, `settle` |
| `structure/stages/market_game/` | the offers of a day as a game: each set of markups is dispatched and settled, Mago searches; one SQLite file per game (`<data>/market_games`), a process per game ([ALGORITHM.md](ALGORITHM.md#the-offers-of-a-day-as-a-game-market-simulation)) | `/api/market/games` |
| `analysis/company/` | company breakdown, statement, finance, asset swap, ESS business case | study hooks |
| `analysis/reliability/` | adequacy / LOLE, outage Monte Carlo, ELCC, correlated sampling, convergence sampling | study hooks; never raise into the solve |
| `model/check/` | `checks.py` (`/api/model-check`), `diagnostics.py` (infeasibility) | `diagnose` hook |
| `component/demand/flexible/flexibility.py` | the value of flexible demand for its buyer and the system (`/api/procurement/flexibility`), on `component/demand/flexible/flex_alone.py` | reads stored runs |
| `demand/forecast/` | demand growth and snapshot retargeting (`growth.py`) | `timeseries` re-exports |
| `network/reduction/` | busmap by column, conflict-aware strategies, parallel-link merge | `cluster_model.py` in the same folder calls it |

The old paths (`backend/run/engine/results/<study>.py`, `network/{reserves,rfnbo,cofiring,custom_constraints,constraint_dsl,constraint_checks,demand_response}.py`,
`stochastic.py`, `model_check.py`, `utils/emissions.py`, `results/{emissions,diagnostics}.py`) were one-line `sys.modules` shims onto the new modules; they were
deleted in module-map step 0.3 (2026-12-22). Import the real module. Not hooks: `model/check/repairs.py` (a visible Forge action), MGA (a native `optimize_mga` path), power flow and contingency (native solves).

**Constraint kinds PyPSA expresses** are routed to native `global_constraints` rows by the `constraints` module (§8.5): carrier energy limits and the load-shed cap
(`operational_limit`), carrier capacity limits (`tech_capacity_expansion_limit`) and a bare DSL `emissions` cap (`primary_energy`), each only when the native row is
provably the same constraint; the kinds PyPSA has no type for (intensity, shares, capacity factors, multi-term lines) and the runs where the native row would differ
(rolling, pathway, stochastic) keep the declared linopy constraint. The `primary_energy` / `operational_limit` rows of the workbook sheet were always native.

### 5.15 `fuel_costs` — fuel price series as time-varying marginal cost

**Module:** `backend/market/market/fuel/`. PyPSA's `marginal_cost` is one number per unit, a fuel price is a series per carrier, and a thermal unit pays
`fuel / efficiency` per MWh of electricity. The module owns that translation, visibly: inputs are model sheets, the written values are in the run notes and the
`fuelCosts` result. Carbon is **not** in it (the carbon-pricing module adds it to the objective, §7.5) and the system marginal price is an **output**
(`buses_t.marginal_price`); nothing here writes either.

**Inputs.** `RAGNAROK_FuelPrices` (a wide temporal sheet in `timeseries.module_series_sheets()`: `snapshot` + one column per fuel carrier, currency/MWh thermal; blank = no price at
that snapshot, the unit keeps the workbook's marginal cost there and the notes say so); the carriers column `fuel_cost_thermal` (written by the fuel-price importer) acts as a
constant series for a carrier with no column in the sheet; `RAGNAROK_VariableOM` (static rows `component` Generator | Link, `name` or `carrier`, `vom` in currency/MWh of electric
output; a name row beats a carrier row; no row = 0 and the notes list the units).

**Editing the inputs** (`backend/market/market/fuel/edit.py`, routes in `market/market/fuel/routes.py`; MCP `get_fuel_inputs`, `set_fuel_price`, `set_vom`, `set_fuel_price_scenario`). `GET /api/fuel-costs/inputs` reads what the module will
see; `POST /api/fuel-costs/{price,vom,scenario-price}/{set,remove}` write one input each and re-read the result with `read_price_sheet` / `read_vom` / `read_price_scenarios`, so a row a run would refuse is a 400 here with the valid
choices. A constant goes to `carriers.fuel_cost_thermal`, a series to a column of `RAGNAROK_FuelPrices` (stored through `merge_series_sheets`, snapshots must be on the model's axis and take the `snapshots` sheet's spelling);
a constant for a carrier that already has a series is refused (the series would win silently). `unit` converts from the fuel's native unit with the fuel-price importer's factors (`tools/data/databases/fuel_prices`: gas MMBtu,
coal / biomass tonne, oil bbl) to currency/MWh_thermal. Unknown carriers, units and component names are 400s that list the valid ones.

**Run-time rule** (`build_step` hook `fuel-costs`, order 20; switch `options.fuelCosts.enabled`, default on only when the model has a price sheet, a VOM sheet or a carrier
`fuel_cost_thermal`, so a model with none is untouched):

$$ mc_{g,t} = \frac{\pi^{f}_{c,t}}{\eta_{g,t}} + v_g \quad [\text{currency}/\mathrm{MWh_{el}}] $$

ASCII: `marginal_cost[g,t] = fuel[c,t] / eta[g,t] + vom[g]`, written as `generators_t.marginal_cost` (η = `generators_t.efficiency` when present, else the static value).

**The Link convention.** PyPSA's Link `marginal_cost` is per MW of `p0`. A Link is a fuel converter when its `bus0` carrier is not an electricity carrier (`""`, `ac`, `dc`, `electricity`,
`elec`, `power`, as in the plants module); a Link on an electricity `bus0` (battery, interconnector, HVDC) is never fuel-priced.
* A priced **supplier** (any Generator on `bus0` whose carrier has a price) carries the fuel: its `marginal_cost[t] = fuel(t)` per MWh thermal (efficiency 1 when none is stated),
  and the Link gets `marginal_cost = VOM x eta` (per MWh_el: `fuel/eta + VOM`). The Link's fuel carrier is the supplier's carrier (the bus carrier decides between several; still ambiguous = left alone, reported).
  Without a `RAGNAROK_VariableOM` row such a Link keeps its own static `marginal_cost` as its VOM (`VOM = mc / eta`, source `workbook`): its fuel is on the supplier, so that value is
  non-fuel cost (the plants catalogue writes `vom x eta` there). A Generator has no such fallback, since its static value may hold fuel.
* **No supplier** on `bus0` (a free source): the fuel carrier is the carrier of `bus0` (else the Link's own), and the Link gets `marginal_cost = fuel(t) + VOM x eta`.
* Multi-output Links keep the VOM on the electric output (`bus1`, its `eta`). Storage and renewables are untouched unless a VOM row names them (then `marginal_cost = VOM`).
* Every Generator on a fuel (non-electricity) bus is a supplier; a blank `efficiency` is 1, and the run notes name the units.

**Guards (HTTP 400).** A priced Generator with an efficiency of 0, or a priced unit with an efficiency series that is blank on a modelled snapshot (in a stochastic run
also an efficiency override that leaves a scenario with none, naming the scenario); a stochastic `marginal_cost` override of a unit the module prices (see below); a malformed price, VOM or scenario row. Units with a piecewise `marginal_cost` curve, or a part-load `stand_by_cost`, keep their own curve and are listed in the notes. Every overridden
unit is listed with its old -> new mean marginal cost.

**Results** (`study` hook `fuel-costs`, key `fuelCosts`; `POST /api/fuel-costs/preview` and MCP `get_fuel_costs` give the same rows before a run). Per unit: the time-mean and dispatch-weighted
fuel / VOM / carbon (`emission_charges.adder_frame`; a Link pays its upstream supplier's adder / eta) / other (the workbook's cost on unpriced snapshots) per MWh_el and their total, and the ex-post LCOE

$$ \mathrm{LCOE}_u = \frac{K_u + F_u + \sum_t w_t\,q_{u,t}\,(c^{fuel} + v_u + c^{CO_2} + c^{other})}{\sum_t w_t\,q_{u,t}} $$

ASCII: `LCOE = (capex + fom + sum_t w*q*(fuel + vom + carbon + other)) / sum_t w*q`, with `capex` + `fom` from `stat_metrics.fixed_cost_table` (PyPSA's `n.statistics.capex` / `.fom` over the
horizon) and `w` the objective weighting; a unit with no generation has `lcoe = null`; a supplier (MWh thermal) has none. Forge slice / temporal reduction keep the price sheet aligned (`fuel_costs.inputs.realign`).
The fuel-price importer no longer writes generator `marginal_cost` at merge time (`fragment_merge`, `mergeFragment.ts`): it only unions `fuel_cost_thermal` into the carriers.
**Fuel contracts** (`contracts.py`, `contract_solve.py`; sheet `RAGNAROK_FuelContracts`). Yearly quantity, contract price, transport and take-or-pay per fuel. Hooks: `fuel-contracts`
(constraints, order 34, before the period budgets), `fuel-contract-costs` (post_solve, 42), `fuel-contracts` (study). Result block `fuelContracts`, not rebuilt for an imported result, because the stored
series do not hold the split. Routes `GET /api/fuel-costs/contracts`, `POST /api/fuel-costs/contracts/set`; MCP `get_fuel_contracts`, `set_fuel_contracts`. Equations: [ALGORITHM.md](ALGORITHM.md#fuel-contracts-and-take-or-pay).

**Stochastic runs.** The module is computed AFTER the scenarios exist: the `fuel-costs` build step (order 20) does nothing in a stochastic run; `fuel-costs-stochastic` (order 95, after `stochastic-overrides`
at 90) writes `(scenario, name)` series, so scenario `S` gets `mc_S = fuel_S(t) / eta_S(t) + VOM` with `eta_S` that scenario's efficiency after its overrides (static or series) and its own workbook cost where a unit is left
alone. The deterministic path is unchanged. Scenario fuel prices, applied in this order to the base series (`RAGNAROK_FuelPrices` / `fuel_cost_thermal`):
1. `RAGNAROK_FuelPriceScenarios` rows `{scenario, carrier, snapshot (blank = all), price | multiplier}` (price replaces, then the multiplier scales; a blank base price stays blank under a multiplier). It is a second, LONG, static sheet, not a
   `scenario` column in `RAGNAROK_FuelPrices`: a key column would repeat the `snapshot` labels and put a text column among the values, which the wide-sheet contract (unique `snapshot` key, numeric columns: windowing, `merge_series_sheets`,
   Forge realign, transforms) does not allow. Rows are ignored (with a note) in a run that is not stochastic.
2. stochastic override rows `carriers.fuel_price` (scope `name` / `carrier` = the carrier, or `all`; `multiply` | `set`), the same mechanism as every other override (`structure/horizon/stochastic/scenarios.py` skips them in `apply_scenarios`; the module reads them).
   They scale the fuel term only: neither the VOM nor the static `marginal_cost`.

An `efficiency` override is honoured. A `marginal_cost` override whose scope reaches a unit the module prices (generators or links, by name, carrier or all rows) is **refused with HTTP 400** naming the scenario and unit (guard and build): the
module writes that cost itself, so the override would scale the VOM too or be overwritten silently; the supported equivalents are the fuel-price rows above. Overrides of units the module does not touch (a wind farm) are unaffected.

*Results.* `post_solve` hook `fuel-costs-capture` (order 5, before `stochastic-collapse` at 10) reads every scenario while the network still has them (dispatch, carbon via `emission_charges.adder_frame` per scenario, PyPSA's fixed-cost
table per scenario); the study then returns `fuelCosts.units` (the representative = highest-probability scenario, named in `fuelCosts.representativeScenario`), `fuelCosts.scenarios` (`[{name, weight, units}]`) and `fuelCosts.expected`
(each per-scenario figure averaged with the scenario probabilities; a scenario in which a unit did not run contributes nothing to its LCOE and the other weights are renormalised). The preview takes `stochasticConfig` and adds
`scenarios` (each scenario's own marginal-cost series and breakdown).
Tests: `test_fuel_costs.py` (analytical SMP of a switching marginal unit, carbon once, LCOE by hand; two scenarios with weights: per-scenario SMP, VOM not scaled, efficiency override, refused `marginal_cost` override, expected values).

## 6. Result extraction

### 6.1 `run_pypsa` return value

`run_pypsa` returns a single dict with the following top-level keys.

| Key | Type | Description |
|---|---|---|
| `summary` | `list[dict]` | Six KPI cards: installed capacity, peak demand, reserve position, peak price, system emissions (tCO2e below 1 kt, else ktCO2e), transmission stress (average line loading %). |
| `dispatchSeries` | `list[dict]` | Per-snapshot carrier-aggregated dispatch (MW). Each row: `{label, timestamp, period, values: {carrier: MW}, total: MW}`. Values below 1e-6 MW are omitted. |
| `generatorDispatchSeries` | `list[dict]` | Same shape but `values` is keyed by generator name. |
| `systemPriceSeries` | `list[dict]` | Per-snapshot average nodal marginal price (currency/MWh). Each row: `{label, timestamp, period, value}`. |
| `systemEmissionsSeries` | `list[dict]` | Per-snapshot emission intensity (tCO2/h). |
| `storageSeries` | `list[dict]` | Per-snapshot aggregated storage: `{label, timestamp, period, charge: MW, discharge: MW, state: MWh}`. |
| `nodalPriceSeries` | `list[dict]` | Per-snapshot per-bus marginal prices: `{label, timestamp, values: {bus: currency/MWh}}`. |
| `carrierMix` | `list[dict]` | Energy by carrier: `{label, value: MWh, color}`, sorted descending. |
| `costBreakdown` | `list[dict]` | Fuel cost, carbon cost, load-shedding cost, and (when expansion occurred) capital cost in currency, each rounded to a whole unit. The total before rounding is `runMeta.totalCost`. |
| `nodalBalance` | `list[dict]` | Average generation and load per bus (MW), sorted by load descending. |
| `lineLoading` | `list[dict]` | Peak loading percentage for lines, links, and transformers: `{label, value: %}`. |
| `expansionResults` | `list[dict]` | Extendable asset expansion details. See [Section 6.4](#64-expansionpy). |
| `meritOrder` | `list[dict]` | Supply stack sorted by marginal cost ascending. See [Section 6.5](#65-marketpy). |
| `co2Shadow` | `dict` | CO2 shadow price information. See [Section 6.5](#65-marketpy). |
| `appliedConstraints` | `list[dict]` | Custom and global constraints active during the solve. |
| `fuelCosts` | `dict \| null` | The fuel-costs module's per-unit fuel / VOM / carbon breakdown and ex-post LCOE (`null` without inputs). See [Section 5.15](#515-fuel_costs--fuel-price-series-as-time-varying-marginal-cost). |
| `emissionsBreakdown` | `dict` | Per-generator and per-carrier emission totals. See [Section 6.3](#63-emissionspy). |
| `narrative` | `list[str]` | Human-readable notes accumulated throughout build and extraction. |
| `runMeta` | `dict` | `totalCost` (unrounded sum of the `costBreakdown` terms), `snapshotCount`, `snapshotWeight`, `modeledHours`, `storeWeight`, `planningMode`, `investmentPeriods`; nested `rolling` dict when rolling is enabled. |
| `pathway` | `dict \| None` | `enabled`, `periods`, `selectedPeriod`, `snapshotMappingMode`, `summaries`. Present only when pathway is enabled. |
| `rolling` | `dict \| None` | `enabled`, `horizonSnapshots`, `overlapSnapshots`, `stepSnapshots`, `windowCount`, `windows`. Present only when rolling is enabled. |
| `stochastic` | `dict \| None` | `enabled`, `representativeScenario`, `scenarios`. Present only when stochastic is enabled. |
| `securityConstrained` | `dict \| None` | `enabled`, `branchCount`. Present only when SCLOPF is enabled. |
| `outputs` | `dict` | Full PyPSA-native output dataset: `{static: {...}, series: {...}}`. See [Section 6.7](#67-full_outputspy). |

**Cost breakdown accounting.** Fuel cost is `n.statistics.opex(cost_types=["marginal_cost"])` per generator (investment-period weighted),
load shedding is the `load_shedding_` generators' share of it, and carbon cost is the carbon-pricing module's objective term evaluated at the
solution (§7.5). `Fuel + Carbon + Load shedding (+ start-up, stand-by, other components, capital)` sums to the objective.

**Line loading.** `lineLoading` covers `network.lines`, `network.links`, and
`network.transformers`. It is only populated for components with non-empty
`_t.p0` frames.

### 6.2 `dispatch.py`

| Function | Returns | Description |
|---|---|---|
| `dispatch_by_carrier(generator_dispatch_frame, generators)` | `dict[str, pd.Series]` | Groups generator dispatch by carrier. Clips at 0 (no negative generation in the mix). |
| `build_dispatch_series(network, by_carrier, load_dispatch, generator_dispatch_frame)` | `(dispatch_series, generator_dispatch_series)` | Builds two per-snapshot dispatch series. |
| `build_price_emissions_series(network, by_carrier, price_series, emissions_factors)` | `(system_price, system_emissions)` | System price from `buses_t.marginal_price.mean(axis=1)`; emissions as Σ(carrier dispatch × emission factor) over non-shedding generators. |
| `build_storage_series(network)` | `list[dict]` | Aggregated storage charge/discharge/state-of-charge. Returns zero-filled rows when no storage units are present. |

### 6.3 `emissions.py`

**`build_emissions_breakdown(network, emissions_factors) -> dict`**

Generators with names starting `load_shedding_` are excluded.

```python
{
    "byGenerator": [
        {
            "name": str,
            "carrier": str,
            "bus": str,
            "energy_mwh": float,       # weighted dispatch over modelled period
            "emissions_tco2": float,
            "intensity_kg_mwh": float  # constant per carrier
        }, ...  # sorted by emissions_tco2 descending
    ],
    "byCarrier": [
        {
            "carrier": str,
            "energy_mwh": float,
            "emissions_tco2": float,
            "intensity_kg_mwh": float  # weighted average by actual dispatch
        }, ...  # sorted by energy_mwh descending
    ]
}
```

Returns `{"byGenerator": [], "byCarrier": []}` when `generators_t.p` is empty.

### 6.4 `expansion.py`

**`build_expansion_results(network) -> list[dict]`**

Returns extendable assets across Generators, StorageUnits, Stores, Links, and
Lines. Each dict:

| Key | Description |
|---|---|
| `name` | Component name |
| `component` | `"Generator"`, `"StorageUnit"`, `"Store"`, `"Link"`, or `"Line"` |
| `carrier` | Carrier string |
| `bus` | Bus name (`bus0` for Lines/Links) |
| `p_nom_mw` | Workbook installed/fixed capacity (MW; MWh for Stores; MVA for Lines) |
| `p_nom_opt_mw` | Optimised capacity from PyPSA (`p_nom_opt` or `e_nom_opt`) |
| `delta_mw` | `p_nom_opt - p_nom` (positive = new build) |
| `capital_cost` | PyPSA's periodised cost per unit for the modelled horizon (`c.capital_cost`: `capital_cost`, or `overnight_cost x annuity x n.nyears`) |
| `capex_horizon` | `n.statistics.capex` over the horizon (installed + expanded; no fom) |
| `capex_annual` | `capex_horizon / n.nyears`: the same cost PER YEAR (display basis; the only conversion) |
| `capex_expanded` / `capex_installed` | `n.statistics.expanded_capex` (new build) / `installed_capex` (already built, sunk) |
| `overnight_total`, `fom_total`, `nyears` | `n.statistics.overnight_cost`, `n.statistics.fom`, `n.nyears` |
| `unit` | `"MWh"` for Stores, `"MVA"` for Lines; absent otherwise |

### 6.5 `market.py`

**`build_merit_order(network) -> list[dict]`**

Returns the supply stack sorted by `marginal_cost` ascending. Excludes
`load_shedding_*` and `system_bess` generators. For extendable generators uses
`p_nom_opt` as block width. Generators with zero or negative capacity are
omitted.

Each dict: `name`, `carrier`, `bus`, `marginal_cost` (rounded to 2 dp),
`p_nom` (MW), `cumulative_mw` (left edge on the supply curve), `color` (hex).

**`build_co2_shadow(network, carbon_price, currency) -> dict`**

Checks two sources in priority order:
1. PyPSA `GlobalConstraints` — matched by `carrier_attribute == "co2_emissions"` or index name containing `"co2"`.
2. Custom linopy constraints — matched by name pattern `cc_<i>_co2_cap`.

Returns:

```python
{
    "found": bool,
    "constraint_name": str | None,
    "shadow_price": float,       # currency/tCO2 (absolute dual value)
    "explicit_price": float,     # scenario carbonPrice
    "cap_value": float | None,   # RHS of the constraint
    "cap_unit": str,             # "ktCO2e" (global) or "kg CO2e/MWh" (custom)
    "status": "binding" | "slack" | "none",
    "note": str
}
```

**`build_applied_constraints(network) -> list[dict]`**

Returns custom and global constraints registered on the solved network: the declared linopy constraints (`cc_*`, `dsl_*` / `spec_*`, plugins) with their dual, and the
custom / DSL constraints routed to native rows (§8.5, same `cc_` / `spec_` / `dsl_` name, `native: true`) with `shadowPrice` = `global_constraints.mu`. A routed
constraint is listed once, with the same `shadowPrice` sign and unit it had as a linopy row.

### 6.6 `summaries.py`

| Function | Returns | Description |
|---|---|---|
| `_rolling_window_summaries(snapshots, horizon, overlap)` | `list[dict]` | Boundary metadata for each rolling-horizon window: `index`, `solvedStart/End`, `acceptedStart/End`, `solvedCount`, `acceptedCount`, `periods`. |
| `_pathway_period_summaries(network, dispatch_frame, load_dispatch, price_series, emissions_factors)` | `list[dict]` | Per-investment-period KPIs: `period`, `snapshotCount`, `modeledHours`, `totalDispatch`, `totalEmissions`, `averagePrice`, `peakLoad`, `objectiveWeight`, `yearsWeight`. Returns `[]` when the snapshot index is not a `MultiIndex`. |

### 6.7 `full_outputs.py`

**`build_full_outputs(network) -> dict`**

Walks every component in the schema and extracts all output attributes.

```python
{
    "static": {
        "<list_name>": {
            "<component_name>": {"<attr>": value, ...},
            ...
        },
        ...
    },
    "series": {
        "<list_name>-<attr>": [
            {"snapshot": "2024-01-01T00:00:00", "<component_name>": value, ...},
            ...
        ],
        ...
    }
}
```

Only attributes with `status="output"` in the runtime schema (`backend/run/engine/pypsa_schema_builder.py`) are extracted.
`static_or_series` output attributes are recorded as series. NaN values are
omitted. Multi-investment results include a `period` key alongside `snapshot`
in each series row.

The frontend uses `outputs` as the `assetDetails` cache for per-asset drilldown
and export-project. The solve pipeline itself keeps no state between runs; the
completed bundle is persisted by the run store (`results/results/history/run_store.py`) for
History / "View result".

---

## 7. Planning modes

### 7.1 Pathway (multi-investment)

**Module:** `backend/run/engine/pathway.py`

**Data classes:**

`PathwayPeriod` — `period: int`, `objective_weight: float`, `years_weight: float`.

`PathwayConfig` — `enabled: bool`, `planning_mode: str` (`"pathway"` or
`"single_period"`), `snapshot_mapping_mode: str` (default
`"explicit_period_column"`), `periods: list[PathwayPeriod]` (sorted
ascending), `selected_period: int | None`.

**`parse_pathway_config(raw) -> PathwayConfig`**

Activated when `raw["enabled"]` is truthy or `raw["planningMode"] == "pathway"`.
Items in `raw["periods"]` with unparseable `period` values are silently skipped.
Returns a disabled config with no periods when `raw` is `None` or empty.

When pathway is enabled:
- `snapshots_index` builds a `MultiIndex` with levels `["period", "timestep"]` using the `period` column in the `snapshots` sheet.
- `_apply_pathway_config` calls `network.set_investment_periods(periods)` and sets `investment_period_weightings`.
- `network.optimize` receives `multi_investment_periods=True`.
- Snapshot windowing ignores `snapshotStart`/`snapshotCount` (pathway workbooks include all periods).

### 7.2 Rolling horizon

**Module:** `backend/run/engine/rolling.py`

**`RollingHorizonConfig`** — windows of a fixed length (`window: "hours"`, `horizonHours` / `overlapHours`, or the
older snapshot counts) or one per calendar month (`window: "month"`, `lookaheadDays`). `resolve_rolling` converts hours
to snapshots with the run's weights. **Nothing is filled in:** windows in hours need their length and overlap (0 = none), and a run, a chain or a check without them
is refused by name (`rollingConfig` in `backend/app/required_inputs/inputs.py`; `samplingConfig` the same for `mode`, `blockSize`, and `blockCount` or `gapSnapshots`).

**`optimize_windows(n, windows)`** solves both kinds in one loop: each window starts from the storage level the previous
one committed. It does what PyPSA's `optimize_with_rolling_horizon` does, with one difference: **it stops at the first
window that has no solution.** Earlier windows are kept, the run note names the window, `runMeta.rolling.windows[].status`
is `solved`, `failed` or `notSolved`, and the solve condition is `warning` (Strict acceptance rejects it). When the first
window fails the run is an error.

Refused with a 400 (nothing is switched off silently): capacity expansion, cyclic storage (step *Make non-cyclic for
rolling*), and `maintainable` units, which PyPSA would put into maintenance once per window (step *Relax maintenance*).
CO2 caps, `e_sum` limits and period budgets are tracked over the windows (`market/policy/limits/period_budgets.py`).

**End of the run.** `terminalSoc` (default off) asks the last window to end with the starting storage level, at a
penalty for every MWh short. The automatic penalty is `min(2 x dearest real cost, 0.9 x discharge efficiency x VOLL)`:
above the cost of refilling, below the value of lost load (`auto_terminal_penalty`).

Rolling cannot be combined with stochastic or SCLOPF.

### 7.3 Stochastic

**Module:** `backend/structure/horizon/stochastic/scenarios.py` (hooks in `structure/horizon/stochastic/hooks.py`)

**Data classes (all frozen):**

`ScenarioOverride` — `sheet`, `attribute`, `scope_type` (`"all"` | `"name"` |
`"carrier"`), `scope_value`, `operation` (`"multiply"` | `"set"`), `value`.

`StochasticScenario` — `name`, `weight` (a probability), `overrides`.

`StochasticConfig` — `enabled`, `scenarios`.

**`parse_stochastic_config(raw) -> StochasticConfig`**

Activated when `raw["enabled"]` is truthy and at least two valid scenarios are
present (a single scenario is a deterministic solve). Weights must sum to 1 (PyPSA's
`set_scenarios` requirement): otherwise HTTP 400 naming the sum and the normalised values;
nothing is rescaled. Scenarios with empty names or non-positive weights are skipped.

**`apply_scenarios(network, config)`**

Calls `network.set_scenarios({name: weight})` to expand all static and dynamic
frames to a `(scenario, name)` MultiIndex, then applies per-scenario overrides
via `_apply_advanced_override`. Must run after all deterministic setup so the
scenario dimension broadcasts over final values. An override with sheet `carriers` and attribute `fuel_price` is not a PyPSA
attribute: it is skipped here and read by the fuel-costs module (§5.15), which scales the FUEL term of a carrier's price
(not the VOM). Fuel price x 2 for gas is therefore `{sheet: carriers, attribute: fuel_price, scope: name, scope_value: gas,
op: multiply, value: 2}`; the same on `generators.marginal_cost` would scale the VOM too and is refused (HTTP 400) for a unit
the fuel-costs module prices.

**`per_scenario_summaries(network, config, emissions_factors, currency_symbol)`**

Reads `n.statistics` (``opex``, ``supply``; the ``scenario`` level is kept) plus the carbon-pricing
module's per-scenario term and returns: `totalEnergyMwh`, `totalEmissionsTco2`, `totalOperatingCost`
(every component's opex + carbon; and formatted variant), `loadShedEnergyMwh`, `name`, `weight`,
`overrideCount`.

**`collapse_to_representative_scenario(network, config) -> str`**

Selects the highest-weight scenario, reduces all static frames from
`(scenario, name)` MultiIndex to `name`, and slices all dynamic frame column
MultiIndexes to the representative scenario. Returns the representative
scenario name.

Stochastic cannot be combined with rolling horizon or SCLOPF.

**CVaR (`options.riskPreference`).** `{alpha, omega}` with `0 < alpha < 1` and
`0 <= omega <= 1` calls `network.set_risk_preference(alpha, omega)`
(`backend/run/engine/optimise_options.py`). It needs an enabled `stochasticConfig`, otherwise
the run is refused with HTTP 400. The GUI has no control for it. Use the API or the MCP
`submit_solve` options.

**Scenario-invariant attributes.** `is_scenario_invariant(attribute)` in `backend/structure/horizon/stochastic/scenarios.py`
checks PyPSA's own `RE_INVARIANT_ATTRS`. An override on one of these attributes (for example
`p_nom_set` or `carrier`) is refused with HTTP 400 naming the scenario and the attribute.
PyPSA would raise a `ConsistencyError` at solve time, so the check runs first.

### 7.4 Security-constrained (SCLOPF)

Enabled via `options["securityConstrainedConfig"]["enabled"] = true`.

`run_pypsa` calls `network.optimize.optimize_security_constrained(...)`. This
enforces N-1 security for every passive branch (lines and transformers), or only the
`securityConstrainedConfig.branchOutages` subset when it is given (for example `'L1'` or
`'Transformer:T1'`). PyPSA adds line-loading constraints for every outage in that set.

SCLOPF cannot be combined with rolling horizon or stochastic mode. Pathway is allowed:
PyPSA 1.4 adds the N-1 constraints per investment period.

The `securityConstrained` key in the result dict reports `enabled: true` and
`branchCount` (lines + transformers).

### 7.5 Carbon price

**Code:** `backend/run/engine/emission_charges/` (`price.py`, `term.py`); the hook and the preview are the module `backend/market/policy/carbon/carbon_pricing/`. PyPSA has no native carbon price (its CO2 instrument is the
`primary_energy` GlobalConstraint), so the module sends one: the price is **one extra term of the objective**, added by
`extra_functionality` (`emission_charges.extra_functionality`, called first inside `run_pypsa`'s closure and by every study that
solves a copy). `marginal_cost` stays what the workbook states, so `n.statistics.opex` is the fuel cost.

$$ \min \; \ldots + \sum_t w_t\,\omega_{p(t)}\,\pi_t \sum_g \frac{e_{c(g)}}{\eta_{g,t}}\,p_{g,t} $$

ASCII: objective += sum_t w[t] * omega[period(t)] * price[t] * sum_g co2[carrier g] / eta[g,t] * p[g,t].
$w_t$ objective snapshot weighting (h), $\omega_p$ period objective weighting, $\pi_t$ price (currency/tCO2; a schedule supersedes the
scalar; pathway: the period label is the year), $e_c$ carrier `co2_emissions` (tCO2/MWh fuel), $\eta_{g,t}$ the generator's own
(static or time-varying) efficiency, $p$ MW. Stochastic runs weight it by the scenario probabilities. Links that convert a fuel bus
carry no emissions: the fuel generator does, at η = 1 (as `primary_energy`). The LP is identical to the old marginal-cost adder
(objectives equal to 1e-9 on the module 8 / 16 cases, schedules, time-varying η, rolling, stochastic, MGA).

* `CarbonPriceConfig`, `parse_carbon_price_config`, `config_from_run(scenario, options)`, `price_series(config, snapshots)`.
* `set_plan` / `plan_of`: the price a built network carries (`network.meta["ragnarok_carbon_price"]`).
* `adder_frame(network)`: currency/MWh per emitting generator and snapshot; `effective_marginal_cost`, `add_adder`: what merit order,
  finance, merchant, bidding and the market simulation price a MWh at (marginal cost + adder).
* `carbon_cost_by_generator(network)` / `carbon_cost`: the term evaluated at the solution. **Results:** fuel cost = `n.statistics.opex(marginal_cost)`
  (`stat_metrics.generator_operating_cost`), carbon cost = the term. The cost breakdown, company statement (with each generator's own η_t: the old
  static-η back-out was wrong when η varies), generator economics, KPIs and finance read these; no back-out arithmetic remains.
* `write_marginal_cost_adder(copy)`: the module's second form, ONLY on scratch copies of studies that rewrite marginal costs or build the model
  through a PyPSA entry point with no hook (MGA, strategic bidding / optimal bid). Merchant and asset swap pass the hook.
* Run options `options.carbonPricing.enabled` (default true). Refused (400): a price with CVaR (the tail constraints cannot see the term) and a
  price with a piecewise `marginal_cost` curve combined with MGA / bidding. A varying schedule with a piecewise curve now works (the term does not depend on the curve).
* MCP: `get_carbon_price` (read-only), `set_carbon_price` (writes the scenario preset). Route `POST /api/carbon-price/preview`.

* Other pollutants (`backend/run/engine/emission_charges/pollutants.py`; `limits.py` and `report.py` in `policy/carbon/emissions/`) use the same term: `charge_frame` = carbon + priced pollutants + abatement cost.
  Their yearly limits are period budgets. The build step runs first (order 5), because it lowers the efficiency that CO2 and the fuel costs read. Result block
  `pollutants`; routes `GET /api/pollutants`, `POST /api/pollutants/preview`, `POST /api/pollutants/set`; MCP `get_pollutants`, `set_pollutants`. Equations:
  [ALGORITHM.md](ALGORITHM.md#pollutants-sox-nox-dust).

Anyone solving `build_network`'s output with a bare `n.optimize()` gets no carbon term: pass `extra_functionality=emission_charges.extra_functionality`.

---

### 7.6 Other PyPSA 1.4 solve options

These are run-option keys (see `GET /api/run-options` for types, defaults and units). The
readers are the functions that consume them.

| Option | Effect | Reader |
|---|---|---|
| `solverName`, `solverOptions` | Installed linopy solver, or `tz-highs`; raw solver options merged last | `optimise_options.py` (`parse_optimise_options`), `tz_highs.py` |
| `crossover` | `on` (default), `off` or `auto` -> HiGHS `run_crossover` = `on` / `off` / `choose`, for interior point (`ipm`, `hipo`). `solverOptions.run_crossover` wins. `off` and `auto` add a run note | `optimise_options.py` (`highs_run_crossover`, `crossover_note`) |
| `transmissionLosses` | Line and link losses by secants or tangents. The secants may ask for more than the true loss; a line keeps its full rating all the same | `optimise_options.py` |
| `linearizedUnitCommitment` | Relaxes committable binaries to an LP | `optimise_options.py` |
| `committableBigM` | Big-M for committable and extendable units | `optimise_options.py` |
| `cycleBasisMethod` | Cycle basis for Kirchhoff voltage law (`bfs-refined`, `paton`) | `optimise_options.py` |
| `computeInfeasibilities` | On an infeasible solve, appends the IIS for solvers that provide one | `optimise_options.py` |
| `fixedLimitsAsBounds` | Off by default. Dispatch limits of fixed capacity go to HiGHS as variable bounds instead of two rows per unit and hour; `mu_lower` / `mu_upper` are read back from the reduced costs. Peak memory of a full-year solve 19.2 -> 10.7 GB, same speed. Single LP solve only (ignored with rolling, pathway, stochastic, SCLOPF, two-stage, iterative expansion, integer variables) | `fixed_limits.py` |
| `riskPreference` | CVaR for stochastic mode ([§7.3](#73-stochastic)) | `optimise_options.py` |
| `iterativeExpansion` | Iterative transmission expansion (`optimize_transmission_expansion_iteratively`) | `iterative_expansion.py` (`run_iterative_expansion`) |
| `twoStage` | Sizes capacities on the LP relaxation, fixes them, then re-solves the dispatch | `optimise_extras.py` (`run_two_stage`) |
| `nonLinearPowerFlowAfterOptimise` | AC power flow on a copy of the solved dispatch; result in `acFeasibility` | `ac_feasibility.py` (`run_ac_feasibility`) |
| `powerFlowConfig` | Power-flow study (`lpf` or `pf`) instead of an LP | `component/network/security/power_flow.py` |

Network-analysis outputs (PTDF, BODF, cycles, incidence) need no solve. They are served by
`POST /api/analysis/network` and the MCP `network_analysis` tool.

## 8. Constraints

All constraint code runs inside the `extra_functionality` closure in
`run_pypsa`, after the linopy model is assembled and before the solve. The
`ModelContext` dataclass (built once per solve by `build_model_context`) holds
the shared linopy variables and weights that both the structured and DSL paths
use.

**`ModelContext`** fields:

| Field | Description |
|---|---|
| `network` | The `pypsa.Network` being solved |
| `gen_p` | `n.model["Generator-p"]` — the dispatch variable |
| `dim` | Generator dimension name in the linopy variable |
| `weights` | `n.snapshot_weightings["generators"]` |
| `supply_gens` | Generator names that are not shedding generators (`app/utils/shedding.py`, by carrier) |
| `shed_gens` | Generator names of the shedding carrier (legacy `load_shedding_` names included) |
| `modeled_hours` | `float(weights.sum())` |
| `cap_var` | `n.model["Generator-p_nom"]` if extendable generators are present, else `None` |
| `cap_dim` | Dimension name of `cap_var`, or `None` |
| `emissions_factors` | `{carrier: tCO2/MWh}` |

### 8.1 `apply_custom_constraints` — structured metrics

Reads `scenario["constraints"]` — a list of dicts, each with `enabled`,
`metric`, `value`, `carrier`, `label`. Only dicts with `enabled: true` are
processed. Each constraint failure is caught and recorded as a note; the solve
continues.

Constraint names in the linopy model follow the pattern `cc_<i>_<metric>`.

Supported metrics:

| `metric` | Constraint | Notes |
|---|---|---|
| `co2_cap` | Σ(ef·dispatch) <= value·Σ(dispatch) | `value` in tCO2/MWh. Sums over all non-shedding generators. |
| `max_load_shed` | Σ(load-shedding dispatch) <= value | `value` in MWh. Requires `enableLoadShedding`. |
| `carrier_max_gen` | Σ(carrier dispatch) <= value | `value` in MWh. |
| `carrier_min_gen` | Σ(carrier dispatch) >= value | `value` in MWh. |
| `carrier_max_share` | Σ(carrier) - (value/100)·Σ(all supply) <= 0 | `value` in %. |
| `carrier_min_share` | Σ(carrier) - (value/100)·Σ(all supply) >= 0 | `value` in %. |
| `carrier_max_cf` | Σ(carrier dispatch) <= (value/100)·capacity·hours | Handles extendable capacity via `Generator-p_nom` linopy variable. |
| `carrier_min_cf` | Σ(carrier dispatch) >= (value/100)·capacity·hours | Same capacity handling as max. |

### 8.5 Native routing (`market/policy/constraints/native_routing.py`)

`_prepare` of the constraints hook (once per run, on the built network, before the solve) reduces every enabled structured constraint, `constraintSpecs` entry or DSL
line (same precedence as the linopy path) to `atom(carrier) <sense> K` (one atom, any coefficient, constants on either side) and writes it as
`n.add("GlobalConstraint", <linopy name>, ...)` when PyPSA's row is the same constraint. The linopy path then skips that index (`n.meta["ragnarok_native_constraints"]`
lists the routed rows). The run notes say `... added as native GlobalConstraint 'cc_0_carrier_max_gen' (operational_limit, carrier_attribute=gas, <= 300 MWh)`; the rows
are written at solve time to the network, not to the workbook (the constraint belongs to the scenario, not to the model).

| User constraint | Native row | Same constraint when |
|---|---|---|
| `carrier_max_gen` / `carrier_min_gen`, DSL `gen(C) <op> K` | `operational_limit`, `carrier_attribute = C`, `constant = K` (MWh, `generators` weighting) | the constraint's generators are all generators of carrier C (all active) and no non-cyclic storage unit or store has carrier C (PyPSA adds their net depletion) |
| `max_load_shed`, DSL `load_shed <op> K` | `operational_limit` on the shedding carrier | the shedding generators are all generators of that carrier (same storage rule) |
| `carrier_max_cap` / `carrier_min_cap`, DSL `cap(C) <op> K` | `tech_capacity_expansion_limit`, `constant = K` minus the fixed `p_nom` of C (PyPSA sums only extendable capacity) | at least one generator of C is extendable and no extendable line, link, transformer, store or storage unit has carrier C |
| DSL `emissions <op> K` (bare) | `primary_energy` on `co2_emissions` | same emitting generators (none negative, no emitting shedding generator), static efficiency above the floor and no efficiency time series or piecewise curve, no non-cyclic storage of an emitting carrier |

Required of every routed row: a single-period, single-scenario, non-rolling run. PyPSA multiplies `primary_energy` / `operational_limit` by the investment-period
`years`, refuses `tech_capacity_expansion_limit` with scenarios, and applies one constant to every rolling window; the linopy rows have none of those, so the exact
form there is the linopy row. Not routable: `co2_cap` (intensity), `*_share`, `*_cf`, `*_cap_share`, DSL lines with several atoms or carriers, a column selector,
`gen` / `cap` over all supply, `emissions(C)`. Routing is conservative: any doubt keeps the linopy path, so no feasible set changes.

**Dual mapping.** `n.global_constraints.mu` is the linopy dual of the same row: identical sign (minimisation: a `<=` row that binds has a negative dual, a `>=` row a
positive one) and unit (currency per MWh, per MW, per tCO2), no scaling in a single-period run; PyPSA's own period weighting would enter only in the pathway runs that are
not routed. `build_applied_constraints` reads `mu` for routed rows and the linopy dual for the others, so `shadowPrice` is unchanged. One visible difference: a routed
`emissions` cap is a CO2 `GlobalConstraint`, so `co2Shadow` (which looks at global constraints first) now reports it (in kt, as for any CO2 budget); before it reported
only `co2_cap` intensity rows. Test: `test_native_constraint_routing.py` (each routed kind solved both ways: equal objective and equal dual, to 1e-9).

### 8.6 Per-snapshot carrier output cap (`market/policy/limits/carrier_output_cap.py`)

The same module reads `RAGNAROK_CarrierOutputFloor`, the same shape with a lower bound (sum >= floor, linopy name
`carrier_output_floor_<column>`, dual source `carrier_output_floor`). In either sheet a column is a carrier name or a
selector `column=value` joined by `&` (alternatives by `|`), e.g. `fuel=lng`, `fuel=coal&region=north`; the column is read
on the generator's own row, else on its bus (`model_frames`, `group_members`). A floor above what the group can give makes
the LP infeasible.

Sheet `RAGNAROK_CarrierOutputCap`: a wide **temporal** sheet, first column `snapshot` (the labels of the `snapshots` sheet), then one column per carrier
name, values in **MW**; a blank cell is no cap at that hour. For every snapshot `t` and carrier `c` with a cap, the fleet's summed dispatch is bounded
(power, not energy: no weighting):

$$\sum_{g:\,\mathrm{carrier}(g)=c} p_{g,t} \le \bar P_{c,t}$$

ASCII: `sum(Generator-p[g, t] for g with carrier c) <= cap[c, t]`. It is a **fleet** bound, not a per-unit `p_max_pu`: the units share it by merit order.

* **linopy name** `carrier_output_cap_<carrier>`, one constraint per carrier over its capped snapshots (blank hours are masked out). Its duals are in
  `appliedConstraints` as `{name, source: "carrier_output_cap", shadowPrice, bindingHours}` (`shadowPrice` = largest-magnitude hourly dual, `bindingHours` =
  hours with a nonzero dual).
* **Run paths.** Hooks `carrier-output-cap-guard` (`guard`) and `carrier-output-cap` (`constraints`, order 35). Supported: single-period optimise
  (including security-constrained) and rolling horizon (the hook runs once per window and reads the sheet at that window's snapshots; nothing is
  apportioned). **Refused with HTTP 400** when the sheet holds a cap: multi-investment-period pathway, stochastic, power-flow and contingency modes.
  A non-numeric or negative cell, a duplicate or missing `snapshot` label is a 400 as well (a mis-read cap must not loosen the study).
* **Alignment.** Cells are matched to the run's snapshots by label (after the snapshot window / sampling), so a window or a sampled run uses its own rows.
  Registered as a series sheet by name in `timeseries.module_series_sheets()` (the session / run stores, the frontend `isSeriesSheet`): kind `series`,
  windowed reads, retarget. Forge slice / merge keep the rows still on the axis; a temporal reduction (resample / downsample / segment) writes the
  block-mean cap of the original hours each kept snapshot stands for, and leaves a block with any blank hour uncapped (`carrier_output_cap.realign`).
* **Model check** warns `carrier_cap_no_generators` (a capped carrier no generator carries) and `carrier_cap_off_axis` (a snapshot label not in `snapshots`).
* **Delivery by a backend plugin.** A `contribute` hook returning `{"sheets": {"RAGNAROK_CarrierOutputCap": rows}}` is stored as a series sheet
  (`plugins/routes_plugins.py::contribute_plugin` sends registered series sheets through `model_store.merge_series_sheets`; `merge_static_model` leaves series alone).

Tests: `backend/tests/market/policy/test_carrier_output_cap.py` (analytical, parity with a hand-written `extra_functionality` at rtol 1e-9, rolling window count, refused
modes, Forge alignment, model check, plugin delivery then a run).

#### Period budgets (`RAGNAROK_PeriodBudgets`, `market/policy/limits/period_budgets.py`)

Energy or emission limits over a period - a month (`period = YYYY-MM`), a year (`YYYY`) or any `start`/`end` range - on a carrier, a list of
generators, or (emissions) every generator; sense `<=`, `>=` or `==`; the value is the period TOTAL (MWh or tCO2). The column contract and the
rule are in the module docstring; [project-file.md](./project-file.md) §3 lists the columns for people filling the sheet.

* **Single solve:** the exact constraint $\sum_{t\in P} w_t \sum_g a_g p_{g,t} \lessgtr B$ ($a_g$ = 1 for energy, $e_{c(g)}/\eta_g$ for emissions).
* **Rolling horizon:** each window gets what is LEFT of the period's budget in proportion to the period hours it sees,
  $B_W = (B - U_W)\,H_{P\cap W}/H_{P,\,t\ge t_0(W)}$, where $U_W$ is what the committed earlier windows used. What a window under-spends
  carries over; the run never overspends; a period inside one window (monthly windows, monthly budgets) is exact.
* **Whole-run limits under rolling** (`carry_whole_run_limits`, called before the rolling check): a `primary_energy` CO2 GlobalConstraint (when
  no storage / store / link carries an emitting carrier), an `operational_limit` on a generator-only carrier and a generator's finite
  `e_sum_max` / `e_sum_min` become whole-run budgets under the same rule and are removed from the PyPSA tables (said in the run notes). Other
  global constraints and capacity expansion are still refused under rolling.
* **Custom constraints under rolling**: `carrier_max_gen`, `carrier_min_gen` and `max_load_shed` become whole-run budgets too
  (`period_budgets.track_energy_totals`, called by `market/policy/limits/hooks.py`). Lines of the constraint language (DSL, `constraintSpecs`) keep a flat share per
  window without carry-over, so the same limit can end lower there: 1150 MWh of coal in three windows gave 1150 as `carrier_max_gen` and 1110 as
  `gen(coal) <= 1150` (`test_limits_over_a_period.py`).
* **Shared rules** (`backend/app/utils/shares.py`): `annual_to_run` (yearly amount x hours / 8760), `window_share` (share of what is left) and `use_on` (use so far),
  taken by the period budgets, the annual budgets (their `year_hours` column states the hours of a year: a number, or `calendar`; blank = 8760), the pollutant limits, the fuel contracts and the market simulation.
* **With a plan** (`RAGNAROK_ChainPaths`): the window follows the plan instead of the hour share
  ([optimisation-chain.md](./optimisation-chain.md) §1.6, `backend/run/engine/plan_paths.py`). Storage plans are added by
  `backend/structure/stages/chain/hooks.py`.
* **Chain over investment periods**: LT applies the rows, and each single year gets its part (`market/policy/limits/investment_periods.py`, [optimisation-chain.md](./optimisation-chain.md) step d).
* **Investment periods and scenarios**: in a pathway run a row holds in each investment period whose hours it covers; in a stochastic run it holds in every scenario.
* **Refused** (400): power-flow and contingency (neither has the rows of a dispatch to limit); a row that cannot be read.
* **Cost of the build:** a year of daily budgets is thousands of rows. Each row holds only the snapshots of its period (`_budget_row`), is frozen to
  linopy's sparse form, and the run's index is read once per solve (`_Window`). Written over the whole year per row, 3,423 budgets took 243 s of a
  270 s full-year build; now 17 s. The LP is the same, and every budget keeps its own name and dual in `appliedConstraints`.

Tests: `backend/tests/market/policy/test_period_budgets.py` (hand-worked objective 5,264,000; aligned, misaligned and overlapping windows equal the single solve;
CO2 cap and `e_sum` tracked under rolling; emissions by month; malformed rows; the sparse rows equal the documented equation, in the LP and in the solution).

### 8.2 `apply_constraint_specs` — JSON spec wire format

Reads `scenario["constraintSpecs"]` — the canonical wire format the frontend
sends. DSL text in the same run is applied too; a line that a spec already states is applied once.

Each spec dict:

```python
{
    "id": str,       # used as the constraint name in the narrative
    "sense": "<="|">="|"==",
    "lhs": [{"coef": float, "kind": str, "carrier": str|None}, ...],
    "rhs": [{"coef": float, "kind": str, "carrier": str|None}, ...]
}
```

Valid `kind` values: `gen`, `cap`, `cf`, `emissions`, `load_shed`, `of`, `const`. `of` is a variable or input of any component
(`component`, `attribute`); `where` is a list of `{column, values}` that must all hold.

Constraint names in the linopy model: `spec_<i>` (1-based).

Bad specs are skipped with a note; the solve continues.

### 8.3 `apply_dsl_constraints` — free-text DSL

Parses the text line by line;
`#` starts a comment; blank lines are ignored. Bad lines fail the solve (HTTP 400).

**Which DSL a run uses (precedence).** At submit time (`_resolve_payload_model`,
`backend/run/queue/options/guards.py`): `scenario.constraintSpecs` when the key is present (even
`[]`), else `scenario.customDsl` when present (even `""`), else the text of the model's
`RAGNAROK_CustomDSL` sheet (first row, column `text`), which is copied into
`scenario.customDsl` so the queued snapshot carries it. The browser always sends
`constraintSpecs`, so its runs are unchanged; MCP and plugin-`contribute` DSL written to
the sheet now applies without a browser re-parse.

**Pre-run guards** (`run_guards.run_input_problems`, called from `_refuse_invalid_model`
and `/api/validate`; ported from the browser's run handler): an empty or inverted snapshot
window (`snapshotCount` wins, else `snapshotEnd - snapshotStart`), DSL text that does not
parse, and an enabled `carrier_*` constraint whose carrier no generator uses. Each refuses
the run with HTTP 400 and a sentence naming what to fix. The same call asks every module in
use (`module_hooks.guard_refusals`). All reasons are said at once, after the errors of the
model: a value that one module lacks does not hide what another lacks. A run, a dry run,
`/api/validate` and the MCP tools `submit_solve` and `validate_model` give the same text.

**Names.** A name that a block of `options` or `scenario` does not have is refused, in nested blocks and in the rows of lists too, and also where the
block is switched off: `reserveConfig.products[0] has no field fracton. Its fields: ...` (`unknown_names` in `backend/app/required_inputs/choices.py`).
The names are the paths of the run-options reference, so a new field is documented there (`reference.py` or `register_options`) before it can be sent. A
block without documented fields has names of the user's own (a carrier, a unit, `solverOptions`, `modelKwargs`) and is not looked into. The chain checks its
definition and `chainStage` by the same rule at submission.

**A model without any cost.** PyPSA stops when every cost is 0. `backend/run/engine/costless.py`
starts the objective at 0 instead, so that a carbon price or another charge of a module can be
the only cost, and a run with no cost at all is solved at cost 0.

**Scenario presets on the backend.** `backend/run/scenarios/presets.py` ports the
browser's preset, carbon-library and DSL-sheet logic; `/api/scenarios/*` serves it and the
MCP tools `list_scenarios`, `describe_scenario`, `submit_scenario`, `submit_scenarios` use
it. `backend/run/queue/options/reference.py` documents every run key (`/api/run-options`,
MCP `describe_run_options`). `backend/tests/fixtures/scenario_parity.json` is shared
with the frontend's `backendParity.test.ts` so the two implementations stay equal.

Constraint names in the linopy model: `dsl_<line_number>` (1-based).

### 8.4 DSL grammar reference

```
line    := linexpr ("<=" | ">=" | "==") linexpr
linexpr := term (("+" | "-") term)*
term    := [NUMBER "*"] atom
atom    := ("gen" | "cap" | "emissions") ["(" SELECTOR ")"]
         | COMPONENT "." ATTRIBUTE ["(" SELECTOR ")"]
         | "cf" "(" CARRIER ")"
         | "load_shed"
         | NUMBER
SELECTOR := CARRIER (("&" | ",") CARRIER)*               any of the carriers
          | COLUMN "=" VALUE ("|" VALUE)* ("&" COLUMN "=" VALUE ("|" VALUE)*)*   every condition holds
```

Atom semantics:

| Atom | Unit | Description |
|---|---|---|
| `gen` | MWh | Weighted total dispatch over all non-shedding generators |
| `gen(C)` | MWh | Weighted dispatch for carrier `C` only |
| `cap` | MW | Sum of installed/optimised capacity, all supply generators |
| `cap(C)` | MW | Capacity for carrier `C` (uses linopy variable for extendable) |
| `emissions` | tCO2 | Σ(ef·dispatch) over all emitting generators |
| `emissions(C)` | tCO2 | Same, restricted to carrier `C` |
| `load_shed` | MWh | Total load-shedding dispatch |
| `link.p`, `line.s`, `store.e_nom`, `load.p_set`, ... | MWh for a flow over time, else the unit of the attribute | Sum over the elements of any component: the decision where the solve has one, else the input value. `load.p_set` makes a share of demand; a link has `p` (what it takes at bus0) |
| `gen(carrier=solar & region=north)` | | Any column of the sheet, the user's own columns included |
| `cf(C)` | fraction | Capacity factor shorthand; rewrites to `gen(C) <op> k·cap(C)·hours` |
| `NUMBER` | — | Numeric literal (scientific notation supported) |

Carrier names are bare `[A-Za-z0-9_]+` tokens or `"quoted strings"` for names
containing spaces. The `cf(C)` atom is only valid as `cf(C) <op> NUMBER` or
`NUMBER <op> cf(C)`.

**Examples:**

```
# Renewable share >= 50 %
gen(Wind) + gen(Solar) >= 0.5 * gen

# CO2 intensity cap 0.1 tCO2/MWh
emissions <= 0.1 * gen

# Capacity factor of solar <= 40 %
cf(Solar) <= 0.4
```

---

## 9. Utilities

### `backend/app/utils/coerce.py`

| Function | Signature | Description |
|---|---|---|
| `number` | `(value, default=0.0) -> float` | Safe float coercion. Returns `default` for `None`, `""`, NaN, Inf. `True` → 1.0, `False` → 0.0. |
| `text` | `(value, default="") -> str` | Safe string coercion. Returns `default` for `None` or blank after strip. |

### `backend/app/utils/workbook.py`

| Function | Signature | Description |
|---|---|---|
| `workbook_rows` | `(model, sheet) -> list[dict]` | Returns `model[sheet]` or `[]` if absent. Never returns `None`. |

### `backend/app/utils/series.py`

| Function | Signature | Description |
|---|---|---|
| `safe_series` | `(frame, name) -> pd.Series` | Returns `frame[name]` or a zero-filled Series with the same index if the column is absent. |
| `weighted_sum` | `(series, weights) -> float` | Computes `(series * aligned_weights).sum()`. Reindexes weights to `series.index` with fill=1.0 to handle post-collapse index mismatches. Used for all MWh energy integrals. |

### `utils/annuity.py` (removed)

Deleted: Ragnarok no longer annuitises anything. Use `capital_recovery_factor(rate, years)` of `backend/app/discounting` (equal to `pypsa.costs.annuity`; `annuity(r, inf) = r`) wherever a module needs an annuity of its own input.

### `backend/run/engine/constants.py`

| Function | Signature | Description |
|---|---|---|
| `default_carrier_color` | `(carrier) -> str` | Deterministic hex colour from a 30-colour palette by hashing the normalised carrier name. |
| `carrier_color` | `(network, carrier) -> str` | Prefers `network.carriers["color"]` when present and non-blank, falls back to `default_carrier_color`. |
| `generator_color` | `(network, generator) -> str` | Prefers explicit `network.generators["color"]`, then delegates to `carrier_color`. |

### `backend/run/engine/pypsa_schema.py`

Schema accessors over the runtime schema. `load_pypsa_schema()` calls
`backend/run/engine/pypsa_schema_builder.build_pypsa_schema()`, which reads the installed PyPSA,
and is cached with `lru_cache(maxsize=1)`. The frontend gets the same schema from
`GET /api/config`, so a PyPSA upgrade changes both sides without code changes.
`network_import_policy.json` is the one curated file.

| Function | Returns | Description |
|---|---|---|
| `load_pypsa_schema()` | `dict` | Full schema dict |
| `load_network_import_policy()` | `dict` | Network import policy dict |
| `component_schema(sheet_name)` | `dict \| None` | Schema for one component sheet |
| `component_sheets()` | `list[str]` | All schema-defined component sheet names |
| `non_component_sheets()` | `set[str]` | Sheet names like `"snapshots"` and `"network"` that are not component tables |
| `network_runtime_import_fields()` | `list[dict]` | Fields with `enabled_for_runtime_import: true` |
| `input_static_attributes(sheet_name)` | `set[str]` | Attributes with `status="input"` and `storage` in `{"static", "static_or_series"}` |
| `input_temporal_attributes(sheet_name)` | `set[str]` | Attributes with `status="input"` and `storage` in `{"series", "static_or_series"}` |
| `output_attributes(sheet_name)` | `set[str]` | Output-only attribute names |
| `required_input_static_attributes(sheet_name)` | `set[str]` | Required input static attributes (`required: true`, not series-only) |
| `bus_reference_attributes(sheet_name)` | `list[dict]` | Input static columns named `bus`, `bus0`, `bus1`, etc., with `required` flag |

---

## 10. Configuration

### `backend/config/system_defaults.json`

Read and cached by `load_system_defaults()` in `backend/app/project_settings/config.py`
(`lru_cache(maxsize=None)`). Loaded once per process.

| Section | Key | Default | Description |
|---|---|---|---|
| `simulation` | `default_snapshot_count` | 24 | Default when not specified |
| `simulation` | `default_snapshot_weight` | 1.0 | Default hours per snapshot |
| `simulation` | `hours_in_year` | 8760.0 | Used for period-factor scaling of annual caps |
| `load_shedding` | `marginal_cost` | 2000.0 | Fallback VOLL cost (currency/MWh) |
| `load_shedding` | `carrier` | `"LoadShedding"` | Carrier assigned to VOLL generators |
| `session` | `max_chart_points_default` | 800 | Default `maxPoints` for series windows ([Section 11](#11-session-subsystem-server-side-working-model)) |
| `session` | `sheet_page_default` | 200 | Default page size for sheet reads |

The `simulation` keys reach the frontend as `simulation_defaults`
(`defaultSnapshotCount`, `defaultSnapshotWeight`) inside the
`GET /api/config` bundle (see [Section 15](#15-boot-config--apiconfig)).

### Environment overrides (`backend/.env`)

`backend/.env` (copy `backend/.env.example`) is loaded once at process start by
`backend/env_file.py` - from `backend/__init__.py`, which Python runs before any package below it,
before any setting is read. A variable already in the process environment wins.
Every `RAGNAROK_*` / `CLIMATERISK_*` variable the code reads is listed in
`.env.example` (enforced by `backend/tests/app/test_env_file.py`). `RAGNAROK_PORT`
and `RAGNAROK_PLUGINS_ENV` are read by the launcher scripts only.

### FastAPI app settings

The FastAPI app (`backend/app/main.py`) adds a CORS middleware with
`allow_origins=["*"]`. In production, scope this to the specific frontend
origin.

The app is launched by `uvicorn` (see `architecture.md`).
`GET /api/log` polling noise is suppressed at the `uvicorn.access`
INFO level and re-emitted at DEBUG via `_SuppressPollLogs`.

---

## 11. Session subsystem (server-side working model)

The backend holds the working model; the frontend is a thin terminal. A model
is imported once (`POST /api/session/model`) and thereafter the browser fetches
only what it shows — a page of static rows or a windowed, downsampled
time-series slice. The solve path consumes the session model server-side
(`_resolve_payload_model`), so no giant payload travels from the browser.

A session is keyed by `session_id` (default `"default"`; the app is single-user
on one machine today). Every store function takes `session_id` so a remote,
multi-session deployment is a configuration change, not a rewrite. Every public
reader is defensive: a missing or cleared session returns `None` rather than
raising.

### 11.1 `model_store.py` — storage facade

Files of 11.1 to 11.4 are in `backend/app/session/`.

All app code (routes, run/queue, plugins) imports `model_store`, never a
concrete store. The engine is selected once at import time from the
`RAGNAROK_STORE` environment variable:

| Value | Engine |
|---|---|
| `sqlite` (**default**, and any value other than `legacy`) | `sqlite_store` — one `project.db` per session |
| `legacy` | `session_store` — JSON + Parquet files (escape hatch while SQLite beds in) |

The public API (signatures and JSON shapes) is identical in both engines, so
the `/api/session/*` contract is unchanged either way:

| Function | Description |
|---|---|
| `save_model(session_id, model, *, filename, scenario_name)` | Persist a full model, replacing any current one. Returns the meta. Raises `ValueError` on an unsafe session id. |
| `merge_static_model(session_id, model)` | Overwrite STATIC sheets only; series untouched. Returns refreshed meta or `None`. |
| `get_meta(session_id)` | Session meta or `None`. |
| `get_sheet_page(session_id, sheet, offset, limit)` | One page of rows (static or series). |
| `get_series_window(session_id, sheet, *, start, end, columns, max_points, agg)` | Windowed + downsampled series slice. |
| `load_full_model(session_id, *, static_only)` | Reconstruct `{sheet: rows}`; `static_only=True` skips series sheets. |
| `get_app_state(session_id)` / `set_app_state(session_id, state, *, replace)` | The project's app settings `{key: value}` (every browser setting incl. the run controls; see [project-file.md](./project-file.md) §5). A `RAGNAROK_AppState` sheet in a saved model is split out into them. |
| `patch_sheet(session_id, sheet, ops)` | Apply edit ops; returns updated `{name, kind, total, columns}`. |
| `clear(session_id)` | Delete the session from disk; returns whether anything existed. |
| `has_model(session_id)` | `get_meta(...) is not None`. |
| `is_series_sheet(name, rows=None)` | True for `<component>-<attribute>` sheet names. `snapshots` is the time axis, classified static. |
| `distinct_values(session_id, sheet, column)` | Sorted distinct non-empty string values. Uses the engine's native query when available (SQLite `SELECT DISTINCT`); the facade computes it from sheet rows on the legacy store. |

**Session meta shape** (returned by `save_model` / `get_meta`; the only thing
the frontend keeps in memory):

```python
{
    "sessionId": str,
    "filename": str,
    "scenarioName": str,
    "savedAt": str,                 # UTC ISO timestamp
    "sheets": [{"name", "kind": "static"|"series", "rowCount", "columns"}, ...],
    "snapshotCount": int,
    "snapshotStart": str | None,    # first/last snapshot label
    "snapshotEnd": str | None,
    "scenarioYear": int | None,     # parsed from the first snapshot label
    "componentCounts": {sheet: row_count, ...}   # known PyPSA component sheets
}
```

### 11.2 `sqlite_store.py` — SQLite session store

One `backend/data/session/<session_id>/project.db` per session — zero
scattered files: the model in a sheet catalog (`_sheets`) with one JSON-row
table per sheet (`pypsa_<i>` / `config_<i>` / `other_<i>` by section), the
project facts in `_project`, and every app setting in `_app_state`. The layout
is specified in [project-file.md](./project-file.md); a version-1 file
(`_kv` + `sheet_<i>`) is upgraded in place on first read (`_ensure_layout`).
`get_app_state` / `set_app_state` read and write the settings; `export_file`,
`import_file`, `validate_file` and `build_file` move a project file in and out
(`/api/project-file`).

Engine-specific behaviour:

- **Connections** — `_connect` opens the db per operation and always closes it
  (open handles break delete/replace on Windows). `PRAGMA journal_mode=WAL` and
  `PRAGMA busy_timeout=5000` let concurrent FastAPI worker threads (e.g. an
  importer plugin storing the model while the UI persists controls) wait
  instead of failing with "database is locked".
- **Reads are queries, not loads** — `get_sheet_page` and `get_series_window`
  use `LIMIT ? OFFSET ?`; `distinct_values` uses
  `SELECT DISTINCT json_extract(d, '$.<column>')` for `[A-Za-z0-9_]+` column
  names and falls back to a Python row scan for odd names.
- **`patch_sheet`** reads the sheet's rows, applies the ops
  (`session_store._apply_ops`), and rewrites the table — correct for
  set/addRow/deleteRows alike.
- **Legacy migration** — `_ensure_migrated` runs on first read: when
  `project.db` is absent but legacy JSON/Parquet files exist, the full legacy
  model is loaded, written into a fresh db, and only then are the legacy
  artifacts deleted (a crash mid-migration leaves them intact for a retry).
- **`clear`** removes the whole session directory.

Shared helpers (id/sheet guards, sheet classification, snapshot parsing, op
application, config defaults) are imported from `session_store` so the two
engines stay in lock-step.

### 11.3 `session_store.py` — legacy JSON+Parquet store

The original file-per-sheet store, kept for one release behind
`RAGNAROK_STORE=legacy`. Layout per session under
`backend/data/session/<session_id>/`:

```
meta.json                 # sheet inventory, snapshot range, component counts
static/<sheet>.json       # component sheets (buses, generators, …) + snapshots
series/<sheet>.parquet    # time-series sheets (generators-p_max_pu, loads-p_set, …)
controls.json             # run controls bound to the model (no rolling-horizon)
```

Time-series sheets are wide and tall (assets × 8760), so they live in Parquet —
columnar, readable one column-subset and one row-window at a time
(`get_series_window` does true column pushdown at the Parquet read). Static
sheets are small and edited cell-by-cell, so they live in JSON.

Helpers also used by the SQLite engine:

| Function | Description |
|---|---|
| `_is_safe_id(session_id)` / `_is_safe_sheet(name)` | Path-traversal guards (`session_id` and sheet names become filesystem names). |
| `is_series_sheet(name, rows=None)` | `<component>-<attribute>` naming convention; `snapshots` is static. |
| `_snapshot_labels(model)` / `_scenario_year_from_labels(labels)` | Snapshot labels from the `snapshots` sheet; year parsed from the first label. |
| `_apply_ops(rows, ops)` | Pure application of `set` / `addRow` / `deleteRows` ops to a row list. |
| `default_max_points()` / `default_page_size()` | Defaults from `system_defaults.json` → `session` (800 / 200). |

### 11.4 `timeseries.py` — windowing and downsampling

Shared maths for the thin-client API: both the session store and the run store
serve time-series the same way — the client asks for a row window `[start, end)`
and a maximum number of points, and the server slices and reduces so the
browser only receives what it draws.

| Function | Description |
|---|---|
| `series_index_col(columns)` | The time-axis column, first match in priority order `snapshot`, `name`, `datetime`, `period`; falls back to the first column. |
| `df_to_records(df)` | DataFrame → JSON-safe row dicts (NaN/NaT → `None`). |
| `downsample(df, max_points, agg, index_col)` | Splits the N rows into `min(N, max_points)` contiguous buckets (`numpy.array_split`); each bucket yields one row labelled by its first index value. `agg` is `mean`, `max`, `min` (numeric reduction; non-numeric cells coerce to NaN) or `point` (first row verbatim — decimation). |
| `slice_and_reduce(df, *, start, end, max_points, agg, index_col)` | Window then downsample. Returns `{indexCol, total, window: {start, end}, returned, agg, columns, rows}`. Invalid `agg` falls back to `"mean"`. |

### 11.5 Session routes — `/api/session/*`

The model, its sheets and its series are in `app/session/routes.py`. Other features own the rest of the addresses: saved settings
`settings/routes_project.py`, run settings `run/scenarios/routes_run_settings.py`, snapshot retarget `model/time/routes_snapshots.py`, the
forecasts `component/demand/forecast/routes.py` and `routes_ev.py`, fragment merge `app/session/routes_fragment.py`.

| Method | Path | Body / Params | Returns |
|---|---|---|---|
| `POST` | `/api/session/model` | `SessionModelPayload` `{model, filename, scenarioName, sessionId}` | meta (ingest a full model, replacing any current one; 400 on unsafe id) |
| `POST` | `/api/session/model/static` | `SessionModelPayload` | meta (merge static sheets, keep series; 400 when no session exists) |
| `GET` | `/api/session/meta` | `?session_id` | meta + the journal's monotonic `version`, or `{}` when nothing is loaded |
| `GET` | `/api/session/model/full` | `?session_id&staticOnly` | `{"model": {sheet: rows} \| null}` — `staticOnly=true` omits series (editor rehydration on boot) |
| `GET` | `/api/session/sheet/{name}` | `?offset&limit` | one page `{name, kind, total, offset, limit, columns, rows}` (404 if absent) |
| `GET` | `/api/session/sheet/{name}/distinct` | `?column` | `{sheet, column, values}` (404 if absent) |
| `GET` | `/api/session/series/{name}` | `?start&end&columns&maxPoints&agg` | windowed slice (404 if absent / not a series). `columns` is comma-separated. |
| `POST` | `/api/session/series/{name}/transform` | `{sessionId, op, columns?, mode?, …}` | set, scale, offset, shift, interpolate, clip or grow, computed from the original values through the log ([`app/log/`](#applog-what-is-applied-to-the-model)) |
| `PATCH` | `/api/session/sheet/{name}` | `SheetPatch` `{ops, sessionId}` | updated `{name, kind, total, columns}` (404 if absent) |
| `POST` | `/api/session/clear` | `?session_id` | `{"cleared": bool}` |

`SheetPatch.ops` are applied in order:

```python
{"op": "set",        "row": <int>, "column": <str>, "value": <any>}
{"op": "addRow",     "values": {<col>: <val>, ...}, "index"?: <int>}  # append if no index
{"op": "deleteRows", "rows": [<int>, ...]}
```

Backend plugins write into the same session via their own router (see
[docs/plugin.md §16](plugin.md#16-backend-server-side-plugins)).

## 11.7 `limits.py` — the user's limits

File: `backend/app/project_settings/limits.py`.

How much work one request or study may do is the user's setting (**Settings > Limits**), never a number in the code.
Every limit starts blank, and blank means no limit. The values are the `limits` object of the Settings object in
`_app_state`; they are also run settings (`GET` / `PUT /api/session/run-settings`, the `RAGNAROK_RunSettings` sheet, MCP
`get_run_settings` / `set_run_settings`; 0 clears one). A request reads its session's value (`limits.of_session`); a study inside
a solve reads `options.limits` (`limits.of_run`), filled from the same setting at submit; a route with no
session of its own (stored-run cards, statistics, plugin and module uploads, climate-risk runs) reads the session named in the
`X-Ragnarok-Session` header (`limits.of_request`; absent = `default`), which the screen and the MCP client send. A limit that applies names its
setting in the refusal or in the note.

| Setting | Place | Over the limit |
|---|---|---|
| `limitSitingCandidates` | `POST /api/siting/weather` | cuts `gridPoints` to this many with a note; without a grid, 422 above it |
| `limitEssSteps` | `results/analysis/company/ess.py` | sweeps this many sizes, note in `essBusinessCase.notes` |
| `limitBidSteps` | `results/analysis/bidding/optimal_bid.py` | sweeps this many markups, note in `optimalBid.notes` |
| `limitFinanceYears` | `results/analysis/company/finance.py` | cash flows stop there, note in `companyFinance.notes`. An infinite or missing lifetime still counts as 25 years |
| `limitCompareRuns` | `GET /api/results/compare` | 400 |
| `limitDemandYears` | `GET /api/demand-db/slice` | 400 |
| `limitDatasetSites` | `POST /api/screening/validate`, `/datasets` | not valid / 422 |
| `limitMatrixSites` | `/api/screening` correlation, lagged, profiles, metrics, optimise, cluster | 422 |
| `limitStructureSites` | `POST /api/screening/regions/structure` | 422 |
| `limitLagHours` | `POST /api/screening/lagged` `maxLagHours` | 422 |
| `limitMatrixBranches` | `POST /api/analysis/network` | the matrix is `{omitted: reason}`; `maxBranches` in the request wins |
| `limitMgaCarriers` | `run/engine/results/mga.py`, two solves per carrier | explores this many, the rest are in `nearOptimal.droppedCarriers` |
| `limitResultRows` | `lmpDecomposition.lines`, `adequacy.worstPeriods`, fuel-cost notes and `GET /api/fuel-costs/inputs`, sheet statistics (`top`), supply-chain sectors | shorter list; said in `note` / `notes` / `truncated` / `topLimit` / `detail` |
| `limitStatisticsTimes` | `POST /api/statistics/query` with `aggregateTime: false` | averaged into this many steps, said in `notes` |
| `limitChartSeries` | the screen's charts (LMP by bus, transition risk, input analyser, screening profiles and lags) | the chart says how many it leaves out |
| `limitUploadMb` | screening dataset, Siting potential, plugin zip, plugin data file, module zip | 413 |
| `limitUnzippedMb` | plugin zip, screen plug-in package, module zip, after unzipping | 413 / 400. Blank = the server's guard: `RAGNAROK_MAX_PLUGIN_UNZIPPED_MB` (500), `RAGNAROK_MAX_MODULE_UNZIPPED_MB` (200) |
| `limitRunFileMb` | stored-run cards that load the whole run (`_bundle` in `results/results/analytics/stored_run/stored_run.py`) | 413. Blank on a server with little memory can run it out of memory (a 2.7 GB run on 8 GB did) |
| `limitJournalEntries`, `limitJournalMb` | `journal.py` after each edit | the oldest entries, or their undo copies, are removed; `notes` of `GET /api/session/journal`. Blank keeps everything, so the undo copies grow on disk |
| `limitUndoSteps` | the screen's Undo button | the oldest steps are forgotten |

Not a setting: `RAGNAROK_SITING_MAX_CHART_POINTS` only thins what a screening chart draws (`downsampledFrom` says so).

Tests: `test_limits.py`.

---

## 11.6 Agent-safe mutation — actor context, journal, event stream

Three pieces that exist so a mutation can come from something other than a human at
a keyboard and still be accountable. An agent driving the model is only acceptable if
every edit is attributable, inspectable and reversible.

### `app/events/actor_context.py`

`ActorContextMiddleware` stamps each request with who is editing — `user` (a browser
with no actor header), `mcp` (a tool call over the MCP server) or `agent`. The value
rides in a context var, so the journal can record it without every endpoint having to
pass it down.

### `app/journal/journal.py` + `app/journal/routes.py`

`wrap_model_store()` wraps the **store facade** (not the endpoints), so every session
mutation is journalled wherever it originates — a browser edit, an importer, an MCP
tool. It is installed in `main.py` before any request can reach a mutating endpoint;
order matters. Each entry records the actor, the sheets touched, a monotonic
`version`, and an undo snapshot of what changed. An undo takes back what the edit changed; a setting changed after it stays.

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/session/journal` | Mutation timeline for a session, newest last |
| `GET` | `/api/session/journal/{entry_id}/diff` | What that entry changed |
| `POST` | `/api/session/journal/{entry_id}/undo` | Revert one entry |
| `POST` | `/api/session/journal/revert` | Revert to a version |

An edit makes no copy of the project: each is a point in the tree of every part it changed (`app/log/`, below), and `undo` in the entry names the points of before and after
(`strategy: log`). Undoing leads each part that is still at the point of after back to the one of before; in a part that went on, the change is taken back where the part is, as a new
point. Only a model that is replaced by another one (import, open), cleared, or put on another number of snapshots outside the log has a copy (`model-snapshot`).

Journal data lands under `backend/data/journal/` and is **gitignored** — it is runtime
state. Tests must not write there: `conftest.py` has an autouse fixture pointing
`RAGNAROK_JOURNAL_DIR` at the test's tmp dir, because the journal wraps the facade at
app import and would otherwise append to the repo from any test that touches a session.

### `app/log/`: what is applied to the model

A function that changes many values at once does not overwrite them. It writes an entry in the log of the part that owns the rows, the
original values are kept, and the values of the model are computed from the originals with the entries in order of time (`app/log/__init__.py`
has the calculation). The journal answers *who changed what, when*; the log answers *what acts on this value now*.

- Applying the same kind of operation again on the same cells **replaces** its earlier entry: x 2, then x 4, is x 4 of the original. `mode: add` keeps the
  earlier one, so both act. The new entry has the present time, so it comes after every other entry of these cells.
- A log belongs to a part: model, network, generation, renewables, storage, demand, policy. A tool that changes rows of several parts, as the Forge,
  makes one entry in each of their logs. Taking an entry out computes its cells again with the entries of all functions that remain.
- The first original of a cell is kept for good: no entry added, replaced or taken out changes or drops it, so back to the original always works.
- A value that is found changed was typed, or written by a function that keeps no log. It counts as the original of that cell, or of that hour of a series, from then on; the
  entries before it no longer act there, and their line says so with the original of before (`earlier`). The first original stays below it: the list `typed` has every
  such value, and taking one back brings the original of before and its entries back.
- An original leaves only with its cell: when the asset is renamed or deleted (`gone`; the values stay), or when the series has another number of snapshots.
- An operation is one journal entry, so undoing it takes back values and log together. No copy of the project is made.

**Points and branches** (`tree.py`, `changes.py`). Each part has a tree of its own. A point is the part after one change: applied, taken out, typed by hand (also a row added or
deleted). A part can go to any point of its tree, back and forward, whatever the others do; a change made at an earlier point starts a new branch there, so nothing is lost.

- A point keeps what its change did, not the state: entries and typed values before and after, and the cells and rows that no entry explains. Values of the log are computed from the
  originals when a point is gone to. The way leads over the last common point: changes back up to it, then down again.
- `remove` and `back` mean what they did. Where an earlier point has just the entries that are left, the part goes there; else a point `taken out` is added.
- A row that one part's point took away and another part changed since: the change cannot be made and is named in `absent`. Rows that come back get the values their other parts gave them.
- An operation that writes rows (fleets, demand response) owns them all in its point. One that moves or removes snapshots (forecast) has `redo` beside `undo` in its kind.
- When the model is put on another number of snapshots outside the log, or edited so as a whole, each part gets a point `rebuilt`. Nothing leads back over it but the undo of the journal.
- A project without a tree gets one from its log at the first change: one branch per part, its entries in order, and the values typed between them.
- A run has the points it was made with as `logPoints` in its meta (`run_store.build_run_meta`), read from the model it keeps; Results > History shows them.
- Stored in five sheets of the project (`RAGNAROK_Log`, `LogCells`, `LogOriginals`, `LogSeries`, `LogRows`, [project-file.md](./project-file.md) section 3), so it is exported and imported.

To put a function on the log: work out an amount per cell from `Book.before(...)`, then `store.change(session, summary, lambda book: book.apply(...))`. An operation that is
not a set, multiply, add or derive registers its effect with `kinds.register(kind, effect, words)` from its own folder. `backend/tools/forge/on_log.py` is the example.

- **Given series**: `apply(..., given={asset: [value per snapshot]})` keeps a series that comes from outside with the entry; the effect has it as `parameters["given"]` (NaN = blank).
  `Book.open_series(sheet, assets)` first, where an asset may have no series yet: its original is blank, and the sheet goes again when nothing is left in it.
- **Switches**: `kinds.register(..., switch=True)`: 1 and 0 are written as `True` and `False`.
- **Blanks**: `kinds.register(..., blanks=True)`: where the effect gives NaN for a number, the cell becomes blank. Without it the cell keeps its original.
- **Snapshots** are called by their place (`#1`), so entries and originals stay with them when a forecast changes the dates or takes some away. The answers have the time as `label`.

- `structure/stages/chain`: the capacities LT chose are `lt_capacity`, and `lt_extendable` (`with`) for the assets that were extendable; removing either brings both back.
- `policy/limits/annual_budgets`: `annual_budget`, one entry per column; a budget taken out of the sheet stays in the cell until its entry is removed.
Transforms of a series (`model/editor/series_transform`) write `multiply` and `set`, as the Forge does, and the kinds `offset`, `grow_in_window`, `shift`, `clip` and
`interpolate`, in the log of the part that owns the asset. The seasonal line rating (`network/line_rating`) writes `seasonal_rating` on `lines-s_max_pu`: it keeps rating / `s_nom` of
the moment it was applied, and `compose` multiplies the original limits, so a repeat does not multiply twice. Both take `mode` (`replace`, `add`).

A kind that also does something else than change values has an `undo`, which runs when its entry is taken out. The functions of demand use it (`on_log.py` in each folder):

- `demand/forecast`: growth and drivers are one kind. A load without a series, with one `p_set` in `loads`, grows too: a second entry of the same forecast (`with`); heat and EV load has a shape and goes to the loads with a series. A forecast made again starts from the original demand and year, also when `fromYear` is the year the last one reached;
  `mode: add` goes on from it. The answer has `fromYear`, `toYear`, the factor and `log`. Taking it out moves the snapshots back; a trend fit keeps one year of the history, and the
  other years are kept in `RAGNAROK_LogRows` and come back (blank in a series written since). Dates stay as they are when somebody set the snapshots to another year after the forecast.
- `demand/ev`: the charging load is added to the original demand (`mode` as above). The fleets are rows of their own, one entry; removing it takes them out.
- `demand/flexible`: the rows are one entry. Their sizes are shares of the peak of their load: after each change of the demand by the log an entry that nobody has to remove
  (`automatic`) brings them to the new peak, `x' = x * peak_after / peak_before`, and it goes when the demand is back (`kinds.follow`).

Steps that a run asks for, with a kind of their own; the engine functions they use (`make_noncyclic`, `relax_maintenance`) still work on a copy where a solve calls them:

- `model/time`: `spacing_weight` (log of the model, one entry for each of the three weighting columns) and `not_cyclic` (by owner, one entry for each cyclic column that has a true flag).
- `generation/outages`: `switch_off` on `maintainable`, by owner. The entries of one step in one log belong together (`with`), so taking one out takes out the step there.
Two operations of the Forge are kinds of their own (`tools/forge/on_log.py`), by owner of the rows:

- Capacity of a carrier to a target (`POST /api/transform/scale-carrier-capacity`): `capacity_target` on `p_nom_max` (`cap`) or `p_nom` (`fix`), and on a `p_nom` that has to come down to the new
  `p_nom_max`; `capacity_extendable` on `p_nom_extendable`. They are taken out together (`with`). Another target for the carrier, of either mode, takes their place and has its shares from the values
  without them. The route writes nothing: its `model` has the sheets of the log, and the caller saves it.
- Rounding (`POST /api/forge/round` `{sessionId, sheet, decimals, op, columns, apply}`): `round`, one entry per column, or one for a series sheet. Rounding again starts from the original, so more
  decimals bring digits back. Without `apply` it says what would change.
Renewable profiles and hydro inflow (`tools/data/databases/openmeteo_renewable/on_log.py`, kinds `weather_profile` and `hydro_inflow`) keep the fetched series with the entry. They
come with a period of their own: the screen adds it to the snapshots, MCP puts it in their place (`snapshots`: `union` or `window` in the route). Taking the entry out also brings the
snapshots of before back (`axis.py` there), except where another series has values at the added ones, or where the snapshots were set to others since; then they stay as they are.

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/function-log?session_id&function&sheet&column` | The entries that act now, each with its cells: original and present value; and `typed`, the values typed over an original |
| `POST` | `/api/function-log/remove` `{sessionId, function, entry}` | Take one entry out |
| `POST` | `/api/function-log/typed/remove` `{sessionId, function, sheet, column, name}` | Take back a value typed over an original |
| `GET` | `/api/function-log/tree?session_id&function` | Points and branches of a part, or of all; `here` = the present point, 0 = the start |
| `GET` | `/api/function-log/tree/point?session_id&function&point` | What a point did |
| `POST` | `/api/function-log/tree/go` `{sessionId, places: [{function, point or branch}]}` | Bring parts to a point, or to the end of a branch |
| `POST` | `/api/function-log/tree/name` `{sessionId, function, branch, name}` | Name a branch |
| `POST` | `/api/function-log/back` `{sessionId, function, entry}` | Take out every later entry of the function; without `entry`, all of them: back to the original |

### `app/events/events_bus.py` + `app/events/routes.py`

An SSE stream (`GET /api/events`) carrying `session.version` events, so a client sees
an out-of-band change without polling — which is what a second actor editing the same
session looks like. `GET /api/session/meta` also returns the current `version` as the
poll/reconnect fallback.

### MCP surface

`backend/mcp/tools/<part>/<function>.py` expose the backend as MCP tools, `backend/mcp/server.py` holds what they
share (server object, confirm guard, file paths), and `backend/mcp/client.py`
reaches the app purely over HTTP (`RAGNAROK_API_BASE`) — nothing in the tool surface
requires being in-process, so an external IDE can drive the same contract the GUI uses.
Coverage is the point: a capability reachable in the GUI but not as a tool is a gap, and
`backend/tests/mcp/test_mcp_server.py` is where that is held.

## 12. Run store (History)

### 12.1 `run_store.py`

File: `backend/results/results/history/run_store.py`.

Every successful solve is persisted automatically: the solve worker hands the
finished bundle (`{model, scenario, options, result}`) to `store_run`, which
writes ONE SQLite file `backend/data/runs/<name>.db`. The run name is
`<label>_<UTC timestamp>` (e.g. `north-sea-2030_2026-06-09T14-30-00`); the
label comes from `options["runLabel"]`, the scenario label, or the model
filename stem. Sanitisation is a **denylist** (path separators, traversal,
control characters), so non-Latin scenario names (日本語, …) survive into
the run name. Generic default filenames (`ragnarok_case.xlsx` etc.) contribute
no label.

**DB layout** (written by `_build_run_db`): the `_kv` table holds `meta` (the
History sidecar), `head` (bundle minus model/result), `result_light` (result
with output series replaced by a `seriesSheets` name list), `analytics` (the
light analytics bundle), and two name→table maps; `m_<i>` tables hold the
input-model snapshot (a run must stay reproducible after the live session is
edited) and `o_<i>` tables hold each output time-series, one JSON row per
sheet row / snapshot. The bundle JSON and the Excel workbook are DERIVED on
demand at export and never stored. Runs saved by older versions (JSON bundle +
meta sidecar + Parquet series) migrate into their `.db` on first access
(build-before-delete, like the session migration).

The **light analytics** bundle drops the input model, the per-component output
series, and the heavy per-snapshot `generatorDispatchSeries`, and adds
`modelStatic` (topology for the network map), `generatorEnergy` (energy of each
generator, for the analysis tables) and `dispatchByUnit` (energy of every unit in
the dispatch by carrier, for the "Dispatch by unit" donut); both are derived from
the stored series for older runs that predate the server-side fields.

Every public function is defensive — a storage failure is logged and never
propagates into the solve.

| Function | Description |
|---|---|
| `store_run(model, scenario, options, result)` | Persist a finished run; returns the meta or `None` on failure (never raises into the solve). |
| `build_run_meta(name, bundle, size_bytes)` | The lightweight meta sidecar: label, snapshot window, component counts, KPIs, carrier mix, pathway/rolling summaries, History-card fields (`scenarioYear`, `resolutionHours`, `windowCount`, `totalDemandMwh`, `tags`). |
| `list_runs()` | Every run's meta, newest first. Unreadable dbs are skipped with a warning; un-migrated legacy `*.meta.json` runs are included. |
| `get_run(name)` | Reassemble the FULL bundle (model snapshot + all output series). Heavy — export/rerun path only. |
| `get_run_for_export(name, *, include_meta, include_model, include_result)` | Load only the bundle pieces the xlsx builder needs for the selected parts (metadata-only export skips the heavy series deserialize). |
| `get_run_analytics(name)` | The light analytics bundle — one small `_kv` read, what "View Result" loads first. Falls back to deriving from the full bundle if the key is corrupt. |
| `run_series_window(name, sheet, *, start, end, columns, max_points, agg)` | Windowed + downsampled slice of an output series (`LIMIT/OFFSET` SQL read). |
| `run_model_sheet_page(name, sheet, offset, limit)` | One page of the stored INPUT model sheet (re-edit / import-project). |
| `delete_run(name)` | Delete the db, legacy artefacts, and WAL sidecars. |
| `run_exists(name)` | Cheap existence check (no bundle load). |
| `run_to_xlsx(name, *, include_meta, include_model, include_result)` | Build the export workbook on demand via `project_workbook.bundle_to_workbook`. |
| `run_to_package(name)` | A Ragnarok Project `.zip` of three derived files: `<name>.json` (lossless bundle), `<name>.meta.json`, `<name>.xlsx`. |

### 12.2 Run and export endpoints

These live in `backend/results/results/history/routes.py`; the export jobs are in `export_jobs.py` beside it.

| Method | Path | Description |
|---|---|---|
| `GET` | `/api/runs` | All stored runs' lightweight metas, newest first |
| `GET` | `/api/runs/{name}` | Full stored bundle (heavy; prefer `/analytics` + `/series`). 404 if missing. |
| `GET` | `/api/runs/{name}/analytics` | Light analytics bundle — what "View Result" loads first |
| `GET` | `/api/runs/{name}/series/{sheet}` | Windowed + downsampled output series (`start`, `end`, `columns`, `maxPoints`, `agg`) |
| `GET` | `/api/runs/{name}/model/sheet/{sheet}` | One page of the stored input model sheet (`offset`, `limit`) |
| `DELETE` | `/api/runs/{name}` | `{"deleted": bool}` |
| `GET` | `/api/runs/{name}/xlsx` | Synchronous workbook download; `?parts=` comma-separated subset of `metadata,model,result` (default all) |
| `GET` | `/api/runs/{name}/package` | Synchronous project `.zip` download |
| `POST` | `/api/exports` | Start a background export build. Body `{name, kind: 'xlsx'\|'package', parts?}`. Returns `{jobId, ...}`. |
| `GET` | `/api/exports/{job_id}` | Poll export status (`pending` / `running` / `ready` / `error`) |
| `GET` | `/api/exports/{job_id}/download` | Stream the finished file, then delete artefact + job |
| `POST` | `/api/export/project` | Package an *unsaved* live model: body `{model, result, scenario, options, sessionId}` → project `.zip` (stored runs use `/api/runs/{name}/package`) |
| `POST` | `/api/export/workbook` | Build the INPUT workbook for Save / Save As: same body, `include_result=False` → `.xlsx` bytes |
| `POST` | `/api/import/project` | Upload a project `.zip` or bare `.xlsx`; parsed to a bundle and stored via `store_run` — the import becomes a History entry. Returns `{meta, name}`. |

Every export whose payload comes from the editor is **hydrated from the session
first** (`_model_with_session_series`): the browser holds only the static sheets,
so `model` arrives with each `<component>-<attr>` sheet empty and the server
re-attaches the session's copy. Without it an export ships the topology and no
profiles. Static sheets and any series the client did send always win, so
unsaved edits are preserved. `scenario` / `options` are written to the
`RAGNAROK_Constraints` / `_Settings` / `_RunState` sheets and are where a
re-import reads the run window back from — omit them and the re-imported project
opens with a 0-snapshot window.

Async exports exist because a full-year workbook build is CPU-bound (minutes):
`POST /api/exports` runs the build off-thread, the client polls, and a TTL
sweeper reaps artefacts never collected (30 min). Project import also runs
off-thread so a large upload doesn't block the event loop (including the boot
screen's `/api/status` poll).

---

## 13. Project workbook

**Module:** `backend/file/files/project_file/workbook.py` — lossless, round-trippable
project xlsx read/write. It produces the **exact layout** the frontend's
`buildProjectWorkbook` / `parseProjectWorkbook` use, so server- and
client-written workbooks are interchangeable. The input/output column
classification comes from the shared PyPSA schema (`pypsa_schema`), so the two
implementations cannot drift apart.

**Workbook layout:**

- One sheet per model component (`generators`, `buses`, …); solved *static*
  outputs (`p_nom_opt`, …) merged in as extra columns. The importer splits
  them back out by the schema's input/output classification.
- Input time-series and config sheets copied verbatim; output series sheets
  named `<list>-<attr>` (no `OUT_` prefix — stays inside Excel's 31-char sheet
  name limit).
- `RAGNAROK_*` metadata sheets (`ResultMeta`, `Constraints`, `RunState`,
  `Settings`, `PluginAnalytics`, …). Long JSON payloads are chunked across rows
  at 30 000 chars (Excel caps a cell at 32 767).
- A human-readable `RAGNAROK_Summary` landing sheet (KPIs, window, constraints,
  settings) is written last and moved to the front. Display-only — skipped on
  re-import.
- Styling (bold headers, frozen panes, column widths, number formats) is
  display-only; cell values are never changed, so re-import is byte-identical
  in meaning. Per-cell number formats are skipped on sheets above 80 000 cells.

| Function | Description |
|---|---|
| `bundle_to_workbook(bundle, *, include_bundle=False, include_meta=True, include_model=True, include_result=True)` | Bundle → xlsx bytes. The three `include_*` flags mirror the Export dialog's Metadata/Model/Result checkboxes. `include_bundle=True` additionally embeds the complete bundle as chunked JSON (`RAGNAROK_Bundle`) so a *standalone* xlsx round-trips losslessly. |
| `workbook_to_bundle(data, filename)` | xlsx bytes → `{model, scenario, options, result}`. Fast path: read the embedded `RAGNAROK_Bundle` JSON verbatim. Fallback: reconstruct from the readable sheets, splitting output-static columns into `result.outputs.static` and `<list>-<attr>` sheets into `result.outputs.series`. Derived analytics are *not* reconstructed — the frontend recomputes them from `outputs`. |
| `bundle_to_package(bundle, base_name, meta=None)` | Project `.zip`: `<stem>.json` (canonical bundle), `<stem>.meta.json` (when provided), `<stem>.xlsx`. |
| `package_to_bundle(data, filename)` | `.zip` → bundle, verbatim from its JSON member (never the `.meta.json` sidecar); falls back to parsing an embedded `.xlsx`. |
| `import_bundle_from_upload(data, filename)` | Dispatch by extension: `.zip` → package, `.xlsx`/`.xls` → workbook, unknown → try package then workbook. (Detection must be by extension — an xlsx is itself a zip.) |
| `project_basename(filename)` | `<stem>_project` from a model filename, stripping data extensions. |

---

## 14. External-data importers — `/api/import/*`

**Module:** `backend/tools/data/routes.py`; importer implementations live
in `backend/tools/data/`. The Data view's three-pane shell routes through
these endpoints: the browser sends only a filter blob (plus any
bring-your-own-key secrets); fetch and convert run on the backend.

| Method | Path | Description |
|---|---|---|
| `GET` | `/api/import/databases` | Flat registry contents (one entry per dataset) |
| `GET` | `/api/import/sources` | Datasets grouped by source for the Country → Database → Datasets tree, each with its `common_filters`; plus `serverSecrets` (the secret *names* the server provides) |
| `GET` | `/api/import/countries` | Country index for the map search box (warms the boundaries cache on first call) |
| `GET` | `/api/import/boundaries/countries.geojson` | Country polygons for the Data-view map (`Cache-Control: max-age=86400`) |
| `POST` | `/api/import/run` | One-trip fetch of one or more datasets → one combined PyPSA-aligned fragment + one preview |
| `GET` | `/api/import/secrets` | `{stored, env}` — secret NAMES only; values never leave the server |
| `PUT` | `/api/import/secrets/{name}` | Record an API key server-side; an empty value deletes it. Write-only. |
| `DELETE` | `/api/import/secrets/{name}` | Remove a server-recorded key |

(`POST /api/import/netcdf` / `/api/import/hdf5` share the prefix but are the
binary format converters in `file/files/pypsa_io/routes.py` — see [Section 2.2](#22-endpoints).)

**`POST /run`** body: `{dataset_ids, country_iso, filters, convert_options?,
secrets?}` (`database_id` is the back-compat single-dataset form). The
requested datasets are expanded with their declared `depends_on` and fetched
dependency-first with the same shared filters; their fragments are folded
together (`combine_fragments`) into one result
`{source_id, dataset_ids, country_iso, preview, fragment}`. The frontend holds
the fragment in React state until the user clicks Add to workbook — no second
network call. Error mapping: unknown dataset → 404, dataset marked unavailable
→ 503, missing required API key (`PermissionError`) or a setting that is not
given (`ValueError`, named in the message) → 400, any other fetch failure → 502.

**Nothing is filled in.** A `Filter` with `required` has no value until the user
gives one (`entries.require`); a column the source does not have stays empty.

**Secrets** are layered (values never leave the server): environment variables
`RAGNAROK_SECRET_<NAME>` provide the importer secret `<name>` (lowercased);
keys typed into Settings → API keys are stored in
`backend/data/secrets.json` (gitignored, chmod 0600) and win over env; a key
sent in a request body (BYOK) overrides both for that one request only.

**KPG193 family** (`databases/kpg193/family.py`): one parser for two sources, each with the datasets
network, renewable capacity, demand profile and renewable profile. An `Edition` states the
repository, the pinned commit, the calendar year and the file paths; a new year or version is one more `Edition`.

| Source | Choice | Editions |
|---|---|---|
| `kpg193` | `version` | v2.0.0 of 2022-2025 (`latest` is 2025), v1.5 |
| `kpg193_bpesd11` | `year` | 2024-2038 |

For the yearly editions:

- Loads are the demand profile of 1 January, hour 1. The bus table of the case holds loads net of local
  generation, which would count renewables, hydro and pumped storage twice.
- A generator's `status` says if it ran in that hour, so every unit with capacity is imported. Lines and DC lines with
  `status` 0 are left out; each circuit is a row.
- Pumped storage becomes `storage_units` (`psh_<unit id>`): turbine power as `p_nom`, pump power as
  `p_min_pu`, energy per plant as `max_hours`, the round trip on `efficiency_store`. Hydro is a generator with its ratio profile.
- Snapshots carry the year of the dataset, 8,784 hours in a leap year.
- Names are English. Plants have only Korean names in the source, so they have ids (`gen_<n>`, `psh_<unit id>`).
- The preview notes list what the source has and the import leaves out.

In v1.5 a unit with `status` 0 comes with `active` = false. The KOR/2023 starter pack is pinned to it.

### 14.1 Demand database — `/api/demand-db/*` (D2)

A Ragnarok-owned, offline snapshot of historical hourly load, so users pull demand without
per-user API calls or keys. Code: `backend/tools/data/demand_store/` (catalogue, parsers, store,
refresh CLI), the Data-view importer `tools/data/databases/demand_db/` (dataset id `demand_db`,
category demand), the router `tools/data/routes_demand_db.py`, and the MCP tools in
`backend/mcp/tools/tools/importers.py` (`list_demand_db`, `get_demand_db_slice`, gated
`import_demand_db`; see [bifrost-agent.md](./bifrost-agent.md) §2.7).

| Method | Path | Description |
|---|---|---|
| `GET` | `/api/demand-db/coverage` | Manifest view: sources (definition, licence), slices (key, area, ISO-3, years, coverage, rows, sha256, retrieved date) |
| `GET` | `/api/demand-db/slice?series=opsd/DE&year_from=2019&year_to=2020` | One series as column arrays (`timestamps`, `load_mw`) + stats, definition, licence, source URLs. `country=DEU` instead of `series` picks the best national series. The user's limit on years applies when set (§11.7). Unknown series 404, bad window 400 |

Loading into a model goes through the normal importer: `POST /api/import/run` with
`dataset_ids: ["demand_db"]`, `country_iso`, and filters `series` (`auto` or `source/area`),
`year_from`, `year_to`, `fill_gaps`. It returns a national bus, a Load, an hourly `loads-p_set`
series and snapshot labels `YYYY-MM-DD HH:00`, like `entsoe_load` / `eia_demand`; interior gaps
are linearly interpolated (count shown in the preview), edge gaps are trimmed, never invented.
The dataset is listed `available: false` (503 on run) until a snapshot exists; its series list and
year bounds come from the manifest on every request, so a refresh needs no restart.

**Series and what they measure.** Every series is MW, UTC, timestamp = start of the hour.

| Source | Series key | Measures | Licence |
|---|---|---|---|
| Open Power System Data, `time_series_60min_singleindex.csv`, release 2020-10-06 | `opsd/<area>` (`DE`, `FR`, `GB_GBN`, `GB_UKM`, `IE_sem`, ... 30+ countries and sub-zones) | `<area>_load_actual_entsoe_transparency`: ENTSO-E *Actual Total Load* (6.1.A) cleaned and re-published by OPSD (net generation + imports - exports - pumping; includes grid losses); not the day-ahead forecast. DE is OPSD's sum of the TSO areas; `DE_LU` is the bidding zone. Data 2015-01 to 2020-09 only (OPSD's last release) | MIT for OPSD processing; underlying ENTSO-E Transparency data reusable with attribution |
| EIA Form-930 bulk balance files (`.../gridmonitor/sixMonthFiles/EIA930_BALANCE_<year>_<Jan_Jun\|Jul_Dec>.csv`) | `eia930/<BA code>` (`ERCO`, `PJM`, `CISO`, ... every BA in the files) | `Demand (MW) (Adjusted)` of a balancing authority (EIA's reported demand with gaps imputed and outliers corrected), falling back to `(Imputed)` then raw. Files are labelled *UTC Time at End of Hour*; shifted back one hour (RI4, same rule as `eia_demand`). Files are cut by local-time half-years, so one UTC year has a few edge hours in its neighbours. From 2015-07 | Public domain (US federal work) |
| ENTSO-E Transparency API (optional) | `entsoe/<ISO-3>` | Same *Actual Total Load* definition, national bidding zone (DE = DE-LU), sub-hourly points averaged to the hour. Only refreshed when a token is configured (`RAGNAROK_SECRET_ENTSOE_KEY` or the stored `entsoe_key`) | Free reuse with acknowledgement; token required |

**Refresh.**

```bash
python -m backend.tools.data.demand_store.refresh --countries DE FR GB --sources opsd
python -m backend.tools.data.demand_store.refresh --countries ERCO PJM CISO --sources eia930 --years 2023
python -m backend.tools.data.demand_store.refresh --countries DEU FRA --years 2021-2023 --sources entsoe   # needs a token
python -m backend.tools.data.demand_store.refresh --dry-run        # print the plan, touch nothing
```

`--countries` takes area codes (`DE`, `GB_GBN`, `ERCO`) or country codes (`DEU`, `GB` expands to
`GB_*`, `US`/`USA` = every BA); default all. `--years` takes years or ranges (default: all for OPSD,
the last three for EIA and ENTSO-E). `--force` re-downloads; `--dir` overrides the folder. Exit
status 1 when any source failed; the other sources still run.

**Layout** (folder `RAGNAROK_DEMAND_DB_DIR`, default `<RAGNAROK_DATA_DIR>/demand_db`, gitignored):

```
manifest.json                   one entry per slice: source, area, measure, licence, attribution, unit/tz/convention,
                                coverage_start/end, years, rows, bytes, sha256, retrieved_at, raw_files[url,sha256,bytes,fetched_at],
                                rejected_rows, schema_version
refresh_log.jsonl               append-only: per write, rows added and existing values changed (revisions)
slices/<source>/<area>.parquet  timestamp (UTC), load_mw, source_url   (~0.1 MB per BA-year span, ~0.6 MB per OPSD area)
raw/<source>/...                untouched downloads + .meta.json sidecar (url, sha256, etag, previous vintages)
```

**Failure behaviour.** Downloads stream to `.part` and are renamed on success; every JSON/parquet
write is temp + `os.replace`, so an interrupted run leaves the previous state and the next run
resumes (raw files whose size/ETag still match are reused; slices are rewritten only if content
changed). Retries: exponential backoff with jitter, `Retry-After` honoured, 5 attempts, one
download at a time. An HTTP 200 carrying an HTML page (EIA does this for files that do not exist,
e.g. `2015_Jan_Jun`) is treated as "not published", never parsed as data; an ENTSO-E
`Acknowledgement` document raises instead of reading as an empty series; the OPSD CSV is verified
against the sha256 in its `datapackage.json`. Rows failing validation (non-finite, negative,
> 1 TW, off the hour, duplicate timestamp) are dropped and counted per reason in the manifest; if
more than 20 % of a slice is rejected the write fails as schema drift. Re-runs are idempotent
(identical content: no file change, `retrieved_at` kept); a revised upstream figure replaces the
stored one and is counted under `changed` in `refresh_log.jsonl`.

Tests: `backend/tests/tools/test_demand_db.py` (fixtures in `backend/tests/fixtures/demand_db/`, no
network). The live OPSD check is marked `integration`: `RAGNAROK_INTEGRATION=1 pytest -m integration`.

### 14.2 Screening — `/api/screening/*`

A statistical pre-screen of solar and wind sites, and of the regions they sit in, on uploaded historical
series. It only analyses; chosen sites go to Siting (§14.3). A part of the module Siting
(frontend `src/component/renewables/siting/screening/`). Code: `backend/component/renewables/siting/screening/` (`datasets.py` parse / validate / store,
`correlation.py` the statistics), router `backend/component/renewables/siting/screening/routes.py`, MCP tools
`backend/mcp/tools/renewables/siting_screening.py` (names keep the `siting_` prefix; see [bifrost-agent.md](./bifrost-agent.md)).

**Dataset store.** A dataset is not model sheets. It lives per session under
`<data root>/screening_datasets/<session id>/<dataset id>/` as `series.parquet` (UTC timestamp index x site
columns, capacity factor 0-1, NaN-free) and `meta.json` (sites, step, window, validation report, provenance),
so it survives reload and restart. `kind="regions"` holds one series per region (meta key `regions`: `name, lat, lon, technology, unit, capacityMw,
geometry`); `kind="reference"` holds one load or price series (not normalised). Ids and session names are guarded
against path traversal. Datasets stored by the earlier Siting > Screening step sit under
`<data root>/siting_datasets/<session id>/`; `datasets_dir()` moves them into `screening_datasets/` the first time the
session is touched (idempotent; a dataset already present in the new folder is left alone), so they keep loading.

**Upload.** Series as CSV or xlsx in two layouts: *long* (`site, timestamp, value`) or *wide* (a timestamp
column, one column per site); the site table (file `sitesFile` or JSON `sitesJson`) has `name, lat, lon,
technology (solar|wind|other)`, optional `region`, `unit` (`cf` | `mw`) and `capacity_mw` (needed for `mw`).
Validation: unparseable timestamps (more than 5 % rejects), duplicate timestamps (averaged), gaps per site
(reported; `gapPolicy=interpolate` fills up to `maxInterpSteps`, blank = the setting `sitingScreeningConfig`, linear in time, and drops what
remains; `drop` removes every timestamp with a gap), time zone (`timezone`, an IANA name, needed for naive
stamps, which are read in it and stored as UTC; stamps with an offset are converted as written), off-grid stamps
(averaged into the median step) and unit sanity (a series outside 0-1 after the MW / capacity division is an
error with a hint, never silently clipped).

| Method | Path | Description |
|---|---|---|
| `POST` | `/validate` | multipart; the validation report, nothing stored |
| `POST` | `/datasets` | multipart; validate and store (`name`, `kind`, `referenceKind`, `unit`, `sessionId`; for `kind=regions` the region table in `sitesFile` / `sitesJson` and optional polygons in `geojsonFile` / `geojson`) |
| `GET` | `/datasets` | `{items, total}` for the session (`kind` = sites | regions | reference, `limit`, `offset`; `siteCount`, `regionCount`) |
| `GET` | `/datasets/{id}` | sites (with mean CF), step, window, validation report |
| `DELETE` | `/datasets/{id}` | remove a dataset |
| `POST` | `/correlation` | matrix on a basis, correlation-vs-distance pairs, optional `reference` (`load`, `price` of a `run`, or an uploaded `dataset`; `align` exact or calendar) |
| `POST` | `/lagged` | cross-correlation of one site against others, lags -N..+N h (N <= 336) |
| `POST` | `/profiles` | diurnal (24), monthly (12), seasonal means per site and a down-sampled series |
| `POST` | `/metrics` | complementarity metrics of a weighted portfolio and its duration curve |
| `POST` | `/optimise` | long-only minimum-variance / maximum-mean portfolio, its metrics, an efficient frontier |
| `POST` | `/cluster` | hierarchical clustering on 1 - r: leaf order, labels, linkage |
| `POST` | `/regions` | the region series in use: members and normalised weights, capacity, centroid, polygon, mean CF |
| `POST` | `/regions/structure` | within- vs between-region correlation and site-vs-region table (site datasets) |
| `POST` | `/promote` | preview (default) or `apply`: sites become generators with `p_max_pu` |

(All paths are under `/api/screening`.) The statistic routes share the selection and basis fields
`datasetId, sites, basis (hourly|daily|weekly|monthly|seasonal|diurnal|month_hour|custom), rule (pandas offset
alias), seasonMap {month: label}, start, end, months, utcOffsetHours, method (pearson|spearman), anomaly,
anomalyStandardise, level, weighting, siteWeights, byTechnology, technology`. Window, clock offset and months apply before the basis; anomalies are hourly values minus
their (month, hour) mean and are refused on the diurnal / month-hour bases. NaN correlations (a constant series)
are returned as `null`.

**Upload, region dataset.** `kind=regions`: a series per region (wide or long) and a region table with `name`
(aliases `region`, `zone`, `area`, `country`), optional `lat` / `lon` (centroid), `technology` (blank allowed), `unit`,
`capacity_mw`, optional `geometry` (a GeoJSON Polygon / MultiPolygon as text, `[lon, lat]`); `geojson` is a
FeatureCollection whose `properties.name` (or `region`, `id`) matches a region. A region with no centroid takes
the shoelace centroid of its polygon's largest ring; with neither it is analysed but not drawn. Polygons are
validated (type, ring size, WGS84 range). The unit / CF-range / gap / time-zone validation is the site upload's.

**Region level.** `level` is `site` (default) or `region` on `/correlation`, `/lagged`, `/profiles`, `/metrics`,
`/optimise` and `/cluster`. At `region` the analysed series are region series: aggregated from the sites of a site
dataset (`weighting` equal | capacity | custom with `siteWeights {site: w}`; `byTechnology` gives
`"<region> | <technology>"` columns; `technology` keeps one) or the series of a region dataset (weights ignored).
CF aggregation: $X_{r,t} = \sum_{i\in r} w_i x_{it} / \sum_{i\in r} w_i$ (equal $w=1$, capacity $w=P_i$ MW, or
user); a capacity weighting needs a positive `capacity_mw` for every member; a region whose weights sum to 0 and
negative weights are 422. The response shapes are the site level's, with region names in `sites` and weights, and
`distance` between centroids (regions without one are left out); `regionCaps` on `/optimise` act on the region
label, so with `byTechnology` they cap a region's total across its technology columns. `/promote` stays
site-level.

**Region statistics** (all in `correlation.py`, pure): `aggregate_regions` (above); `pair_stats` (n, mean, median,
std, min, q1, q3, max of a set of correlations); `within_between_correlation(corr, group_of)`: for the site
correlation matrix $r_{ij}$, within sets $W_g=\{r_{ij}: g(i)=g(j)=g\}$ and between sets $B_{gh}=\{r_{ij}:
g(i)=g, g(j)=h\}$ summarised by `pair_stats`, pooled means $\bar r_W, \bar r_B$ and the gain $\bar r_W-\bar r_B$
(positive: sites of a region move together more than across regions, so spreading across regions buys
diversification; about 0: region borders carry no information); `site_region_correlation`: $r_{i,h}=
\mathrm{corr}(x_i,X_h)$ for every region and, for the site's own region, the leave-one-out $X_{g(i)}^{(-i)}$ (the full
series contains the site, so it would correlate for free); a site is *odd* when its best other region beats its own.
`/regions/structure` applies them to the site dataset on the chosen basis and adds `aggregateR`,
the correlation of the two aggregated region series, to each between entry.

**Statistics** (each function in `correlation.py` carries an `Algorithm:` block with LaTeX and an ASCII line):
Pearson and Spearman (Pearson of average ranks); portfolio $y_t=\sum_i w_i x_{it}$ with mean CF, CV
$\sigma_y/\bar y$, P10 / P50 / P90 as *exceedance* (P90 is the 10th percentile: the output reached in 90 % of
the hours), low-output share $\Pr(y<\theta)$, coincident-low probability of a pair next to its independent
product, ramp correlation of the step changes, worst-N loss $1-\bar y_{(N)}/\bar y$ and diversification ratio
$\sum w_i\sigma_i/\sigma_y$; optimiser $\min w^\top\Sigma w$ s.t. $\mathbf 1^\top w=1$, $\mu^\top w\ge\mu^*$, $0\le
w\le w_{max}$, region sums $\le c_r$ (SLSQP; or $\max\mu^\top w$ s.t. $w^\top\Sigma w\le v_{cap}$); infeasible targets
are found first with an LP / the minimum variance and the error states the reachable value; clustering is
average-linkage (scipy) on $D=1-r$ with optimal leaf ordering. `scipy` is in `requirements.txt`.

**To the model.** Screening does not touch it. `POST /api/siting/potentials/from-screening` makes a potential of chosen sites (§14.3).

**Limits** (environment variable, default): `RAGNAROK_SITING_MAX_CHART_POINTS` 500. The longest gap interpolated, thresholds and lag are the setting `sitingScreeningConfig`. Upload size, sites per dataset, sites per analysis
(regions count as sites) and the longest lag are limited only by the user's own settings (§11.7).

Tests: `test_screening_correlation.py` (analytical), `test_screening_regions.py` (region statistics: identical regions = 1,
one site repeated k times = that site, capacity weighting by hand, two independent blocks: within 0.80 +- 0.03 and
between 0.00 +- 0.03 at seed 7, leave-one-out, odd site, polygon centroid), `test_screening.py` (validation, routes, region
level, region upload, old-folder migration), `test_mcp_screening.py`.

### 14.3 Siting — `/api/siting/*`

A renewable potential from the user's file is shared among the buses, cut into plants and added to the model. Equations: [ALGORITHM.md](ALGORITHM.md#renewable-potential-shared-among-buses).
Code: `backend/component/renewables/siting/`: `files.py` finds the layers in the uploaded files, `potential.py` reads a table or map (pandas; geopandas, pyogrio and pyproj) and reports each row that cannot be used, `raster.py` shares a raster cell by cell in windows (rasterio), `share.py` and `sphere.py` share it, `availability.py`
puts hourly series on the snapshots, `weather.py` fills missing ones on request, `mix_plan.py` reads totals, load and standing plants for the best mix and `mix.py` solves it, `cut.py` cuts, `sheets.py` and `tables.py` read the model and uploaded tables, `plan.py` holds the user's choices (`Plan`) and joins the steps (`compute`), `entry.py` writes and removes the rows,
`hooks.py` holds the potential over the building years, `store.py` keeps the files.

| Route | What it does |
|---|---|
| `GET /potentials` | uploaded potentials, and `applied`: what is in the model from them |
| `POST /potentials` (multipart `file` one or more times, `sessionId`, `name`) | keep the files, a zip unpacked; answers `kind` (points, map, raster), layers, columns or bands, sample, a proposal for the mapping |
| `POST /potentials/{id}/files` (multipart `file`) | more files, such as a second raster; one of the same name is replaced |
| `GET`, `DELETE /potentials/{id}` | `layer` and `crs` read the file in another way than the plan |
| `POST /potentials/from-screening` `{datasetId, sites, mw}` | sites of a screening dataset with their hourly series |
| `PUT /potentials/{id}/plan` | keep the plan in the project (`ui:siting:plan:<id>`) |
| `POST`, `DELETE /potentials/{id}/availability` | hourly series (`layout` wide or long, `timezone`); `kind=weather` removes the filled ones |
| `POST /weather` `{potentialId, plan}` | fetch weather for places without a series (Open-Meteo, PVGIS, NASA POWER) |
| `POST /preview` `{potentialId, plan, ifApplied}` | totals, groups by bus and carrier, plants, left out with reason, problems, `missing`, `blocked`, `map` (`with_map=false` leaves it out; `plantMw` = what of a place enters), and `mix`: generation and residual-load term of the mix and of each term alone, `gap`, totals, MW by bus, residual load before and after; `null` where no mix is asked for or something is missing |
| `POST /apply` | the same body. One journal entry. 409 where the potential is in the model and `ifApplied` is blank (`replace`, `add`); 422 with what is missing |
| `POST /remove` `{applications}` | take out what was added; one journal entry |

`plan` blank = the one the project holds. A potential counts as the same by its id or by a fingerprint of its places, whatever the order of rows or the file name. The record is the sheet `RAGNAROK_SitingPotential`: a row for each generator,
project and limit, with the application, the way, the bus, the carrier and the MW. The hook reads it at every run; without the sheet, copies for several years are no longer held together. Files are in
`<data root>/siting_potentials/<session>/<id>/`.

Rasters need `rasterio`, pinned in `backend/requirements.txt`. Without it the app starts and reads everything else, and the upload of a raster answers 422 with the command that installs it. Files are written as streams; the shared
result of a raster is cached, so only a change of the raster, the buses, the distance or the meaning of the cells reads it again.

Tests: `test_siting_files.py` (every file type, coordinate systems, rasters against the same cells as areas), `test_siting_cases.py` (many situations and random cases with the same checks, runs in the three ways), `test_siting_potential.py` (split by surface, MW kept, order and size of plants, weighted availability, two investment years through the run path, a small market run), `test_siting_mix.py` (the best mix against known optima and an independent solver), `test_siting_mix_plan.py` (totals, load, standing plants, ways of entry, HTTP, MCP), `test_siting.py` (routes, twice, undo, weather, Screening, MCP).

---

## 15. Boot config — `/api/config`

**Module:** `backend/settings/routes.py`, an isolated wrapper around
`backend/app/project_settings/config_provider.py`. The bundle is dynamic — the PyPSA schema and
standard types are computed live from the installed package, capabilities come
from the live backend registry — and memoised for the life of the process.

| Method | Path | Description |
|---|---|---|
| `GET` | `/api/config` | Full `ConfigBundle` (~110 kB JSON, gzip ~25 kB). The frontend caches it in `localStorage` keyed by `build_id`. |
| `GET` | `/api/config/build-id` | `{build_id, backend_version}` — cheap freshness probe |
| `POST` | `/api/config/reload` | Drop the cache; the next request rebuilds. Dev affordance for upgrading PyPSA without a restart. Re-points `/api/status` at the new `build_id`. |

`ConfigBundle` payloads:

| Key | Description |
|---|---|
| `schema` | PyPSA component schema, built live (`pypsa_schema_builder.build_pypsa_schema`) |
| `standard_types` | PyPSA line + transformer catalogues, built live |
| `network_import_policy` | Curated rule table, read from disk |
| `capabilities` | Solver-backend capability list from the backend registry |
| `simulation_defaults` | `{defaultSnapshotCount, defaultSnapshotWeight}` from `system_defaults.json` → `simulation` |
| `experimental` | Experimental registry from `backend/data/config/experimental.json` (shared by the app, UI and MCP server). `sheets`: rows in one refuse a run while the switch is off; `routes`: refused by `options.refuse_route`, a dependency of every route ([plan-experimental.md](plan-experimental.md)) |
| `build_id` / `backend_version` | The frontend's cache key |

---

## 16. Tab-modules — `/api/modules/*`

A **tab-module** is a whole Ragnarok tab (see [module.md](./module.md)); a
**plugin** (`/api/plugins/*`) is a small extension. Third-party modules are
stored on the server by `plugins/tab_modules.py`:

```
backend/data/modules/<id>/tabmodule.json   manifest (id, label, hint, description, order, entry)
backend/data/modules/<id>/index.js         CommonJS entry exporting mount(el, ctx)
backend/data/modules/.state.json           {"<id>": {"enabled": true}}
```

Server-side on purpose: a module is project content, and the frontend's
`localStorage` is wiped both by the "Clear cache" button and by the build-id
reset that runs on every app update — a module kept there would be uninstalled
by the next deploy. `RAGNAROK_TAB_MODULES_DIR` overrides the location.

| Method | Path | Returns |
|---|---|---|
| `GET` | `/api/modules` | `{modules: [{manifest, files, enabled, installedAt}]}`, ordered by bar position then id |
| `POST` | `/api/modules/install` | install/update from an uploaded `.zip` → the installed module |
| `POST` | `/api/modules/install-path` | install/update from a server-side directory (`{path}`) — the agent/CLI form |
| `POST` | `/api/modules/{id}/enabled` | `{enabled}` → show/hide the tab (persisted server-side) |
| `DELETE` | `/api/modules/{id}` | `{id, removed}` — deletes the package directory and its flag |

Rules the store enforces (all surfaced as HTTP 400):

- ids must match `^[A-Za-z][A-Za-z0-9_-]*$` and must not collide with a
  tab of the app (`RESERVED_IDS` in `plugins/tab_modules.py`);
- the manifest's `entry` file must exist in the package;
- zip entries with absolute or `..` paths are refused (zip-slip), and the
  unpacked size is guarded (`RAGNAROK_MAX_MODULE_UNZIPPED_MB`, zip bombs; the archive itself: `limitUploadMb`);
- re-installing an id replaces the directory but KEEPS its enabled flag;
- discovery never raises — a malformed module on disk is logged and skipped, so a
  broken package can't stop the backend from starting.

The same four operations are exposed over MCP (`list_tab_modules`,
`install_tab_module`, `set_tab_module_enabled`, `remove_tab_module`), with the
mutating three behind the autonomy guard.

---

## 17. Security guards — `backend/app/security.py`

Registered in `backend/app/hook_registry/table.py` (`app.cors_kwargs`,
`app.install_auth_middleware`, `app.require_plugin_install_allowed`) and wired
into `backend/app/main.py` and the plugin/module install routers:

- **CORS (`cors_kwargs`)**: Defaults to loopback-only cross-origin requests
  (`^https?://(localhost|127\.0\.0\.1|\[::1\])(:\d+)?$`). Same-origin LAN access
  to the served UI needs no CORS header. Set `RAGNAROK_CORS_ORIGINS` (comma-separated
  origins or `*`) to override.
- **Bearer auth (`BearerAuthMiddleware`)**: Pure ASGI middleware (SSE-safe for
  `/api/events`). No-op when `RAGNAROK_AUTH_TOKEN` is unset. When set, every
  `/api/*` request except `OPTIONS` preflight and `/api/health` must match via
  constant-time `hmac.compare_digest` in `Authorization: Bearer <token>`,
  `X-Ragnarok-Token`, or the `ragnarok_token` cookie (else HTTP 401 with
  `WWW-Authenticate: Bearer`). Static SPA routes stay accessible.
- **Remote plugin/module install guard (`require_plugin_install_allowed`)**:
  Attached via `Depends(...)` to `POST /api/plugins/install`,
  `POST /api/session/frontend-plugins`, `POST /api/modules/install`, and
  `POST /api/modules/install-path`. Defaults to allowing loopback clients
  (`127.0.0.1`, `::1`, `localhost`, `testclient`) and returning HTTP 403 for
  remote clients (ignoring spoofable `X-Forwarded-For`). Override explicitly
  with `RAGNAROK_ALLOW_PLUGIN_INSTALL=1` (allow all) or `=0` (deny all).

---

## 18. Flow — `/api/flow*` (Experimental)

**Modules:** `backend/run/flow/{schema,store,engine,routes}.py`, and for the cases of modules
`cases.py` (the differences of a case: found, applied, compared), `boxes.py` (modules and cases as boxes of a
Flow), `modules.py` (the modules, from the register), `addresses.py` (the inputs of a case by address), `place.py` (the working copy that the pages of a module edit) and `routes_cases.py`; MCP wrappers in
`backend/mcp/tools/run/flow.py` (`get_flow`, `save_flow`, `plan_flow`, `run_flow`,
`export_flow`, `import_flow`, `list_flow_modules`, `add_flow_module`, `add_flow_case`, `change_flow_case`,
`compare_flow_cases`, `delete_flow_case`, `apply_flow_case`). Registered as experimental (`run-flow`) in
`backend/data/config/experimental.json`.

- Persists the project's Flow definition (process groups, `↻ Loop` containers,
  step/branch/feedback/evaluate nodes, side-feeds, and optional canvas `pos: {x, y}`)
  in `project.db` `_app_state` (`ragnarok:flow:definition`).
- `GET /api/flow`, `PUT /api/flow`, `POST /api/flow/plan`, `POST /api/flow/run`,
  `GET /api/flow/export`, `POST /api/flow/import`.
- Modules and cases ([plan-flow-cases.md](./plan-flow-cases.md)): `GET`/`POST /api/flow/modules`, `POST /api/flow/cases/add`,
  `/change`, `/delete`, `/compare`, `/apply`. With `flow` in the body they work on that Flow and save nothing. Only `/apply`
  writes into the project.
- `POST /api/flow/cases/place/open`, `/begin`, `/collect`, `/close`: the working copy behind the popup of a case, a hidden session `flowcase-...`. `collect` puts what was edited there into the case of the Flow
  in the body and saves nothing. `begin` says that the pages are open: what they filled in by themselves is no edit. They have no MCP tool: a tool edits the case directly with `change_flow_case`.
- A request with the header `X-Ragnarok-Session: flowcase-...` comes from a page in a case. `backend/app/session/in_case.py`, a dependency of the whole app, answers 409 when it would reach another session or do what a case cannot do.
- `PUT /api/flow`, `POST /api/flow/run`, `POST /api/flow/import` and every change of modules and cases answer 400 while `showExperimental` is off (`routes` of the register).
- All MCP tools of Flow are gated by `backend/mcp/experimental.py`: refused when
  `showExperimental` is off, and executed with an `experimentalWarning` when on.
