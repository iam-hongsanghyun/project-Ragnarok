# Ragnarok — Architecture

This document is the system-level orientation guide for contributors and AI sessions.
It covers tech stack, repository layout, communication topology, end-to-end data flow,
process logic for every major operation, constraint mechanisms, plugin runtime, and UI
design philosophy.

Per-function and per-component reference detail lives in the reference docs, not here.
For end-user click-by-click instructions, see the user manual. For plugin authoring
detail, see the plugin guide.

---

## Table of contents

1. [Overview and tech stack](#1-overview-and-tech-stack)
2. [Repository layout](#2-repository-layout)
3. [Communication topology](#3-communication-topology)
4. [End-to-end data flow](#4-end-to-end-data-flow)
5. [RunPayload schema](#5-runpayload-schema)
6. [WorkbookModel sheet index](#6-workbookmodel-sheet-index)
7. [Process logic](#7-process-logic)
   - 7.1 [Opening a workbook](#71-opening-a-workbook)
   - 7.2 [Editing the model](#72-editing-the-model)
   - 7.3 [Validation (dry run)](#73-validation-dry-run)
   - 7.4 [The run lifecycle](#74-the-run-lifecycle)
   - 7.5 [Network build: `build_network`](#75-network-build-build_network)
   - 7.6 [Solve branch logic in `run_pypsa`](#76-solve-branch-logic-in-run_pypsa)
   - 7.7 [Result extraction: `run_pypsa` to `RunResults`](#77-result-extraction-run_pypsa-to-runresults)
   - 7.8 [Rendering results in the frontend](#78-rendering-results-in-the-frontend)
   - 7.9 [Run history](#79-run-history)
   - 7.10 [Export and import pipelines](#710-export-and-import-pipelines)
   - 7.11 [Pathway (multi-year) planning](#711-pathway-multi-year-planning)
   - 7.12 [Rolling horizon](#712-rolling-horizon)
   - 7.13 [Stochastic mode](#713-stochastic-mode)
   - 7.14 [Security-constrained (SCLOPF)](#714-security-constrained-sclopf)
8. [Constraints](#8-constraints)
9. [Plugin runtime](#9-plugin-runtime)
10. [The menu bar and external modules](#10-the-menu-bar-and-external-modules)
11. [UI design philosophy](#11-ui-design-philosophy)
12. [Current scope and limitations](#12-current-scope-and-limitations)
13. [Server-side deployment & frontend/backend separation](#13-server-side-deployment--frontendbackend-separation)

---

## 1. Overview and tech stack

Ragnarok is a browser-based GUI for building and running single-year (and multi-year)
PyPSA power-system models. The user opens or edits an Excel workbook — one sheet per
PyPSA component — configures run parameters in a modal dialog, and the React frontend
posts the workbook data to a local FastAPI backend. The backend constructs a
`pypsa.Network`, solves it with HiGHS, and returns structured results. Charts, maps,
and tables display the outputs without any round-trips to a remote server.

| Layer | Technology |
|---|---|
| Frontend | React 19, TypeScript 5.8, Vite 6 (Jest 29 + ts-jest for unit tests) |
| Mapping | react-leaflet / Leaflet |
| Charting | ECharts |
| Workbook I/O | ExcelJS |
| Backend | Python 3.11+, FastAPI, Uvicorn |
| Power model | PyPSA 1.4.0 |
| Solver | HiGHS (default; other linopy-supported solvers selectable) |
| Transport & security | REST JSON over `http://127.0.0.1:8000` (optional Bearer auth via `RAGNAROK_AUTH_TOKEN`, loopback-default CORS, remote plugin-install guard in `backend/app/security.py`) |

---

## 2. Repository layout

The repository is a pluggable frontend plus a pluggable backend. The backend is split
into an engine-agnostic host (`backend/app/`) and the reference engine
(`backend/run/engine/`); a second engine would be a sibling package under `backend/`. The
frontend lives in its own npm package (`frontend/Ragnarok_default/`); a second
frontend would be a sibling under `frontend/`. The tree below is representative, not
exhaustive.

```
pypsa_gui/
├── backend/
│   ├── app/                         what no part owns; engine-agnostic FastAPI host
│   │   ├── main.py                  FastAPI app: middleware, start-up, list of routes, web client
│   │   ├── security.py              opt-in Bearer auth, loopback-default CORS, remote plugin-install guard
│   │   ├── session/                 working model: stores, series windows, sheet statistics, RunPayload (payloads.py)
│   │   ├── project_settings/        saved settings, limits, config files, data folder
│   │   ├── setting_defaults/        defaults of the project settings: thresholds, run settings
│   │   ├── required_inputs/         required inputs of the run options, each stated once, and the one error message
│   │   ├── hook_registry/           cross-unit import table (`table.py`) and run hooks (`module_hooks.py`)
│   │   ├── exchange/ composites/ retirement/ outages/ expansion/ finance/ discounting/   calculations several parts use
│   │   ├── utils/                   coerce.py, workbook.py, series.py: small readers of a network and of sheets
│   │   └── journal/ events/ server/ selectors/ units/ upstream/
│   ├── */*/routes.py                the API routes of each function
│   ├── model/                       editor, build, time, files, check
│   ├── network/                     reduction, line_rating, security, expansion
│   ├── generation/ renewables/ demand/    plants, siting, flexible demand, EVs, power-to-X, …
│   ├── market/                      fuel, rules, companies, reserves, capacity, contracts, day_ahead
│   ├── policy/                      carbon, limits, support, constraints
│   ├── structure/                   horizon, stages (the chain and the market simulation)
│   ├── run/                         scenarios, queue, flow (experimental graphical scenario tree)
│   │   └── engine/                  PyPSA reference engine (the only backend today)
│   │       ├── adapter.py           PypsaBackend — implements the Backend protocol
│   │       ├── engines/             pluggable-backend seam: base.py (Backend protocol), registry.py
│   │       ├── network/             build_network() — assembles pypsa.Network from the model
│   │       │   ├── __init__.py      public entry: build_network(), validate_model()
│   │       │   ├── components.py    generic schema-driven component import loop
│   │       │   ├── network_sheet.py `network` sheet runtime-import allow-list
│   │       │   ├── snapshots.py     snapshot index (flat / pathway MultiIndex)
│   │       │   ├── load_shedding.py optional load-shedding backstop generator
│   │       │   └── validators.py    structural pre-solve validation checks
│   │       ├── results/             extract results from the solved network
│   │       │   ├── __init__.py      public entry: run_pypsa() → RunResults dict
│   │       │   ├── full_outputs.py  schema-driven solved-output cache
│   │       │   ├── dispatch.py      carrier- and generator-level dispatch series
│   │       │   ├── expansion.py     capacity expansion delta (p_nom_opt − p_nom)
│   │       │   ├── market.py        merit order, CO2 shadow price, applied constraints
│   │       │   └── summaries.py     per-scenario / KPI summaries
│   │       ├── emission_charges/    emissions of a run and their price
│   │       ├── pathway.py           multi-period pathway planning helpers
│   │       ├── rolling.py           rolling-horizon helpers
│   │       ├── pypsa_schema.py      PyPSA-facing schema helpers (input/output attributes)
│   │       └── constants.py         carrier → colour map shared by builder + extractors
│   ├── results/                     a stored run read back: history, analytics, reporting
│   ├── analysis/                    reliability, prices, company, bidding, contracts, climate_risk
│   ├── tools/                       data (importers), forge, master
│   ├── settings/ plugins/           addresses of the app settings and stored keys; plugins and tab modules
│   ├── mcp/                         the light MCP program
│   ├── pypsa/                       forwards the old address of the engine, for plugins
│   ├── config/                      JSON config consumed by backend/app/project_settings/config.py
│   └── tests/                       pytest suite
│
└── frontend/
    └── Ragnarok_default/            default React/TypeScript UI (Vite 6 + TypeScript 5.8 + Jest 29)
        ├── package.json             npm project root
        ├── index.html               Vite HTML entry point
        ├── vite.config.ts           Vite dev proxy (`/api` → `127.0.0.1:8000`), production `build/` output, ExcelJS browser alias
        ├── jest.config.cjs          Jest 29 + `ts-jest` test configuration (`jest.polyfills.cjs` for jsdom)
        ├── public/                  static assets (`favicon.svg`)
        ├── scripts/                 build and docs generators (`build.mjs`, `generate-support-matrix.mjs`)
        └── src/
            ├── App.tsx              Root component: calls the hooks of the features, wires them to the views
            ├── index.tsx            ReactDOM entry point
            ├── index.css            Core CSS (design tokens in `:root`, scoped by component prefix)
            ├── app/                 what many functions use: shell/ (top bar, panels, tab registry), components/, hooks/,
            │                          charts/, map/, constants/, config/, workbook/ (ExcelJS), utils/, types/
            └── <part>/<function>/   screens, hooks, API client and logic of one function; the parts of the backend, and training/
```

One function is one folder, `<part>/<function>/`, with the same name in `backend/`, `src/`, `backend/mcp/tools/` and `backend/tests/`. The full list is in
[`module-map.md`](module-map.md), with the steps for a new feature; `backend/tests/app/test_module_map.py`
fails when a file stands outside it.

Per-module function reference for the backend is in
[`backend.md`](backend.md). Frontend component reference is in
[`frontend.md`](frontend.md).

---

## 3. Communication topology

Understanding which components talk to which is the single most important orientation
fact for plugin authors and contributors.

```
Browser (Ragnarok frontend)
  |
  |  REST JSON  (http://127.0.0.1:8000 — or a LAN server)
  v
Ragnarok backend  (FastAPI / HiGHS solver)
  |
  +-- backend plugins (3rd-party Python, installed at runtime,
  |                    run IN the backend process via /api/plugins/*)

Browser (Ragnarok frontend)
  |
  |  REST / fetch  (localhost:<plugin port> — registered per-plugin)
  v
Frontend plugin's own local server  (optional; any language/framework)
```

The rules:

| Link | Allowed |
|---|---|
| Frontend-plugin JS <-> Ragnarok frontend | Yes — frontend plugins run in the browser and call frontend APIs |
| Ragnarok frontend <-> Ragnarok backend | Yes — the only path to the solver and the session |
| Frontend plugin <-> Ragnarok backend | No — a frontend plugin needing server-side computation runs its own local server |
| Backend plugin <-> Ragnarok backend | In-process — installed via `/api/plugins/install`, dispatched through `backend/plugins/plugins.py` |

The **solve pipeline** is plugin-agnostic: `{sessionId, scenario, options}` arrives
at `POST /api/queue` and no plugin code executes at any solve stage. Backend
plugins act *before* the solve — their `transform`/`contribute` hooks write into
the server-side session under a strict contract: the hook receives a defensive
copy of the model, only its return value is persisted, and any hook exception
becomes a clean HTTP 400. See
[docs/plugin.md §16](plugin.md#16-backend-server-side-plugins).

The backend runs locally at `http://127.0.0.1:8000` or as a single-worker LAN
server. The frontend is the only browser-side client of the Ragnarok backend, so
deploying the backend on a server requires no plugin changes.

---

## 4. End-to-end data flow

```
1. OPEN
   User opens .xlsx → parseWorkbook() (SheetJS)
   → WorkbookModel { network, buses, generators, ... }   (all in React state)

2. EDIT
   TablesPane → updateRowValue / addRow / deleteRow / addColumn
   → mutates WorkbookModel in state (no backend call)

3. RUN
   Run button → RunDialog (modal)
   → first the one thing to solve (GET /api/session/run-choices), then the conditions it takes
   → user picks snapshotStart/End, snapshotWeight, carbonPrice, dryRun

   POST /api/session/model/static   the GUI syncs its workbook into the session
   POST /api/queue                  enqueue the run (POST /api/validate for a dry run)
   Body: RunPayload {
     sessionId: "default",         the queue snapshots the session model at submit
     scenario:  { constraints, constraintSpecs, carbonPrice, ... },
     options:   { snapshotStart, snapshotCount, snapshotWeight, ... }
   }

4. BACKEND
   _queue_pump starts the item in a spawned worker (_solve_worker)
   build_network(model, scenario, options)
     → attach buses, loads, generators, lines, links, transformers,
       storage_units, stores, global_constraints
     → attach time-series profiles (p_max_pu, p_min_pu, loads-p_set, inflow)
     → slice & weight snapshots

   extra_functionality applies constraintSpecs / custom_constraints

   network.optimize()  — HiGHS via PyPSA linopt
       (or rolling.optimize_windows / optimize_security_constrained)

   run_pypsa(model, scenario, options)
     → extract dispatch, emissions, prices, storage, line loading
     → per-asset details (generators, buses, storage_units, stores, branches)
     → merit order, CO2 shadow, capacity expansion delta
     → build RunResults dict

5. RENDER
   RunResults → React state (results)
   ResultsDashboard — fixed predefined charts (dispatch, load, price, storage …)
   AnalyticsPane (Analytics tab) — interactive map + user-defined chart cards
   Sidebar "Results" group — KPI summary cards
```

---

## 5. RunPayload schema

Sent as JSON to `POST /api/queue` and `POST /api/validate`. The browser sends `sessionId`
in place of `model`; the field list is in [backend.md §2.1](backend.md#21-requestresponse-models).

```json
{
  "model": {
    "network":            [{ "name": "my_network", ... }],
    "snapshots":          [{ "name": "2019-01-01 00:00", ... }],
    "carriers":           [{ "name": "solar", "co2_emissions": 0, ... }],
    "buses":              [{ "name": "Bus1", "x": 127.0, "y": 37.5, ... }],
    "generators":         [{ "name": "Solar1", "bus": "Bus1", "carrier": "solar", ... }],
    "loads":              [{ "name": "Load1", "bus": "Bus1", "p_set": 100, ... }],
    "lines":              [...],
    "links":              [...],
    "stores":             [...],
    "storage_units":      [...],
    "transformers":       [...],
    "shunt_impedances":   [...],
    "global_constraints": [...],
    "shapes":             [...],
    "processes":          [...],
    "generators-p_max_pu":   [{ "name": "2019-01-01 00:00", "Solar1": 0.85, ... }],
    "generators-p_min_pu":   [...],
    "loads-p_set":            [...],
    "storage_units-inflow":   [...],
    "links-p_max_pu":         [...]
  },
  "scenario": {
    "constraints": [
      { "id": "c1", "enabled": true, "label": "CO2 cap",
        "metric": "co2_cap", "carrier": "", "value": 1000, "unit": "ktCO2" }
    ],
    "constraintSpecs": [
      { "type": "carrier_share_min", "carrier": "solar", "value": 0.3 }
    ],
    "carbonPrice": 0
  },
  "options": {
    "snapshotCount": 24,
    "snapshotStart": 0,
    "snapshotWeight": 1
  }
}
```

Time-series sheets (`generators-p_max_pu` etc.) use the first column as the snapshot
label (`name` key) and subsequent columns keyed by component name.

---

## 6. WorkbookModel sheet index

| Sheet | Type | PyPSA component | Notes |
|---|---|---|---|
| `network` | static | `Network` attrs | name, co2_limit etc. |
| `snapshots` | static | `Network.snapshots` | `name` column = datetime strings |
| `carriers` | static | `Carrier` | `co2_emissions` in t/MWh |
| `buses` | static | `Bus` | `x`/`y` for map, `v_nom` |
| `generators` | static | `Generator` | `p_nom_extendable`, `capital_cost`, `marginal_cost` |
| `loads` | static | `Load` | static `p_set` (overridden by `loads-p_set`) |
| `lines` | static | `Line` | `bus0`, `bus1`, `s_nom`, `x`, `r` |
| `links` | static | `Link` | `bus0`, `bus1`, `p_nom`, `efficiency` |
| `stores` | static | `Store` | `bus`, `e_nom`, `capital_cost` |
| `storage_units` | static | `StorageUnit` | `bus`, `p_nom`, `max_hours` |
| `transformers` | static | `Transformer` | `bus0`, `bus1`, `s_nom`, `x` |
| `shunt_impedances` | static | `ShuntImpedance` | rarely used |
| `global_constraints` | static | `GlobalConstraint` | `type`, `carrier_attribute`, `sense`, `constant` |
| `shapes` | static | geometry | optional GeoJSON shapes |
| `processes` | static | custom | app-specific process metadata |
| `generators-p_max_pu` | time-series | `Generator.p_max_pu` | columns = generator names |
| `generators-p_min_pu` | time-series | `Generator.p_min_pu` | columns = generator names |
| `loads-p_set` | time-series | `Load.p_set` | columns = load names |
| `storage_units-inflow` | time-series | `StorageUnit.inflow` | columns = storage unit names |
| `links-p_max_pu` | time-series | `Link.p_max_pu` | columns = link names |

For the authoritative attribute counts per component (input static, input time-series,
outputs, map marker availability), see [SUPPORT_MATRIX.md](SUPPORT_MATRIX.md).

---

## 7. Process logic

### 7.1 Opening a workbook

Entry point: `handleOpenWorkbook` in `file/files/project_file/useWorkbookFile.ts`.

1. On Chromium, `showOpenFilePicker` returns a `FileSystemFileHandle`. On other
   browsers the hidden `<input type="file">` fires `handleImport` instead.
2. Either path calls `parseWorkbook(file)` in
   `src/app/workbook/workbook.ts`. SheetJS reads the `ArrayBuffer` via
   `XLSX.read(arrayBuffer, { type: 'array', cellDates: true })`.
3. `parseSheets` iterates every sheet, normalises the sheet name to a canonical key,
   and calls `XLSX.utils.sheet_to_json` with `defval: null`. Each cell passes through
   `normalizeCell`, which converts `Date` objects to ISO-8601 strings and coerces
   numbers and booleans.
4. The result is a `WorkbookModel` — a plain object keyed by sheet name, where each
   value is `GridRow[]`.
5. `normalizeInputDatesToIso` walks every temporal sheet and calls
   `normalizeSnapshotIso` (respecting the user's date-format setting), converting
   Excel date serials and `Date` objects to `YYYY-MM-DDTHH:MM:SS`.
6. `resetForNewModel` is the single choke point for loading any model into live state.
   It reads embedded pathway, rolling, and scenario config from the model, applies the
   active scenario's parameters to the React state sliders, and clears `results`,
   `resultsModel`, and `resultsContext`.

**Project import** (`handleImportProject`) follows the same path but calls
`parseProjectWorkbook`, which splits static component sheets into input columns (model)
and solved output columns (`outputs.static`). Private `RAGNAROK_*` sheets carry
settings, constraints, run-state, provenance, and plugin analytics, each decoded by its
own branch.

### 7.2 Editing the model

All model state lives in a single `model: WorkbookModel` React state value in
`app/session/useWorkingModel.ts`. Every mutation produces a new object; nothing is mutated in place.

`pushHistory()` snapshots the current model onto `undoStack` (capped at 50 entries).
`undo()` / `redo()` pop from the respective stacks. Keyboard shortcuts (`Ctrl/Cmd+Z`,
`Ctrl+Shift+Z`, `Ctrl+Y`) are wired only on the Model and Build tabs and are
suppressed when a text input has focus.

Core mutation helpers:

| Function | What it does |
|---|---|
| `updateRowValue(sheet, rowIndex, key, value)` | Single-cell edit |
| `bulkPaste(sheet, edits, extraRows)` | Multi-cell paste as one undoable operation |
| `addRow(sheet)` | Appends a row seeded from `getDefaultRowForSheet` |
| `deleteRow(sheet, rowIndex)` | Removes row by index |
| `moveRow(sheet, rowIndex, direction)` | Swaps row with its neighbour |
| `addColumn(sheet, col, defaultValue)` | Adds a column to every row if absent |
| `deleteColumn(sheet, col)` | Removes a key from every row |
| `renameColumn(sheet, oldCol, newCol)` | Renames a key across every row |
| `clearSheet(sheet)` | Replaces the array with `[]` |

Pathway config, rolling config, and scenario catalog are stored in their own React
state values. Three `useEffect` hooks write them back to the embedded `RAGNAROK_*`
model sheets only when a round-trip read detects an actual change, preventing
re-render loops.

### 7.3 Validation (dry run)

1. The user opens `RunDialog`, chooses what to solve, toggles "Dry run" on the second page, and clicks "Validate".
2. `handleRunModel` deep-clones the model and ISO-normalises timestamps via
   `prepareModelForBackend`, then posts `{ model, scenario, options }` to
   `POST /api/validate`.
3. `validate_case` in `backend/model/check/routes.py` calls `validate_model(payload)` from
   `backend/run/engine/network/validators.py`.
4. `validate_model` performs schema-driven checks without building a `pypsa.Network`:
   unknown sheets, duplicate names, required fields, bus references, numeric sanity,
   carrier references, and time-series column/snapshot alignment.
5. Returns `{ valid, errors, warnings, notes, snapshotCount, networkSummary }`.
6. The frontend stores the result in `validateResult` state and switches to the
   Analytics → Validation sub-tab.

### 7.4 The run lifecycle

#### Options assembly (frontend)

`handleRunModel` in `run/queue/useRunSubmit.ts` assembles:

- `scenario`: `{ constraints: enabled[], constraintSpecs: compiledSpec[],
  customDsl: string, carbonPrice, discountRate }`. `constraintSpecs` is the compiled
  JSON representation of Advanced Constraints (from the `RAGNAROK_CustomDSL` sheet
  and any plugin `contribute` output); `customDsl` is the raw DSL text accepted as a
  fallback.
- `options`: snapshot window (`snapshotStart`, `snapshotCount`, `snapshotWeight`),
  solver settings (`solverThreads`, `solverType`), feature flags (`forceLp`,
  `enableLoadShedding`, `loadSheddingCost`), backend selector (`backend: 'pypsa'`),
  `pathwayConfig`, `rollingConfig`, `stochasticConfig`, `securityConstrainedConfig`,
  `carbonPriceSchedule`.

#### Starting the job (`POST /api/queue`)

1. `enqueue_run` in `backend/run/queue/routes.py` receives `RunPayload`. It validates the backend
   name (`get_backend`, unknown names return 400).
2. `_resolve_payload_model` copies the session model into the payload, so later session
   edits cannot change a queued run. `_refuse_invalid_model` rejects a model that fails
   the pre-run checks.
3. `_enqueue_payload` writes the queue item and returns `{id, status, position}`.
   `?staged=true` parks the item as `staged` until the user starts it.
4. `_queue_pump` (an asyncio loop) fills free slots up to the queue concurrency. Each
   item runs `_run_queue_item`, which starts a `multiprocessing` `spawn` child running
   `_solve_worker`. The worker calls `backend.run(model, scenario, options)` (which calls
   `run_pypsa`).
5. On success the run is stored in the run store (History, `GET /api/runs`).

#### Polling (`GET /api/queue`)

The GUI refreshes `GET /api/queue` while items are active and notifies the user when one
finishes. The concurrency setting is read from `GET /api/queue` and changed with
`POST /api/queue/concurrency`. The finished run is then loaded from History:
`GET /api/runs/{name}` and `GET /api/runs/{name}/analytics`.

A running job also carries `progress`, and a queued, staged or running one `estimate`:

- `progress` (`backend/run/queue/progress/solve_progress.py`): `phase` (`building`, `solving`, `crossover`, `results`) plus what HiGHS
  last wrote to its log. The worker writes `progress.json` at phase changes and HiGHS writes `solver.log`, both in the
  job's queue folder; the endpoint reads them. Interior point gives `iteration`, `error` and `fraction` (decades of
  error closed toward 1e-8, not a share of the time), simplex `iteration`, a MILP `gap`, PDLP nothing. Rolling horizon
  gives `solveIndex` / `solveCount` and, from the third window, `remainingSeconds` at the average window time. A pathway
  run is one problem, so it has no per-period progress. `null` for backends that report nothing. On Windows HiGHS
  cannot open a log in a folder whose path has characters outside the system code page: such a job shows its phase only.
- `estimate` (`backend/run/queue/progress/estimate.py`): median duration of up to 5 stored runs with the same solver, unit
  commitment and run modes and within 25 % in snapshots and in components. `null` when there are none; runs stored
  before `solveProfile` was recorded in the run meta do not count.

#### Cancel, rerun, delete

`POST /api/queue/{item_id}/cancel` cancels a queued item or kills a running worker. The queue
row and its payload are kept. `POST /api/queue/{item_id}/rerun` runs the item again in place.
`DELETE /api/queue/{item_id}` removes the queue row and its payload. It does not delete History entries.

### 7.5 Network build: `build_network`

`build_network(model, scenario, options)` in `backend/run/engine/network/__init__.py`
returns `(network, notes)`. This is the sole public entry for network assembly;
internal sub-modules are not imported directly from outside `network/`.

1. **Parse options.** `parse_pathway_config` and `parse_stochastic_config` build typed
   config objects.
2. **Create the network.** `pypsa.Network()` is instantiated. `_apply_network_sheet`
   applies the `network` sheet (name, CRS) from a runtime-import allow-list.
3. **Build the snapshot index.** `snapshots_index` reads the `snapshots` sheet. For
   pathway mode with `explicit_period_column`, it constructs a
   `pd.MultiIndex(["period", "timestep"])`. For single-period mode it deduplicates
   labels and calls `pd.to_datetime`. `_apply_pathway_config` calls
   `network.set_investment_periods` and populates `investment_period_weightings`.
4. **Add components.** `_ordered_component_sheets` returns all component sheets in
   dependency-safe order (carriers → buses → everything else). For each sheet: rows
   without a `name` are dropped; a DataFrame is built; schema-driven column filtering
   removes non-input attributes; `_drop_broken_bus_refs` removes rows with invalid bus
   references; `_ensure_carriers` auto-adds missing carriers; `network.add(cls, names,
   **kwargs)` bulk-inserts.
5. **Attach time-series sheets.** Every model key containing `-` is parsed as
   `list_name-attr`. Each sheet is converted to a DataFrame aligned to
   `network.snapshots` (including period-broadcast for pathway mode) and stitched onto
   `network.<list_name>_t.<attr>`.
6. **Snapshot window.** `snapshotStart` / `snapshotCount` slice `network.snapshots` and the workbook's
   weightings are kept. There is **no stride**: `snapshotWeight` above 1 is refused (resolution is the visible
   Model → Time → Temporal clustering transform). The test-run sampling module (`backend/run/engine/sampling.py`) writes sampled snapshots
   and weightings when `samplingConfig` is on. For pathway mode the full snapshot set is kept.
7. **Period-factor scaling.** Annual energy caps (`*_sum_min`, `*_sum_max`) are scaled
   by `min(modelled_hours / 8760, 1.0)` so they are proportional to the modelled
   window.
8. **Carbon price.** `apply_carbon_price` adds `price × emission_factor` to each
   emitting generator's marginal cost in both static and `_t` frames. A varying
   schedule is always written to `_t`.
9. **Cost basis: one column is converted.** `capital_cost` (PyPSA's periodised cost per modelled horizon),
   `overnight_cost` (annuitised by PyPSA: `overnight × annuity(discount_rate, lifetime) × n.nyears`) reach PyPSA
   exactly as the workbook holds them (`pypsa.costs.periodized_cost`). `fom_cost` is per year in the workbook and
   per horizon in PyPSA, so `build_network` multiplies it by `n.nyears` (`backend/app/retirement/fixed_cost.py`);
   a run whose investment periods have different lengths is refused, as PyPSA does for `overnight_cost`. The builder only checks that an `overnight_cost` row carries its own
   `discount_rate` and refuses the run otherwise (Forge → Fill discount rate writes it). See
   [The core is a PyPSA shell](#the-core-is-a-pypsa-shell).
10. **Time units.** `RAGNAROK_TimeUnits` (and the `rampConfig` default rate) become PyPSA's per-snapshot ramps and
    UC times with the weights the solve uses (`backend/run/engine/network/time_units.py`).
11. **Force-LP** is PyPSA's `linearized_unit_commitment` (set in `optimise_options`); nothing is cleared in the
    model. A `maintainable` unit refuses the run with the visible step that relaxes it.
12. **Load shedding.** `n.optimize.add_load_shedding` adds a `"<bus> load shedding"` generator per bus
    (carrier `LoadShedding`) when `enableLoadShedding` is true.
13. **Stochastic expansion.** `apply_scenarios` calls
    `network.set_scenarios(weights)` and applies per-scenario overrides to both static
    and dynamic frames.

### 7.6 Solve branch logic in `run_pypsa`

`run_pypsa(model, scenario, options)` in `backend/run/engine/results/__init__.py`
orchestrates the solve after `build_network` completes. This is the sole public entry
for result extraction.

**Mode selection and mutual-exclusion checks** happen first. The function raises
HTTP 400 if stochastic + rolling, or SCLOPF + rolling/stochastic/pathway are combined.

**`extra_functionality(n, snapshots)`** is a closure passed into every solve call. It
calls `apply_custom_constraints` to apply UI-authored point-and-click constraints, then
applies `constraintSpecs` via `apply_constraint_specs`, or falls back to
`apply_dsl_constraints` for raw DSL text when `constraintSpecs` is absent. All
constraint additions are made to `n.model` (the linopy model) before the solver runs.
The backend is plugin-agnostic: no plugin code executes at any solve stage.

**Solve branches:**

| Mode | PyPSA call |
|---|---|
| Rolling horizon | `rolling.optimize_windows(network, windows, multi_investment_periods, ...)`: one `network.optimize` per window, stops at a failed one |
| Security-constrained (SCLOPF) | `network.optimize.optimize_security_constrained(...)` |
| Single-period or pathway | `network.optimize(multi_investment_periods=pathway.enabled, ...)` |

All three receive `solver_name="highs"`, a `solver_options` dict (threads,
simplex/IPM), and `extra_functionality`.

If the solver returns without raising but the solve condition is not `'optimal'`, the
backend raises HTTP 500 with a diagnostic message identifying common causes (placeholder
`1e12`/`inf` values, conflicting constraints).

### 7.7 Result extraction: `run_pypsa` to `RunResults`

After the solve, `run_pypsa` assembles the `RunResults` dict. The extraction runs
entirely in the backend worker process before the result is placed in the
multiprocessing queue.

| Output field | Source |
|---|---|
| `dispatchSeries`, `generatorDispatchSeries` | `build_dispatch_series` in `run/engine/results/dispatch.py` |
| `systemPriceSeries`, `systemEmissionsSeries` | `system_price_series` / `build_price_emissions_series` in `dispatch.py`. Price: bus marginal prices weighted by `n.statistics.withdrawal` (the per-snapshot form of `n.statistics.prices(weighting="load")`); the run average is `runMeta.averageSystemPrice` = `n.statistics.prices(weighting="load")`. Emissions series: generators only (storage depletion is a stock change, in the total). |
| `curtailmentSeries`, `generatorEnergy[].curtailmentMwh` | `n.statistics.curtailment` via `curtailment_mw_by_generator` in `dispatch.py`: `max(p_max_pu * p_nom_opt - p, 0)` for generators with a time-varying `p_max_pu`, load shedding excluded, units outside their build/lifetime window masked in multi-period runs (PyPSA does not mask them). Energy uses the `generators` snapshot weights. |
| `dispatchByUnit` | `electricity_dispatch_by_unit` + `unit_dispatch_energy` in `dispatch.py`: MWh of every unit behind the dispatch by carrier (generators on electricity buses with load shedding and demand reductions, and conversion Links / Processes), so both have the same total. `generatorEnergy` is supply only |
| `metricDefinitions` | `metric_definitions` in `dispatch.py`: unit + one-line definition of every field whose meaning follows PyPSA |
| `storageSeries` | `build_storage_series` in `dispatch.py` |
| `carrierMix` | `carrier_supply_mwh` in `dispatch.py`: `n.statistics.supply` into the electricity buses, by carrier (generators, plus conversion Links / Processes). PyPSA applies the snapshot weightings; the per-snapshot `dispatch_by_carrier` series only draw the stack |
| `costBreakdown` | Fuel and load-shedding cost = `n.statistics.opex` (`generator_operating_cost`, includes `*_piecewise_opt`); carbon cost = the declared carbon term at the solution (`emission_charges.carbon_cost_by_generator`); expansion CAPEX / fom = `n.statistics.capex` / `fom` |
| `runMeta.totalCost` | Sum of the `costBreakdown` terms before rounding (currency), with the terms too small for a line of their own. The lines are rounded to whole units, so take the difference of two runs from this number (`cost_breakdown.total_cost`, which adds up the lines of a run stored before the key existed). Absent where a payload has no cost breakdown |
| `runMeta.modeledHours`, `runMeta.snapshotWeights` | `sum` and the list of `snapshot_weightings["generators"]`: PyPSA's own hours per snapshot (a sampled run is not `count x one weight`); the browser multiplies a window sum by each snapshot's own weight |
| `GET /api/runs/{name}/derived`, per-asset `summary` of `/assets`, `/analysis/load-analysis` | `run/engine/results/run_statistics.py`: `n.statistics.supply` / `opex` / `curtailment` / `withdrawal` / `prices(weighting="load")` per generator, bus and Process on the network rebuilt from the stored outputs, plus the carbon term and `primary_energy` emissions |
| `nodalBalance` | Per-bus average load and generation |
| `lineLoading` | Peak `\|p0\| / s_nom_opt * 100` for lines, links, transformers (a peak ratio; `n.statistics.transmission` is net MWh and does not replace it) |
| `meritOrder` | `build_merit_order` in `run/engine/results/market.py` |
| `co2Shadow` | `build_co2_shadow` in `market.py` |
| `emissionsBreakdown` | `build_emissions_breakdown` in `backend/run/engine/emission_charges/breakdown.py`, on PyPSA's `primary_energy` accounting (`primary_energy_emissions` in `backend/run/engine/emission_charges/accounting.py`): generators `sum(w * p / efficiency) * co2_emissions` (signed, investment-period `years` weight in a multi-period solve), plus non-cyclic StorageUnits/Stores `co2_emissions * (initial - final stock)`. `totalTco2` equals the left-hand side of a `primary_energy` GlobalConstraint. **Link and Process flows are deliberately not counted**: PyPSA does not count them, and the fuel-supply generator already carries the fuel's emissions, so emissions stay at the fuel generator. Per-owner emissions (`companyBreakdown`, `companyStatement`) allocate the same terms to owners (`unassignedEmissionsTonnes` = untagged remainder), so they sum to the total. |
| `generatorEconomics` | `build_generator_economics` in `run/engine/results/market.py`: generators, storage units and **Processes** (`processes`: net port value at nodal prices, `marginal_cost * p`, capex of extendable ones). Revenue, supply/withdrawal and capacity factor are `n.statistics.revenue/supply/withdrawal/capacity_factor` per asset and investment period (`run/engine/results/stat_metrics.py`; money x period objective weight; inactive assets 0); `capturePrice` = revenue / supply (`market_value`); variable cost stays on the dense marginal cost (carbon adder, piecewise overlay). Company finance (`results/analysis/company/finance.py`) takes Process owners through the same `process_assets` rule |
| `expansionResults` | `build_expansion_results` in `run/engine/results/expansion.py`: `capex_horizon` = `n.statistics.capex` over the modelled horizon, `capex_annual` = that / `n.nyears` (per year, the only conversion), plus `capex_expanded` / `capex_installed` (new vs sunk), `overnight_total`, `fom_total`, `capital_cost` = `c.capital_cost`; every field is read from PyPSA |
| `pathway.summaries` | `_pathway_period_summaries` in `run/engine/results/summaries.py` |
| `outputs` | `build_full_outputs(network)` in `run/engine/results/full_outputs.py` |

**`build_full_outputs`** is the schema-driven full extraction pass. It walks every
component in `load_pypsa_schema()`, splits output attributes into static vs series
categories, and emits:

- Static output attributes (e.g. `p_nom_opt`, `mu_upper`) into
  `static_out[list_name][component_name][attr]`.
- Time-series output attributes (e.g. `p`, `state_of_charge`, `marginal_price`) into
  `series_out["<list_name>-<attr>"]`, with one row per snapshot keyed by component
  name.

The shape mirrors the input model format so the same workbook parser handles project
export/import round-trips.

**`summary`** is a six-item list of human-readable KPIs: installed capacity, peak
demand, reserve position, peak price, system emissions, transmission stress.

**`runMeta`** carries `totalCost`, `snapshotCount`, `snapshotWeight`, `modeledHours`,
`planningMode`, `investmentPeriods`, and embedded rolling/pathway descriptors.

### 7.8 Rendering results in the frontend

**`displayResults` memo** in `app/runs/useShownRun.ts` is the single transformation point from raw
`results` to display-ready data.

- The stored run's analytics payload is the base. The browser computes no metric.
- For pathway results the selected period's payload (`GET /api/runs/{name}/period/{period}`,
  produced from that period's slice of `n.statistics`, see 7.11) is spread over it, with
  loading and error state shown next to the period selector.
- `assetDetails` is the server's per-asset record set (`GET /api/runs/{name}/assets`), loaded
  for the asset kinds the dashboard layout needs.

**`analyticsModel`** is `resultsModel ?? model`. When `resultsModel` is set (after a
run or after restoring a history entry), analytics use the frozen topology snapshot
rather than the live editable model.

### 7.9 Run history

History is stored on the server. Every successful solve is written to the run store
(`backend/results/results/history/run_store.py`, one SQLite file per run) and listed by `GET /api/runs`. The
GUI loads an entry's analytics on demand (`GET /api/runs/{name}/analytics`). It renames
and deletes entries with `POST /api/runs/{name}/rename` and `DELETE /api/runs/{name}`.

### 7.10 Export and import pipelines

Workbook and LP exports open `showSaveFilePicker` (Chromium) or fall back to a programmatic `<a>`
download; the other exports use the download (`file/files/project_file/files.ts`).

**Export Project (inputs + outputs as one xlsx)**

`buildProjectWorkbook` writes every static component sheet merged with solved output
columns, all input and output time-series sheets, embedded config sheets
(`RAGNAROK_PathwayConfig`, `RAGNAROK_RollingConfig`, `RAGNAROK_Scenarios`), and
private metadata sheets (`RAGNAROK_ResultMeta`, `RAGNAROK_Settings`,
`RAGNAROK_Constraints`, `RAGNAROK_RunState`, `RAGNAROK_Provenance`). The file is an
ordinary `.xlsx` that PyPSA can import natively.

**Export Result Workbook**

The backend writes the result workbook of a stored run (`backend/results/results/history/export_jobs.py`).

**Export / Import CSV Folder**

Each sheet is written as a separate CSV into a zip archive via `exportModelAsCsvFolderZip`
in `src/model/editor/logic/csvFolder.ts`.

**Export / Import netCDF and HDF5**

Both formats require a backend round-trip because the browser has no native parser.

- Export: the frontend POSTs the current model to `POST /api/export/netcdf` or
  `/api/export/hdf5`. The backend calls `build_network` (no solve), then
  `network.export_to_netcdf` or `network.export_to_hdf5`, and returns the bytes.
- Import: the frontend uploads the file to `POST /api/import/netcdf` or
  `/api/import/hdf5`. The backend reads it via `pypsa.Network().import_from_netcdf`
  or `import_from_hdf5`, then serialises the network back into the `{sheet: rows[]}`
  format via `_network_to_model_json`. A file written after a solve carries its solution:
  the server lifts it into a stored run (`solved_network_to_bundle` in
  `run/engine/results/derive_outputs.py`: `network_to_model` + `build_full_outputs`, `pathwayConfig` read
  from `investment_period_weightings`, `buildVersion` 2 because a PyPSA-native file is already on
  PyPSA's cost semantics) with `origin="netcdf_import"`, and the response carries
  `runName`. An unsolved file returns `runName: null`.

**Imported results are stored runs**

Every result-bearing import (`POST /api/import/project/load`, `/api/import/result`,
`/api/import/netcdf`, `/api/import/hdf5`) ends in `_store_bundle_as_run` (`results/results/history/import_results.py`): the
bundle's analytics are kept verbatim when it carries them, else derived from its outputs
(`derive_results_from_outputs`, then `derive_imported_result`, then the raw outputs), and
the run goes through `run_store.store_run`. Why a stored run and not a stateless "derive
this upload" endpoint: one code path serves solved and imported results (KPIs, companies,
assets, metrics, period views, statistics, comparison, export, the Bifrost / MCP tools all
take a run name); the upload is parsed and derived once; the result survives a refresh and
appears in History; and the browser holds no raw outputs, so it computes no metric. The
cost is one History entry per imported results file.

### 7.11 Pathway (multi-year) planning

Pathway mode enables multi-investment-period capacity planning across several years.
`parse_pathway_config` builds a `PathwayConfig` from `options.pathwayConfig`. The
snapshot index becomes a `pd.MultiIndex(["period", "timestep"])` when
`snapshot_mapping_mode == "explicit_period_column"`. `network.set_investment_periods`
and `investment_period_weightings` are populated from the pathway period objects.
`network.optimize(multi_investment_periods=True)` lets PyPSA handle investment-period
coupling natively. `_pathway_period_summaries` groups the snapshot MultiIndex by
`period` and computes per-period total dispatch, emissions, average price, peak load,
and objective weight.

A single period's view is a server payload: `GET /api/runs/{name}/period/{period}` rebuilds
the stored run's network from its model and outputs (`network_from_outputs` semantics,
multi-period rows keyed on `(period, timestep)`), takes the period's slice
(`period_view_network`: `Network.copy(snapshots=, investment_periods=[p])`) and runs the same
`_build_solved_payload` extraction as a solve. The rules are those of `run/engine/results/stat_metrics.py`:
assets outside their build/lifetime window are masked, money (fuel, carbon, CAPEX, revenue) is
weighted by the period's `objective` weight, energy is summed, emissions carry the `years`
weight. `kpis`, `companies`, `assets` and `metrics` take the same `period`. The MCP tool is
`get_period_results`.

### 7.12 Rolling horizon

`parse_rolling_config` builds a `RollingConfig` from `options.rollingConfig`; the window and overlap are given in
hours (`horizonHours` / `overlapHours`) and `resolve_rolling` converts them to PyPSA's snapshot counts with the weights
the run uses (`ceil(hours / step)`); old presets with snapshot counts pass unchanged. Cyclic storage is refused
(visible step `POST /api/model/make-noncyclic`); the terminal-SOC soft target is an explicit option, default off.
PyPSA carries storage, dispatch and commitment across windows, so ramps and minimum times are coupled natively.
`_rolling_window_summaries` pre-computes window metadata before the solve so the
result payload carries it even if the solve raises. The solve is
`rolling.optimize_windows(network, windows, multi_investment_periods, ...)`,
which stops at the first window without a solution; `maintainable` units are refused. Rolling horizon and stochastic mode cannot be combined.
Rolling horizon and SCLOPF cannot be combined.

### 7.13 Stochastic mode

`parse_stochastic_config` builds a `StochasticConfig` from `options.stochasticConfig`.
`apply_scenarios` calls `network.set_scenarios(weights)` to expand all frames to a
`(scenario, name)` MultiIndex, then applies per-scenario `ScenarioOverride` objects.
After the solve, `per_scenario_summaries` reads `n.statistics.opex` / `supply` (they keep the
`scenario` level, unweighted by probability) plus the carbon module's per-scenario term. Scenario
weights must sum to 1 (PyPSA's rule; the run is refused otherwise, the Stochastic section has a
visible *Normalise weights* button). `collapse_to_representative_scenario` then slices all static and dynamic frames
to the highest-weight scenario, restoring the deterministic shape that all downstream
extraction code expects.

### 7.14 Security-constrained (SCLOPF)

When `securityConstrainedConfig.enabled` is true, the solve is
`network.optimize.optimize_security_constrained(...)`. PyPSA enforces N-1 security by
adding line-loading constraints for each passive branch. SCLOPF cannot be combined with
rolling horizon, stochastic mode, or pathway mode.

---

### The core is a PyPSA shell

Ragnarok's core hands data to PyPSA and receives and presents the results. **It never reimplements
something PyPSA does.** Features PyPSA lacks live in modules or plugins, which process the user's data and
send it to PyPSA as visible inputs in the workbook. Workbook columns carry PyPSA's semantics exactly:

| Column | Meaning (`pypsa/costs.py`) | What Ragnarok does |
|---|---|---|
| `capital_cost` | periodised cost per unit **for the modelled horizon** | passes it through as is: no annuity, no scaling |
| `overnight_cost` | upfront price; PyPSA computes `overnight × annuity(discount_rate, lifetime) × n.nyears` | passes it through; refuses a row with no `discount_rate` |
| `fom_cost` | fixed O&M **per horizon**, added unscaled | holds it **per year** and multiplies by `n.nyears` |

* `build_network` is the *run* builder (window, load shedding, time-units conversion ...; it records the carbon price for the carbon-pricing module and runs the annual-budgets module, neither converts a PyPSA attribute);
  `build_components` is the pure 1:1 hand-over used by every build that is serialised back to a workbook
  (Forge transforms, netcdf / h5 export). Neither converts a cost.
* Reports read PyPSA: `n.statistics.capex / expanded_capex / installed_capex / overnight_cost / fom`,
  `c.capital_cost` / `c.periodized_cost` / `c.annuity`. The one arithmetic left is `/ n.nyears` where a per-year
  figure is shown, and the field says so (`capex_annual`).
* A module that needs a conversion does it on its own input and writes the result visibly: the plant and
  P2X templates write `overnight_cost`, `lifetime`, `discount_rate` and `fom_cost` (yearly
  O&M), and leave `capital_cost` blank. Their annuity is
  `capital_recovery_factor` of `backend/app/discounting`, equal to `pypsa.costs.annuity`.
* The discount rate is a column. Settings → Discount rate is a Forge action ("Fill discount_rate") that writes
  it into the rows; nothing is filled in at run time.
* **Modules that send PyPSA what it lacks** (the carbon price and yearly budgets are not PyPSA features):
  * `backend/run/engine/emission_charges/`: `price × co2 / η × p` as a declared objective term (`extra_functionality`, run option
    `options.carbonPricing.enabled`); fuel cost is `n.statistics.opex`, carbon cost is the term at the solution.
  * `backend/market/policy/limits/annual_budgets/`: yearly `e_sum` / GlobalConstraint budgets (`RAGNAROK_AnnualBudgets`) written as `annual × Σw / 8760`
    into the PyPSA column, visibly; Market → Policy → Limits → Annual budgets.
  * `backend/market/market/fuel/`: fuel price series (`RAGNAROK_FuelPrices`, `carriers.fuel_cost_thermal`) and VOM (`RAGNAROK_VariableOM`) written at run time as
    `generators_t.marginal_cost` / `links_t.marginal_cost` (`fuel / η + VOM`; a Link with a supplier carries `VOM × η`), run option `options.fuelCosts.enabled`;
    results `fuelCosts` (fuel / VOM / carbon split, ex-post LCOE); the importer and the merge step no longer write `marginal_cost`.
* **Modules that send PyPSA what it counts in snapshots (steps 4 and 5)** (`docs/backend.md` §5.13). PyPSA weights costs, energy, `e_sum`, storage, maintenance, Link / Process delay,
  load shedding, multi-period years and all statistics by the snapshot weightings, and counts snapshots in ramps, UC times and the rolling window; core passes the weights through and:
  * **resolution** is the Forge temporal transform (resample = block means, downsample = PyPSA's point sampling): it writes snapshots, weightings and series into the workbook; the Run dialog's
    Resolution buttons call it; there is no run-time stride. **Weightings from the spacing** is a visible action (snapshots sheet, import, Forge, offered by the `weighting_spacing` warning);
  * **test-run sampling** (`sampling.py`) writes sampled snapshots, `objective` / `generators` = window / kept, `stores` physical, and scales start-up costs;
  * **time units** (`RAGNAROK_TimeUnits`): ramps per hour / minute and UC times in hours, converted at solve time with the actual weights; PyPSA's own constraint enforces them;
  * **rolling** in hours, cyclic storage refused with a visible fix, terminal SOC an explicit option (default off); **Force-LP** = `linearized_unit_commitment`; **load shedding** = `n.optimize.add_load_shedding`
    identified by carrier (`app/utils/shedding.py`, legacy names still read).
* **Everything else PyPSA lacks is a module behind the hook registry (step 7)**: `run_pypsa` is build, optimise, store. Operating reserves, custom constraints and the DSL,
  RFNBO and co-firing matching, stochastic overrides and collapse, demand response, the market studies (simulation, merchant, bidding, PPA, LMP split), the company views, the adequacy
  Monte Carlo, emissions accounting and the infeasibility diagnosis each live in `backend/<part>/<function>/` and plug in through `backend/app/hook_registry/module_hooks.py`: a declared constraint
  contribution, a build step, or a study that reads the solved network. The core imports no module by name and the host runs with zero modules. The hook kinds, the module list and
  the guards that keep the boundary are in `docs/backend.md` §5.14 (one home for the contract).
* Workbook schema version: the model sheet `RAGNAROK_Schema` (`ragnarok_schema_version`). Schema 1 (implicit)
  held an overnight price in `capital_cost` and annuitised it at run time; it is migrated once, visibly, when
  such a workbook is loaded (`backend/run/engine/network/cost_basis.py`, `docs/backend.md` §5.11). Stored runs carry
  `options.buildVersion` (5 now: `fom_cost` per year; 4 = temporal and operations modules; 3 = carbon module + annual budgets); a run before 2 is re-derived through the cost migration, in memory, and a run before 3 has its annual `e_sum` scaled as it was solved (`legacy_e_sum_scale`). Schema 3: annual `e_sum` values move into `RAGNAROK_AnnualBudgets`. Schema 4: ramps / UC times typed per snapshot by the plant templates (and per-hour ramp overrides of an enabled `rampConfig` preset) move into `RAGNAROK_TimeUnits`; a stored run before 4 is re-derived with the stride and sampled weights it was solved with (`run/engine/network/legacy_window.py`). Schema 5: `fom_cost` is per year; values that a builder had written for the horizon are divided by its years once, typed values are kept and listed for review; a stored run before 5 is re-derived with `fom_cost` as it was solved.

## 8. Constraints

Ragnarok has three distinct constraint mechanisms, all of which converge at
`extra_functionality` inside `run_pypsa`. The backend is unaware of which mechanism
produced any given constraint.

### Standard constraints (`global_constraints` sheet)

Native PyPSA `GlobalConstraint` rows live in the `global_constraints` workbook sheet.
They are imported by `build_network()` directly into `network.global_constraints` and
applied by PyPSA's own optimizer without any special backend logic.

### Advanced constraints (custom DSL to `constraintSpecs`)

The Constraints workspace tab exposes a text-based DSL. Before submission, the frontend
compiles the DSL text into a `constraintSpecs` JSON array via `dslToSpecs()` in
`src/market/policy/constraints/logic/dsl.ts`. The `constraintSpecs` array is sent inside
`scenario.constraintSpecs` in the `RunPayload`. The backend applies them via
`apply_constraint_specs()` in `backend/market/policy/constraints/constraint_dsl.py` inside
`extra_functionality`. Older payloads that still contain raw DSL text in
`scenario.customDsl` are accepted; when both are present both are applied, a line that a
spec already states once.

### Plugin-contributed constraints

A plugin's `contribute` hook may return a `constraints` array of DSL strings alongside
optional sheet rows. `PluginDetail` appends those strings to the live `customDsl` state
(prefixed with a `# plugin-name` comment), or the plugin may produce a
`RAGNAROK_CustomDSL` sheet via `contribute`; the frontend merges that sheet into
`customDsl` in the same way. Either path passes through the same `dslToSpecs()`
compilation step and arrives at the backend as part of `constraintSpecs`,
indistinguishable from constraints the user typed directly. There is no separate plugin
execution stage on the backend.

---

## 9. Plugin runtime

Two plugin kinds exist; both are installed from the Plugins tab (the single
"Install plugin…" button auto-detects the package kind) and Ragnarok ships
zero of either — plugins are purely 3rd-party. For full authoring detail see
[`docs/plugin.md`](plugin.md).

### 9.0 Where a plugin can touch the system

The complete involvement map. Every plugin touchpoint, what the plugin sees
there, what it can change, and what contains it. Anything not in this table is
out of a plugin's reach by construction — most importantly **the solve**:
`POST /api/queue` executes zero plugin code, for either kind.

Lifecycle of a backend plugin:

```
install (.zip upload)            discovery (registry scan)
  └─ extracted, zip-slip checked   └─ plugin.py top-level code EXECUTES in-process
                                      (every backend start / registry refresh)

form open                        apply                            after solve
  ├─ options(name,cfg,ctx)         ├─ transform(model,cfg) ──┐      └─ analyze(result,cfg)
  ├─ <action>(cfg) → cfg patch     └─ contribute(model,cfg) ─┤
  └─ file upload → scratch dir                               ▼
                                     ONLY the RETURN VALUE is persisted
                                     into the session (input is a copy)
solve (POST /api/queue)
  └─ no plugin involvement — the solve pipeline is plugin-free
```

| Touchpoint | Kind | Runs when | Plugin sees | Plugin can change | Containment |
|---|---|---|---|---|---|
| Install / discovery | backend | upload; every backend start | — (top-level code executes) | anything (it is in-process Python) | zip-slip check; broken plugin logged + skipped; **trust boundary** — install = code execution by design |
| Install | frontend | upload | — (no code runs at install) | the project's app state (`ragnarok:fe-plugins:installed`) | package parsed, evaluated only on use; one that came with a project or from an agent runs only after consent in that browser |
| Config form render | both | Plugins tab | — (manifest JSON only, no code) | — | schema-driven renderer; no plugin markup |
| `options(name, config, ctx)` | backend | select opens / dependency changes | form config; read-only session via `ctx.distinct` / `ctx.sheet_page`; own scratch dir | nothing — returns option rows | errors → HTTP 400 |
| `<action>(config)` named hook | both | action button click | form config (+ scratch dir, backend) | a `config` patch written back into the **form** (user-visible, nothing persisted) | errors → 400 / toast |
| `transform(model, config)` | both | "Apply to model" / action with `hook:"transform"` | **defensive copy** of the model | session model — via return value ONLY | copy + return-only; errors → 400 / toast |
| `contribute(model, config)` | both | apply | defensive copy of the model | merged sheets / appended DSL — via return value ONLY | same as transform |
| `analyze(result, config)` | both | Output tab / results change | the run result it is handed | nothing — returns display data; host renders all markup | errors → 400 / toast |
| Data-file upload | backend | file picker | own scratch dir `plugin_files/<id>/` only | files in that dir | path injected by host; dir removed on uninstall |
| Own local server | frontend | `plugins.env` launch | whatever its process can | its own process | separate OS process; never contacted by the Ragnarok backend |
| Solve | — | `POST /api/queue` | — | — | **no plugin code executes** |

**The trust boundary, stated plainly.** Everything in the Containment column is
*behavioral* containment (what the framework persists, how errors surface). It
is not a sandbox. A backend plugin runs as full Python inside the backend
process: nothing stops it from importing `backend.app.session.model_store` and writing
the session directly, blocking a worker thread forever, or exhausting memory —
the containment above keeps *honest* plugins from corrupting state by accident,
not hostile ones from doing harm. Likewise a frontend plugin is JavaScript
evaluated in the page and can reach the whole app. Installing a plugin of
either kind is executing trusted code; on a LAN deployment, only install
plugins you trust. Hard isolation (subprocess hook workers with timeouts,
Web-Worker sandboxing) is deliberate future hardening, not a current property.

### 9.1 Frontend plugins (browser)

A frontend plugin is a `.zip` package containing at minimum a `module.json`
manifest. The package is installed into browser `localStorage` by
`useFrontendPlugins()` in `plugins/frontendPlugins.ts` and saved in the project with every
other setting; `/api/session/frontend-plugins` reads and writes the same list for an agent. Code that did not come
in through the Plugins tab of this browser waits for the person's consent (`logic/trust.ts`). There is no enable/disable toggle; a plugin is either installed or
not.

**JS hook contracts** (all run in the browser, called from `PluginDetail.tsx`):

| Hook | When called | Effect |
|---|---|---|
| `transform(model, config)` | "Apply to model" button | Replaces the entire `WorkbookModel` in React state |
| `contribute(model, config)` | "Apply to model" button | Merges sheets and appends DSL constraint lines |
| `analyze(result, config)` | After each successful solve | Returns display data rendered in the plugin's Output tab |
| Named hooks (e.g. `connect`) | Action-type field button | Returns `{ ok, message }`; used for server health checks |

`transform` and `contribute` are mutually exclusive per plugin. `analyze` runs
automatically when `results` changes. Plugin actions mutate React model state directly
in the browser before any run is submitted. The `RunPayload` sent to `POST /api/queue`
contains only the resulting `{model, scenario, options}` — the backend never sees
plugin identity.

**Optional local plugin server.** A plugin may declare a `server` block in its
`module.json` (`run`, optional `cwd`, `port`, `health` fields). To auto-start the
server, the user adds a line to the Ragnarok project's `plugins.env` file at the
project root (next to `run.command`) in the form:

```
<absolute path to server dir>|<run command>
```

`run.command` reads `plugins.env` at startup and starts each listed server in a
subshell, activating the server directory's `.venv` if present. The plugin's frontend
code then contacts the server directly over localhost. The Ragnarok backend is not
involved.

`PluginDetail` renders a "Server setup" advisory when the manifest declares a `server`
block, showing the exact `plugins.env` entry the user needs to add.

### 9.2 Backend plugins (server-side)

A backend plugin is a `.zip` of Python (`manifest.json` + `plugin.py`, plus any
vendored modules) installed by upload into `backend/data/plugins/` (gitignored)
and run **inside the backend process** via `/api/plugins/*`
(`backend/plugins/plugins.py` is the framework; `backend/plugins/routes_plugins.py` is
the router). It may import the bundled PyPSA source directly. Its
`transform`/`contribute` hooks write into the server-side session, so the model
never enters the browser — the right kind for heavy builds and the thin-client
deployment.

Isolation contract (enforced by the framework):

- **Discovery never raises** — a broken plugin is logged and skipped; the app
  runs cleanly with zero plugins.
- **Error containment** — any hook exception becomes a clean HTTP 400, never a
  crashed request.
- **One-way, return-value-only model handoff** — hooks receive a defensive copy
  of the session model; only the returned dict (transform) or fragment
  (contribute) is persisted. In-place mutation of the argument never sticks.
- **Collision-free module namespaces** — `plugin.py` is imported under a
  synthetic per-id name, and a vendored library must be loaded under a
  plugin-unique alias (no `sys.path` mutation, no bare package name in
  `sys.modules`), so two plugins shipping equally-named packages never swap
  each other's code. See [docs/plugin.md §16.3](plugin.md#163-the-pluginpy-contract).
- **Per-plugin scratch dirs** — uploaded data files live under
  `backend/data/plugin_files/<id>/`, zip-slip-checked on install, removed on
  uninstall.

**Trust model.** Installing a backend plugin is executing trusted Python inside
the backend by design (LAN-only deployment, no auth). There is no hard
sandboxing: a plugin runs with full backend privileges in-process. A multi-user
or remote deployment must gate install behind auth/sandboxing.

**What is not in v1:**

- Remote registry, signed modules, or sandboxed worker-process isolation
  (frontend plugins are eval'd into the page; backend plugins run in-process)
- `activate()` / `deactivate()` lifecycle hooks

---

## 10. The menu bar and external modules

The menu bar is the folder tree of the screen: one menu for each of the eight groups (`src/<group>/`), in it the parts of the
group, and one entry for each function folder. A function states its entry in the `menu.tsx` of its folder (name, hint, icon, items: whole views or sections);
the list is written from the folders ([screen-register.md](./screen-register.md)), `parts.ts` holds the order of the groups and parts, and a test compares both with the folders. There is no
"core tab" and no "module tab": every function is always in its menu. The table of the parts and the files is in
[module.md](./module.md#1-the-menu-bar).

**Where P2X sits.** P2X has no engine of its own. Its chain builder
(`backend/component/demand/p2x/chains.py`, served by `component/demand/p2x/routes.py`) emits an ordinary workbook fragment
(buses, carriers, Links, `Process`es for the synthesis, ASU and CO2-capture steps, Stores, Loads and a `RAGNAROK_P2X` registry row) that goes through
the same fragment merge as the Build conversions, so the core solve, run store and every analytics view
see plain PyPSA components. RFNBO matching is one more `extra_functionality` fragment in the solve
(`backend/component/demand/p2x/rfnbo.py`, enabled by `options.rfnboConfig`), and the P2X results
(`backend/component/demand/p2x/results.py`) are a read of a stored run, like the report perspectives.

**Where plants sit.** The composite builder: Component / All composites shows every plant; Generation / Plants, Storage / Plants and Demand / Power-to-X show their own kinds (`app/composites/CompositesView.tsx`, `PlaceForm.tsx`, `CompositeTable.tsx`) is
presentation over `/api/build/plant*` (`backend/app/composites/`; generation, storage and demand register their plant types with it). A plant is a group of ordinary
components that share a `plant` column plus one `RAGNAROK_PLANTS` registry row; add, edit (re-derive) and delete all return one
*change set* (`remove`, `release`, `fragment`) that the browser applies to its model (`app/composites/logic/plants.ts`, one undoable edit) and the session
applies identically, so MCP (`backend/mcp/tools/app/composites.py`) and the UI share the code. The P2X chain in the picker is built by `component/demand/p2x/chains.py`. The gas + H2
blend-share limit is one more `extra_functionality` fragment (`backend/component/generation/plants/cofiring.py`, `options.cofiringConfig`) next to the RFNBO one;
the results (`app/composites/results.py`) are a read of a stored run grouped by plant id.

**One calculation, many parts.** Composites, retirement, outages and expansion each have one calculation in `backend/app/<name>/` that knows no part. A part
registers what is its own (its plant types, or which assets it holds) in a `hooks.py` of its own folder, for example `backend/component/storage/retirement/hooks.py`, and its screen shows only
that. `app/retirement_view/` and `app/expansion_view/` list the assets by part for the screens and MCP, so the calculation itself needs no session.

**Module ≠ plugin.** A plugin (§9) is a small extension — a panel, an importer, an
analytics card — loaded through the plugin host. A module is something big: a whole
tab, from a directory the user adds and loaded at runtime. It names the part whose menu
holds it and is managed in Plugins → External modules. The two vocabularies stay disjoint on purpose.

External modules are added by the user from a directory or `.zip`: a
`tabmodule.json` manifest plus a CommonJS entry exporting `mount(el, ctx)`, where
`ctx` carries the backend API base and session id — the same reach a native tab has
(read the model, submit runs, read analytics). Packages are stored SERVER-side
(`backend/data/modules/`, `plugins/tab_modules.py` + `/api/modules/*`) because a module
is project content: `localStorage` is cleared both by "Clear cache" and by the
build-id reset that fires on every app update, which would silently uninstall it.
The same operations are exposed over MCP (`list_tab_modules`,
`install_tab_module`, `set_tab_module_enabled`, `remove_tab_module`). See
[module.md](./module.md) for the full contract, and `src/app/shell/tabs/external/` for the
client, host and manager.

Views consume App state today (prop-drilled). The plan is a typed ModuleContext, so that each
function folder owns its state and API calls — the same context an external module receives.

---

## 11. UI design philosophy

The aesthetic is simple and monochromatic: an engineering tool, not a consumer app.
Flat surfaces, square corners, a monospace voice for anything that reads like data, one
accent colour, and no decoration that does not carry information. When in doubt, remove
it.

The single source of truth for visual decisions is the design-token block at the top of
`src/index.css` (`:root`). Component CSS reads from those variables; nothing else
should hardcode a colour, radius, or font stack.

**Corners are square. Only buttons are rounded.**

- Boxes are square: cards, panels, inputs, selects, textareas, modals, table wrappers,
  the map frame, badges, chips — every rectangular container has `border-radius: 0`.
- Buttons are the sole exception, using `var(--radius-button)` (4 px).
- Circles (`50%`) and pills (`999px`) are intentional geometry, not rounded boxes.

**One accent colour: teal.**

```
--brand         #0f766e   active / focus / primary CTA
--brand-strong  #0b5d56   pressed / emphasis
--brand-soft    #f0fdfa   tint backgrounds
```

There is no blue. Semantic colours are reserved for meaning: `--danger #dc2626`
(errors), `--warn #f59e0b` (warnings). Status text is neutral by default, coloured
only when the colour is the signal.

**Typography: sans for prose, mono for data.**

```
--font-sans   IBM Plex Sans     body, labels, descriptions, headings
--font-mono   JetBrains Mono    numbers, IDs, counts, filenames, chips, code-like values
```

Use mono wherever the content is a value read precisely (MW/kV figures, snapshot
timestamps, component names in chips). Base size is 13 px. Sizes are drawn from a
fixed rem scale; do not introduce new sizes.

**Spacing** uses the rung: 4 / 6 / 8 / 12 / 14 / 18 / 24 px.

**Tables are sized to content.** Data-grid columns are measured from the header and a
sample of cell values, clamped by `COL_MIN_WIDTH` and `COL_MAX_WIDTH` in
`src/model/editor/grid/DataGrid.tsx`. Fixed uniform widths are avoided.

**CSS hygiene.** `src/index.css` has one canonical rule per selector. Appending a
second top-level block for the same selector is the main source of "I changed it and
nothing happened" bugs. New visual constants go in the `:root` token block.

---

## 12. Current scope and limitations

For the authoritative, code-checked list see [CAPABILITIES.md](user-manual.md). The
headline limitations are:

- **Optimization only.** Every run goes through `network.optimize()`. PyPSA's `pf()` /
  `lpf()` power-flow modes are roadmapped, not implemented.
- **Multiple study modes are supported.** Beyond single-period, the backend runs
  multi-period pathway, rolling-horizon, two-stage stochastic, and
  security-constrained (SCLOPF / N-1) solves.
- **Copper-plate by default.** If no lines/links are defined, all buses are effectively
  connected without congestion. DC-OPF spatial routing requires impedances and `s_nom`
  limits in the workbook.
- **No ETS / carbon market.** Carbon price is a flat $/tCO2 adder to generator
  marginal costs; there is no ETS permit price curve or intertemporal banking.
- **HiGHS by default.** HiGHS is the default solver. Run → Queue → Solver → Advanced lists the other
  solvers installed in the backend (`options.solverName`); Ragnarok does not install them, except TZ-HiGHS,
  an optional second HiGHS build (`backend/scripts/install_tz_highs.py`, `backend/run/engine/tz_highs.py`).
- **API base is the page's own origin.** The frontend calls `API_BASE` = `REACT_APP_API_BASE` / `api.baseUrl` in
  `app_config.json` when one is set, else the origin it was served from, whatever the hostname (`localhost`, `127.0.0.1`, a LAN
  name); it used to switch to `http://127.0.0.1:8000` on `localhost`, which broke a single-port server opened as
  `http://localhost:<port>`. The dev server reaches the backend through the CRA `proxy`.
- **Backend assumed local by default.** The default launcher serves it at `http://127.0.0.1:8000`.
  Moving the backend server-side is architecturally safe (the frontend/backend
  separation is already clean) but no authentication layer exists yet.
- **Session-scoped run history.** Past runs can be viewed, compared, pinned, renamed,
  restored, and exported, but the list lives only for the browser session.

---

## 13. Server-side deployment & frontend/backend separation

Ragnarok is built so the **backend is the single source of truth** and the
frontend is a thin terminal — the shape a server-side (and eventually iPad)
deployment needs.

**What lives where**

- **Backend owns the model — one SQLite file per project.** The working model
  is a server-side *session* stored as
  `backend/data/session/<session_id>/project.db` (`backend/app/session/sqlite_store.py`,
  selected by `RAGNAROK_STORE`, default `sqlite`; copying the file = sharing the
  project). The frontend imports a model once (`POST /api/session/model`) and
  thereafter everything is a SQL query: a page of rows (`GET …/sheet/{name}`,
  `LIMIT/OFFSET`), a windowed downsampled series slice (`GET …/series/{name}`),
  distinct column values for pickers (`GET …/sheet/{name}/distinct`). Edits go
  back as patches (`PATCH …/sheet/{name}`); static edits sync on a debounce.
  Pre-SQLite sessions (JSON + Parquet) migrate into their `project.db` on first
  read. The heavy model never lives in browser memory.
- **Runs submit by `sessionId`.** `POST /api/queue` takes `{sessionId, scenario,
  options}`; the backend snapshots the session model into the queued item. The
  giant model payload never travels from the browser. A running solve survives a
  backend restart: the worker persists its outcome on disk and the restarted
  backend adopts or watches the orphaned process (`outcome.json` + pid).
- **Runs are one SQLite file each.** A finished run is `backend/data/runs/
  <name>.db`: the meta link, the input-model SNAPSHOT (so editing the live
  session can't corrupt past runs), and the result. `GET /api/runs/{name}/
  analytics` is one key read (instant View); model pages and chart windows are
  SQL queries. Legacy JSON/Parquet runs migrate on first access.
- **Excel is export-only.** No workbook is ever auto-written. The Export dialog
  (Metadata / Model / Result checkboxes, all on by default) derives one
  PyPSA-import-ready xlsx on demand (`GET /api/runs/{name}/xlsx?parts=…`);
  `…/package` derives the bundle JSON + meta + xlsx zip the same way.
- **Compute is server-side.** The solve runs in a backend worker process; backend
  plugins (below) also run in-process.

**Two plugin kinds, one hook contract** (see `docs/plugin.md`). Ragnarok ships
**no plugins** — they are purely 3rd-party (examples in `example_plugins/`). Both
kinds expose `transform(model,config)→model`, `contribute(model,config)→{sheets,
constraints}`, and/or `analyze(result,config)→data`.

- *Frontend plugin* — browser JS (`.zip` of module.json + index.js, kept in
  the project's app state); may run its **own** local server registered in `plugins.env`.
- *Backend plugin* — `.zip` of manifest.json + plugin.py, **installed by upload**
  into the gitignored `backend/data/plugins/`; runs in the backend and imports the
  bundled PyPSA source directly; **nothing in `plugins.env`**. `transform`/
  `contribute` write straight into the session; an optional
  `options(name, config, ctx)` hook answers its dropdowns on demand (ctx gives
  read-only session access, e.g. `ctx.distinct`) — no per-plugin localhost
  server. Endpoints: `GET /api/plugins`, `POST /api/plugins/install`,
  `DELETE /api/plugins/{id}`,
  `POST /api/plugins/{id}/transform|contribute|analyze|options`. (Install runs
  uploaded Python — RCE by design; gate behind auth for multi-user.)

**Already remote-ready**

- `session_id` is a first-class parameter everywhere (default `"default"`), so
  multi-session is a config flip, not a rewrite.
- CORS is open (`allow_origins=["*"]`); `API_BASE` is env-configurable; no
  hardcoded `127.0.0.1` in the data-path code.

**Remaining for a hardened multi-user server** (not yet built)

- **Auth** — there is no authentication/authorization layer.
- **Per-user sessions** — a single `"default"` session is assumed; concurrent
  users would need session isolation and a shared store (Redis/DB/object
  storage) instead of the warm single-process cache.
- **`run.command` launches local processes** — fine for a workstation; a server
  deployment runs the backend (and any backend plugins) as a managed service.
- **A few result objects** (e.g. `assetDetails`) are still derived in the
  browser from raw outputs; the per-component series fetch is on-demand.
