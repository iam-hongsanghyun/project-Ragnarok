# Frontend Details Reference

Implementation reference for `frontend/Ragnarok_default/src/`. Covers application
structure, root state and handlers, view and feature components, and shared
utilities. This is not a user manual (see `user-manual.md`) and not
an architecture overview (see `architecture.md`).

---

## Table of Contents

1. [Directory Layout](#1-directory-layout)
2. [App.tsx — Root Component](#2-apptsx--root-component)
   - 2.1 [State Overview](#21-state-overview)
   - 2.2 [Derived Values (useMemo)](#22-derived-values-usememo)
   - 2.3 [Model Lifecycle: resetForNewModel](#23-model-lifecycle-resetfornewmodel)
   - 2.4 [Undo / Redo](#24-undo--redo)
   - 2.5 [Model Edit Handlers](#25-model-edit-handlers)
   - 2.6 [File Open and Save](#26-file-open-and-save)
   - 2.7 [Project Import / Export](#27-project-import--export)
   - 2.8 [Result Workbook Export](#28-result-workbook-export)
   - 2.9 [CSV / netCDF / HDF5 Import-Export](#29-csv--netcdf--hdf5-import-export)
   - 2.10 [Run Lifecycle](#210-run-lifecycle)
   - 2.11 [Run-History Handlers](#211-run-history-handlers)
   - 2.12 [Scenario Handlers](#212-scenario-handlers)
   - 2.13 [Plugin Host Wiring](#213-plugin-host-wiring)
   - 2.14 [customDsl and constraintSpecs](#214-customdsl-and-constraintspecs)
   - 2.15 [Internal Helpers](#215-internal-helpers)
3. [Layout](#3-layout)
   - 3.1 [The top bar menus](#31-the-top-bar-menus)
   - 3.2 [ResizablePanels](#32-resizablepanels)
4. [Views](#4-views)
   - 4.1 [BuildView](#41-buildview)
   - 4.2 [ModelView](#42-modelview)
   - 4.3 [Sections](#43-sections)
   - 4.4 [AnalyticsView](#44-analyticsview)
   - 4.5 [PluginsView](#45-pluginsview)
5. [Features](#5-features)
   - 5.1 [Build Authoring](#51-build-authoring)
   - 5.2 [Analytics Dashboard and Cards](#52-analytics-dashboard-and-cards)
   - 5.3 [Run Dialog, Queue and History](#53-run-dialog-queue-and-history)
   - 5.4 [Plugin Host: frontendPlugins and the runtime](#54-plugin-host-frontendplugins-and-the-runtime)
   - 5.5 [PluginDetail](#55-plugindetail)
   - 5.6 [PluginPanel](#56-pluginpanel)
   - 5.6b [BackendPluginDetail](#56b-backendplugindetail)
   - 5.7 [Input Tables](#57-input-tables)
   - 5.8 [Map Components](#58-map-components)
   - 5.9 [Validation](#59-validation)
   - 5.10 [Settings Hook](#510-settings-hook)
   - 5.11 [Constraints Table](#511-constraints-table)
6. [Shared — Types](#6-shared--types)
7. [Shared — Utilities](#7-shared--utilities)
   - 7.1 [workbook.ts](#71-workbookts)
   - 7.2 [Result export](#72-result-export)
   - 7.3 [csvFolder.ts](#73-csvfolderts)
   - 7.4 [helpers.ts](#74-helpersts)
   - 7.5 [analytics.ts](#75-analyticsts)
   - 7.6 [resultsDerived.ts](#76-resultsderivedts)
   - 7.7 [Per-asset details](#77-per-asset-details)
   - 7.8 [Constraint DSL (dsl.ts)](#78-constraint-dsl-dslts)
   - 7.9 [Custom DSL text (custom.ts)](#79-custom-dsl-text-customts)
   - 7.10 [usePersistedState.ts](#710-usepersistedstatets)
   - 7.11 [pathway.ts](#711-pathwayts)
   - 7.12 [rolling.ts](#712-rollingts)
   - 7.13 [scenarios.ts](#713-scenariosts)
   - 7.14 [exportChart.ts](#714-exportchartts)
   - 7.15 [formatRelTime.ts](#715-formatreltimets)

---

## 1. Directory Layout

```
frontend/Ragnarok_default/src/
  App.tsx                    Root component: calls the hooks of the functions and wires them to the views.
  index.tsx                  React entry point.
  app/shell/                 App frame.
    TopBar.tsx               The top bar: menus, queue, tutorial, file menu, status, Run.
    useViews.ts              The open view and the views on offer. useLeaveGuard.ts asks before the page is left.
    MenuBar.tsx              The view switches in the top bar: group menus, single views, file menu.
    PopupMenu.tsx            The menu overlay they share.
    pointedView.ts           Lets a tour step point at a view inside a closed menu.
    ResizablePanels.tsx      Draggable split container, sizes persisted.
    FunctionPage.tsx         The page of a function: its items and the open one.
    tabs/                    parts.ts (order of the groups and parts), registry.ts (the menu.tsx files in order), savedPlace.ts (old tabs),
                             viewsOnOffer.tsx, types.ts, sectionProps.ts, external/ (installed tab modules).
  <group>/<part>/<function>/ One function, or <group>/<function>/: its screen, API client and pure logic.
                             The names are the same as in the backend: see module-map.md.
    *View.tsx, *Panel.tsx    Screens and panels.
    menu.tsx                 Its entry in the menu bar: name, hint, icon and items.
    sections/                Its sections, drawn on its page.
    cards/                   Its cards in Analytics.
    api.ts or api/           HTTP client (a folder when there are several files).
    use*.ts                  Its state and handlers, called by App.tsx when several views share them (see Section 2).
    logic/                   Pure code: no React, no UI imports (lint rule in package.json).
  file/                      files (project_file, pypsa_io), log (every part and the journal on one page).
  model/                     build, check, editor (grid, sld, piecewise), time.
  component/                 network: reduction, line_rating, security, outages, expansion. generation, storage: plants, outages, retirement,
                             expansion. renewables: siting (with screening) and the same. demand: forecast, flexible, ev, p2x. composites.
  market/market/             fuel, rules, companies, reserves, capacity, contracts, day_ahead.
  market/policy/             carbon, limits, support, constraints.
  structure/                 horizon (window, pathway, rolling, sampling, stochastic), stages (chain, market simulation).
  tools/                     data (importers), forge, master.
  run/                       queue (with options), scenarios.
  results/results/           history, reporting, analytics: dashboard/ (grid and presets), cards/, comparison/, logic/, api/.
  results/analysis/          reliability, prices, company, bidding, contracts, climate_risk.
  training/ plugins/ settings/   Parts that are one function: the course and the guided tour, the plugin host, the app settings.
  app/                       What many functions use.
    session/ journal/ events/ server/ project_settings/   The state of the program.
    composites/ retirement/ outages/ expansion/           Screens of what applies to several parts.
    types/index.ts           All shared TypeScript types and interfaces.
    utils/                   Utility modules (see Section 7).
    constants/               Schema adapters, config (API_BASE, RUN_WINDOW, RUN_POLLING), sheets.
    workbook/                Workbook, CSV-folder and project parse / save.
    map/                     FitToBounds, MapLegend, NoZoomAnimation.
    components/Toast.tsx     Toast notification context + hook.
    hooks/                   Shared React hooks.
    config/                  Frontend-only JSON (app_config.json, currencies.json).
```

---

## 2. App.tsx — Root Component

`App.tsx` exports `App`: it wraps `AppInner` in the error boundary and the toast and dialog
providers. The state and the handlers of a function are in a hook in its folder.
`AppInner` calls these hooks in the order below, gives each one the results of the earlier
hooks it needs, and hands all of them to the views as one object, `AppParts` (`app/shell/tabs/appParts.ts`). It takes the hooks of functions
by name ([screen-register.md](./screen-register.md)).

| Hook | What it does |
|---|---|
| `app/shell/useViews` | The open view, the views on offer and the ways to switch between them. |
| `training/useTraining` | The open tutorial, the progress and the running walkthrough. Called by the app, not by the Training view, because a walkthrough goes on in other views. |
| `app/session/useWorkingModel` | The model on the screen, its undo history, and how its edits reach the backend session. |
| `app/run_settings/useRunControls` | The live settings of the next run: read as a scenario, and set from one. |
| `app/run_settings/useScenarios` | The saved scenarios, which one is active, and the file name that follows it. |
| `app/runs/useShownRun` | The run whose results are on the screen: its payload, the parts fetched on demand, and what the charts look at. |
| `app/run_settings/useModelRestore` | What a loaded model and the saved run controls set: run window, run modes, scenarios, name, shown results. The session calls it (`app/session/modelRestore.ts`). |
| `app/session/useModelLoad` | Replacing the working model: a new one, the one the session holds, or its static sheets after a change on the server. |
| `app/session/useOutsideChanges` | Changes made by someone else (an agent over MCP, another client): model, settings, other sessions. |
| `app/run_settings/useConfigSheets` | Writes the run's configuration into the RAGNAROK_* sheets of the model, so it travels with the workbook. |
| `app/session/useSessionRestore` | Restores the last session when the app starts and saves the run controls as they change. |
| `app/session/useModelFacts` | What the screens read off the working model: map geometry and the values their pickers offer. |
| `model/check/useWorkingModelIssues` | The issues of the working model: its static sheets here, its series from the sheet list of the session. |
| `tools/data/useImportedFragments` | Merges imported data into the working model and the session. |
| `app/composites/useComposites` | Adds, edits and removes composites and conversions, and holds which one is open. |
| `app/session/useSheetEdits` | Edits of rows, columns and series sheets from the grids, each sent to the session. |
| `app/runs/useStoredRuns` | The runs stored on the backend: list, rename, export, delete. |
| `results/results/history/useOpenRun` | Opens a stored run, to look at its results or as the working project, and imports result files as runs. |
| `run/queue/useRunQueue` | The queue on the backend: polling, notices when a run ends, and the actions on its rows. |
| `run/queue/useRunSubmit` | Starts work from the live settings: a run, a batch of scenarios, a validation, an LP file. |
| `file/files/project_file/useWorkbookFile` | Open and Save of the input workbook (.xlsx). |
| `file/files/project_file/useProjectFiles` | Whole projects: import, export, the bundled examples, an empty start, and a model derived from the master. |
| `file/files/pypsa_io/usePypsaFiles` | PyPSA's own file formats: netCDF, HDF5, the CSV folder and the PyPSA workbook. |
| `tools/forge/useForgeActions` | The Forge actions that change the working model on the server and bring the result back. |
| `app/session/useTimeAxisActions` | Visible changes to the workbook's time axis and storage flags that a run asks for. |
| `app/session/useClearModel` | Clear drops the model; Clear cache also wipes every saved preference and reloads. |
| `app/shell/useLeaveGuard` | Asks before the browser leaves the page while there is a model or a run to lose. |
| `plugins/usePluginStorageNotice` | Tells the user when the browser refused to store a plugin. |
| `plugins/usePluginModelActions` | What a plug-in may do to the working model: build it on the backend, or add sheets to it. |

### 2.1 State Overview

| State variable | Type | Role |
|---|---|---|
| `model` | `WorkbookModel` | Live editable input workbook |
| `results` | `RunResults \| null` | Raw result from the last completed or restored run |
| `resultsModel` | `WorkbookModel \| null` | Topology snapshot taken at run or restore time |
| `queueJobs` | `QueueJob[]` | Server run queue, refreshed from `GET /api/queue` |
| `backendRuns` | `BackendRunMeta[]` | Stored runs (the run history), refreshed from `GET /api/runs`; drives History and Analytics > Comparison |
| `activeRunName` | `string \| null` | Stored run whose results are shown; `null` for an imported project or an unsaved result. Cards that read server-side results (KPI strip, company comparison, asset details, duration curves, ramp and set-point duals) use it as the run key |
| `scenarioCatalog` | `ScenarioCatalog` | Named solver scenarios |
| `pathwayConfig` | `PathwayConfig` | Multi-period investment path settings |
| `rollingConfig` | `RollingHorizonConfig` | Rolling horizon solve settings |
| `stochasticConfig` | `StochasticConfig` | Stochastic scenario configuration |
| `sclopfConfig` | `SecurityConstrainedConfig` | SCLOPF toggle and settings |
| `constraints` | `CustomConstraint[]` | Active standard constraints |
| `customDsl` | `string` | Raw text of the Advanced Constraints code box |
| `carbonPrice` | `number` | Carbon price in current currency per tCO2 |
| `carbonPriceSchedule` | `CarbonPriceScheduleEntry[]` | Per-period carbon price overrides |
| `tab` | `WorkspaceTab` | Active view (Build / Model / Settings / Analytics / Plugins) |
| `analyticsSubTab` | `AnalyticsSubTab` | Active Analytics sub-tab |
| `settings` | `AppSettings` | Persisted app preferences (currency, solver, date format, etc.) |
| `maxSnapshots` | `number` | Upper bound for snapshot window sliders |
| `snapshotStart/End/Weight` | `number` | Run window sliders |
| `forceLp` | `boolean` | Force LP relaxation flag |
| `analyticsFocus` | `AnalyticsFocus` | Currently focused asset in Analytics |
| `chartSections` | `ChartSectionConfig[]` | Analytics dashboard card layout |
| `runBox` | `RunBox` | The run box (`useRunBox`): open or not, its page, and the draft of the choice |
| `dryRun` | `boolean` | Whether the next run is a dry-run validation |
| `validateResult` | `ValidationResult \| null` | Backend dry-run result |
| `fileHandle` | `BrowserFileHandle \| null` | File System Access API handle for in-place saves |

### 2.2 Derived Values (useMemo)

#### `displayResults`

Type: `RunResults | null`. The processed result fed to all analytics components.

The browser derives nothing here. The stored run's analytics payload is the base;
for a pathway run the selected period's server payload (`GET /api/runs/{name}/period/{period}`,
`fetchRunPeriod`) is spread over it, and `assetDetails` is the server's per-asset detail
records (see 7.7). While the period request is in flight, or if it fails, the whole-horizon
payload stays on screen and the Pathway period card shows the loading or error state
(`periodStatus`). A payload left over from another period is never shown under this
period's label.

Recomputes when `results`, the hydrated pivot series, the active run, the period payload,
the selected period, or the loaded asset details change.

#### `analyticsModel`

Type: `WorkbookModel`. Evaluates to `resultsModel ?? model`. All analytics
always use this model, not the live editable model, so the user can edit
buses without corrupting the active result display.

#### `bounds` / `busIndex`

Geographic bounding box and name-to-row lookup derived from `model.buses`.
Analogues `analyticsBounds` / `analyticsBusIndex` are derived from
`analyticsModel.buses`.

#### `activeScenario`

The `ScenarioPreset` matching `scenarioCatalog.activeScenarioId`, or `null`.

#### `scenarioDirty`

`boolean`. True when the live slider state differs from `activeScenario`
(JSON comparison via `captureCurrentScenario`).

### 2.3 Model Lifecycle: resetForNewModel

Code: `app/session/useModelLoad.ts`; what it sets of the run is in `app/run_settings/useModelRestore.ts`.

```
resetForNewModel(nextModel: WorkbookModel, name?: string) -> void
```

Single choke-point for all model-load paths: open workbook, import project,
CSV folder import, netCDF import, HDF5 import, demo, plugin preview, and
history restore.

Actions performed in order:

1. Calls `normalizeInputDatesToIso(nextModel, settings.dateFormat)` — idempotent.
2. Reads snapshot range from `nextModel.snapshots` and updates `maxSnapshots` and `snapshotEnd`.
3. Reads `pathwayConfig`, `rollingConfig`, `customDsl`, and `scenarioCatalog` from the model.
4. Resets `results`, `resultsModel`, `resultsContext`, `hydratedRunSeries`, `chartSections`, `validateResult` and `analyticsFocus`. Callers that load a model from outside a stored run also clear `activeRunName`.
5. Does NOT touch `backendRuns` or `queueJobs`. Run history lives on the server (`GET /api/runs`, `GET /api/queue`), so prior runs survive model swaps.
6. Applies the imported active scenario (or a synthesised default) to all live sliders.

### 2.4 Undo / Redo

Code: `app/session/useWorkingModel.ts`.

The undo stack is a `useRef<WorkbookModel[]>` without a limit unless the
user sets Settings > Limits > Undo steps on the screen (`limitUndoSteps`). Every mutation handler calls `pushHistory()` before
changing `model`.

| Function | Action |
|---|---|
| `pushHistory()` | Saves `model` to undo stack; clears redo stack |
| `undo()` | Pops undo stack, pushes current model to redo stack, sets model |
| `redo()` | Pops redo stack, pushes current model to undo stack, sets model |

A `useEffect` registers keyboard shortcuts on `window`:
- `Ctrl/Cmd+Z` — undo
- `Ctrl/Cmd+Shift+Z` or `Ctrl+Y` — redo

Shortcuts fire only when the active `tab` is `'Model'` or `'Build'` and no
text input or textarea has focus.

### 2.5 Model Edit Handlers

Code: `app/session/useSheetEdits.ts`.

All handlers call `pushHistory()` before mutating. All mutations produce a new
immutable model via `setModel`.

| Handler | Signature | Effect |
|---|---|---|
| `updateRowValue` | `(sheet, rowIndex, key, value) -> void` | Single-cell update |
| `bulkPaste` | `(sheet, edits, extraRows) -> void` | Multi-cell paste; appends `extraRows` schema-default rows first |
| `addRow` | `(sheet) -> void` | Appends a schema-default row via `getDefaultRowForSheet` |
| `deleteRow` | `(sheet, rowIndex) -> void` | Removes the row at `rowIndex` |
| `moveRow` | `(sheet, rowIndex, direction) -> void` | Swaps with neighbour; `direction` is `-1` or `1` |
| `addColumn` | `(sheet, col, defaultValue) -> void` | Inserts `col` with `defaultValue` on every existing row; idempotent |
| `deleteColumn` | `(sheet, col) -> void` | Removes `col` from every row |
| `renameColumn` | `(sheet, oldCol, newCol) -> void` | Renames column key on every row |
| `clearSheet` | `(sheet) -> void` | Replaces the sheet's row array with `[]` |

### 2.6 File Open and Save

Code: `file/files/project_file/useWorkbookFile.ts`.

| Handler | Notes |
|---|---|
| `handleOpenWorkbook()` | Uses `showOpenFilePicker` (Chromium) or hidden `<input type="file">`. Calls `resetForNewModel`. Stores the file handle. |
| `handleImport(event)` | `onChange` for the hidden file input fallback. Calls `resetForNewModel`. Does not retain a handle. |
| `saveWorkbook()` | Saves in place when a handle exists; falls through to `saveAsWorkbook`. |
| `saveAsWorkbook()` | Opens a save-file picker and writes via `workbookToArrayBuffer`. |

#### `saveFileWithPicker(opts)`

Shared helper used by all export functions.

| Option | Type | Meaning |
|---|---|---|
| `suggestedName` | `string` | Default filename |
| `description` | `string` | File-type filter label |
| `mime` | `string` | MIME type |
| `extensions` | `string[]` | e.g. `['.xlsx']` |
| `buildData` | `() => BlobPart` | Called lazily after the picker opens |
| `successMsg` | `string` | Toast on success |

Uses `window.showSaveFilePicker` when present; falls back to a programmatic
`<a download>` click. Silent on `AbortError` (user cancelled).

`XLSX_MIME` is `'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'`.

### 2.7 Project Import / Export

Code: `file/files/project_file/useProjectFiles.ts`.

| Handler | Notes |
|---|---|
| `handleImportProject(event)` | Calls `parseProjectFile`, then `resetForNewModel`. Restores settings, constraints, run-state sliders, pathway and rolling config. When the file carries solved results the server stores them as a run (`runName`) and the handler opens it the way History's "Import project" does (`handleOpenBackendRun(name, {asProject: true})`); an inputs-only file creates no History entry. |
| `handleExportProject()` | Serialises the currently displayed run (not run history) via `projectWorkbookToArrayBuffer`. Uses `analyticsModel` so the file is self-consistent with the active result. |

### 2.8 Result Workbook Export

`handleExportResultWorkbook()` — guards on `displayResults`, then calls
`fullResultsArrayBuffer(analyticsModel, displayResults)` and saves via
`saveFileWithPicker`. The exported file contains all `OUT_*` sheets.

### 2.9 CSV / netCDF / HDF5 Import-Export

Code: `file/files/pypsa_io/usePypsaFiles.ts`.

| Handler | Notes |
|---|---|
| `handleExportCsvFolder()` | Dynamically imports `csvFolder.ts`, calls `exportModelAsCsvFolderZip`, triggers `<a download>` for a `.zip`. |
| `handleImportCsvFolder(event)` | Reads a `.zip`, calls `importCsvFolderZip`, normalises dates, calls `resetForNewModel`. |
| `exportViaBackend(endpoint, filenameOut)` | POSTs `{model, scenario, options}` JSON to `endpoint`; receives binary blob; triggers download. Used by `handleExportNetcdf` and `handleExportHdf5`. |
| `importViaBackend(endpoint, file)` | POSTs `multipart/form-data` to `endpoint`; receives `{model}` JSON; calls `resetForNewModel`. Used by `handleImportNetcdf` and `handleImportHdf5`. |

### 2.10 Run Lifecycle

Code: `run/queue/useRunSubmit.ts` (start) and `run/queue/useRunQueue.ts` (track).

Solves run through the server queue. The browser does not poll a single job.

#### `handleRunModel() -> Promise<void>`

**Phase 1 — sync the model.** The workbook is posted to the session with
`putStaticModel` (`POST /api/session/model/static`). Submission then sends only
`sessionId`, so the backend snapshots the session model into the queue item.

**Phase 2 — dry run or enqueue.** With `dryRun` set, `POST /api/validate` runs and the
result goes to the Analytics → Validation sub-tab. No job starts. Otherwise
`POST /api/queue` receives `{sessionId, scenario, options}`; `?staged=true` is sent for
"Queue next Run". `scenario` holds `constraints`, `constraintSpecs` (from `customDsl` via
`dslToSpecs`, `market/policy/constraints/logic/dsl.ts`), `carbonPrice` and `discountRate`. `options` holds the
solver settings, snapshot window, pathway / rolling / stochastic / SCLOPF config, and the
advanced solve options (`advancedSolve`, flattened into `options`). The response is
`{id, status, position}`.

**Phase 3 — track.** `refreshQueue` calls `GET /api/queue` on an interval (faster while
items are active; the interval comes from `settings.queuePollSeconds`) and updates
`queueJobs`. When a job newly reaches `done`, `error` or `cancelled`, a toast fires once
(keyed by job id and start / finish time, so a re-run notifies again) and `backendRuns` is
refreshed. A finished run is a stored run, listed in History (`GET /api/runs`). Opening it
(`handleOpenBackendRun`) loads the light analytics bundle with `GET /api/runs/{name}/analytics`
and sets `activeRunName`. There is no client-side run status or run-history array.

#### `handleCancelQueueItem(id) -> Promise<void>`

Sends `POST /api/queue/{id}/cancel`. A running worker is killed and the queue row is kept.
The other queue actions are `POST /api/queue/{id}/rerun`, `POST /api/queue/{id}/import`
(load the item's model back into the session) and `DELETE /api/queue/{id}`.

A scenario batch posts one `POST /api/queue` per scenario, each with its own `runLabel`.

### 2.11 Stored-Run (History) Handlers

Code: `app/runs/useStoredRuns.ts` and `results/results/history/useOpenRun.ts`.

The server is the single source of truth for run history: every successful solve is stored
(`backend/results/results/history/run_store.py`) and listed by `GET /api/runs` as a `BackendRunMeta`. The
browser keeps no history array of its own.

| Handler | Signature | Effect |
|---|---|---|
| `refreshBackendRuns` | `() -> Promise<BackendRunMeta[]>` | `GET /api/runs`; replaces `backendRuns`. Runs on mount, after a queued job finishes, and every 5 s while the History tab is open |
| `handleOpenBackendRun` | `(name, opts?) -> Promise<void>` | "View results": fetches the light analytics bundle and calls `handleRestoreRun`. With `asProject` it promotes the run into the session server-side (`POST /api/runs/{name}/promote`) and loads the model into the editor |
| `handleViewSelectedRuns` | `(names) -> void` | One run opens its Result; two or more open Analytics > Comparison |
| `handleRestoreRun` | `(entry, opts?) -> void` | Sets `results`, `resultsModel`, `resultsContext` from a restorable run. The editor's model and run settings are replaced only with `loadIntoEditor` |
| `handleRenameBackendRun` | `(name, newName) -> Promise<void>` | `POST /api/runs/{name}/rename`; follows `activeRunName` to the new name |
| `handleDeleteBackendRuns` | `(names) -> Promise<void>` | Deletes stored runs and clears `activeRunName` if it was one of them |

### 2.12 Scenario Handlers

Code: `app/run_settings/useScenarios.ts`; the live controls are in `useRunControls.ts` beside it.

| Handler | Signature | Effect |
|---|---|---|
| `captureCurrentScenario` | `(overrides?) -> ScenarioPreset` | Builds a `ScenarioPreset` from the current live slider state |
| `applyScenarioPreset` | `(scenario) -> void` | Applies a preset to all live sliders; clamps snapshot window; shows toast |
| `handleSelectScenario` | `(scenarioId) -> void` | Looks up and applies a scenario by id |
| `handleCreateScenarioFromCurrent` | `() -> void` | Calls `captureCurrentScenario`; appends to catalog |
| `handleDuplicateScenario` | `() -> void` | Clones the active scenario (new id, label suffixed " copy") |
| `handleUpdateActiveScenarioFromCurrent` | `() -> void` | Overwrites the active scenario's fields; preserves id, label, notes |
| `handleDeleteScenario` | `() -> void` | Removes the active scenario; no-op if only one remains |
| `handleRenameScenario` | `(scenarioId, label) -> void` | Updates label in-place; falls back to existing if trim is empty |
| `handleScenarioNotesChange` | `(scenarioId, notes) -> void` | Updates the `notes` field |

### 2.13 Plugin Host Wiring

`App.tsx` calls `useFrontendPlugins()` once at the root level and stores the
result as `frontendPlugins`. This value is passed as the `host` prop to
`PluginsView`, which passes it to `PluginDetail`. All plugin installs,
uninstalls, config reads, and config writes go through `host`. None of them
touch the Ragnarok backend. What a plug-in does to the model (build it on the backend, add sheets) is in
`plugins/usePluginModelActions.ts`.

### 2.14 customDsl and constraintSpecs

`customDsl` is a `string` of raw Advanced Constraints DSL text. It is:

- Loaded into state by `resetForNewModel` via `readCustomDslFromModel`.
- Persisted to the model before backend exports via `writeCustomDslToModel`.
- Passed to the Constraints section (`SectionProps`) and `PluginsView` as a
  prop so plugins can append new constraint lines via `onCustomDslChange`.
- Converted to `constraintSpecs` (a `ConstraintSpec[]`) by calling
  `dslToSpecs(customDsl)` at run time, just before the `POST /api/queue` call.

### 2.15 Internal Helpers

#### `prepareModelForBackend(source) -> WorkbookModel`

Deep-clones `source` and applies `normalizeInputDatesToIso` with the current
`settings.dateFormat`. Called before every backend POST to ensure canonical
ISO timestamps reach the solver.

#### `refreshQueue() -> Promise<void>`

One tick of the queue poll: `GET /api/queue`, then `setQueueJobs` and the completion toasts.
An effect repeats it every `settings.queuePollSeconds` while any job is queued or running,
and on a slow heartbeat (at least 15 s) otherwise. The effect's cleanup clears the timer on unmount.

#### `handleImportTsSheet(sheet, rows) -> void`

Canonicalises rows via `canonicalizeTemporalRows` and replaces `model[sheet]`
in place. Used by both `BuildView` and `ModelView` for per-sheet CSV imports.

---

## 3. Layout

### 3.1 The top bar menus

**File:** `app/shell/MenuBar.tsx`, with `app/shell/PopupMenu.tsx`, `app/shell/FunctionPage.tsx` and `app/shell/tabs/`

The menu bar is the folder tree of `src`: one menu for each of the eight groups, in it the parts of the group (`tabs/parts.ts`: order and
names), and one entry for each function folder. File, Model, Structure, Tools and Run have no parts and open their functions directly; a part unfolds its functions
in the same menu. Training, Plugins and Settings have an entry of their own at the right.

- A function states its entry itself, in the `menu.tsx` of its folder: id, folder, name, hint, icon and its items. An item is a whole view (`tab` and
  `view`) or a section (`render`). `tabs/registry.ts` puts the menus in order; `registry.menu.test.ts` compares it with the folders on all three levels.
  A new function needs its folder and a `menu.tsx`; the list is written from the folders.
- `FunctionPage` draws a function: its items beside the open one, or above it when one of them is a whole view. A function that is one
  whole view has no list. The open item is a project key, `ui:menu:<part>/<function>`: the id of the function, which names no group and stays when the folder moves.
- `useViews`: `openItem(id)` opens a section or view wherever it is, `openFunction(id)` a menu entry. No caller needs to know the tab.
- `tabs/savedPlace.ts` is the only file that knows the old tabs and section keys (`Market`, `PostAnalysis`, `ui:settings-section`, ...). It
  is asked for every tab that comes from outside: a saved project, `?view=`, an embedding host, an agent. `savedPlace.test.ts` lists all of them.
- External modules name a part as `area` in `tabmodule.json`; `setup` is Structure, `risk` is Analysis, anything else is Tools.
- `file/log` shows the log of every part (`app/log/PartLog.tsx`) and the journal; the chosen part is kept in `ui:log:part`. The old tab `<part>/log` opens it with that part.
- The open function stands beside the name of its group (`Market: Policy → Carbon`) and is marked in the menu.
- `useViews` holds only the open view (`tab`). Which menu is open is known only inside `GroupMenus`, and the menu is drawn
  at the end of the page (`position: fixed`, `--z-popover`), so the content neither moves nor renders again.
- Keys follow the menu-bar pattern: one tab stop, arrows, Home / End, first letter, Enter, Escape. The mouse moves an
  open menu to the neighbour group. Right on a part goes into its functions, left goes back to the part; touch opens and closes by tap.
- Badges: the last validation on Analytics and on Results, the number of plug-ins on Plugins.
- `data-tour="nav-<view>"` names the entry of a function by its first tab (`nav-history`, `nav-policy-carbon`), `area-<group>` the menu of a group, `part-<part>` a part in it.
  While a tour step or a walkthrough stop points at an entry (`usePointAtView`), the menu that holds it stays open.
  `data-settings-section="<item>"` names an item on the page of its function.
- `FileMenu` is the file name with Clear and Clear cache below it.
- In a narrow window the status text shortens first, then the file name; Training, Plugins and Settings become icons
  and the tour button reads "Tour". What still does not fit goes to a second row, never over the menus.
  The menus keep their names.

### 3.2 ResizablePanels

**File:** `app/shell/ResizablePanels.tsx`

Flexbox split container with draggable gutters between child panels. Panel
sizes are stored as percentages and persisted to `localStorage` under the key
`pypsa.panelSizes.<id>`. Double-clicking a gutter resets to `initialSizes`.

**Props:**

| Prop | Type | Meaning |
|---|---|---|
| `id` | `string` | Stable key for localStorage persistence |
| `direction` | `'horizontal' \| 'vertical'` | Split axis |
| `children` | `React.ReactNode` | One element per panel; falsy children are dropped |
| `initialSizes` | `number[]` | Default sizes as percentages summing to 100 |
| `minSize` | `number` | Minimum panel size in px; default `140` |
| `className` | `string` | Additional class on the container element |

Nest two instances (one of each direction) to create 2-D layouts. `ModelView`
uses `[20, 40, 40]` for SheetTree / TablesPane / MapPane.

---

## 4. Views

Views are thin shell components. They own layout and local selection state;
all data mutations are delegated to callbacks received as props from `App.tsx`.

### 4.1 BuildView

**File:** `model/build/BuildView.tsx`

Guided wizard for constructing a PyPSA model from scratch. Renders a horizontal
step strip, a `TablesPane` scoped to the active step's sheet, a schema/issue
detail pane, and a `BuildNetworkMap`.

Each build step (defined in `steps.ts`) maps to one or two schema sheets in
dependency order: Network → Carriers → Buses → Generators → Loads → Storage →
Lines → Links → Transformers → Snapshots → Review. Switching steps does not
reset the model.

**Key props:**

| Prop | Type | Meaning |
|---|---|---|
| `model` | `WorkbookModel` | Live model |
| `busIndex` | `Record<string, GridRow>` | Bus name lookup for the map |
| `onUpdateRow` | `(sheet, rowIndex, col, val) => void` | Cell edit |
| `onAddRow` | `(sheet) => void` | Append row |
| `onDeleteRow` | `(sheet, rowIndex) => void` | Delete row |
| `onAddColumn` | `(sheet, col, defaultValue) => void` | Add column |
| `onDeleteColumn` | `(sheet, col) => void` | Delete column |
| `onRenameColumn` | `(sheet, oldCol, newCol) => void` | Rename column |
| `onClearTable` | `(sheet) => void` | Clear all rows |
| `onImportTsSheet` | `(sheet, rows) => void` | Import CSV into a TS sheet |
| `onBulkPaste` | `(sheet, edits, extraRows) => void` | Paste from clipboard |
| `modelIssues` | `ModelIssue[]` | Issues to highlight per sheet |
| `currencySymbol` | `string` | For CAPEX / cost columns |
| `dateFormat` | `DateFormat` | For snapshot parsing |
| `onOpenRunSetup` | `() => void \| undefined` | Open the run dialog |
| `onOpenConstraintsWorkspace` | `() => void \| undefined` | The Constraints step's button: App opens Policy, Constraints (`openItem('constraints')`); the step itself is a read-only summary |
| `onSessionSync` | `() => Promise<void> \| undefined` | Push the working model to the session (the time-units preview is computed by the server from the session); absent = no Time units button |

**Time units drawer.** On the Generators, Links and Processes steps (`TIME_UNIT_SHEETS`) a **Time units (n)** button in the
step guidance bar opens `model/time/TimeUnitsPanel.tsx`, a drawer that edits the `RAGNAROK_TimeUnits` sheet through the same
`onUpdateRow` / `onBulkPaste` / `onDeleteRow` handlers as any sheet (so edits are undoable and synced to the session by
`patchSheet`). The vocabulary (components, ramp / time attributes, units) comes from `GET /api/time-units`
(`model/time/api/timeUnits.ts`), never from the browser; a row is added only with a non-negative value, so the sheet never holds a
half-written row. **Preview per-snapshot values** pushes the model (`onSessionSync`) and calls `POST /api/time-units/preview`;
the converted table (`stepHours`, `pypsaValue`, `blank`, `note`) is displayed as the server returned it and is dropped as soon as
a row changes. The preview is at the workbook's own weightings; a run converts at its own step.

### 4.2 ModelView

**File:** `model/editor/ModelView.tsx`

The workbook input editor. Three resizable columns: `SheetTree` (left),
`TablesPane` (centre), `MapPane` (right). `FileToolbar` sits above the columns.

`ModelView` owns one piece of local state: `sel: TableSel`, the currently
selected sheet and kind (`'static'` or `'temporal'`). The model and its edits come
as props from `App.tsx` (`useWorkingModel`, `useSheetEdits`).

**Key props (extends `FileToolbarProps`):**

| Prop | Type | Meaning |
|---|---|---|
| `model` | `WorkbookModel` | Full input workbook |
| `bounds` | `LatLngBoundsExpression \| null` | Geographic bounds for `MapPane` |
| `busIndex` | `Record<string, GridRow>` | Bus name lookup for `MapPane` |
| `onUpdateRow` | `(sheet, rowIndex, col, val) => void` | Cell edit |
| `onAddRow` | `(sheet) => void` | Append default row |
| `onDeleteRow` | `(sheet, rowIndex) => void` | Delete row |
| `onAddColumn` | `(sheet, col, defaultValue) => void` | Add schema-extra column |
| `onDeleteColumn` | `(sheet, col) => void` | Remove column |
| `onRenameColumn` | `(sheet, oldCol, newCol) => void` | Rename column key |
| `onClearTable` | `(sheet) => void` | Remove all rows |
| `onImportTsSheet` | `(sheet, rows) => void` | Replace a TS sheet from CSV |
| `onBulkPaste` | `(sheet, edits, extraRows) => void` | Multi-row clipboard paste |
| `modelIssues` | `ModelIssue[]` | Cells to highlight |
| `jumpTo` | `{sheet, rowIndex} \| null` | Scroll to row after tab switch |
| `currencySymbol` | `string` | Cost column display |
| `dateFormat` | `DateFormat` | Snapshot parsing |
| `hasResults` | `boolean` | Enables the Export Result button |

File-operation props (`onOpen`, `onSave`, `onSaveAs`, `onImportProject`,
`onExportProject`, `onExportResult`, `onImportCsvFolder`, `onExportCsvFolder`,
`onImportNetcdf`, `onExportNetcdf`, `onImportHdf5`, `onExportHdf5`) are all
`() => void` callbacks passed through to `FileToolbar`.

#### `FileToolbar`

**File:** `file/files/project_file/FileToolbar.tsx`

The file-operation toolbar at the top of `ModelView`. Less-common formats
(CSV folder, netCDF, HDF5) are grouped under a `<details>` disclosure element
labelled "More formats…".

#### `SheetTree`

**File:** `model/editor/SheetTree.tsx`

Left-column component navigator. Shows only groups where the static sheet or
at least one temporal sheet has data. Supports a text filter and collapsible
groups. Issue badge counts are memoized from `ModelIssue[]`. Groups are
defined by `TABLE_GROUPS` from `constants/index.ts`.

### 4.3 Sections

A section is an item of a function that is drawn on the page of the function (`app/shell/FunctionPage.tsx`, [3.1](#31-the-top-bar-menus)).
Its file is in the `sections/` folder of the function, its entry in the `menu.tsx`, and its props are `SectionProps`
(`app/shell/tabs/sectionProps.ts`). Which section is where: the `menu.tsx` files, and the table in
[structure-map.md](./structure-map.md#sections-of-the-old-settings).

`retirement` is shown by three parts: `app/retirement/sections/Retirement.tsx` holds the values common to all. One part with its units:
`component/generation/retirement/GenerationRetirement.tsx`, `component/renewables/retirement/RenewablesRetirement.tsx`, `component/storage/retirement/StorageRetirement.tsx`, over
`app/retirement/sections/PartRetirement.tsx`, each opened by the Retirement menu of its part.

**Section files, each in the `sections/` folder of its function (`<part>/<function>/sections/`):**

| File | Section ID |
|---|---|
| `Scenarios.tsx` | `scenarios` |
| `Window.tsx` | `window` |
| `Sampling.tsx` | `sampling`; under *Sampled blocks* the **Start-up and shut-down costs** switch (`samplingConfig.scaleStartUpCosts`; the preset carries the key only when it is `false`, in both normalisers: `normalizeSamplingConfig` and `scenario_presets.normalize_sampling_config`, pinned by the shared parity fixture) |
| `Carbon.tsx` | `carbon` |
| `Planning.tsx` | `planning` |
| `Rolling.tsx` | `rolling`; the Terminal SOC target switch and, when on, the **Terminal SOC penalty** field (blank = automatic: the backend's 2 x the highest marginal cost, floor 1; the key is dropped from `rollingConfig` when blank) |
| `Stochastic.tsx` | `stochastic` |
| `Sclopf.tsx` | `sclopf` |
| `Constraints.tsx` | `constraints` and `constraintsAdvanced` (exports `StandardConstraintsSection` and `AdvancedConstraintsSection`) |
| `Solver.tsx` | `solver` |
| `Appearance.tsx` | `appearance` |
| `ProjectDefaults.tsx` | `projectDefaults` |
| `Limits.tsx` | `limits`; one box per entry of `LIMIT_FIELDS` (`app/project_settings/logic/limits.ts`), blank = no limit. The keys and labels match `backend/app/project_settings/limits.py`. `headOf(rows, key, what)` cuts a chart's series and gives the sentence that says so; `SESSION_HEADER` (`app/session/api/session.ts`) names the session on a request without one |

**Sub-tabs of a section.** Where the inputs of one item differ in meaning or kind, they are split into sub-tabs. The criterion is the meaning, not the length of the page: an item
with a few inputs of one kind stays one page. The strip is horizontal and stands at the top of the main area; sub-tabs in the left rail are allowed only when they fold under their item. The rule
holds for every menu.

- Use `SectionTabs` with one `SectionTab` per group (`app/components/primitives/SectionTabs.tsx`). Names are short, plain English and say what the inputs mean.
- The title, one short description and the On/Off switch *Mode* stand above the strip, so they are in every sub-tab.
- The open sub-tab is kept under `ui:section-tab:<id>` in the project; an id that is not there opens the first one. Choosing a sub-tab changes no setting.
- All groups stay mounted and the closed ones are `hidden`, so what is typed and not stored yet stays.
- Nothing wrong may be hidden without a sign. A tab gets a mark when its group holds a `role="alert"`, an empty input with the placeholder `needed...` or `aria-required`, or an element with
  `data-unfinished` (typed, not saved). A cause that no single input shows is stated in `problem`. Mark as needed only what a run refuses (`backend/app/required_inputs/inputs.py`).
- A tour or training step points at a group with `[data-section-tab="<id>.<tab>"]`, or at an element in it; the overlay opens the sub-tab. A path in a text names it: *Item → Sub-tab → Input*.

A section never calls `setModel` directly. All mutations go through the
callbacks from `App.tsx` (`useRunControls`, `useSettings`).

### 4.4 AnalyticsView

**File:** `results/results/analytics/AnalyticsView.tsx`

Results and validation dashboard with five sub-tabs: Validation, Result,
Analytics, Comparison and Log. The view owns no local state; sub-tab routing is
driven by `analyticsSubTab` (`useShownRun`). Layout: `AnalyticsSubnav` above the
active sub-tab body. History is its own tab (`HistoryView`); there is no run
sidebar here.

Sub-tab routing:
- `'Validation'` → `ValidationPane`
- `'Result'` and `'Analytics'` → `AnalyticsPane` (or `EmptyAnalytics` when no results), which hosts `AnalyticsDashboard`; Result always rebuilds from the curated preset, Analytics keeps the user's layout
- `'Comparison'` → `ComparisonPane`
- `'Log'` → `LogPane`

**Representative props:**

| Prop | Type | Meaning |
|---|---|---|
| `analyticsSubTab` | `AnalyticsSubTab` | Active sub-tab |
| `onAnalyticsSubTabChange` | `(s) => void` | Sub-tab switch |
| `displayResults` | `RunResults \| null` | Derived results |
| `model` | `WorkbookModel` | Results-owning topology |
| `bounds` | `LatLngBoundsExpression \| null` | Analytics map bounds |
| `busIndex` | `Record<string, GridRow>` | Bus lookup |
| `analyticsFocus` | `AnalyticsFocus` | Focused asset |
| `setAnalyticsFocus` | `(focus) => void` | Focus change |
| `chartSections` | `ChartSectionConfig[]` | Dashboard layout |
| `backendRuns` | `BackendRunMeta[]` | Stored runs offered by the Comparison picker |
| `activeRunName` | `string \| null` | Stored run being shown; passed to the cards that read server-side results |
| `pathwayConfig` | `PathwayConfig` | Period selector state |
| `onSelectedPeriodChange` | `(period) => void` | Period pill click |
| `onNeedSeries` | `(windows) => void` | Asks `useShownRun` to hydrate per-asset output series for a stored run |

**Server-side results.** For a stored run, these read the backend instead of
recomputing from raw series, and show loading and error states (`app/hooks/useAsync.ts`,
client in `app/runs/api/resultsDerived.ts`, routes `backend/results/results/analytics/<name>/routes.py`):

| Surface | Endpoint |
|---|---|
| `ComparisonPane` / `ComparisonMatrix` | `GET /api/results/compare?runs=&topics=` |
| `KpiStripCard` | `GET /api/runs/{name}/kpis` |
| `PathwayOverviewCard` (all periods of a pathway run) | `GET /api/runs/{name}/kpis` once for the whole run and once per `period`; capacity from `result.pathway.summaries[].installedCapacityMw` / `storageCapacityMw` |
| `AnnualBudgetsCard` | `GET /api/runs/{name}/annual-budgets` |
| `CompanyComparisonCard` | `GET /api/runs/{name}/companies` |
| `MapDetailCard` (per-asset popup) | `GET /api/runs/{name}/assets?kind=&names=` |
| `ServerDurationCurveCard` (system price and load) | `GET /api/runs/{name}/derived/{metric}` |
| `SetpointDualsCard` (light bundle) | `GET /api/runs/{name}/series/{sheet}` |

Every one of these takes `period` for a pathway run. Results imported from a file are
stored as runs by the server, so there is no result without a run behind it and no
in-browser derivation.

### 4.5 PluginsView

**File:** `plugins/PluginsView.tsx`

Two-column layout (via `ResizablePanels`, initial sizes `[22, 78]`): a left
rail for install and plugin selection, and a `PluginDetail` main area. The
view owns one piece of local state: `selectedId`, the id of the plugin shown
in the main area. When `selectedId` is null or the plugin is uninstalled, the
view falls back to `installed[0]`.

**Props:**

| Prop | Type | Meaning |
|---|---|---|
| `host` | `FrontendPluginHost` | Plugin host from `useFrontendPlugins()` |
| `model` | `WorkbookModel` | Live workbook, passed to `PluginDetail` |
| `onReplaceModel` | `(next: WorkbookModel) => void` | Called when a plugin replaces the workbook |
| `onMergeSheets` | `(sheets) => void` | Called when a plugin contributes sheets |
| `customDsl` | `string` | Current constraint DSL text |
| `onCustomDslChange` | `(text: string) => void` | Called when a plugin appends constraint lines |
| `results` | `unknown` | Last run results, passed to the plugin `analyze` hook |

**Left rail behaviour:**
- "Install plugin…" button opens a hidden `<input type="file" accept=".zip">`.
  On selection, calls `host.install(file)`. Success toasts with the installed id
  and selects the new plugin.
- Each installed plugin is a button. An `x` button calls `host.uninstall(id)`.
- There is no enable/disable toggle. Every installed plugin is immediately
  available.

---

### 4.6 Siting, with Screening as a part

**Files:** `renewables/siting/`: `SitingView.tsx` (potentials, preview, add, take out, undo), `PlanFields.tsx` (the questions), `fields.tsx` (their boxes), `MixFields.tsx` and `HourTable.tsx` (the best mix and its weights by month and hour), `SitingMap.tsx`, `PreviewTables.tsx`, `logic/plan.ts` (the plan as the
server keeps it), `api.ts`. For a raster `PlanFields.tsx` asks for the band and what a cell holds instead of the columns.

The server calculates. The view puts the browser's edits on the server (`onSyncModel`), asks `POST /api/siting/preview` 0.4 s after the last change, and shows the answer. After *Add*, *Take out* or *Undo* it reads the model
again (`onModelChanged`). State in the project: `ui:siting:potential` (the open one) and `ui:siting:plan:<id>`. Keys of the old scan (`ui:siting:bbox` and others) are ignored.

`SitingView.tsx` has two parts, *Potential to plants* and *Screening* (`screening/`), kept in `ui:siting:view`. The old module id `Screening` and the address `?view=screening` lead to the second one (`app/shell/tabs/registry.ts`).
In Screening, **Open in Siting** opens `HandOverDialog` for the MW of each site, posts `potentials/from-screening` and shows the first part on the new potential.

## 5. Features

### 5.1 Build Authoring

**Files:** `model/build/`

#### `BuildNetworkMap`

Interactive Leaflet map for the Build wizard. The active step's layer is
fully interactive; all other layers render as faint context.

**Key props:**

| Prop | Type | Meaning |
|---|---|---|
| `model` | `WorkbookModel` | Current topology |
| `activeSheet` | `string` | Sheet being edited in the current build step |
| `selectedRowIndex` | `number \| null` | Highlighted row |
| `onSelectRow` | `(rowIndex: number) => void` | Row selection callback |
| `onPlaceComponent` | `(lat, lng) => void` | Right-click to place a new component |
| `onUpdateCoords` | `(sheet, rowIndex, x, y) => void` | Drag marker to update x/y |
| `onLinkToBus` | `(rowIndex, busName) => void` | Link-mode: attach component to bus |
| `linkMode` | `LinkMode` | Whether link-to-bus mode is active |
| `onLinkModeChange` | `(mode: LinkMode) => void` | Toggle link mode |

**Exported constants:**
- `BRANCH_SHEETS` — `Set<string>`: `{'lines', 'links', 'transformers'}`.
- `isGeoSheet(sheet) -> boolean` — true for sheets that support map placement.
- `LinkMode` — `'off' | 'active'`.

#### `BUILD_STEPS` (from `steps.ts`)

Array of `BuildStep` objects defining the build wizard order. Each step has
`id`, `label`, `sheets`, `description`, and `helpText`.

#### `getStepIssues(step, modelIssues) -> ModelIssue[]`

Filters `modelIssues` to only those belonging to the step's sheets.

#### `BuildDetailPane`

Displays schema documentation and validation issues for the active step.
Purely presentational.

#### `BuildAttributeForm`

Inline attribute form shown when a row is selected on the build map. Renders
schema-driven field inputs for the selected row.

### 5.2 Analytics Dashboard and Cards

**Files:** `results/analytics/`, and the `cards/` folder of each feature

#### `AnalyticsPane`

Main analytics result panel for the `'Result'` sub-tab. Hosts the analytics
display and optionally a pathway period selector strip.

#### `EmptyAnalytics`

Placeholder shown when no results exist. Renders a heading and instructions.

#### `ComparisonPane`

Renders `RunComparisonTable` in a pane container.

#### `AnalyticsDashboard`

Drag-and-drop dashboard for the `'Analytics'` sub-tab. Manages a grid layout
of chart cards (capacity, dispatch, price, emissions, merit order, etc.). Users
can add, remove, and reorder cards.

#### `Dashboard`

Core drag-and-drop grid container. Renders `DashboardCard` items in a CSS grid
and handles drop events to reorder cards.

#### `useDashboardLayout(storageKey, defaultLayout) -> [layout, setLayout, resetLayout]`

Hook that persists the dashboard card layout to `localStorage`. Returns the
current layout, a setter, and a reset-to-default function.

#### `PRESETS` (from `presets.ts`)

Array of named dashboard preset configurations (e.g. "Overview", "Capacity",
"Dispatch"). Each preset is a list of card descriptors.

#### `buildResultPreset(results) -> DashboardPreset`

Builds a dashboard preset tailored to the specific results: includes capacity
expansion cards only when extendable assets exist, pathway cards only for
multi-period solves, etc.

#### `useMetricOptions(results, ...) -> MetricOption[]`

Hook that derives the list of metric options (dispatch, price, storage, load,
emissions) available for interactive chart cards. Returns memoized options
based on current results and dispatch rows.

#### `AnalyticsSubnav`

Horizontal sub-tab navigation bar rendered above the analytics main area.
Displays the four sub-tab labels with optional issue or validation badges.

### 5.3 Run Dialog, Queue and History

**Files:** `run/queue/RunDialog.tsx`, `run/queue/QueueView.tsx`, `results/results/history/HistoryView.tsx`

#### `RunDialog`

The run box, drawn from `useRunBox`. It returns `null` while the box is closed; a click on the backdrop is *Cancel*.

- **Page 1, `ChoicePage`**: the one thing the run solves, a radio list. `useRunBox.openBox()` pushes the model and the settings, reads
  `GET /api/session/run-choices`, and chooses the row of the open page if it can run, else the grid; with two things to solve on in the project
  (`several`) it chooses none. Each press asks the list again. Rows are
  `chosen`, `possible` or `off` (`data-state`); an `off` row shows its reasons and a link to its page.
- **Page 2**: the conditions, with the choice as title. `ConditionRows` shows the rows that the choice takes (`accepted`) and any that is on and not
  taken, which holds the run back. `FlowConditions` shows the name of the Flow and the number of solves to be made. An action the choice does not have is absent and named with the reason (`row.without`).

Everything in the box is a draft. `start` (`RunStart`: the choice, its way, the option blocks it changes, `forceLp`, `dryRun`) is handed to
`useRunSubmit` or `useScenarios`; `useRunControls.captureChoice` puts it over the live settings for the body of the run, and `applyChoice` stores it in
the settings of the pages. The way is `queue`, `chain` (`/api/queue` with `chainRun: true`), `companies` (`/api/market/runs`) or `flow` (`/api/flow/run`, then the page of Flow opens).

#### `RunningMenu`

The *Running (n)* chip of the top bar: runs of the queue that wait or run and running simulations of companies, by name, each with *Cancel* after one question.

#### `QueueView`

The run queue (`run/queue/QueueView.tsx`), fed by `queueJobs`. Each `QueueJob` renders on a single
horizontal-scroll row (`.queue-list-scroll` / `.queue-row-main`) with a leading selection checkbox,
status (`staged`, `queued`, `running`, `done`, `error`, `cancelled`), position, cores, elapsed time,
and chips flush left, plus a right-pinned `⋮` menu button. A running row shows the phase and solver
progress (`RunProgressStatus`), and active rows show how long similar stored runs took
(`app/utils/runProgress.ts`). Selection supports checkboxes, **Select all**, click, **Ctrl/Cmd+click**,
and **Shift+click** range selection in a fixed-height `.queue-selection-bar`. Right-clicking a row
(or clicking `⋮`) opens a floating context menu supporting single and batch **Run** (staged),
**Rerun** (`POST /api/queue/{id}/rerun`), **Cancel** (`POST /api/queue/{id}/cancel`), single-row
**Import project** (`POST /api/queue/{id}/import`), and **Delete** (`DELETE /api/queue/{id}`).
A concurrency control posts `POST /api/queue/concurrency`.

#### `FlowView` (Experimental)

Graphical scenario-tree and yearly feedback-loop editor (`run/flow/FlowView.tsx`,
`FlowRailCell.tsx`, `FlowNodeInspector.tsx`, `logic/ops.ts`, `logic/adding.ts`, `logic/types.ts`, `api/flowApi.ts`). One grid
with a row for each process group or `↻ Loop`: its cell of the rail and its band, so both have one height. The **+** of a band or a
box opens one search for everything that can be added (`cases/AddPanel.tsx`). Bands have automatic vertical-step /
horizontal-branch layout (`layoutGroupBoxes`), pointer-drag repositioning inside each group with
20 px grid & magnetic column/row snapping (`snapNodePosition`), auto-expanding band dimensions,
and obstacle-avoiding SVG Bézier/rounded-orthogonal connectors (`computeConnectorRoute`).
Backed by `/api/flow*` and persisted in `project.db` `_app_state`.

#### Experimental function gating

`app/project_settings/logic/experimental.ts` consumes `ConfigBundle.experimental` (served from
`backend/data/config/experimental.json`) and `settings.showExperimental` (default `false`): hides
experimental items at every level when off (`app/shell/tabs/hidden.ts`: a function, part or group goes only when nothing in it is left), marks them with red **Experimental** badges
when on, and displays non-blocking notices when opening saved projects that reference experimental
features. `useViews` takes every way to a hidden page (saved place, link, button, agent) to the nearest shown one, and `HiddenPlaceBanner` says so.
A page that has a button or a card leading to an experimental item leaves it out with `useExperimentalSwitch()` and `isExperimentalItem()`. The server refuses the `routes` of the register while the switch is off, so a component that asks one
by itself reads `useExperimentalSwitch()` (`app/project_settings/ExperimentalSwitch.ts`) and skips the call; `App.tsx`
sends a change of the switch to the project at once.

#### `HistoryView`

The run history (`results/results/history/HistoryView.tsx`), fed by `backendRuns`. One row per stored run:
a select checkbox, the label (click to rename), metadata, and View results, Download Excel,
Export project and Delete actions, with bulk delete on the selection. Rows can be
reordered by drag and drop (order kept in `localStorage`, key `ragnarok.history.manualOrder`).
View selected opens one run's Result or, for two or more, the Comparison sub-tab.

| Prop | Type | Meaning |
|---|---|---|
| `backendRuns` | `BackendRunMeta[]` | Stored runs to list |
| `onViewSelected` | `(names) => void` | One name: Result; two or more: Comparison |
| `onImportBackendRun` | `(name) => void` | Promote the run's model into the editor |
| `onRenameBackendRun` | `(name, newName) => void` | Commit a rename |
| `onDeleteBackendRuns` | `(names) => void` | Delete stored runs |
| `onDownloadBackendXlsx` / `onExportBackendProject` | `(names, ...) => void` | Export |

#### `ComparisonPane`

Analytics > Comparison (`results/results/analytics/comparison/ComparisonPane.tsx`). The user picks two or more stored
runs (Settings > Limits can limit how many); one request, `GET /api/results/compare`, returns a column per run for the shown topics
(key metrics, generation mix, installed capacity, cost, emissions, capacity expansion,
generation over time). `ComparisonMatrix` draws one row per topic with a shared legend and
shows a loading cell until the response arrives or the error if it fails. With more than five runs the
matrix scrolls sideways (`.cmp-scroll`) with each column at least 220 px wide.

### 5.4 Plugin Host: frontendPlugins and the runtime

**Files:** `plugins/frontendPlugins.ts`, `plugins/logic/runtime.ts`

#### `useFrontendPlugins() -> FrontendPluginHost`

Hook that manages the frontend plugin system. Plugins are installed from a `.zip`
file into `localStorage` (saved in the project), configured in the Plugins tab, and
executed in the browser. They never contact the Ragnarok backend directly. A change
an agent makes to the list shows without a reload (`APP_STATE_LIVE_EVENT`).

**Returned object (`FrontendPluginHost`):**

| Field | Type | Meaning |
|---|---|---|
| `installed` | `InstalledPlugin[]` | All currently installed plugins |
| `install(file)` | `(File) => Promise<{ok, error?, id?}>` | Parse a `.zip` and add to `localStorage`; replaces any existing plugin with the same id |
| `isAllowed(plugin)`, `allow(plugin)` | `(InstalledPlugin) => boolean` | Whether this browser may run the package's code; record the person's consent (`logic/trust.ts`) |
| `uninstall(id)` | `(string) => void` | Remove a plugin from `installed` |
| `getConfig(id)` | `(string) => Record<string, unknown>` | Return stored config for the plugin id (empty object if none) |
| `setConfig(id, value)` | `(string, Record<string, unknown>) => void` | Replace the entire config for a plugin |
| `setConfigField(id, key, value)` | `(string, string, unknown) => void` | Update a single config field |

There is no enable/disable toggle. Every installed plugin is available
immediately, but code that came with a project or from an agent runs only after the person
allows it: until then `PluginConsent.tsx` stands in for the plugin and `loadPluginModule` refuses.

**localStorage keys:**
- `ragnarok:fe-plugins:installed` — JSON array of `InstalledPlugin` objects.
- `ragnarok:fe-plugins:trusted` — plugin id → SHA-256 of the allowed package. Never part of a project.
- `ragnarok:fe-plugins:configs` — JSON object keyed by plugin id.

`FrontendPluginHost` is the return type of `useFrontendPlugins()` (`ReturnType<typeof useFrontendPlugins>`).

#### `InstalledPlugin` interface

| Field | Type | Meaning |
|---|---|---|
| `id` | `string` | Unique identifier from `module.json` |
| `name` | `string` | Display name from `module.json` |
| `version` | `string \| undefined` | Optional semver string |
| `description` | `string \| undefined` | Optional description text |
| `manifest` | `Record<string, unknown>` | Full parsed `module.json` |
| `files` | `Record<string, string>` | Text files from the package keyed by relative path |

#### `plugins/logic/runtime.ts`

Provides the in-browser CommonJS evaluator for plugin entry files.

**`loadPluginModule(plugin) -> PluginModule`**

Reads `plugin.files[manifest.entry]`, evaluates it as CommonJS via
`new Function('module', 'exports', src)`, and returns `module.exports`. Throws
if the entry file is missing.

**`pluginCapabilities(plugin) -> CapabilityFlags`**

Calls `loadPluginModule` and checks which of `transform`, `contribute`, and
`analyze` are exported functions. Returns `{transform, contribute, analyze}`
booleans. Returns all `false` on any load error.

**`PluginModule` interface:**

```typescript
interface PluginModule {
  transform?: (model: WorkbookModel, config: Record<string, unknown>)
    => WorkbookModel | Promise<WorkbookModel>;
  contribute?: (model: WorkbookModel, config: Record<string, unknown>)
    => PluginContribution | Promise<PluginContribution>;
  analyze?: (result: unknown, config: Record<string, unknown>)
    => Record<string, unknown> | Promise<Record<string, unknown>>;
}
```

`PluginContribution` is `{ sheets?: Record<string, GridRow[]>; constraints?: string[] }`.

### 5.5 PluginDetail

**File:** `plugins/PluginDetail.tsx`

Detail pane for one installed plugin. Renders config fields, run actions, and
analyze output.

When the manifest declares a config schema (field descriptors with a `type`
property), `PluginDetail` renders the full `PluginPanel` GUI: Description /
Input / Output inner tabs, the `panel.inputLayout` grid, grouped sections, and
every field or table editor. A schema-less manifest falls back to a raw JSON
config textarea. Everything runs in the browser.

**Key props (`PluginDetailProps`):**

| Prop | Type | Meaning |
|---|---|---|
| `host` | `FrontendPluginHost` | Plugin host from `useFrontendPlugins()` |
| `plugin` | `InstalledPlugin` | The plugin to display |
| `model` | `WorkbookModel` | Current workbook, passed to plugin hooks |
| `onReplaceModel` | `(next: WorkbookModel) => void` | Called when `transform` replaces the workbook |
| `onMergeSheets` | `(sheets) => void` | Called when `contribute` adds or updates sheets |
| `customDsl` | `string` | Current constraint DSL text |
| `onCustomDslChange` | `(text: string) => void` | Called when `contribute` appends constraint lines |
| `results` | `unknown` | Last run results, passed to the `analyze` hook |

**Plugin hook dispatch:**
- `transform(model, config)` — replaces the entire workbook; triggered by "Apply to model" or an `action` field with `hook: "transform"`.
- `contribute(model, config)` — merges sheets and/or appends constraint DSL lines.
- `analyze(results, config)` — called automatically when `results` changes; output shown in the Output tab.
- Named hooks (e.g. `connect`) — invoked by `action` fields whose `hook` matches the export name; return value shown as a toast.

**`ServerSetupNotice`** (internal): When the manifest declares a `server` block,
renders an advisory showing the `plugins.env` entry the user must add so
`run.command` will launch the server. The Ragnarok backend does not launch
plugin servers; this component is advisory only.

### 5.6 PluginPanel

**File:** `plugins/PluginPanel.tsx`

Panel area for one or more plugins with a manifest config schema. Renders
Description / Input / Output inner tabs.

**Key props:**

| Prop | Type | Meaning |
|---|---|---|
| `modules` | `ModuleDescriptor[]` | Plugin descriptors (built from `InstalledPlugin` manifests by `PluginDetail`) |
| `moduleConfigs` | `Record<string, Record<string, unknown>>` | Config values per plugin id |
| `onModuleConfigChange` | `(moduleId, key, value) => void` | Config field change |
| `carriers` | `string[] \| undefined` | Carrier names for action fields with carrier autocomplete |
| `pluginAnalytics` | `Record<string, PluginAnalyticsEntry>` | `analyze`-hook output keyed by plugin id |
| `onModuleAction` | `(moduleId, fieldKey, field) => Promise<void>` | Action button handler |

**Inner tabs:**
- `Description` — renders `panel.descriptionSections` or `module.description`.
- `Input` — renders config fields grouped by `type: "group"` entries in the schema.
- `Output` — renders `PluginResults` from the `analyze` hook output, grouped by `hint.section`.

#### `ConfigFieldRow`

Renders one plugin config field row. Supports types: `text`, `number`,
`boolean` toggle, `select`, `file` picker, `action` button. Exported from
`plugins/ModuleManagerSection.tsx` for reuse in both `PluginPanel`
and `PluginDetail`.

### 5.6b BackendPluginDetail

**Files:** `plugins/BackendPluginDetail.tsx`, `plugins/api.ts`

Detail pane for one **backend** (server-side) plugin — the counterpart of
`PluginDetail` for plugins installed into the Ragnarok backend (see
[docs/plugin.md §16](plugin.md#16-backend-server-side-plugins)). It renders the
same `PluginPanel` config GUI from the manifest's `config` schema, but every
hook runs on the server via `plugins/api.ts`:

- A `transform`/`contribute` action POSTs to `/api/plugins/{plugin_id}/transform` (or `/contribute`); the
  backend writes the result into the session and the parent rehydrates the
  editor from there — the model never enters the browser.
- Any other `action` hook POSTs to `/api/plugins/{id}/action`; a returned
  `config` patch is written back into the form (e.g. a "Fill table" button).
- `select` fields whose option source is plugin-served POST to
  `/api/plugins/{id}/options` on open / dependency change.
- A manifest `file` field is rendered as a **server-side file picker**, not a
  base64 input: the file uploads once to `/api/plugins/{id}/files` and the
  config holds only the chosen filename.
- `analyze` output renders in the Output tab exactly like a frontend plugin's.

The single "Install plugin…" button auto-detects the package kind
(`peekPackageKind` in `frontendPlugins.ts`): `manifest.json` + `plugin.py` →
backend upload; `module.json` + JS entry → frontend localStorage install.

### 5.7 Input Tables

**Files:** `model/editor/grid/`

#### `TablesPane`

The central table editor. Renders a sheet-selector rail on the left and a
`DataGrid` on the right, wrapped in `ResizablePanels`. For temporal sheets,
also renders an `InputAnalyser` above the grid.

**Key props:**

| Prop | Type | Meaning |
|---|---|---|
| `model` | `WorkbookModel` | Full model for row data and TS lookup |
| `sel` | `TableSel` | Currently selected sheet and kind (`static` / `temporal`) |
| `onSelChange` | `(sel) => void` | Sheet selection change |
| `onUpdate` | `(sheet, rowIndex, col, val) => void` | Cell edit |
| `onBulkPaste` | `(sheet, edits, extraRows) => void` | Multi-cell paste |
| `jumpTo` | `{sheet, rowIndex} \| null` | Scroll to a specific row |
| `modelIssues` | `ModelIssue[]` | Highlighted cells |
| `currencySymbol` | `string` | For cost column display |
| `dateFormat` | `DateFormat` | For snapshot parsing |

#### `DataGrid`

Low-level spreadsheet grid. Renders rows and columns as a styled `<table>`.
Handles single-cell edits, keyboard navigation, multi-cell selection, and
clipboard paste. Highlights cells with model issues.

#### `range.ts`

- `parseRange(sel) -> {start, end}` — parses a selection range object.
- `selectionToEdits(selection, parsedTsv, sheet, rows, columns) -> {rowIndex, col, val}[]` — maps a clipboard paste onto the correct grid cells.

#### `tsv.ts`

- `parseTsv(text) -> string[][]` — parses a tab-separated value string (e.g. from clipboard) into a 2D array. Handles quoted fields with embedded tabs and newlines.

### 5.8 Map Components

**Files:** `app/map/`

#### `MapPane`

Read-only Leaflet map displaying the model topology. Shows buses as circle
markers, generators and loads as smaller markers, and lines/links/transformers
as polylines. Togglable layers per component type. Results-agnostic.

**Key props:**

| Prop | Type | Meaning |
|---|---|---|
| `model` | `WorkbookModel` | Topology to render |
| `bounds` | `LatLngBoundsExpression \| null` | Auto-fit viewport |
| `busIndex` | `Record<string, GridRow>` | Bus coordinate lookup |

#### Basemap

Every Leaflet map takes its tile layer from `app/map/basemap.ts` (`BASEMAP_URL`, `BASEMAP_ATTRIBUTION`, `BASEMAP_MAX_NATIVE_ZOOM`):
Esri World Light Gray Base, keyless. The CARTO `basemaps.cartocdn.com` raster tiles replaced earlier now answer every request with an
"API KEY REQUIRED" image, so they are not used. The layer has no place names, and its detail is not uniform (outside cities the service
answers with a "Map data not yet available" tile from zoom 14), so tiles are requested to zoom 13 and stretched beyond.

#### `FitToBounds`

Leaflet child component that calls `map.fitBounds(bounds)` whenever `bounds`
changes. Uses `NoZoomAnimation` to prevent jarring tile flicker.

#### `MapLegend`

Static legend overlay labelling each component type with its colour.

#### `NoZoomAnimation`

Disables Leaflet's CSS zoom animation (`zoomAnimation: false`) for programmatic
bounds fitting.

### 5.8b Model check and clean-ups

`model/check/ModelCheckPanel.tsx` runs `POST /api/model-check` (`model/check/api.ts`) on the session's workbook
(debounced when the model changes; **Check again**) and lists the warnings with their visible actions. It is mounted by the Data
view (`DataView` passes `afterImport` to `DataImportView`, under the "added to the workbook" banner) and by the Forge view. A finding
whose `code` the panel knows gets its button: `weighting_spacing` runs App's `handleSetWeightingsFromSpacing`;
`placeholder_bounds` opens `PlaceholderBoundsPanel`. A finding with an unknown code is listed without a button. The panel renders
nothing when the session holds no model or no warning.

`PlaceholderBoundsPanel` is the preview-then-apply form of `POST /api/forge/clean-placeholder-bounds`
(`cleanPlaceholderBounds` in `model/check/repairsApi.ts`): **Preview clean-up** lists the cells, **Apply clean-up** writes. It is also the
Forge tool *Clean placeholder bounds* (group Numeric). Both take `onSessionSync` (App `handleSessionSync`: push the working model to
the session, the server reads the session) and `onSessionReload` (`reloadSessionModel`: pull the session back after the server wrote
sheets).

### 5.9 Validation

**Files:** `model/check/`

#### `ValidationPane`

Displays model issues from `useModelIssues` and optionally a backend validation
result. Issues are shown in a scrollable list (truncated to 20 by default, with
a "Show all" toggle). Each issue item navigates to the relevant sheet and row.

**Key props:**

| Prop | Type | Meaning |
|---|---|---|
| `validateResult` | `ValidationResult \| null` | Backend dry-run result |
| `issues` | `ModelIssue[]` | Client-side model issues |
| `onValidate` | `() => void` | Trigger a dry run |
| `onRun` | `() => void` | Open the run dialog |
| `onNavigate` | `(sheet, rowIndex) => void` | Navigate Model tab to a row |

#### `useModelIssues(model) -> ModelIssue[]`

Returns a memoized array of `ModelIssue` objects. Checks performed on every
model update:

- Duplicate names within a sheet.
- Required fields that are blank.
- Bus references (`bus`, `bus0`, `bus1`, etc.) that name a non-existent bus.
- Type references in `lines` or `transformers` not in the combined catalogue.
- Non-negative attribute violations (`p_nom`, `capital_cost`, etc.).
- Per-unit range violations for `*_pu` attributes (outside `[0, 1]`).
- Efficiency > 5 (likely in % not ratio).
- CO2 emissions > 5 (likely wrong units).
- Carrier cross-references naming a carrier absent from the `carriers` sheet.
- Temporal sheet: row count vs snapshot count mismatch, missing snapshot
  label column, unknown component column names, out-of-range per-unit or
  load values.

`ModelIssue` shape: `{sheet, rowIndex, col?, severity: 'error'|'warning', message}`.

### 5.10 Settings Hook

**File:** `app/project_settings/useSettings.ts`

#### `useSettings() -> [AppSettings, (patch: Partial<AppSettings>) => void]`

Loads `AppSettings` from `localStorage` on mount and provides a stable
`updateSettings` callback. Settings are persisted on every update, and travel
with the project like every project setting (`app/project_settings/logic`,
[project-file.md](./project-file.md) §4).

**`AppSettings` fields:**

| Field | Type | Default |
|---|---|---|
| `dateFormat` | `DateFormat` | `'auto'` |
| `solverThreads` | `number` | `0` (let HiGHS decide) |
| `solverType` | `SolverType` | `'simplex'` |
| `currencyCode` | `string` | `'USD'` |
| `currencySymbol` | `string` | `'$'` |
| `enableLoadShedding` | `boolean` | `false` |
| `loadSheddingCost` | `number` | VOLL in selected currency per MWh |
| `discountRate` | `number` | `0.05` |
| `limits` | `Limits` | absent (no limit) |

### 5.11 Constraints Table

**File:** `market/policy/constraints/GlobalConstraintsSection.tsx`

Renders a table for adding and editing `CustomConstraint` rows (metric, carrier,
value, unit, enabled toggle). Used by Policy / Constraints for the Standard
Constraints section.

The same section also holds the native `global_constraints` sheet editor
(`market/policy/constraints/sections/Constraints/GlobalConstraintsTableEditor.tsx`) and buttons to the
carrier growth-limit editor (`app/expansion/CarrierGrowthEditor.tsx`), which the Expansion of each part shows. The
growth editor edits `max_growth` (MW of new capacity per investment period) and
`max_relative_growth` (ratio) on the `carriers` sheet; empty means unlimited. Both
editors show per-row hints (`market/policy/constraints/logic/globalConstraintHints.ts` and `app/expansion/growthLimitHint.ts`), which mirror
the server's `validate_model` checks (`backend/market/policy/constraints/constraint_checks.py`):
`investment_period` on a single-period run for `primary_energy` / `operational_limit`
(a PyPSA 1.4 `ValueError`), a period outside the configured ones, a
`tech_capacity_expansion_limit` without a carrier, and growth limits that cannot bind
on a single-period run.

---

## 6. Shared — Types

**File:** `app/types/index.ts`

Key types and their meanings:

| Type | Definition |
|---|---|
| `Primitive` | `string \| number \| boolean \| null` |
| `GridRow` | `Record<string, Primitive>` |
| `WorkbookModel` | `Record<string, GridRow[]>` — a map from sheet name to rows |
| `SheetName` | `string` (sheet names are schema-driven; not an enum) |
| `WorkspaceTab` | `'Build' \| 'Model' \| 'Settings' \| 'Analytics' \| 'Plugins'` |
| `AnalyticsSubTab` | `'Validation' \| 'Result' \| 'Analytics' \| 'Comparison' \| 'Log'` |
| `ChartMode` | `'line' \| 'area' \| 'bar'` |
| `TimeframeOption` | `'aggregated' \| 'yearly' \| 'monthly' \| 'weekly' \| 'daily' \| 'hourly'` |
| `PlanningMode` | `'single_period' \| 'pathway'` |
| `ConstraintMetric` | Union of 8 constraint type strings (co2_cap, carrier_max_gen, etc.) |
| `CustomConstraint` | `{id, enabled, label, metric, carrier, value, unit}` |
| `PathwayConfig` | `{planningMode, enabled, snapshotMappingMode, periods, selectedPeriod}` |
| `RollingHorizonConfig` | `{enabled, horizonSnapshots, overlapSnapshots, stepSnapshots}` |
| `StochasticConfig` | `{enabled, scenarios: StochasticScenarioOverride[]}` |
| `SecurityConstrainedConfig` | `{enabled}` |
| `AnalyticsFocus` | `{type: 'system'} \| {type: 'asset', sheet, name}` |
| `BackendRunMeta` | One stored run as listed by `GET /api/runs`: label, window, KPIs, summary and carrier mix (no series) |
| `QueueJob` | One queue item from `GET /api/queue`: status, position, timing, run name |
| `ScenarioCatalog` | `{scenarios: ScenarioPreset[], activeScenarioId: string \| null}` |
| `ScenarioPreset` | Full solver configuration snapshot saved by the user |
| `ConstraintSpec` | Wire format sent to the backend for DSL-parsed constraints |
| `ModuleDescriptor` | Descriptor built from an `InstalledPlugin` manifest for `PluginPanel` |

`WorkbookModel` is dynamically keyed. `createEmptyWorkbook()` pre-populates
every documented PyPSA sheet with `[]`, so `model.generators` and similar
are always defined at runtime.

---

## 7. Shared — Utilities

### 7.1 workbook.ts

Handles all XLSX read/write and the project round-trip format. Every temporal
sheet is canonicalised on entry (ISO-8601 `T`-separated snapshot values, with
`period?` then `snapshot` as leading columns) regardless of the import path.

**Private metadata sheet name constants:**

`RESULT_META_SHEET`, `PLUGIN_ANALYTICS_SHEET`, `SETTINGS_SHEET`,
`CONSTRAINTS_SHEET`, `RUN_STATE_SHEET`, `RUN_HISTORY_SHEET`, `PROVENANCE_SHEET`

**Temporal canonicalisation functions:**

| Function | Signature | Effect |
|---|---|---|
| `normalizeCell` | `(value) -> Primitive` | Converts a raw ExcelJS cell value (primitive, UTC `Date`, formula result, richText, hyperlink) to `Primitive`; `Date` objects become wall-clock UTC ISO-`T` strings |
| `hasSnapshotColumn` | `(rows) -> boolean` | True if any row has a `'snapshot'` key |
| `orderTemporalRow` | `(row) -> GridRow` | Returns a copy with `period?` then `snapshot` as the first two keys |
| `canonicalizeTemporalRows` | `(rows, fmt) -> GridRow[]` | Converts `snapshot` to ISO; re-orders columns. Idempotent |
| `canonicalizeTemporalSheets` | `(sheets, fmt) -> void` | Applies `canonicalizeTemporalRows` in place to every sheet with a `snapshot` column |
| `canonicalizeOutputSeries` | `(series, fmt) -> void` | Thin wrapper scoped to `outputs.series` |
| `normalizeInputDatesToIso` | `(model, fmt) -> void` | Applies `canonicalizeTemporalSheets` to the whole model in place |

`prepareTemporalRowsForExport` is an alias for `canonicalizeTemporalRows`,
exported for back-compat.

**Workbook construction and parsing (ExcelJS):**

| Function | Signature | Effect |
|---|---|---|
| `createEmptyWorkbook` | `() -> WorkbookModel` | Returns a model with every known sheet initialised to `[]` |
| `worksheetToRows` | `(ws) -> Record<string, Primitive>[]` | Reads an `ExcelJS.Worksheet` into plain row objects (`null` for blank cells) |
| `appendJsonSheet` | `(wb, name, rows, header?) -> ExcelJS.Worksheet` | Appends a sheet of row objects to an `ExcelJS.Workbook` |
| `parseSheets` | `(workbook) -> WorkbookModel` | Converts an `ExcelJS.Workbook` to `WorkbookModel` |
| `parseWorkbook` | `(file) -> Promise<WorkbookModel>` | Reads a `File`, loads it with `ExcelJS`, delegates to `parseSheets` |
| `buildWorkbook` | `(model, dateFormat?) -> ExcelJS.Workbook` | Constructs an `ExcelJS.Workbook` from the model |
| `writeWorkbookToArrayBuffer` | `(workbook) -> Promise<ArrayBuffer>` | Serialises an `ExcelJS.Workbook` to an exact-length `ArrayBuffer` |
| `workbookToArrayBuffer` | `(model, dateFormat?) -> Promise<ArrayBuffer>` | Calls `buildWorkbook` then `writeWorkbookToArrayBuffer` |

**CSV parsing:**

| Function | Signature | Effect |
|---|---|---|
| `parseDelimitedTextToGridRows` | `(text) -> GridRow[]` | Parses CSV or TSV via RFC-4180 `parseCsvText`; column 0 stays as literal text, others cast to number where parseable |
| `parseCsvToGridRows` | `(file) -> Promise<GridRow[]>` | Reads a `File` as text and calls `parseDelimitedTextToGridRows` |

**Project workbook (round-trip with outputs and metadata):**

| Function | Signature | Effect |
|---|---|---|
| `buildProjectWorkbook` | `(model, outputs?, metadata?) -> ExcelJS.Workbook` | Full project `.xlsx`: input sheets, output sheets, internal config sheets, metadata sheets |
| `parseProjectWorkbook` | `(arrayBuffer) -> Promise<{model, outputs, metadata}>` | Async ExcelJS reader reversing `buildProjectWorkbook` |

`buildProjectWorkbook` chunks long JSON values across rows to respect Excel's
32 767-character cell limit. `parseProjectWorkbook` reassembles multi-chunk
values in `part` order.

**Temporal header helper:**

`temporalHeader(rows) -> string[]` — returns `['period'?, 'snapshot', ...rest]`;
used by `appendTemporalSheet` to fix column order before ExcelJS export.

### 7.2 Result export

The backend writes the result workbook of a stored run (`backend/results/results/history/export_jobs.py`); the screen only starts
the job and saves the file (`app/runs/useStoredRuns.ts`).

### 7.3 csvFolder.ts

PyPSA-native CSV folder import/export. Round-trips with
`pypsa.Network.import_from_csv_folder` / `export_to_csv_folder`. Zip structure
is `<archiveName>/<sheetName>.csv`.

| Function | Signature | Effect |
|---|---|---|
| `exportModelAsCsvFolderBytes` | `(model, archiveName) -> Uint8Array` | Converts known non-empty model sheets to CSV; packs into a deflated zip via `fflate.zipSync` |
| `exportModelAsCsvFolderZip` | `(model, archiveName) -> Blob` | Wraps bytes as `application/zip` |
| `importCsvFolderZip` | `(file) -> Promise<CsvFolderImportResult>` | Decompresses via `fflate.unzipSync`; parses known PyPSA CSV files via RFC-4180 `parseCsvText` (preserving leading-zero string IDs and piecewise wide tables); returns `{model, unknownFiles, importedSheets}` |

### 7.4 helpers.ts

General-purpose value coercions, colour utilities, and geometry helpers.

| Function | Signature | Effect |
|---|---|---|
| `numberValue` | `(value) -> number` | Coerces to finite number; returns `0` for non-finite, null, undefined |
| `stringValue` | `(value) -> string` | Returns `''` for null/undefined; otherwise `String(value)` |
| `hashColor` | `(value) -> string` | Deterministic `hsl(H 65% 46%)` colour from a string |
| `setCarrierColorOverrides` | `(rows) -> void` | Rebuilds module-level override map from `{name, color}` rows |
| `carrierColor` | `(carrier) -> string` | User override first, then deterministic palette; `'#94a3b8'` for blank |
| `resolvedColor` | `(explicitColor, carrier?) -> string` | Explicit hex if valid; else `carrierColor(carrier)` |
| `clamp` | `(value, min, max) -> number` | Standard numeric clamp |
| `inferInputValue` | `(raw, current) -> Primitive` | Infers correct `Primitive` type from user-typed text and existing cell value |
| `getColumns` | `(rows, sheet) -> string[]` | Union of schema default columns and all keys in rows; `'name'` pinned first |
| `getTsFirstCol` | `(rows) -> string` | First timestamp-like column name in `rows[0]`; falls back to `'snapshot'` |
| `orderByCarrierRows` | `(carrierRows, keys) -> string[]` | Sorts keys so user-defined carriers come first in their declared order |
| `priceColor` | `(value, min, max) -> string` | Interpolated teal-to-red colour for nodal price choropleth |
| `loadingColor` | `(pct) -> string` | Green at 0%, yellow at 50%, red at 100% |
| `rowCoords` | `(row) -> [number, number] \| null` | Returns `[lat, lng]` from row `y`/`x`; null if either is missing |
| `getBounds` | `(model) -> LatLngBoundsExpression \| null` | `[lat, lng]` pairs for buses and generators with coordinates |
| `getBusIndex` | `(model) -> Record<string, GridRow>` | `name -> row` lookup over `model.buses` |
| `isoDate` | `(d) -> string` | `'YYYY-MM-DD'` using local date components |
| `isoTime` | `(d) -> string` | `'HH:MM'` using local date components |
| `formatTimestamp` | `(raw?) -> string` | Parses ISO and formats as `'YYYY-MM-DD HH:MM'`; returns raw if unparseable |
| `normalizeDateToIso` | `(raw, fmt?) -> string` | Converts user date format to ISO; four-digit leading component overrides fmt |
| `snapshotMaxFromWorkbook` | `(rows) -> number` | Row count of `snapshots` sheet; minimum 1 |

### 7.5 analytics.ts

Utility functions for chart data preparation and aggregation.

| Function | Signature | Effect |
|---|---|---|
| `normalizeSeriesPoint` | `(point) -> TimeSeriesRow` | Flattens a `SeriesPoint` (nested `values` map or flat numeric keys) into a `TimeSeriesRow` |
| `buildRowsFromGeneratorDetails` | `(generators, mode) -> TimeSeriesRow[]` | Aggregates per-generator output series by generator name or carrier |
| `buildSystemLoadRows` | `(results) -> TimeSeriesRow[]` | Returns load time-series; falls back to aggregating `netSeries.load` across buses |
| `aggregateValues` | `(values, reducer) -> number` | `'sum'`, `'mean'`, or `'last'`; returns `0` for empty arrays |
| `getTimeBucket` | `(timestamp, timeframe) -> string` | Maps an ISO timestamp to a bucket label for the chosen aggregation level |
| `aggregateMetricRows` | `(metric, startIndex, endIndex, timeframe) -> TimeSeriesRow[]` | Slices and groups by time bucket; applies `aggregateValues` per series key |
| `buildDonutFromMetric` | `(metric, startIndex, endIndex) -> Array<{label, value, color}>` | Aggregates to one total per series key; filters zeros; sorts descending |

### 7.6 resultsDerived.ts

Clients of the server's result routes (`app/runs/api/resultsDerived.ts`); the browser renders
what they return and derives none of it.

| Function | Route | Notes |
|---|---|---|
| `fetchRunPeriod(run, period)` | `GET /api/runs/{name}/period/{period}` | One investment period of a pathway run: `{run, period, result}`; `result` has the shape of the run's analytics `result` without `outputs`. Every figure is the period's slice of `n.statistics` (inactive assets masked, money x the period's objective weight, energy summed) |
| `fetchRunKpis(run, period?)` | `GET /api/runs/{name}/kpis` | KPI strip |
| `fetchRunCompanies(run, sortBy?, period?)` | `GET /api/runs/{name}/companies` | Company comparison |
| `fetchRunAssets(run, kind, names, period?)` | `GET /api/runs/{name}/assets` | Named assets with series |
| `fetchRunAssetKind(run, kind, {period, end})` | `GET /api/runs/{name}/assets?series=true` | Every asset of a kind, paged; `end` = first N snapshots |
| `fetchRunMetrics(run, query)` | `GET /api/runs/{name}/metrics` | Per-asset chart metrics, `period` and `end` (`start` and `timeframe` exist for other callers; the card reduces the rows itself) |
| `fetchRunDerived(run, period?)` | `GET /api/runs/{name}/derived` | PyPSA's weighted per-asset totals and the per-snapshot weights (`n.statistics`) |
| `fetchRunAnnualBudgets(run)` | `GET /api/runs/{name}/annual-budgets` | `{run, items, total}`; each item is the module's table row (`annual`, `horizonYears`, `value`, `scope`) with `achieved` / `achievedUnit` (generator energy from `n.statistics.supply`, or the CO2 `primary_energy` left-hand side; `null` where nothing is read back), `dual` (`global_constraints.mu`) and `binding` |
| `fetchRunAnalysis(run, topic, query)` | `GET /api/runs/{name}/analysis/{topic}` | Typed by topic (`AnalysisTopics`): `load-analysis`, `carrier-performance`, `transition-risk`, `duration-curve`, `setpoint-duals`, `totals`. The cards print these values and compute nothing; `period` selects a pathway period |

### 7.7 Per-asset details

`RunResults.assetDetails` holds the server's per-asset records for the cards that still read
them (the map's nodal prices and the load analysis). The dashboard reports the kinds its layout
needs (`onNeedAssets`); `useShownRun` loads them with `fetchRunAssetKind` for the selected period
and `emptyAssetDetails()` (`app/runs/logic/analytics.ts`) is the value until they arrive. Per-asset
charts do not use them: `useMetricOptions` reads `GET /api/runs/{name}/metrics`.

### 7.8 Constraint DSL (dsl.ts)

**File:** `market/policy/constraints/logic/dsl.ts`

Parses the human-friendly Advanced Constraints code box into structured
`ConstraintSpec` objects (the wire format sent to the backend). Mirrors the
backend parser in `backend/market/policy/constraints/constraint_dsl.py`.

**Grammar (one constraint per line; `#` comments; blank lines ignored):**
```
line     := linexpr ("<="|">="|"==") linexpr
linexpr  := term (("+"|"-") term)*
term     := [NUMBER "*"] atom
atom     := ("gen"|"cap"|"cf"|"emissions") ["(" selector ")"] | "load_shed" | NUMBER
selector := VALUE ("&" VALUE)*                  # carrier ∈ {values}
          | COLUMN "," VALUE ("&" VALUE)*       # generator column ∈ {values}
```

| Function | Signature | Effect |
|---|---|---|
| `parseConstraintDsl` | `(text) -> ParsedConstraintLine[]` | Parses all lines; returns per-line `{spec?, lineNo, raw, error?}` |
| `dslToSpecs` | `(text) -> ConstraintSpec[]` | Convenience: valid specs only (drops lines with parse errors) |

`ParsedConstraintLine.spec` is a `ConstraintSpec` with `{id, lhs, sense, rhs}`.
`ConstraintTerm` has `{coef, kind: ConstraintTermKind, carrier?, column?, values?}` —
`carrier` for the legacy single-carrier form, `column` + `values` for column
selectors (`column` omitted with `values` set means the carrier column).

### 7.9 Custom DSL text (custom.ts)

**File:** `market/policy/constraints/logic/custom.ts`

Persistence for the free-text Advanced Constraints DSL. Stored as a single-row
sheet `RAGNAROK_CustomDSL` holding the raw multiline text.

| Function | Signature | Effect |
|---|---|---|
| `readCustomDslFromModel` | `(model) -> string` | Reads `model[CUSTOM_DSL_SHEET][0].text`; returns `''` if absent |
| `writeCustomDslToModel` | `(model, text) -> WorkbookModel` | Returns new model with `CUSTOM_DSL_SHEET` overwritten |

`CUSTOM_DSL_SHEET` is the constant `'RAGNAROK_CustomDSL'`.

### 7.10 usePersistedState.ts

#### `usePersistedState<T>(key, initial) -> [T, (v: T) => void]`

`useState` backed by `localStorage`. Survives view remounts and full page
reloads, and is saved with the project (`app/project_settings/logic`). Uses `initial` on the first run and whenever stored JSON fails to
parse. Silently ignores quota errors.

Used by `useViews` for `tab` (key `'ui:workspace-tab'`) and by `FunctionPage`
for the open item of a function (key `'ui:menu:<part>/<function>'`; Settings keeps `'ui:settings-section'`).

### 7.11 pathway.ts

Pathway (multi-period investment) config serialisation.

| Function | Signature | Effect |
|---|---|---|
| `defaultPathwayConfig` | `() -> PathwayConfig` | `enabled: false`, `planningMode: 'single_period'`, empty periods |
| `readPathwayConfigFromModel` | `(model) -> PathwayConfig` | Reads `RAGNAROK_Pathway` and `RAGNAROK_PathwayPeriods`; sorts periods ascending |
| `writePathwayConfigToModel` | `(model, config) -> WorkbookModel` | Overwrites pathway internal sheets |
| `samePathwayConfig` | `(a, b) -> boolean` | JSON-equality check for change detection |
| `getDefaultSelectedPeriod` | `(config) -> number \| null` | `config.selectedPeriod` if present; else first period; else `null` |

### 7.12 rolling.ts

Rolling-horizon config serialisation.

| Function | Signature | Effect |
|---|---|---|
| `defaultRollingConfig` | `() -> RollingHorizonConfig` | `enabled: false`; window, overlap and step `null`: the fields are blank until the user enters them |
| `readRollingConfigFromModel` | `(model) -> RollingHorizonConfig` | Reads `RAGNAROK_Rolling` first row, including `terminalSoc` and the optional `terminalSocPenalty` (a blank cell is automatic, not 0) |
| `writeRollingConfigToModel` | `(model, config) -> WorkbookModel` | Overwrites `RAGNAROK_Rolling`; `terminalSocPenalty` is written only when set |
| `normalizeRollingConfig` | `(config) -> RollingHorizonConfig` | Clamps snapshot counts to positive integers; derives `stepSnapshots` as `horizon - overlap` |
| `sameRollingConfig` | `(a, b) -> boolean` | JSON-equality check |

### 7.13 scenarios.ts

Scenario catalog serialisation.

| Function | Signature | Effect |
|---|---|---|
| `createScenarioId` | `() -> string` | Returns `'scenario-<timestamp>-<random>'` |
| `buildScenarioPreset` | `(input) -> ScenarioPreset` | Constructs a preset; generates id if none provided; deep-clones pathway, rolling, constraints |
| `defaultScenarioCatalog` | `(params) -> ScenarioCatalog` | Single default scenario built from params |
| `readScenarioCatalogFromModel` | `(model) -> ScenarioCatalog` | Reads `RAGNAROK_Scenarios`; each row stores full scenario JSON |
| `writeScenarioCatalogToModel` | `(model, catalog) -> WorkbookModel` | Overwrites `RAGNAROK_Scenarios` |
| `sameScenarioCatalog` | `(a, b) -> boolean` | JSON-equality check |

### 7.14 exportChart.ts

#### `svgToPng(svgEl) -> Promise<string | null>`

Serialises an SVG element to a PNG base64 string via an off-screen canvas at
2x resolution for retina sharpness. Returns `null` on any error.

#### `exportChartToExcel(title, headers, rows, containerEl, filename?) -> Promise<void>`

Writes an ExcelJS workbook with a `Data` sheet (bold header row, auto-width
columns) and a `Chart` sheet (embedded PNG if SVG render succeeded). The first
`<svg>` child of `containerEl` is used for the chart image. Triggers a
`<a download>` browser download. Default filename is `<title>_<date>.xlsx`.

### 7.15 formatRelTime.ts

#### `formatRelTime(iso) -> string`

Returns a human relative time label from an ISO 8601 timestamp: `'just now'`
(less than 1 minute), `'Nm ago'` (less than 1 hour), `'Nh ago'` (less than 1
day), `'Nd ago'` (otherwise). Used in `HistoryView`, `QueueView` and `JournalView`.
