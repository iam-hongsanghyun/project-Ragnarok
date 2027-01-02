# Bifrost — the agentic AI model-builder for Ragnarok

**Status:** design / roadmap (TODO items **L1** conversational builder, **L2** data-ask loop).
**Goal:** a user states an intent in plain language ("build a 2030 power system for a country with 40% renewables and tell me the cost and emissions"), and an AI agent **builds the model in Ragnarok, runs it under the user's settings, and analyses the result** — with the human in the loop for anything expensive or irreversible.

The central insight: **Ragnarok's HTTP API + the session store already are a complete tool layer.** Everything a human does in the GUI is one REST call against a stateful working model. So Bifrost is not new modelling capability — it is (1) a **driver** (an LLM agent loop), (2) a **tool catalog** over the existing API, and (3) a **chat surface**. Nothing about the solver, importers, or analytics needs to change for the first working version.

---

## 1. Architecture at a glance

```
┌────────────────────────── Bifrost UI (new "Assistant" tab) ──────────────────────────┐
│  chat stream · tool-call cards · confirmation gates · inline model diff & analytics    │
└───────────────────────────────────────┬───────────────────────────────────────────────┘
                                         │ SSE / WebSocket
┌────────────────────────────── Agent orchestrator (backend) ───────────────────────────┐
│  plan → act → observe → reflect loop · budgets · guardrails · audit log                 │
│                                                                                         │
│   ┌──────────────── LLMProvider (pluggable) ────────────────┐   ┌──── Tool executor ──┐ │
│   │  ClaudeAPI  │  ClaudeCode/CLI  │  Local (Hermes/Ollama)  │   │  calls Ragnarok API │ │
│   └──────────────────────────────────────────────────────────┘   └─────────┬──────────┘ │
└────────────────────────────────────────────────────────────────────────────┼───────────┘
                                                                               │
                        ┌──────────────────────────────────────────────────────┘
                        ▼
       Existing Ragnarok API  (session store = shared working memory)
   import/* · session/* · transform/* · /api/queue · runs/*/analytics · plugins/*
```

Two deployment shapes, same tool catalog:
- **Embedded** — the orchestrator runs in Ragnarok's backend; the chat tab talks to it. This is the product.
- **External (MCP)** — the same tools exposed as an **MCP server**, so Claude Code / Claude Desktop / any MCP client can drive Ragnarok directly. This is the *fastest path to a working prototype* (Phase 0) and doubles as the power-user interface.

---

## 2. The tool catalog (maps 1:1 to today's API)

Grouped by the phase of a modelling session. Each tool is a thin, typed wrapper over an existing endpoint; the **session store is the shared state** between tools, so the agent composes them without passing the model around.

### 2.1 Introspect / ground (read-only, cheap — call freely)
| Tool | Endpoint | Purpose |
|---|---|---|
| `list_importers` | `GET /api/import/sources` | what data sources exist, per country, their filters |
| `describe_component` | (from `pypsa_schema_builder`) | attributes + units + status of a PyPSA component |
| `source_health` | `GET /api/import/health` | which upstreams are reachable now (skip dead ones) |
| `get_world_state` | `GET /api/session/meta` + `/sheet/{n}/stats` | what's loaded: buses, carriers, snapshot window, sizes |
| `get_sheet_page` | `GET /api/session/sheet/{name}` | inspect rows (paged — never dump 8760) |
| `derive_series` | `GET /api/session/sheet/{n}/derive` | duration curve / daily profile / grouped aggregate |

### 2.2 Data-in
| Tool | Endpoint |
|---|---|
| `one_click_model(iso3)` | `POST /api/import/location-model/{iso3}` |
| `build_starter_pack(iso3, year)` | `POST /api/import/starter-packs/{iso3}/{year}/build` |
| `import_dataset(sources, filters, country)` | `POST /api/import/run` |
| `attach_renewable_profiles(...)` | `POST /api/transform/renewable-profiles` |
| `attach_hydro_inflow(...)` | `POST /api/transform/hydro-inflow` |

### 2.3 Model-edit / transform
| Tool | Endpoint |
|---|---|
| `edit_sheet(name, ops)` | `PATCH /api/session/sheet/{name}` (set / addRow / deleteRows) |
| `retarget_snapshots(...)` | `POST /api/session/snapshots/retarget` |
| `forecast_demand(...)` / `driver_forecast(...)` | `POST /api/session/snapshots/forecast` \| `/driver-forecast` |
| `ev_reshape_demand(...)` | `POST /api/session/snapshots/ev-demand` |
| `cluster_network(n, method)` | `POST /api/transform/cluster` |
| `adjust_carrier_capacity(carrier, target_mw, method, mode)` | `POST /api/transform/scale-carrier-capacity` |

### 2.3b Build from primitives (pypsa-mcp-style, native to the session)
Ergonomic component constructors so an agent can build a network from scratch —
the same low-level surface as the community [`pypsa-mcp`](https://github.com/open-energy-transition/pypsa-mcp),
but mapped onto Ragnarok's **shared session** (via `edit_sheet` `addRow`), so what
the agent builds is persisted, visible live in a GUI on the same session, importer-augmentable, and
solvable via the real queue with full analytics — one unified world, not a
separate in-memory scratch network.

| Tool | Adds to sheet |
|---|---|
| `add_bus(name, v_nom, x, y, carrier, extra)` | `buses` |
| `add_generator(name, bus, carrier, p_nom, marginal_cost, p_nom_extendable, …)` | `generators` |
| `add_load(name, bus, p_set, carrier, extra)` | `loads` |
| `add_line(name, bus0, bus1, s_nom, x, r, s_nom_extendable, …)` | `lines` |
| `add_storage(name, bus, carrier, p_nom, max_hours, …)` | `storage_units` |
| `set_snapshots(snapshots)` | replaces `snapshots` |

Each drops unset fields and passes any other PyPSA attribute via `extra`. They're
"cheap" in-session edits — they run under `guided`, gate only under `manual`.

### 2.4 Configure + solve
| Tool | Endpoint | Notes |
|---|---|---|
| `submit_solve(scenario, options)` | `POST /api/queue` | **async**: queues the run and returns its queue item. `scenario` and `options` are the user settings (carbon price, discount rate, solve mode, solver, …); `describe_run_options` documents every key |
| `get_queue()` | `GET /api/queue` | the agent polls this for each item's status (`queued`, `running`, `done`, `error`) |
| `cancel_solve(item_id)` | `POST /api/queue/{id}/cancel` | cancels a queued item or kills a running one. Never gated |

### 2.5 Analyse
| Tool | Endpoint |
|---|---|
| `get_analytics(run)` | `GET /api/runs/{name}/analytics` (summary, carrier mix, cost, emissions, adequacy…) |
| `get_derived(run, metric)` | `GET /api/runs/{name}/derived/{metric}` |
| `run_plugin_analysis(id, config, runs)` | `POST /api/plugins/{id}/analyze` (X6 multi-run comparison) |
| (no separate tool) | `GET /api/queue` | the infeasibility diagnosis (`backend/model/check/diagnostics.py`) is written into a failed run's error text; the agent reads it from `get_queue` and repairs the model for **self-repair** |

### 2.6 The rest of the GUI's reach
Everything else a person can do from the web UI. Read tools run freely; writes
gate like their peers (`confirm=true`).

| Tool | Endpoint |
|---|---|
| `get_server_info` | `GET /api/health` + `/status` + `/identity` + `/backends` + `/config/build-id` |
| `get_server_log(tail, level)` / `reload_config` | `GET /api/log` / `POST /api/config/reload` |
| `list_examples` / `load_example(id)` | `GET /api/examples` / `POST /api/examples/{id}/load` |
| `list_import_databases` / `list_starter_packs` / `list_import_countries` / `get_import_provenance` | `GET /api/import/databases` \| `/starter-packs` \| `/countries` \| `/provenance` |
| `list_import_secrets` / `set_import_secret` / `delete_import_secret` | `GET` / `PUT` / `DELETE /api/import/secrets[/{name}]` (names only — values never returned) |
| `get_distinct_values(sheet, column, master)` | `GET /api/session/sheet/{n}/distinct` \| `/api/session/master/distinct` |
| `import_master(path)` / `clear_master` | `POST /api/session/master/import` \| `/clear` |
| `get_run_model_sheet(run, sheet)` / `load_queue_item(id)` | `GET /api/runs/{n}/model/sheet/{s}` / `POST /api/queue/{id}/import` |
| `export_workbook(dest)` / `import_result(path)` | `POST /api/export/workbook` / `POST /api/import/result` |
| `list_frontend_plugins` / `install_frontend_plugin(path)` / `uninstall_frontend_plugin` | `GET`, `POST`, `DELETE /api/session/frontend-plugins`: the browser plugins saved in the project. The browser runs a new one only after the person allows it |
| `get_plugin` / `refresh_plugins` / `install_plugin(path)` / `uninstall_plugin` | `GET /api/plugins/{id}` \| `?refresh=true`, `POST /api/plugins/install` (a .zip, or a directory zipped on the fly), `DELETE /api/plugins/{id}` |
| `list_plugin_files` / `upload_plugin_file` / `delete_plugin_file` | `/api/plugins/{id}/files[/{name}]` |
| `get_plugin_options` / `run_plugin_action` | `POST /api/plugins/{id}/options` \| `/action` |
| `install_tab_module_zip(path)` | `POST /api/modules/install` |
| `upload_siting_potential`, `add_siting_files`, `set_siting_availability`, `fill_siting_availability`, `set_siting_plan`, `preview_siting_potential`, `apply_siting_potential`, `remove_siting_plants`, `delete_siting_potential`, `list_siting_potentials`, `get_siting_potential` | `/api/siting/*`: a renewable potential from a file becomes plants. `set_siting_plan` takes only the fields that change and answers with the preview |
| `pypsa_earth_status` / `_configure` / `_build` / `_build_status` / `_stop` / `_apply(job, replace)` | `/api/pypsa-earth/*` |

Fragments from `import_dataset` and `pypsa_earth_apply(replace=false)`
merge through `POST /api/session/merge-fragment` (`backend/app/session/fragment_merge.py`,
the same implementation the GUI uses): rows are appended with name dedupe (never a whole-sheet
replace), carriers and snapshots are unioned, temporal sheets are widened.
`submit_solve` reports the run **its own** queue job stored (the queue item's
`runName`), not the newest run in History.

Not wrapped, on purpose: eleven operations an agent cannot use (the SSE stream, the async export jobs, the country GeoJSON, the whole-run bundle,
purging the journal, UI-only acknowledgements). They are listed with their reasons in `EXCLUDED` of `backend/tests/mcp/test_mcp_coverage.py`, which
fails when any other `/api` operation is not reached by a tool (static resolution of every client call, plus a recording run of the tools whose path
takes a format argument), when a run option is missing from `describe_run_options`, when a backend module with `hooks.py` has no entry in its
`MODULES` table, or when a study hook's payload key is not readable through `get_study_result`.

**Confirmation-gated tools** (never auto-run): `submit_solve` (minutes of compute), `import_dataset`/`one_click_model` (live network, rate limits), any `edit_sheet`/`delete` that overwrites user data, and anything spending money (paid APIs). The UI shows a diff/preview and an Approve button; an "autonomy level" setting can pre-authorise the cheap tiers.

### 2.7 MCP-only modelling and scenario tools

The MCP server has 389 tools (§2.1–§2.6 group most of them, not all). They are in
`backend/mcp/tools/<part>/<function>.py`, with the names of the folders in `backend/` ([module-map.md](module-map.md) §1, which lists the files with another name). The file names in the headings below are relative to `backend/mcp/tools/`. The table below covers the 38 added before 2026-10-28; `compare_run_statistics` (`results/results.py`, read-only, `GET /api/results/compare?topics=statistics`) compares runs through `pypsa.NetworkCollection` statistics, and `get_metric_options` (same module, read-only, `GET /api/runs/{name}/metrics`), `get_period_results` (same module, read-only, `GET /api/runs/{name}/period/{period}`) and `get_run_analysis` (same module, read-only, `GET /api/runs/{name}/analysis/{topic}`) are listed in the last table below. The GUI reaches the same backend routes through its own
controls (Forge, the Solver section, the Scenarios panel). This table is a snapshot from 2026-10-28, read from the
code: the tool name and module from the `@mcp.tool` decorator, the endpoints from the `RagnarokClient` method each
tool calls, the gate from the `confirm` argument, and the purpose from the first sentence of the description. The
MCP `list_tools` call returns the full descriptions, and `describe_run_options` documents every run-option key.

**Scenario authoring and run specs (`run/scenarios.py`, `policy/constraints.py`)**

| Tool | Endpoint(s) | Gate | What it does |
|---|---|---|---|
| `list_scenarios` | `GET /api/scenarios`; `GET /api/scenarios/carbon-schedules`; `GET /api/scenarios/dsl` | — | List the model's saved scenario presets (id, label, window, carbon price, enabled study modes, constraint count, model overrides), its carbon-schedule library, and the status of its … |
| `describe_scenario` | `POST /api/scenarios/resolve` | — | One saved scenario in full (every preset field) and the exact {scenario, options} run body submit_scenario would send |
| `submit_scenario` | `POST /api/scenarios/resolve`; `POST /api/queue` | confirm | Solve ONE saved scenario exactly as the web UI's scenario run would (preset + the model's DSL sheet + solver defaults) - no hand-built options |
| `submit_scenarios` | `GET /api/scenarios`; `POST /api/scenarios/resolve`; `POST /api/validate`; `GET /api/queue`; `POST /api/queue` | confirm | Queue SEVERAL saved scenarios as a batch (scenario_ids=None or [] runs ALL saved scenarios), one queue job each with a distinct run label, like the UI's 'run scenarios' |
| `save_scenario` | — | confirm | Create or update a saved scenario preset — the same record the Scenarios panel in the web UI edits. 'fields' merge over the stored preset (a config block such as pathwayConfig replaces the … |
| `set_active_scenario` | — | confirm | Make a saved scenario the model's active one (the preset the web UI loads its run controls from) |
| `delete_scenario` | — | confirm | Remove a saved scenario preset from the model (stored runs are untouched) |
| `set_custom_dsl` | `PUT /api/scenarios/dsl` | confirm | Replace the model's custom-constraint DSL sheet (RAGNAROK_CustomDSL) — one constraint per line, e.g. 'gen("gas") <= 120' or 'emissions() <= 5000' |

**Result metrics (`results/results.py`)**

| Tool | Endpoint(s) | Gate | What it does |
|---|---|---|---|
| `get_metric_options` | `GET /api/runs/{name}/metrics` | — | Chart-ready metrics (rows, series, colours) of one per-asset focus (generator, bus, storageUnit, store, branch, process, shuntImpedance) of a stored run - the options the Analytics chart card offers; narrow by `keys`, `group_by`, `bus_filter`, `carrier_filter`, `period`, `start`, `end`, `timeframe`. Returns `{run, focus, items, total}` |
| `get_run_pivot` | `POST /api/runs/{name}/pivot` | — | Pivot table of any component attribute of a stored run: grouped by model columns, filtered, aggregated, over time, per category, as shares, ranked or as points. Same numbers as the pivot card (`backend/tests/fixtures/pivot_parity.json` is computed by both) |
| `get_period_results` | `GET /api/runs/{name}/period/{period}` | — | The result payload of ONE investment period of a pathway run, from that period's slice of `n.statistics` (inactive assets masked, money x the period's objective weight, energy summed); compact sections by default, `fields` for others. Returns `{run, period, result}`. `get_kpis`, `compare_companies`, `get_asset_details` and `get_metric_options` take the same `period` |
| `get_run_analysis` | `GET /api/runs/{name}/analysis/{topic}` | — | The Analytics-card metrics the browser no longer computes (P28), by `topic`: `load-analysis` (system peak / energy, load factor, coincidence, per-bus shares), `carrier-performance` (nameplate / generated MW, energy, shares, `n.statistics` capacity factor and curtailment, totals), `transition-risk` (company net margin while the carbon price rises; `base_year`, `years`, `base_price`, `escalation_pct`, `stranded_threshold`, `demand_growth_pct`, `fuel_growth_pct`), `duration-curve` (`source` price or load, ranked descending) and `totals` (sums over result rows). `period` picks a pathway investment period. Mean nodal price per bus is `get_asset_details(kind='buses')` field `averageSmp` |

**Analysis and Forge edits (`results/results.py`, `analysis/company.py`, `tools/forge.py`, `model/workbook.py`)**

| Tool | Endpoint(s) | Gate | What it does |
|---|---|---|---|
| `compare_runs` | `GET /api/results/compare` | — | Side-by-side comparison of 2-5 stored runs - the Analytics -> Comparison matrix as data. 'topics' picks columns of detail: kpi (summary KPIs with the generator/storage capacity split), … |
| `get_kpis` | `GET /api/runs/{name}/kpis` | — | The KPI strip of a stored run: total cost, dispatch MWh, load-weighted average price (`runMeta.averageSystemPrice` = `n.statistics.prices(weighting="load")`; the unweighted series mean only for runs stored before that field), min/max price, peak load MW, load factor, renewable share % (zero-emission carriers excluding nuclear and storage), … |
| `compare_companies` | `GET /api/runs/{name}/companies` | — | Company comparison for a stored run: the per-owner breakdown (capacity, energy, revenue, emissions), project finance (NPV, IRR, payback) and P&L (net margin) joined by company and ranked by … |
| `get_asset_details` | `GET /api/runs/{name}/assets` | — | Per-asset details of a stored run. kind is one of generators, buses, storageUnits, stores, branches, processes, shuntImpedances (default all) |
| `list_conversions` | `GET /api/build/conversions` | — | The sector-coupling conversion templates (CCGT, OCGT, CHP, electrolyser, fuel cell, heat pump, resistive heater, gas boiler, methanation) with efficiency, capital cost and fuel assumptions, … |
| `snap_to_buses` | `POST /api/forge/snap` | confirm | Forge spatial snap: set bus / bus0 / bus1 of every row on 'sheet' that carries x/y (x0/y0, x1/y1 for branches) to its nearest bus within 'buffer_km' (great-circle) |
| `adjust_values` | `POST /api/forge/adjust` | confirm | Forge bulk adjust: 'adjustments' is a list of {sheet, attribute, action: multiply\|add\|set, amount, filters: [{column, value}]} (filters are ANDed equality matches; multiply amount is a … |
| `revert_adjustments` | `POST /api/forge/adjust/revert` | confirm | Undo adjust_values: restore the cells targeted by 'adjustments' to their ORIGINAL value from 'baseline' (a cell that was absent originally is removed). 'adjustments' is a list of {sheet, … |
| `add_conversion` | `POST /api/build/conversion` | confirm | Build: add one conversion technology to the working model - the Link plus any missing carrier bus, carriers and (for gas-fed templates) a fuel-supply generator, reusing existing ones. … |
| `merge_fragment` | `POST /api/session/merge-fragment` | confirm | Merge a WorkbookFragment (from import_dataset or PyPSA-Earth) into the working model with the GUI's 'Add to workbook' rules: rows are appended with name dedupe (never a … |

**Optimisation options, network analysis and transforms (`run/options.py`, `tools/forge.py`, `model/model_check.py`, `policy/constraints.py`, `results/results.py`)**

| Tool | Endpoint(s) | Gate | What it does |
|---|---|---|---|
| `describe_optimise_options` | `GET /api/optimise/options` | — | Installed solvers (capability flags) and every n.optimize / study option key accepted in submit_solve's options: transmissionLosses, linearizedUnitCommitment, committableBigM, … |
| `export_lp` | `POST /api/optimise/export-lp` | — | Write the working model's LP (or .mps) file WITHOUT solving, for inspection or an external solver. options may carry the same model-building keys as submit_solve (transmissionLosses, … |
| `consistency_check` | `POST /api/analysis/consistency` | — | Run PyPSA's n.consistency_check on the working model (no solve): returns errors (strict failures such as maintenance/phase-shift/scenario-invariant violations) and every warning. … |
| `network_analysis` | `POST /api/analysis/network` | — | Grid-analysis outputs of the topology (no solve): include any of subnetworks (slack bus/generator), ptdf, bodf, cycles, adjacency, incidence. cycle_basis_method bfs-refined\|paton |
| `get_statistics` | `POST /api/statistics/query` | — | One PyPSA n.statistics metric on a stored run with PyPSA's own parameters. metric: … |
| `temporal_cluster` | `POST /api/session/model`; `POST /api/transform/temporal` | confirm | Reduce the time axis with PyPSA's native temporal clustering and replace the working model. method: resample (offset like '3h' or '1D', optional drop_leap_day, aggregation_rules), … |
| `slice_model` | `POST /api/session/model`; `POST /api/transform/slice` | confirm | Keep only a snapshot window (start/end: integer positions, end exclusive, or ISO labels, inclusive) and/or a bus subset (buses) of the working model via n.slice_network |
| `merge_models` | `POST /api/session/model`; `POST /api/transform/merge` | confirm | Merge another model into the working model with n.merge: give other_run (a stored run name) OR other_session_id |
| `cluster_network_hac` | `POST /api/transform/cluster`; `POST /api/session/model` | confirm | Hierarchical agglomerative (HAC) spatial clustering to n_clusters buses on numeric bus columns (features, default ['x','y']), linkage ward\|complete\|average\|single, affinity … |
| `set_carrier_growth_limit` | `POST /api/forge/query/apply` | confirm | Set a carrier's PyPSA growth limits on the carriers sheet: max_growth (MW of NEW capacity per investment period) and/or max_relative_growth (ratio) |

**Component coverage and PyPSA-native I/O (`model/pypsa_io.py`, `tools/forge.py`, `model/workbook.py`)**

| Tool | Endpoint(s) | Gate | What it does |
|---|---|---|---|
| `apply_seasonal_rating` | `POST /api/transform/seasonal-rating` | confirm | Write per-snapshot line limits (lines-s_max_pu) from summer/winter MVA ratings, by the rule of PyPSA's Lines.apply_seasonal_rating. ratings = {line: {summer: MVA, winter: MVA}}; s_nom is unchanged … |
| `set_maintenance` | `GET /api/session/sheet/{name}`; `PATCH /api/session/sheet/{name}` | confirm | Configure scheduled maintenance (PyPSA 1.3+) on a Generator, Link or Process |
| `import_pypsa_native` | `POST /api/import/pypsa-excel`; `POST /api/import/pypsa-csv`; `POST /api/import/matpower`; `POST /api/import/pandapower` | confirm | Import a PyPSA-native or grid-model file INTO the working model through PyPSA's own importers. kind (inferred from the extension when omitted): 'pypsa-excel' (.xlsx, … |
| `export_pypsa_native` | `POST /api/export/pypsa-excel`; `POST /api/export/pypsa-csv` | — | Export the CURRENT working model as a PyPSA-native Excel workbook (kind='excel', Network.export_to_excel) or a zip of a PyPSA CSV folder (kind='csv', export_to_csv_folder). … |
| `pypsa_io_capabilities` | `GET /api/import/pypsa-io/capabilities` | — | Which PyPSA-native import/export paths the backend offers, the netCDF export option keys, and whether the optional pandapower library is installed |

**Piecewise curves (`model/piecewise.py`)**

| Tool | Endpoint(s) | Gate | What it does |
|---|---|---|---|
| `describe_piecewise` | `GET /api/piecewise/catalog` | — | Reference for piecewise-linear cost / efficiency curves (PyPSA 1.3+): which component attributes accept a curve (marginal_cost on Generator/Link/Process/StorageUnit/Store; capital_cost also … |
| `get_piecewise_curve` | `GET /api/piecewise/catalog`; `GET /api/session/model/full`; `POST /api/piecewise/check` | — | Read piecewise curves from the working model. component: 'Generator' or 'generators' etc.; name and attribute (marginal_cost \| capital_cost \| efficiency \| rate0..) narrow the result |
| `set_piecewise_curve` | `GET /api/piecewise/catalog`; `POST /api/piecewise/check`; `PATCH /api/session/sheet/{name}` | confirm | Set (replace) the piecewise curve of ONE component: component 'Generator'\|'Link'\|'Process'\|'StorageUnit'\|'Store' (capital_cost also 'Line'\|'Transformer'), name, attribute ('marginal_cost' \| … |
| `clear_piecewise_curve` | `GET /api/piecewise/catalog`; `PATCH /api/session/sheet/{name}` | confirm | Remove the piecewise curve of one component (the scalar cost / efficiency applies again). attribute omitted = every curve of that component |
| `check_piecewise_options` | `POST /api/piecewise/options/check` | — | Validate and normalise the piecewise run option |

**Self-hosted demand database (`tools/importers.py`, D2)**

| Tool | Endpoint(s) | Gate | What it does |
|---|---|---|---|
| `list_demand_db` | `GET /api/demand-db/coverage` | — | What the offline hourly-demand snapshot holds: per series (`opsd/DE`, `eia930/ERCO`, ...) the years, coverage, rows, retrieved date, licence, and what each source measures. MW, UTC, hour-beginning |
| `get_demand_db_slice` | `GET /api/demand-db/slice` | — | One series for `year_from..year_to` (by `series` or `country`): full-window stats (hours, TWh, peak/mean MW) plus up to `max_values` hourly values |
| `import_demand_db` | `POST /api/import/run` (`demand_db`); `POST /api/session/merge-fragment` | confirm | Put a series into the working model as a national bus, a Load and an hourly `loads-p_set` with snapshots; reads the local snapshot only, no network or key |

**Screening, a part of Siting (`renewables/siting_screening.py`, tool names keep the `siting_` prefix)** — read-only unless marked confirm; routes under `/api/screening/*`, see [backend.md](backend.md) §14.2. The statistic tools take `level='region'` (regions aggregated from a site dataset, or a region dataset) with `weighting`, `site_weights`, `by_technology`, `technology`.

| Tool | Gate | What it does |
|---|---|---|
| `list_siting_datasets`, `get_siting_dataset`, `validate_siting_dataset` | — | List, read and validate per-site historical series (CF 0–1, UTC) |
| `upload_siting_dataset`, `delete_siting_dataset` | confirm | Store or delete a dataset (without confirm, upload returns the validation preview) |
| `siting_correlation`, `siting_lagged_correlation`, `siting_profiles` | — | Pearson/Spearman matrices on a chosen basis, lagged cross-correlation, diurnal/seasonal profiles |
| `siting_portfolio_metrics`, `siting_optimise_portfolio`, `siting_cluster_sites` | — | Portfolio complementarity metrics, min-variance / max-CF weights, hierarchical clusters |
| `siting_region_series`, `siting_region_structure` | — | Region series in use (members, weights, centroid); within- vs between-region correlation and site-vs-region table |
| `promote_siting_sites` | confirm | Hand selected sites with their series to Siting as a potential |

**P2X and plants (`demand/p2x.py`, `app/composites.py`)**

| Tool | Gate | What it does |
|---|---|---|
| `get_p2x_chain_defaults`, `preview_p2x_chain`, `get_p2x_results` | — | The values a chain takes; a chain preview; LCOH/LCOA/LCOM and RFNBO compliance for a run |
| `build_p2x_chain` | confirm | Add an H2 chain (electrolyser, storage, NH3/MeOH/e-fuel Processes) to the model |
| `list_plant_types`, `get_plant_results` | — | Plant types and defaults; per-plant generation, CF, starts, H2 share and CO2 avoided. These two, `list_plants`, `list_composite_templates`, `add_plant` and `place_composite` take an optional `part` (`generation`, `storage`, `demand`); without it they cover every part |
| `add_plant`, `edit_plant`, `remove_plant` | confirm | Add, re-derive or remove a whole plant (Generator, BESS, pumped hydro, CCGT/OCGT, co-firing, hydro cascade, P2X chain) |

**What may close or grow, by part (`app/retirement.py`, `app/expansion.py`)**

| Tool | Endpoint(s) | Gate | What it does |
|---|---|---|---|
| `list_retirement_units(part, year)` | `POST /api/retirement/units` | — | Units of generation, renewables and storage: size, fixed cost per year, age, and why one may not retire |
| `list_expansion_room(part, year)` | `POST /api/expansion/room` | — | Assets whose size a run chooses, projects and lines with the MW left, and the limits, for generation, renewables, storage and network |

**Fuel costs, annual budgets and the other policy modules (`market/fuel_costs.py`, `policy/annual_budgets.py`, `policy/carbon_pricing.py`)** — inputs are the model's own sheets; see [backend.md](backend.md) for the formulation.

| Tool | Endpoint(s) | Gate | What it does |
|---|---|---|---|
| `get_fuel_inputs` | `GET /api/fuel-costs/inputs` | — | What the fuel-costs module reads: price per carrier (series statistics or flat), VOM rows, scenario price rows, native units |
| `set_fuel_price` | `POST /api/fuel-costs/price/set` \| `/price/remove` | cheap | A carrier's price as a constant (`carriers.fuel_cost_thermal`) or a series (`RAGNAROK_FuelPrices` column), optionally in the fuel's native unit; `remove=true` drops it |
| `set_vom` | `POST /api/fuel-costs/vom/set` \| `/vom/remove` | cheap | One `RAGNAROK_VariableOM` row (a unit by name, or a carrier), currency/MWh_el |
| `set_fuel_price_scenario` | `POST /api/fuel-costs/scenario-price/set` \| `/scenario-price/remove` | cheap | One `RAGNAROK_FuelPriceScenarios` row (scenario, carrier, snapshot, price \| multiplier) |
| `get_fuel_contracts` | `GET /api/fuel-costs/contracts` | — | The `RAGNAROK_FuelContracts` rows, what is wrong with them, and the quantities for the hours of the model |
| `set_fuel_contracts` | `POST /api/fuel-costs/contracts/set` | cheap | Contract quantity, price, transport and take-or-pay per fuel (MWh of fuel per year) |
| `get_auction_inputs(zone_column)` | `GET /api/market/auction-inputs` | — | The offers, blocks, zone limits and reserve offers of the auction, what is wrong with them, and the zones of the buses |
| `set_auction_inputs` | `POST /api/market/auction-inputs/set` | cheap | Hourly offer steps, block offers, limits between zones and reserve offers of the auction |
| `get_annual_budgets(run_name)` | `GET /api/annual-budgets`; `GET /api/runs/{name}/annual-budgets` | — | The budget rows and horizon values; with `run_name`, what a stored run applied against what it achieved |

**Studies and coverage gaps (`results/results.py`, `app/composites.py`, `demand/p2x.py`, `model/model_check.py`)**

| Tool | Endpoint(s) | Gate | What it does |
|---|---|---|---|
| `describe_studies`, `get_study_result` | `GET /api/runs/{name}/analytics`, `/period/{period}?fields=` | — | The index of module studies (option key, result key, how to enable) and one study's result of a stored run, long lists capped |
| `get_run_totals` | `GET /api/runs/{name}/derived` | — | PyPSA-weighted per-asset totals (energy, operating and carbon cost, emissions, curtailment; bus load and price), top-N with a truncation notice |
| `list_plants` | `GET /api/build/plants` | — | The plants in the model (id, type, bus, capacity, component count) |
| `get_p2x_chain_defaults`, `get_rfnbo_config`, `check_rfnbo` | `GET /api/p2x/chain/defaults`, `GET /api/p2x/rfnbo/config`, `POST /api/p2x/rfnbo/checks` | — | Chain-designer defaults; stored RFNBO settings; pre-solve additionality / geographic checks |
| `set_rfnbo_config` | `PUT /api/p2x/rfnbo/config` | cheap | Store the session's RFNBO settings (what a run without `options.rfnboConfig` uses) |
| `fill_discount_rate`, `clean_placeholder_bounds` | `POST /api/forge/fill-discount-rate`, `/clean-placeholder-bounds` | confirm | The Forge fixes `check_model` points to; the server's own count-only dry run is the preview |

**Operations and temporal modules (`model/temporal.py`)** — PyPSA counts ramps, UC times and rolling windows per snapshot; these tools keep the user's hours and per-hour rates visible and write the per-snapshot values at solve time with the run's weights. See [backend.md](backend.md) §5.13.

| Tool | Gate | What it does |
|---|---|---|
| `get_time_units`, `preview_time_units` | — | The stated ramp and UC-time rows (`RAGNAROK_TimeUnits`), and what a run would write for PyPSA from them |
| `set_time_units` | confirm | Upsert time-unit rows (hours / minutes, per_hour / per_minute) |
| `set_weightings_from_spacing` | confirm | Fill the snapshot weightings from the timestamp spacing |
| `sample_workbook` | confirm | Write test-run sampling (snapshots, weights, averaged series) into the workbook |
| `make_noncyclic_for_rolling`, `relax_maintenance` | confirm | The visible steps rolling horizon and Force-LP ask for: cyclic flags off; `maintainable` off |

### 2.8 Tool catalogue by area (generated)

Every tool carries one area tag, declared next to the tool with `declare_areas({...})` and collected in `backend/mcp/catalogue.py` (the single source of truth). That registry feeds three things: the routing map in the server instructions, the read-only `tool_catalogue(area)` tool (tools of one area, one line each, plus recipes), and the block below. A test fails when a tool has no area or when this block is stale; regenerate it with `.venv-pypsa/bin/python scripts/gen_mcp_catalogue_doc.py`. The offline routing eval (`backend/tests/mcp/test_mcp_catalogue.py`, cases in `backend/tests/fixtures/mcp_routing_cases.json`) checks that a keyword search over names, descriptions and areas finds the right tool for common requests in English and Korean.

<!-- tool-catalogue:start (generated by scripts/gen_mcp_catalogue_doc.py; do not edit by hand) -->

The server has 389 tools in 19 areas (mode: R read-only, W+confirm preview then confirm=true, W writes without confirm).

| Area | Tools | Start with |
|---|---|---|
| `inspect` | 15 | `get_world_state`, `check_model`, `get_sheet_page` |
| `data` | 25 | `list_starter_packs`, `build_starter_pack`, `import_dataset`, `one_click_model` |
| `files` | 18 | `export_workbook`, `import_project`, `export_model`, `load_example` |
| `build` | 34 | `add_generator`, `edit_sheet`, `forge_query`, `add_component` |
| `composites` | 14 | `list_plants`, `list_plant_types`, `add_plant`, `place_composite`, `get_plant_results` |
| `p2x` | 7 | `get_p2x_chain_defaults`, `preview_p2x_chain`, `build_p2x_chain`, `get_p2x_results` |
| `time_ops` | 39 | `get_time_units`, `set_time_units`, `retarget_snapshots` |
| `transforms` | 11 | `cluster_network`, `temporal_cluster`, `slice_model`, `sample_workbook` |
| `fuel_costs` | 7 | `get_fuel_inputs`, `set_fuel_price`, `set_fuel_contracts`, `set_vom`, `get_fuel_costs` |
| `procurement` | 8 | `get_procurement`, `make_procurement_site`, `add_procurement_heat`, `set_procurement_rows`, `compare_procurement_cases`, `set_procurement_loop` |
| `policy` | 19 | `set_carbon_price`, `set_pollutants`, `set_annual_budget`, `set_custom_dsl`, `apply_demand_response` |
| `run` | 39 | `submit_solve`, `get_queue`, `describe_run_options`, `submit_scenario` |
| `results` | 18 | `list_runs`, `get_kpis`, `get_analytics`, `get_report` |
| `studies` | 16 | `describe_studies`, `get_study_result`, `describe_analytics`, `value_flexible_demand`, `set_auction_inputs` |
| `market` | 46 | `list_market_rules`, `list_company_rules`, `list_policy_sets`, `list_market_contracts`, `check_market_inputs`, `start_market_run`, `get_market_run`, `get_market_statement` |
| `physical_risk` | 10 | `physical_risk_seed`, `physical_risk_run`, `physical_risk_report` |
| `siting` | 25 | `upload_siting_potential`, `set_siting_plan`, `apply_siting_potential`, `upload_siting_dataset`, `siting_portfolio_metrics` |
| `plugins` | 21 | `list_plugins`, `get_plugin`, `run_plugin_analysis`, `list_tab_modules` |
| `session` | 17 | `tool_catalogue`, `get_journal`, `undo_journal_entry`, `get_server_info` |

**`inspect`** - Inspect the model. Read what is loaded: sheets, component schema, series windows, validity and grid-topology checks. Never changes anything.

| Tool | Mode | What it does |
|---|---|---|
| `check_model` | R | Answer 'is this the model I asked for?' by READING the model back |
| `consistency_check` | R | Run PyPSA's n.consistency_check on the working model (no solve): returns errors (strict failures such as maintenance/phase-shift/scenario-i… |
| `derive_series` | R | Derive a chart-ready series from a sheet of the WORKING model (inputs |
| `describe_component` | R | Describe a PyPSA component's full attribute schema (name, type, unit, default, required, description) |
| `get_assumptions` | R | Read universal project assumptions from the RAGNAROK_Assumptions sheet in project.db (key, value, unit, category, source, notes) |
| `get_distinct_values` | R | Sorted distinct non-empty values of one column in a working-model sheet (master=true: in the master model)  |
| `get_module_register` | R | Every function (module) of the program with its place in the menu, its pages, what a run can solve of it, and what each page takes in |
| `get_series_window` | R | A windowed, downsampled slice of an INPUT time-series sheet in the working session (e.g. one asset's year of a demand or p_max_pu sheet) |
| `get_sheet_page` | R | Return one page of a sheet's rows (static or time-series) |
| `get_sheet_stats` | R | Per-column statistics for an input sheet (count, nulls, min/max/mean/median/std/quartiles/histogram |
| `get_world_state` | R | What is loaded right now in the working session: file name, component counts, snapshot window, sheet list with columns and sizes, and costB… |
| `list_components` | R | List every PyPSA component type Ragnarok supports (Bus, Generator, Line, Link, Transformer, StorageUnit, Store, Carrier, GlobalConstraint,… |
| `list_standard_types` | R | The standard line and transformer types a model may name in the `type` column of its lines and transformers sheets: name, r, x and c per km… |
| `network_analysis` | R | Grid-analysis outputs of the topology (no solve): include any of subnetworks (slack bus/generator), ptdf, bodf, cycles, adjacency, incidence |
| `validate_model` | R | Validate the working model WITHOUT solving  |

Recipes:

- what is loaded and is it right: get_world_state -> check_model -> validate_model
- look inside a sheet: get_sheet_stats -> get_sheet_page -> derive_series
- check the grid structure before a solve: consistency_check -> network_analysis -> validate_model

**`data`** - Data import. Bring data in: country models and starter packs, importer datasets, the demand database, weather-derived profiles, PyPSA-Earth builds, importer API keys.

| Tool | Mode | What it does |
|---|---|---|
| `attach_hydro_inflow` | W+confirm | Fetch GloFAS river-discharge-shaped inflow (keyless Open-Meteo Flood API) for the model's hydro storage units and attach it as storage_unit… |
| `attach_renewable_profiles` | W+confirm | Fetch weather-derived capacity-factor profiles for the model's existing solar/wind fleet and attach them, aligning the snapshot axis to the… |
| `build_starter_pack` | W+confirm | Assemble a workbook for a country + year from its starter-pack recipe and load it |
| `delete_import_secret` | W+confirm | Remove a stored importer API key |
| `get_demand_db_slice` | R | Hourly load of one series from the self-hosted demand database for year_from..year_to (UTC years |
| `get_import_provenance` | R | Recent data imports from the persistent provenance log (source, dataset, country, filters, time), newest first |
| `import_dataset` | W+confirm | Import one source's datasets for a country and merge them into the working model |
| `import_demand_db` | W+confirm | Import one series from the self-hosted demand database into the working model: a national bus, a Load and an hourly loads-p_set series over… |
| `import_series_file` | W+confirm | Read a CSV file into ONE time-series sheet of the working model (Tables -> Import CSV), e.g. sheet='loads-p_set' |
| `list_demand_db` | R | What the self-hosted hourly demand database holds: per series (key 'source/area', e.g. 'opsd/DE', 'eia930/ERCO') the country, years, covera… |
| `list_import_countries` | R | The country index importers accept (ISO codes and names) |
| `list_import_databases` | R | The flat dataset registry: one entry per importable dataset across every source (id, source, kind, filters) |
| `list_import_secrets` | R | Names of the API keys the backend holds for importers (stored on the server or set in its environment) |
| `list_importers` | R | List the data-import sources Ragnarok knows, with their per-country datasets and filters |
| `list_starter_packs` | R | Country starter-pack recipes (country → years) that build_starter_pack can assemble, each with its steps: the datasets and every setting it… |
| `merge_fragment` | W+confirm | Merge a WorkbookFragment (one you wrote: {sheets: {sheet: rows}, snapshots: [labels]}) into the working model with the GUI's 'Add to workbo… |
| `one_click_model` | W+confirm | Put a country's power plants, network and demand together in one call: fetch the datasets you name for one country and load them as the wor… |
| `pypsa_earth_apply` | W+confirm | Load a finished PyPSA-Earth build into Ragnarok |
| `pypsa_earth_build` | W+confirm | Start a PyPSA-Earth build for a country (country_iso is ISO-3, like 'DEU'): runs the snakemake workflow in the background (can take hours,… |
| `pypsa_earth_build_status` | R | Status of one PyPSA-Earth build job (queued / running / done / error / stopped, phase, detail) |
| `pypsa_earth_configure` | W+confirm | Point Ragnarok at a pypsa-earth checkout on the server (must contain a Snakefile) |
| `pypsa_earth_status` | R | PyPSA-Earth: whether the workflow is set up on the server (and where), suggested checkout dirs, and every build job this backend knows about |
| `pypsa_earth_stop` | W+confirm | Stop a running PyPSA-Earth build |
| `set_import_secret` | W+confirm | Store an importer API key on the backend (name = entsoe_key, eia_key, ember_key, or another name a dataset lists under requires_secrets in… |
| `source_health` | R | Which upstream data sources are reachable right now |

Recipes:

- a model for a country from the datasets of a pack: list_starter_packs -> build_starter_pack -> build_starter_pack(confirm=true) -> check_model
- build a model from data, check it and solve: list_starter_packs -> build_starter_pack(confirm=true) -> check_model -> validate_model -> submit_solve(confirm=true) -> get_kpis
- pick datasets for a country yourself: list_importers -> list_import_databases -> import_dataset -> import_dataset(confirm=true)
- add weather-based solar and wind profiles to the fleet: attach_renewable_profiles -> attach_renewable_profiles(confirm=true) -> check_model
- take demand from the demand database: list_demand_db -> get_demand_db_slice -> import_demand_db(confirm=true)
- build a country grid with PyPSA-Earth: pypsa_earth_status -> pypsa_earth_build(confirm=true) -> pypsa_earth_build_status -> pypsa_earth_apply(confirm=true)

**`files`** - Files, projects and examples. Save and load the model as a project file (.db, model + every setting), workbook, project zip, PyPSA netCDF / HDF5 / Excel / CSV or a MATPOWER / pandapower case; author a project file from another tool; export a stored run; the multi-year master model; bundled examples.

| Tool | Mode | What it does |
|---|---|---|
| `build_project_file` | W | Write a Ragnarok project file (.db) from a model WITHOUT touching the working project  |
| `clear_master` | W+confirm | Remove the stored master model (the working model is untouched) |
| `describe_project_file` | R | How to make a Ragnarok project file (project.db)  |
| `export_model` | W | Export the CURRENT working model to a file: format ∈ netcdf \| hdf5 \| project |
| `export_project_file` | W | Save the CURRENT working project as one project file (.db): the model plus every app setting (each module's options, run controls, plugin s… |
| `export_pypsa_native` | W | Export the CURRENT working model as a PyPSA-native Excel workbook (kind='excel', Network.export_to_excel) or a zip of a PyPSA CSV folder (k… |
| `export_run` | W | Export a STORED run to a file on disk |
| `export_workbook` | W | Save / export the CURRENT working model to an Excel workbook (.xlsx), input-only  |
| `get_master_meta` | R | Metadata for the multi-year MASTER model stored in this session (its sheets and the calendar 'years' it spans), or {} if none is stored |
| `get_project_template` | W | Write the Ragnarok project TEMPLATE to disk: every input sheet a person or agent fills in, with its columns and without values - the model… |
| `import_master` | W+confirm | Store a multi-year project (.db/.zip/.xlsx on disk) as the MASTER model  |
| `import_network` | W+confirm | Import a PyPSA-native netCDF (.nc) or HDF5 (.h5) file from disk INTO the working model (format inferred from the extension) |
| `import_project` | W+confirm | Import a Ragnarok project from disk: a project file .db (model + every app setting |
| `import_pypsa_native` | W+confirm | Import a PyPSA-native or grid-model file INTO the working model through PyPSA's own importers |
| `import_result` | W+confirm | Import a RESULT-bearing file from disk as a new History run (model + results): a Ragnarok project .zip, a solved PyPSA file (.nc, .h5, .hdf… |
| `list_examples` | R | List the bundled example models (id, label, description) |
| `load_example` | W+confirm | Load an example model (sample network) as the working model (replaces the current model) |
| `pypsa_io_capabilities` | R | Which PyPSA-native import/export paths the backend offers, the netCDF export option keys, and the state of the isolated pandapower environm… |

Recipes:

- save the model to a file: export_workbook -> export_model
- open a PyPSA or grid-model file: pypsa_io_capabilities -> import_pypsa_native -> import_pypsa_native(confirm=true) -> check_model
- export a stored run for someone else: list_runs -> export_run
- start from a bundled example: list_examples -> load_example -> load_example(confirm=true) -> check_model
- make a Ragnarok project file from another tool (VOID, a script): describe_project_file -> get_project_template -> build_project_file -> import_project(confirm=true) -> check_model
- save the whole project, settings included: export_project_file
- keep a multi-year master and work on one year: import_master(confirm=true) -> get_master_meta -> derive_from_master -> derive_from_master(confirm=true)

**`build`** - Build and edit components. Add or change buses, generators, loads, lines, storage and any PyPSA component; bulk edits; piecewise cost curves; Forge fixes (discount rate, placeholder bounds).

| Tool | Mode | What it does |
|---|---|---|
| `add_bus` | W+confirm | Add a bus (node) to the working model |
| `add_component` | W+confirm | Add ANY PyPSA component (generic constructor over the full registry) |
| `add_generator` | W+confirm | Add a generator on a bus. Set p_nom_extendable=true for capacity expansion. capital_cost is PyPSA's periodised cost per MW for the MODELLED… |
| `add_line` | W+confirm | Add an AC transmission line between two buses (bus0, bus1) |
| `add_load` | W+confirm | Add a load (electricity demand) on a bus |
| `add_storage` | W+confirm | Add a battery (BESS), pumped hydro or other storage unit on a bus (basic StorageUnit row |
| `adjust_carrier_capacity` | W+confirm | Increase or decrease the total installed capacity of a carrier (e.g. all gas, wind or solar generators) to a target (MW), distributed acros… |
| `adjust_values` | W+confirm | Increase, decrease or set values in bulk, e.g. scale all gas generator capacity or costs by a percentage (Forge bulk adjust): 'adjustments'… |
| `apply_seasonal_rating` | W+confirm | Write per-snapshot line limits (lines-s_max_pu) from summer/winter MVA ratings, by the rule of PyPSA's Lines.apply_seasonal_rating |
| `clean_placeholder_bounds` | W+confirm | Blank every finite placeholder bound of 1e9 or more (1e12 standing for 'no limit') so the row takes PyPSA's inf default (Forge fix |
| `clear_piecewise_curve` | W+confirm | Remove the piecewise curve of one component, or of several with names (the scalar cost / efficiency applies again) |
| `clear_sheet` | W+confirm | Remove every row of one sheet of the working model (the sheet stays, empty): a component sheet, a time-series sheet or a RAGNAROK_ sheet |
| `describe_piecewise` | R | Reference for piecewise-linear cost / efficiency curves (PyPSA 1.3+): which component attributes accept a curve (marginal_cost on Generator… |
| `edit_columns` | W+confirm | Add, rename or delete columns of one sheet of the working model, static or time-series (generators-p_max_pu: a column is one component's se… |
| `edit_sheet` | W+confirm | Edit a sheet in the working session, static or time-series |
| `fill_discount_rate` | W+confirm | Write the project discount rate (fraction per year, 0.05 = 5 %) into the discount_rate column of every row that has an overnight_cost, so P… |
| `forge_query` | W+confirm | Bulk conditional edit — Ragnarok's Forge Query & Edit. Select a component 'target' sheet (e.g. 'generators') and an 'attribute' column; nar… |
| `get_function_log` | R | What is applied to the model now: the log of bulk operations (multiply, add, set, ...) that act on its values, by the function that owns th… |
| `get_log_point` | R | What one point of the tree of the log did: the entries applied or taken out, and the values and rows changed by hand, before and after |
| `get_log_tree` | R | The tree of the log: every state (point) of each part of the model, in branches |
| `get_piecewise_curve` | R | Read piecewise curves from the working model |
| `go_back_in_log` | W+confirm | Go back to an entry of the log of a function: every later entry of that function is taken out, those of other functions stay |
| `go_to_log_point` | W+confirm | Bring parts of the model to any earlier or later point of their logs, or to the end of a branch |
| `name_log_branch` | W+confirm | Name a branch of the tree of the log |
| `remove_component` | W+confirm | Remove components by name (any component type) |
| `remove_log_entry` | W+confirm | Take one entry out of the log of a function: its cells are computed again from the original with the entries that remain, also those of oth… |
| `revert_adjustments` | W+confirm | Undo adjust_values: restore the cells targeted by 'adjustments' to their ORIGINAL value from 'baseline' (a cell that was absent originally… |
| `round_values` | W+confirm | Round the numbers of a sheet (Forge -> Round): op = round (half up) \| ceil \| floor, to `decimals` places |
| `seed_series_sheet` | W+confirm | Make a time-series sheet to fill in, e.g. sheet='generators-p_max_pu': one row per snapshot of the model and one column per component |
| `set_assumptions` | W+confirm | Upsert, remove, or replace rows in RAGNAROK_Assumptions (stored inside project.db) |
| `set_component` | W+confirm | Set attributes on an existing component (by name)  |
| `set_piecewise_curve` | W+confirm | Set (replace) the piecewise curve of one component, or the same curve on several (names = a list instead of name): component 'Generator'\|'L… |
| `snap_to_buses` | W+confirm | Forge spatial snap: set bus / bus0 / bus1 of every row on 'sheet' that carries x/y (x0/y0, x1/y1 for branches) to its nearest bus within 'b… |
| `take_back_typed_value` | W+confirm | Take back a value that was typed over an original: the original of before counts again, and the entries of the log made before act on the c… |

Recipes:

- build a small network from scratch: add_bus -> add_generator -> add_load -> add_line -> set_snapshots -> validate_model
- bulk-change a column with a preview: adjust_values -> adjust_values(confirm=true) -> get_journal_diff
- see what is applied to the model and go back to the original values: get_function_log -> remove_log_entry -> go_back_in_log -> go_back_in_log(confirm=true)
- take up an earlier state of one part of the model, and come back to the present one: get_log_tree -> get_log_point -> go_to_log_point -> go_to_log_point(confirm=true)
- clean an imported model: annuity rate and placeholder bounds: check_model -> fill_discount_rate -> fill_discount_rate(confirm=true) -> clean_placeholder_bounds -> clean_placeholder_bounds(confirm=true)

**`composites`** - Plants and composite builders (CCGT, OCGT, BESS, co-firing, conversions). Add one plant as a unit (CCGT / OCGT with part-load and start costs, gas + H2 co-firing, BESS battery, hydro cascade) or a sector-coupling conversion, list and edit the plants in the model, place a composite on several buses, read plant-level results.

| Tool | Mode | What it does |
|---|---|---|
| `add_conversion` | W+confirm | Add a heat pump, electric boiler, CHP, fuel cell, methanation or simple gas turbine conversion link to the working model - the Link plus an… |
| `add_plant` | W+confirm | Add a plant: put a CCGT, OCGT gas turbine, BESS battery, plain generator, gas + hydrogen co-firing, P2X plant or hydro cascade (dams on one… |
| `delete_composite_template` | W+confirm | Delete a saved composite template by name (see list_composite_templates) |
| `detach_composite` | W+confirm | Detach a composite into ordinary rows: its generators, links, stores and buses stay with every value but are no longer one asset (the plant… |
| `edit_plant` | W+confirm | Edit a CCGT / OCGT / BESS battery / co-firing plant or hydro cascade (change capacity, bus, efficiency, hydrogen share, dams) |
| `get_plant_results` | R | Results of a stored run grouped by plant id (server-side groupby): per plant the generation, capacity factor, full-load hours, starts (solv… |
| `list_composite_templates` | R | List the saved composite templates (RAGNAROK_CompositeTemplates): name, plant type and the stored spec of each |
| `list_conversions` | R | The sector-coupling conversion templates (CCGT, OCGT, CHP, electrolyser, fuel cell, heat pump, resistive heater, gas boiler, methanation):… |
| `list_plant_types` | R | List the plant types add_plant accepts (CCGT, OCGT gas turbine, BESS battery, pumped hydro, generator, gas + hydrogen co-firing, P2X, hydro… |
| `list_plants` | R | List of the power plants in the working model (which plants are in it): one card each with plantId, type (ccgt, ocgt, bess, generator, cofi… |
| `place_composite` | W+confirm | Place a composite (CCGT, OCGT, BESS, co-firing plant, P2X chain |
| `remove_plant` | W+confirm | Remove a CCGT / OCGT / BESS battery / co-firing plant or hydro cascade |
| `save_composite_template` | W+confirm | Save an existing composite as a reusable template (its spec without plantId and bus) in RAGNAROK_CompositeTemplates |
| `sync_composites` | W+confirm | Sync composites with their sheet rows: after RAGNAROK_Composites cells (bus, p_nom, build_year, lifetime, ports ...) were edited, re-expand… |

Recipes:

- add a CCGT on bus X and solve: list_plant_types -> add_plant -> add_plant(confirm=true) -> submit_solve -> get_plant_results
- see which plants exist and change one: list_plants -> edit_plant -> edit_plant(confirm=true) -> get_plant_results
- add a simple conversion link (heat pump, boiler, CHP): list_conversions -> add_conversion -> add_conversion(confirm=true)
- put a composite on several buses, or keep it as a template: list_composite_templates -> save_composite_template -> save_composite_template(confirm=true) -> place_composite -> place_composite(confirm=true)
- detach a composite into plain rows, or re-sync edited sheet rows: detach_composite -> detach_composite(confirm=true) -> sync_composites -> sync_composites(confirm=true)

**`p2x`** - Power-to-X (hydrogen, ammonia, methanol, e-fuel). Preview and build of an electrolyser / storage / synthesis chain, RFNBO settings and pre-solve checks, LCOH / LCOA / LCOM results of a stored run.

| Tool | Mode | What it does |
|---|---|---|
| `build_p2x_chain` | W+confirm | Build a hydrogen (electrolyser) / ammonia / methanol / e-fuel power-to-X chain into the working model through the fragment merge (buses, ca… |
| `check_rfnbo` | R | Pre-solve RFNBO checks on the working model: additionality (Art |
| `get_p2x_chain_defaults` | R | What a P2X chain takes: the empty chain spec (every key |
| `get_p2x_results` | R | P2X results of a stored run (hydrogen production cost): LCOH per kg H2, LCOA per t NH3, LCOM per t MeOH, e-fuel cost per MWh and per litre,… |
| `get_rfnbo_config` | R | The session's stored RFNBO settings (EU renewable fuels of non-biological origin, Delegated Regulation 2023/1184: temporal matching hourly… |
| `preview_p2x_chain` | R | Preview a P2X chain (electrolyser, H2 compression and storage, ammonia / methanol / e-fuel synthesis, N2 and CO2 supply, product tanks, off… |
| `set_rfnbo_config` | W+confirm | Store the session's RFNBO settings (conditions for certified renewable hydrogen: enabled, temporal hourly \| monthly, additionality, geograp… |

Recipes:

- hydrogen production cost (LCOH): get_p2x_chain_defaults -> preview_p2x_chain -> build_p2x_chain(confirm=true) -> submit_solve -> get_p2x_results
- RFNBO-compliant hydrogen: get_rfnbo_config -> set_rfnbo_config -> check_rfnbo -> build_p2x_chain(confirm=true) -> submit_solve(confirm=true) -> get_p2x_results

**`time_ops`** - Time units and operations. Ramp rates, minimum up/down time and start-up times stated in hours or minutes; snapshot step and weightings; maintenance; the plans (chain paths) a rolling run follows for yearly limits and storage.

| Tool | Mode | What it does |
|---|---|---|
| `apply_chain_capacities` | W+confirm | Write the capacities LT chose in a chain run into the project, as fixed values (p_nom / e_nom / s_nom, not extendable any more) |
| `apply_chain_paths` | W+confirm | Write the chain paths an MT run made (build_chain_paths) into the project, all of them or only names |
| `build_chain_paths` | W+confirm | Make chain paths by calculation: an MT (medium-term) run solves the whole run window once on coarse time blocks and turns the use of every… |
| `delete_chain_path` | W+confirm | Delete one chain path (the plan of a yearly limit or a storage level that a rolling run follows), by kind (yearly_limits \| storage_level) a… |
| `get_built_chain_paths` | R | The chain paths (plans) an MT run made, not yet in the project: per limit and storage the price, dates and total, and what got no plan and… |
| `get_chain_definition` | R | The chain of this project: its stages in running order (LT chooses extendable capacities, PASA dates maintenance, MT solves the year on coa… |
| `get_chain_paths` | R | Chain paths of the project: every plan with its follow method (target \| hard \| price), band, prices and dates, the module settings with the… |
| `get_chain_run` | R | MT against ST of one chain: cost (load shedding and missing reserve included), shed load, emissions, average price, reserveShortMwh (operat… |
| `get_column_values` | R | Distinct values of one column of a component sheet with their row counts, e.g. component='generators', column='carrier', to choose the valu… |
| `get_control_switches` | R | The control panel: switch rules that turn constraints such as ramp limits off for a filtered set of components without deleting their values |
| `get_inflow_scenarios` | R | The inflow scenarios MT is solved for when the chain setting inflowScenarios is on or sddp |
| `get_maintenance_plan` | R | Where planned outages would go, without changing anything: per unit its class (schedule: own dates |
| `get_outages` | R | Outages and maintenance by part of the system: network, generation, renewables, storage (part blank = all four, and withoutPart: the assets… |
| `get_partial_outages` | R | The units that can be partly out, and problem: what a run would refuse (null = nothing) |
| `get_pasa_regions` | R | The regions PASA would use for transmission limits, without running anything: per region its buses, peak load, generation and storage (MW) |
| `get_time_units` | R | The ramp and unit-commitment times of the working model, as stated by the user (sheet RAGNAROK_TimeUnits): component generators \| links \| p… |
| `get_water_values` | R | The value of stored water of an MT run with inflow scenarios: per storage the mean by probability, the lowest and highest scenario and the… |
| `list_chain_runs` | R | The ST runs that submit_chain or Run chain made, newest first: period (the investment period in a pathway, else null), how each was set (ab… |
| `make_noncyclic_for_rolling` | W+confirm | Rolling horizon refuses cyclic storage (each window starts from the previous window's end state) |
| `place_maintenance` | W+confirm | Place planned outages on the days with most room and write them into the project (sheet RAGNAROK_MaintenanceSchedule) |
| `preview_chain` | R | Check the chain against the loaded model without running it: canRun, the problem if it cannot (problems: those of the definition, each with… |
| `preview_control_switches` | R | Preview a control-panel rule list without saving it: per rule the matched names and the cells, time-series columns and time-unit rows switc… |
| `preview_time_units` | R | What a run with these options would write for PyPSA from the time-units rows: per row the stated value, the step in hours (smallest stores… |
| `relax_maintenance` | W+confirm | Force-LP is PyPSA's linearized unit commitment and cannot relax scheduled maintenance (no native switch), so a Force-LP run with maintainab… |
| `rerun_chain_st` | W+confirm | Solve only ST of a chain again, on the plans of the same MT run, with other windows, methods or bands |
| `retarget_snapshots` | W+confirm | Change the time step / resolution (e.g. hourly to 3-hourly) and the date window: regenerate the snapshot index over [start,end] at step_hou… |
| `set_chain_definition` | W+confirm | Store the chain of this project, from a template (an id of get_chain_definition, e.g. 'mt-st/fast') or as a definition: {version: 1, stages… |
| `set_chain_path` | W+confirm | Write one chain path: create it with rows, or change the follow method, band or prices of an existing one |
| `set_chain_settings` | W+confirm | Chain-module settings, stored in the project and used by every chain path that does not state its own: method (target \| hard \| price), band… |
| `set_control_switches` | W+confirm | Store the control-panel rule list in the project (replaces the list |
| `set_inflow_scenarios` | W+confirm | State the inflow scenarios of MT. rows replaces the whole list: [{name, probability (a weight |
| `set_maintenance` | W+confirm | Configure scheduled maintenance (PyPSA 1.3+) on a Generator, Link or Process |
| `set_maintenance_schedule` | W+confirm | Replace the maintenance schedule, the placement limits, or both (a part left out stays |
| `set_outages` | W+confirm | Set outage and maintenance columns of assets of one part (network \| generation \| renewables \| storage) |
| `set_partial_outages` | W+confirm | Give units a third outage state, partly out, next to up and out |
| `set_snapshots` | W+confirm | Set the model's snapshots (time steps), replacing the snapshots sheet |
| `set_time_units` | W+confirm | Set the ramp rate (e.g. 2 % per minute) and minimum up / down times (hours, minutes, per minute) of generators, links and CCGT units |
| `set_weightings_from_spacing` | W+confirm | Fill objective / stores / generators of the snapshots sheet from the timestamp spacing (each snapshot weighs the gap to the next |
| `submit_chain` | W+confirm | Run LT, PASA, MT and ST as one queue item: LT chooses the capacities that are extendable (coarse steps |

Recipes:

- state a ramp limit in per-minute or hours: get_time_units -> set_time_units -> preview_time_units
- switch ramp limits off for coal and gas without deleting the values: get_control_switches -> get_column_values -> set_control_switches -> submit_solve(confirm=true)
- change the time step to 3 hours: retarget_snapshots -> set_weightings_from_spacing -> validate_model
- choose capacities on coarse steps, check them in rolling windows, then keep them: set_chain_settings -> preview_chain -> submit_chain(confirm=true) -> get_chain_run -> apply_chain_capacities(confirm=true)
- give planned maintenance fixed dates within crew limits: set_maintenance -> set_maintenance_schedule(confirm=true) -> get_maintenance_plan -> place_maintenance(confirm=true)
- plan the year coarsely and run it in rolling windows in one go (MT to ST): get_chain_definition -> set_chain_definition(template) -> preview_chain -> submit_chain(confirm=true) -> get_chain_run -> rerun_chain_st(confirm=true)
- make the plans with MT, look at them, then run the windows: set_chain_settings -> build_chain_paths(confirm=true) -> apply_chain_paths(confirm=true) -> set_run_settings -> submit_solve(confirm=true)
- make a rolling run follow a yearly plan (method, band, prices): get_chain_paths -> set_chain_path -> set_chain_settings -> submit_solve(confirm=true) -> get_analytics
- schedule maintenance: set_maintenance -> set_maintenance(confirm=true) -> get_study_result

**`transforms`** - Transforms (cluster, slice, merge, sample, reshape). Reduce or reshape the working model: spatial clustering, temporal clustering, window/bus slice, merge another model, test-run sampling, demand forecast, series scaling, derive a year from the master.

| Tool | Mode | What it does |
|---|---|---|
| `cluster_network` | W+confirm | Cluster/reduce the network to fewer buses (method: modularity\|kmeans\|single |
| `cluster_network_hac` | W+confirm | Hierarchical agglomerative (HAC) spatial clustering to n_clusters buses (needed, no default) on numeric bus columns (features, default ['x'… |
| `derive_from_master` | W+confirm | Derive this session's working model from its stored multi-year MASTER by keeping only selected 'years' and applying attribute 'filters' ([{… |
| `driver_forecast` | W+confirm | Driver-based demand forecast  |
| `ev_reshape_demand` | W+confirm | Reshape per-region demand from an EV fleet's daily movement (charging at home and at work) |
| `forecast_demand` | W+confirm | Forecast demand growth to a future year (load projection) |
| `merge_models` | W+confirm | Merge another model into the working model with n.merge: give other_run (a stored run name) OR other_session_id |
| `sample_workbook` | W+confirm | Representative-day sampling for a fast test run, written into the workbook: the sampled snapshots, their weightings (objective/generators =… |
| `slice_model` | W+confirm | Keep only part of the model, e.g. the first week of snapshots or a subset of buses |
| `temporal_cluster` | W+confirm | Reduce the number of snapshots (representative days, resampling, downsampling) to speed up a run, with PyPSA's native temporal clustering a… |
| `transform_series` | W+confirm | Bulk-transform a time-series sheet (e.g. loads-p_set, generators-p_max_pu) |

Recipes:

- make the model small for a quick test: cluster_network -> cluster_network(confirm=true) -> slice_model -> validate_model
- project demand to 2040: forecast_demand -> forecast_demand(confirm=true) -> check_model

**`fuel_costs`** - Fuel prices, fuel contracts and variable O&M. Fuel prices per carrier (a constant or a series, in MWh_thermal or the fuel's native unit), variable O&M, per-scenario fuel prices for stochastic runs: marginal cost = fuel / efficiency + VOM. Fuel contracts with a yearly quantity and take-or-pay. Read the inputs, preview the resulting costs.

| Tool | Mode | What it does |
|---|---|---|
| `get_fuel_contracts` | R | Fuel contracts of the working model (LNG long-term contract, take-or-pay): the rows of sheet RAGNAROK_FuelContracts, problem = what is wron… |
| `get_fuel_costs` | R | What the fuel-costs module would send PyPSA, without solving: per Generator / Link the marginal-cost series fuel price / efficiency + VOM (… |
| `get_fuel_inputs` | R | Check the fuel price inputs: what the fuel-costs module will read from the working model, without computing anything: per carrier its fuel… |
| `set_fuel_contracts` | W+confirm | Set fuel contracts: a yearly quantity at a contract price, and a quantity that is paid for even when it is not used |
| `set_fuel_price` | W+confirm | Set (or remove) a carrier's fuel price (one value or a time series |
| `set_fuel_price_scenario` | W+confirm | Set (or remove) how a STOCHASTIC scenario changes a carrier's fuel price (high / low gas), one row of RAGNAROK_FuelPriceScenarios: scenario… |
| `set_vom` | W+confirm | Set (or remove) one variable O&M row (VOM, currency per MWh of ELECTRIC output, of a StorageUnit per MWh discharged |

Recipes:

- gas price series and VOM: get_fuel_inputs -> set_fuel_price -> set_vom -> get_fuel_costs -> submit_solve(confirm=true) -> get_study_result
- a gas contract with take-or-pay: set_fuel_price -> get_fuel_contracts -> set_fuel_contracts(confirm=true) -> submit_solve(confirm=true) -> get_study_result
- high and low gas price scenarios: set_fuel_price_scenario -> get_fuel_costs -> describe_run_options -> submit_solve(confirm=true) -> get_study_result
- gas price and carbon price together: set_fuel_price -> set_carbon_price -> get_fuel_costs -> submit_scenario(confirm=true) -> compare_runs

**`procurement`** - Procurement (site of a buyer: offers, tariff, own equipment). What a buyer of electricity should sign: a site with its load, offers made to it, its retail tariff, own solar or battery on the site bus, its heat and gas, renewable targets with certificates, and programs that pay its equipment. A run of the site gives the cheapest purchase plan and the bill by line, the cost of the contracts in many scenarios (risk, CVaR, hedging mix), and a table of stored cases side by side. A buyer large enough to change the price is solved in turns with the grid model. Each part is there when it has rows.

| Tool | Mode | What it does |
|---|---|---|
| `add_procurement_heat` | W+confirm | Give a site its heat demand and its present gas boiler: a heat bus with a load, a gas bus and the boiler between them |
| `compare_procurement_cases` | R | Cases of a buyer side by side, such as today, without the PPA, without the battery: what is signed, the cost of each line, own equipment, r… |
| `get_procurement` | R | Read the procurement of a buyer (a factory, a data centre): its sites, the offers made to it, its retail tariffs, its renewable targets, th… |
| `get_procurement_loop` | R | Read the price loop of a large buyer (set_procurement_loop) |
| `make_procurement_site` | W+confirm | Make the site of a buyer: its row in RAGNAROK_BuySites and, unless buses names buses of the model, a bus with its load |
| `set_procurement_loop` | W+confirm | Set up the price loop of a large buyer, whose draw changes the market price: the grid model and the site are solved in turns |
| `set_procurement_rows` | W+confirm | Set or delete rows of the procurement tables |
| `set_procurement_series` | W+confirm | Set or delete a series of procurement (sheet RAGNAROK_BuySeries): hourly market or export prices [currency/MWh], or the output of an offer… |

Recipes:

- hedge power procurement: how far the cost can move and which mix lowers that: set_procurement_rows(sheet=RAGNAROK_BuyRisk, confirm=true) -> submit_solve(confirm=true) -> get_study_result -> compare_procurement_cases -> get_report(perspective=procurement)
- a buyer so large that its draw changes the market price: set_procurement_rows(confirm=true) -> set_procurement_loop(confirm=true) -> run_flow(confirm=true) -> get_procurement_loop
- which offers should a factory sign: make_procurement_site(confirm=true) -> set_procurement_rows(confirm=true) -> get_procurement(check=true) -> submit_solve(confirm=true) -> get_study_result
- solar and a battery behind the meter against a tariff: make_procurement_site(confirm=true) -> add_generator -> add_plant(confirm=true) -> set_procurement_rows(confirm=true) -> submit_solve(confirm=true) -> get_study_result

**`policy`** - Policy (carbon, pollutants, budgets, constraints, demand response, EV fleets). Carbon price (flat or schedule), SOx / NOx / dust factors, prices, limits and abatement, annual energy/emission budgets, custom constraint DSL, carrier growth limits, demand response, EV fleets with smart charging and V2G; RFNBO is under p2x, fuel prices under fuel_costs.

| Tool | Mode | What it does |
|---|---|---|
| `apply_annual_budgets` | W+confirm | Write the module's horizon values (annual x sum(w)/8760) into the e_sum / constant cells of the working model, so the workbook shows what P… |
| `apply_demand_response` | W+confirm | Write the demand-response module's rows into the working model (buses / links / stores / loads / generators / carriers), replacing its prev… |
| `apply_ev_fleets` | W+confirm | Add electric-vehicle fleets with smart charging and vehicle-to-grid (EV, V2G) to the working model as storage units: writes one storage_uni… |
| `delete_carbon_schedule` | W+confirm | Remove a named carbon-price curve from the project's carbon-schedule library (ids: list_scenarios carbonSchedules) |
| `get_annual_budgets` | R | The annual-budgets sheet (RAGNAROK_AnnualBudgets) and the horizon values the module writes for the model's own horizon: annual x sum(w)/876… |
| `get_carbon_price` | R | What the carbon-pricing module sends PyPSA for a price: per emitting generator the carbon cost per MWh (price x co2_emissions / efficiency)… |
| `get_demand_response` | R | Demand response as workbook rows: what the module would write for a config (shiftable load: bus dr_<load>, link drlink_<load> from the pare… |
| `get_ev_fleets` | R | Electric vehicles, smart charging and vehicle-to-grid (EV, V2G) as workbook rows |
| `get_pollutants` | R | SOx, NOx, dust and other pollutants of the working model (air pollution): the rows of its three sheets (pollutants: price per tonne and lim… |
| `list_flex_demand` | R | List the flexible demand resources of the project (sheet RAGNAROK_FlexDemand), with the loads and buses a resource can name |
| `preview_flex_demand` | R | Preview what a run would add to the network for the flexible demand resources: the buses, links, stores and priced generators with their si… |
| `remove_flex_demand` | W+confirm | Remove a flexible demand resource from the project by name, with its hourly limits |
| `set_annual_budget` | W+confirm | Cap or floor the annual energy (MWh) of one generator, or change the annual limit of a row of the global_constraints sheet, such as a CO2 c… |
| `set_carbon_price` | W+confirm | Set the carbon price (CO2 price / tax, currency per tCO2) of a saved scenario preset, a new scenario_id adds one (the module's input): pric… |
| `set_carbon_schedule` | W+confirm | Save a named carbon-price curve in the project's carbon-schedule library, the list on the screen's Carbon card: schedule = [{year, month (1… |
| `set_carrier_growth_limit` | W+confirm | Set a carrier's PyPSA growth limits on the carriers sheet: max_growth (MW of NEW capacity per investment period) and/or max_relative_growth… |
| `set_custom_dsl` | W+confirm | Add custom constraints, e.g. a CO2 emissions cap or a generation limit per carrier: replace the model's custom-constraint DSL sheet (RAGNAR… |
| `set_flex_demand` | W+confirm | Add a flexible demand resource to the project, or replace the one of the same name |
| `set_pollutants` | W+confirm | Set the emission factors, price, yearly limit and abatement equipment of SOx, NOx, dust .... Each list holds rows |

Recipes:

- price carbon and compare: set_carbon_price -> set_carbon_price(confirm=true) -> submit_scenario -> compare_runs
- price or cap SOx, NOx or dust and read the shadow price: get_pollutants -> set_pollutants(confirm=true) -> submit_solve(confirm=true) -> get_study_result
- cap a carrier's annual energy and see whether it bound: get_annual_budgets -> set_annual_budget -> apply_annual_budgets -> submit_solve(confirm=true) -> get_annual_budgets
- add a CO2 cap or a generation limit as a constraint: set_custom_dsl -> set_custom_dsl(confirm=true) -> submit_solve
- let demand shift in time: get_demand_response -> apply_demand_response -> apply_demand_response(confirm=true) -> get_study_result
- let part of a load be reduced at a cost, or run work by a deadline: list_flex_demand -> set_flex_demand -> preview_flex_demand -> submit_solve(confirm=true) -> get_study_result
- add an EV fleet with smart charging and V2G: get_ev_fleets -> apply_ev_fleets -> apply_ev_fleets(confirm=true) -> submit_solve(confirm=true) -> get_study_result

**`run`** - Run and solve. Queue solves (deterministic, stochastic, pathway, rolling and the other modes), watch and cancel them, saved scenarios, run options and solver reference, stored-run housekeeping.

| Tool | Mode | What it does |
|---|---|---|
| `add_flow_case` | W | Add a case to a module box of the Flow (experimental): a new one that follows the project, or with copy_of (id or name) a copy of another w… |
| `add_flow_module` | W | Put a module into the project's Flow (experimental) as a box with one case that follows the project, and a solve box below it |
| `apply_flow_case` | W+confirm | Write the differences of one case into the project (experimental): its rows, series and run settings |
| `cancel_solve` | W | Cancel or stop a queued or running solve (kill it)  |
| `change_flow_case` | W | Change what a case of the Flow holds (experimental) |
| `check_piecewise_options` | R | Validate and normalise the piecewise run option |
| `compare_flow_cases` | R | Read the inputs of a module as rows, with the project and each case of the Flow beside each other (experimental) |
| `compare_scenarios` | R | The settings in which saved scenarios differ, the table of the screen's Scenarios panel: {scenarios: [{id, label}], differences: [{setting,… |
| `delete_flow_case` | W+confirm | Delete a case from the Flow (experimental) with every box below it, also the cases of other modules that hang there |
| `delete_queue_item` | W+confirm | Delete a queue item and its retained model payload (prune the queue) |
| `delete_run` | W+confirm | Delete a stored run from History (bundle + meta) |
| `delete_scenario` | W+confirm | Remove a saved scenario preset from the model (stored runs are untouched) |
| `describe_optimise_options` | R | Installed solvers (capability flags) and every n.optimize / study option key accepted in submit_solve's options: crossover, fixedLimitsAsBo… |
| `describe_run_options` | R | Reference for EVERY key submit_solve's scenario/options accept: type, default, unit, allowed values, meaning and the backend reader, for ~7… |
| `describe_scenario` | R | One saved scenario in full (every preset field) and the exact {scenario, options} run body submit_scenario would send |
| `export_flow` | W | Export the working project's Flow to a portable .flow.json file (experimental) |
| `export_lp` | W | Write the working model's LP (or .mps) file WITHOUT solving, for inspection or an external solver |
| `get_flow` | R | Read the working project's Flow (experimental): user-defined process groups (directories and yearly/convergence Loop containers), individua… |
| `get_queue` | R | The solve queue: jobs with their status (staged/queued/running/done/error), solver, start / finish times and concurrency settings |
| `get_run_controls` | R | The live run controls of the project, which the screen shows and submit_solve uses for every key it is not given: window, carbon price and… |
| `get_run_settings` | R | Read the working project's run settings as one table: setting, value (null = app default), unit, default, choices, meaning |
| `import_flow` | W+confirm | Import a .flow.json file into the working project (experimental) |
| `list_flow_modules` | R | List the modules whose inputs a Flow can hold cases of (experimental): every function of the app that takes something in, by its place in t… |
| `list_run_choices` | R | What a run of the working project can solve, and why not: the list of the run box of the screen |
| `list_scenarios` | R | List the model's saved scenario presets (id, label, window, carbon price, enabled study modes, constraint count, model overrides), its carb… |
| `load_queue_item` | W+confirm | Load a queue item's model snapshot back into the working model (to tweak and re-run as a new entry) |
| `plan_flow` | R | Preview the Flow execution plan without solving (experimental): resolves top-to-bottom branch inheritance, loop iterations (years or conver… |
| `promote_run` | W+confirm | Load a stored run's input model back into the working session as the editable model  |
| `rename_run` | W+confirm | Rename a stored run (its file, identity and display labels together)  |
| `rerun_queue_item` | W+confirm | Re-run a staged, finished or cancelled queue item in place  |
| `run_flow` | W+confirm | Run stale boxes of the saved Flow (experimental): resolves RAGNAROK_Assumptions bindings into node params and inputHash (editing an assumpt… |
| `save_flow` | W+confirm | Save or replace the working project's Flow definition (experimental) in project.db (_app_state) |
| `save_scenario` | W+confirm | Create or update a saved scenario preset  |
| `set_active_scenario` | W+confirm | Make a saved scenario the model's active one |
| `set_queue_concurrency` | W+confirm | Set the maximum number of concurrent solves (1 = serial) |
| `set_run_settings` | W+confirm | Set run settings of the working project: values = {setting: value} (names and units from get_run_settings |
| `submit_scenario` | W+confirm | Solve ONE saved scenario exactly as the web UI's scenario run would (preset + the model's DSL sheet + the project's solver settings, see ge… |
| `submit_scenarios` | W+confirm | Queue SEVERAL saved scenarios as a batch (scenario_ids=None or [] runs ALL saved scenarios), one queue job each with a distinct run label,… |
| `submit_solve` | W+confirm | Run / solve (optimise) the working model (submits to the queue, which the web UI shows for every session) |

Recipes:

- set how the project runs (window, rolling, carbon price, solver): get_run_settings -> set_run_settings -> set_run_settings(confirm=true) -> submit_solve
- choose what a run solves and see why something cannot run: list_run_choices -> submit_solve -> submit_solve(confirm=true) -> get_queue
- solve the working model and read the cost: validate_model -> submit_solve -> submit_solve(confirm=true) -> get_queue -> get_kpis
- run saved scenarios as a batch: list_scenarios -> submit_scenarios -> submit_scenarios(confirm=true) -> compare_runs
- stochastic scenarios with an expected cost: describe_run_options(key=options.stochasticConfig) -> submit_solve(confirm=true) -> get_study_result
- multi-period capacity expansion (pathway): describe_run_options(key=options.pathwayConfig) -> submit_solve(confirm=true) -> get_period_results
- rolling-horizon dispatch: make_noncyclic_for_rolling -> describe_run_options(key=options.rollingConfig) -> submit_solve(confirm=true) -> get_kpis
- compare several variants of one module, such as PPA prices in procurement, without a change of the project (cases in Flow, experimental): list_flow_modules -> add_flow_module(module=market/procurement) -> add_flow_case -> change_flow_case -> compare_flow_cases -> run_flow(confirm=true) -> compare_procurement_cases
- build, branch, run and export a multi-stage project Flow (experimental): get_flow -> save_flow -> plan_flow -> run_flow(confirm=true) -> export_flow

**`results`** - Results and analytics. Read stored runs: KPIs, carrier mix, prices, cost, emissions, dispatch series, weighted per-asset totals, PyPSA statistics, comparison, reports.

| Tool | Mode | What it does |
|---|---|---|
| `compare_companies` | R | Company comparison for a stored run: the per-owner breakdown (capacity, energy, revenue, emissions), project finance (NPV, IRR, payback) an… |
| `compare_run_statistics` | R | PyPSA-native statistics side by side for two or more stored runs, evaluated in ONE pypsa.NetworkCollection (n.statistics with PyPSA's own d… |
| `compare_runs` | R | Compare scenarios: side-by-side comparison (base vs alternative) of two or more stored runs - the Analytics -> Comparison matrix as data |
| `get_analytics` | R | Full analytics for a stored run: summary, carrier mix, cost, emissions, adequacy |
| `get_asset_details` | R | Per-asset details of a stored run |
| `get_derived` | R | A system chart series of a stored run: metric is dispatch_by_carrier (hourly generation per carrier), load or system_price |
| `get_kpis` | R | Headline results of a stored run: total system cost, emissions, dispatch MWh, load-weighted average price (n.statistics.prices), min/max pr… |
| `get_metric_options` | R | Chart-ready metrics of one per-asset focus of a stored run - what the Analytics chart card offers: rows, series and colours per metric opti… |
| `get_period_results` | R | The result payload of ONE investment period of a stored pathway (multi-period) run, extracted from that period's slice of n.statistics: ass… |
| `get_report` | R | Assemble the deterministic report document for a stored run under a perspective (run_name may be 'latest') |
| `get_run_analysis` | R | Analytics-card metrics of a stored run, computed on the server (the UI cards show the same numbers) |
| `get_run_model_sheet` | R | One page of a STORED run's input model sheet (what that run solved), e.g. to compare it with the working model |
| `get_run_pivot` | R | Pivot table of a stored run: any attribute of a component, grouped, filtered and aggregated - the numbers of the Analytics pivot card, for… |
| `get_run_series` | R | A windowed, downsampled slice of a stored run's OUTPUT time-series sheet  |
| `get_run_totals` | R | Weighted per-asset totals of a stored run, read from PyPSA's own n.statistics under the run's snapshot weightings (so a sampled or clustere… |
| `get_statistics` | R | One PyPSA n.statistics metric on a stored run with PyPSA's own parameters |
| `list_report_perspectives` | R | List the report perspectives (policy maker, investor, PPA buyer, lender, procurement) with their audience and section outline |
| `list_runs` | R | List stored solve runs (newest first) with their names and metadata |

Recipes:

- explain a run: list_runs -> get_kpis -> get_analytics -> get_report
- compare two runs: list_runs -> compare_runs -> compare_run_statistics
- who produced what, and at what cost: get_run_totals -> get_asset_details -> compare_companies

**`studies`** - Reliability, market and company studies. Studies that ride a normal solve as options: adequacy (LOLE / EENS), reserves, outage Monte Carlo, ELCC, LMP decomposition, price formation, merchant revenue, bid strategy, PPA, ESS, company finance, stochastic, near-optimal; value of flexible demand; finance of candidate projects and policies; one day of the market simulation. Auction clearing with block offers, zones, reserve and settlement.

| Tool | Mode | What it does |
|---|---|---|
| `compare_market_runs` | R | Stored market runs side by side, such as one for each policy set (compare policies, compare runs): over the years all of them finished, cap… |
| `compare_market_ways` | R | Compare two or three stored market runs of the same system that differ in who decides (comparison of the three ways): whole = one optimisat… |
| `compare_project_policies` | R | Compare policies (subsidy, public connection cost, interest support, policy loan, guarantee and its fee, foreign capital, long contract, RE… |
| `decide_market_baseline` | R | What a capacity optimisation would decide in the place of the actors of the market simulation (baseline optimisation, of the whole period o… |
| `describe_analytics` | R | Reliability and adequacy (loss of load, LOLE, EENS) and market analytics: the seven solve-mode reliability/market analytics (reserves, forc… |
| `describe_studies` | R | Index of the studies a solve can carry: per study its id, the options.* key that enables it, the result key(s) it writes into the run paylo… |
| `get_auction_inputs` | R | Inputs of the auction clearing (day-ahead auction, block bids, zonal prices): the rows of the sheets RAGNAROK_AuctionOffers, RAGNAROK_Aucti… |
| `get_finance_formulas` | R | Formulas of project finance and their references: for each the formula, its meaning in one line, its kind (definition, practice, assumption… |
| `get_price_outlook` | R | Price that yearly investment decisions can expect where no simulated day and no price stated in RAGNAROK_SimOutlookValues serves them (LT a… |
| `get_project_finance` | R | Finance of one candidate project of the market simulation (project finance, WACC): needed price (the price at which equity earns exactly it… |
| `get_study_result` | R | Read one study's result of a stored run, such as the loss of load or the supply reliability, without the rest of the analytics payload: stu… |
| `list_expansion_room` | R | What can still be expanded, by part of the system, from the sheets alone (nothing is solved) |
| `list_retirement_units` | R | Units that may retire, by part of the system, from the sheets and settings alone (nothing is solved) |
| `set_auction_inputs` | W+confirm | Set the offers, block offers, zone limits and reserve offers of the auction |
| `try_market_day` | R | Try one day of the market simulation on the loaded model (daily dispatch, SMP, limits of the grid, must-run, shortage) |
| `value_flexible_demand` | R | What the flexible demand of a stored run (list_flex_demand) is worth |

Recipes:

- run an adequacy and reserve study: describe_studies -> describe_run_options -> submit_solve -> submit_solve(confirm=true) -> get_study_result
- merchant revenue or PPA value of one owner: describe_studies(study=merchant) -> submit_solve(confirm=true) -> get_study_result -> compare_companies
- what sets the price (price formation, LMP components): submit_solve(confirm=true) -> get_study_result(study=price-formation) -> get_study_result(study=lmp-decomposition)
- storage business case: describe_studies(study=ess) -> submit_solve(confirm=true) -> get_study_result(study=ess)
- how a policy changes WACC and needed price of a project: list_policy_sets -> get_project_finance -> compare_project_policies -> get_finance_formulas
- one day of the market: price, dispatch with and without the grid, cost of must-run rules: list_market_rules -> set_market_rule -> try_market_day -> try_market_day(compare_rules=true)
- the price that investments can expect from costs and market rules, without a daily market: get_sheet_page(sheet=RAGNAROK_SimOutlookDays) -> edit_sheet(sheet=RAGNAROK_SimOutlookDays) -> get_price_outlook -> get_project_finance
- what a policy set changes in a whole market run: list_policy_sets -> start_market_run(settings={policies: [..]}) -> start_market_run(confirm=true) -> list_market_runs -> compare_market_runs
- what an optimiser would build in the place of the actors, and what foresight and the actors cost: get_sheet_page(sheet=RAGNAROK_SimBaseline) -> decide_market_baseline(way=yearly) -> decide_market_baseline(way=whole) -> compare_market_ways
- value of flexible demand: set_run_settings(flexDemandFixed=true) -> submit_solve(confirm=true) -> set_run_settings(flexDemandFixed=false) -> submit_solve(confirm=true) -> value_flexible_demand
- clear a day-ahead auction with block offers, zones and reserve: get_auction_inputs -> set_auction_inputs(confirm=true) -> set_run_settings(confirm=true) -> submit_solve(confirm=true) -> get_study_result(study=market-simulation)

**`market`** - Market simulation (companies decide by year, month and day). Each company decides on its own plants and demand, dispatch and prices follow, and every payment is booked: choose the rules, check the inputs, run, stop and continue, read decisions with reasons, prices, payments and statements; the offers of a day as a game between companies.

| Tool | Mode | What it does |
|---|---|---|
| `add_ppa_contracts` | W+confirm | Find the PPAs as find_ppa_partners does and add those that would be signed to the contracts of the project |
| `change_policy_set` | W+confirm | Copy, rename or delete a whole policy set with its rules, pairs and limits |
| `check_market_game` | R | How many dispatches the game of a day's offers may take (size of the game), before it is started: the companies with their lists of markups… |
| `check_market_inputs` | R | Check the inputs of a market run of the market simulation, in which each company decides year by year (LT), month by month (MT) and day by… |
| `continue_market_game` | W | Go on with a game of a day's offers that was stopped, interrupted or failed |
| `continue_market_run` | W | Go on with a market run that was stopped, interrupted or failed, from its last whole step, with the inputs and settings it began with |
| `delete_market_game` | W+confirm | Delete a stored game of a day's offers for good |
| `delete_market_run` | W+confirm | Delete a stored market run for good |
| `find_ppa_partners` | R | Who would sign a PPA with whom in a year, and at which price (matching of partners, price range) |
| `get_capacity_limits` | R | Limits on new capacity in the market simulation (capacity limits: totals by bus, region and technology, and what may be built in a year) wi… |
| `get_market_game` | R | One game of a day's offers, or all stored ones without game |
| `get_market_ledger` | R | A page of the ledger of a market run: every payment with time, payer, receiver, reason (energy, constrained_on, constrained_off, fuel, carb… |
| `get_market_run` | R | One market run: status (queued = waits for the run before it, starting, running, stopping, stopped, interrupted, failed, done), the stages… |
| `get_market_settings` | R | Settings of market runs in this project, how each stage (LT, PASA, MT, ST) is done, which settings are missing, and the connected parts (di… |
| `get_market_state` | R | States of a market run: plants with status and years, accounts, loans, contract balances, what rules remember, last output |
| `get_market_statement` | R | Statement of each actor and parent company of a market run for a year (profit and loss, ledger): received and paid by reason, net, cash and… |
| `get_market_table` | R | A page of a result table of a market run |
| `get_policy_results` | R | Results of the policies in a market run (who applied, who was selected, money spent, what stopped the rest) |
| `list_company_rules` | R | What companies of the market simulation decide by (decision rules by company, offer strategies): rules = those the connected power pack off… |
| `list_market_contracts` | R | Contracts, PPAs that may be signed and the renewable obligation of the market simulation (RPS, certificates) |
| `list_market_rules` | R | Every rule the market of the market simulation can have (price setting, settlement, caps, reserve, adequacy), by group: name, what it means… |
| `list_market_runs` | R | Stored market runs, newest first: title, status, steps done of all, settings, the stages each ran |
| `list_market_tariffs` | R | Who finances the grid, supply tariffs that follow cost, and refunds to consumers in the market simulation |
| `list_policy_options` | R | Every combination of policies a candidate project may have, each with the MW it lets be built, the price it needs and expects (currency/MWh… |
| `list_policy_sets` | R | Policy sets of the market simulation (subsidy, policy loan, guarantee, required return of equity, long contract, carbon price) and one of t… |
| `move_policy_instrument` | W+confirm | Give an instrument or a whole block of a policy set another target, region or years, or leave single projects and plants out, with its valu… |
| `order_policies` | W+confirm | The order in which the automatic policies of a set are taken where two do not go together or there are more than max_policies (priority of… |
| `remove_market_contract` | W+confirm | Take one row out of a sheet of list_market_contracts (delete a contract, an obligation or a certificate row) |
| `remove_market_tariff` | W+confirm | Take one row out of a sheet of list_market_tariffs |
| `set_capacity_limit` | W+confirm | State, change or remove (mw=null) a limit on new capacity in RAGNAROK_SimBuildLimits |
| `set_company_rule` | W+confirm | Choose the rule an actor or a whole type of the market simulation decides by, in RAGNAROK_SimRules |
| `set_company_rule_values` | W+confirm | Give the values a company's rule asks for (such as a list of markups), in RAGNAROK_SimRuleValues: values = {name: number}, a list where the… |
| `set_market_contract` | W+confirm | State cells of one row of the sheets of list_market_contracts (contracts, PPA terms, tariffs, RPS obligations, certificates) |
| `set_market_game_settings` | W | Change how the game of a day's offers is searched, saved in the project |
| `set_market_rule` | W+confirm | State one rule of the market (such as price_rule = zonal, payment_rule = as_offered, price_cap = 500) in the project (sheet RAGNAROK_SimMar… |
| `set_market_settings` | W | Change the settings of market runs, saved in the project |
| `set_market_tariff` | W+confirm | State cells of one row of the sheets of list_market_tariffs |
| `set_policy_limit` | W+confirm | Yearly limit of an automatic or chosen policy (budget, cap) on any of cost (currency), mw, mwh (energy of the first year of operation) and… |
| `set_policy_pair` | W+confirm | Allow or forbid that one project has two policies of a set at the same time (policies used together) |
| `set_policy_rules` | W+confirm | How a policy of a set applies (mandatory, automatic or chosen), and the most policies one project may have |
| `set_policy_values` | W+confirm | State instruments of a policy set with their values in RAGNAROK_SimPolicies |
| `start_market_game` | W+confirm | Play the offers of a day as a game (market game, Nash equilibrium, markup): each set of markups is dispatched and settled as in a market ru… |
| `start_market_run` | W+confirm | Start a market run (the market simulation) on a copy of the model and settings as they are now |
| `stop_market_game` | W | Ask a game of a day's offers to stop after the dispatch it is in |
| `stop_market_run` | W | Ask a running market run to stop after the step it is in |
| `switch_policy_instrument` | W+confirm | Switch an instrument of a policy set on or off |

Recipes:

- choose the rules of the market and what each company decides by: list_market_rules -> set_market_rule -> list_company_rules -> set_company_rule -> set_company_rule_values -> check_market_inputs
- let companies choose among policies with yearly limits, and see who got what: list_policy_sets -> set_policy_rules -> set_policy_pair -> set_policy_limit -> list_policy_options -> check_market_inputs -> start_market_run -> get_policy_results
- make a policy set, copy it with more in it, and compare the two: list_policy_sets -> set_policy_values -> change_policy_set(action=copy) -> set_policy_values -> switch_policy_instrument -> list_policy_sets -> compare_project_policies -> set_market_settings
- limit how much capacity may stand at a bus, in a region or of a technology, and see the room left: get_capacity_limits -> set_capacity_limit -> get_capacity_limits -> check_market_inputs
- find who would sign a PPA with whom, at which price, and add the contracts: list_market_contracts -> set_market_contract(sheet=offers) -> set_market_rule(name=ppa_price_rule) -> find_ppa_partners -> add_ppa_contracts
- state a renewable obligation (RPS) with its certificates: list_market_contracts -> set_market_contract(sheet=obligations) -> set_market_contract(sheet=certificates) -> set_market_rule(name=certificate_price_rule) -> check_market_inputs
- finance the grid, let the tariff follow cost and hand incomes back: list_market_tariffs -> set_market_tariff(sheet=lines) -> set_market_rule(name=line_rule) -> set_market_tariff(sheet=grid_finance) -> set_policy_values(instrument=grid_grant_share) -> set_market_tariff(sheet=tariff_rules) -> set_market_tariff(sheet=refunds) -> check_market_inputs
- simulate how companies decide: get_market_settings -> set_market_settings -> check_market_inputs -> start_market_run -> start_market_run(confirm=true) -> get_market_run
- run only some stages of the simulation, such as the investments alone: set_market_settings(settings={stages:{PASA:off,MT:off,ST:off}}) -> check_market_inputs -> start_market_run(confirm=true) -> get_market_run -> get_market_table(table=project_finance) -> get_market_table(table=fleet) -> get_market_table(table=loans)
- decide investments every five years and run one year for them, months by quarter, days in steps of 4 hours: set_market_settings(settings={timing:{LT:{every:5},MT:{every:3},ST:{hours:4}},years:[{year:1,standsFor:5}]}) -> check_market_inputs -> start_market_run(confirm=true) -> get_market_run
- decide all investments first and then run the days with them: set_market_settings(settings={order:once}) -> check_market_inputs -> start_market_run(confirm=true) -> get_market_run
- why did a company do that and what did it earn: list_market_runs -> get_market_table(table=decisions) -> get_market_statement -> get_market_ledger
- stop a long run and go on later: stop_market_run -> continue_market_run -> get_market_run
- which offers of the companies are an equilibrium on a day: list_company_rules(decision=offer) -> set_company_rule_values -> set_market_game_settings -> check_market_game -> start_market_game -> start_market_game(confirm=true) -> get_market_game

**`physical_risk`** - Physical climate risk. A separate subsystem (own session id): seed a portfolio from the model, set perils/climate/horizon, run, read damage, transition and finance results.

| Tool | Mode | What it does |
|---|---|---|
| `physical_risk_edit_assets` | W+confirm | Edit the assets of the physical-risk portfolio (not the model): change, add or remove |
| `physical_risk_finance` | W | Compute the Climate Risk Premium (finance) for a DONE physical run  |
| `physical_risk_get_portfolio` | R | The physical-risk portfolio (assets + scenario config) for a session |
| `physical_risk_get_run` | R | Poll one physical-risk run by id (a pure status read) |
| `physical_risk_libraries` | R | What the physical-risk inputs can name: perils (with the unit of the intensity where a peril takes one curve for every class), climate scen… |
| `physical_risk_report` | R | The physical-risk report bundle for a session: portfolio, latest result per run kind, transition and (when available) finance |
| `physical_risk_run` | W | Submit a physical-risk analysis (kind: physical (default) \| uncertainty \| cost-benefit \| supply-chain \| calibration \| forecast) for the see… |
| `physical_risk_seed` | W+confirm | Start a physical climate-risk analysis (flood, heatwave, wildfire damage to assets): seed a physical-risk portfolio from the CURRENT workin… |
| `physical_risk_set_scenario` | W+confirm | Update the portfolio's scenario in place: set any of perils (peril ids), climate (RCP/SSP id), horizon_year, sector, transition (name of th… |
| `physical_risk_transition` | W | Compute the portfolio's transition (carbon-cost) risk: emissions x the carbon prices of the scenario |

Recipes:

- climate damage for the current model: physical_risk_seed -> physical_risk_set_scenario -> physical_risk_run -> physical_risk_report

**`siting`** - Siting and screening. Add a renewable potential from a file (points or areas with MW, or a raster) as plants: share it among the buses, cut it into plants, for expansion, as existing plants or for the market simulation. Screen sites on their history: correlation, portfolio diversification.

| Tool | Mode | What it does |
|---|---|---|
| `add_siting_files` | W+confirm | Put more files to an uploaded potential, such as a second raster of the same place with the class or the mean availability (then state rast… |
| `apply_siting_potential` | W+confirm | Add the plants of a potential to the model as its plan says: extendable generators, existing generators, or projects of the market simulati… |
| `delete_siting_dataset` | W+confirm | Delete a stored siting-screening dataset (series + site table) |
| `delete_siting_potential` | W+confirm | Delete an uploaded potential with its hourly availability and its plan from this session |
| `fill_siting_availability` | W+confirm | Get hourly availability from the weather for the places of a potential whose file has none (weather in the plan: source, days, solar or win… |
| `get_siting_dataset` | R | One siting-screening dataset: its sites (name, lat, lon, technology, region, unit, mean CF), step, window and the full validation report (t… |
| `get_siting_potential` | R | One potential: columns of its file, five sample rows, layers, coordinate system, a proposal which column means what, its hourly availabilit… |
| `list_siting_datasets` | R | List the siting-screening datasets stored for this session (uploaded per-site capacity-factor series + site table, or reference load / pric… |
| `list_siting_potentials` | R | The renewable potentials uploaded to Siting in this session (id, name, file), and `applied`: what is in the model from them (application id… |
| `preview_siting_potential` | R | What the plan of a potential would add to the model: totals, MW and plants by bus and carrier, MW left out with the reason, rows that canno… |
| `promote_siting_sites` | W+confirm | Hand chosen sites of a screening dataset to Siting as a renewable potential, with their hourly availability |
| `remove_siting_plants` | W+confirm | Take plants out of the model that Siting added: applications = ids from `applied` in list_siting_potentials |
| `set_siting_availability` | W+confirm | Add hourly availability (0-1) to an uploaded potential, from a CSV or XLSX: layout wide = a time column and one column for each place, name… |
| `set_siting_plan` | W | State or change the plan of a potential, and see what it gives: changes = only the fields to change, null clears one |
| `siting_cluster_sites` | R | Hierarchical clustering of sites on 1 - correlation (linkage average\|complete\|single\|ward) |
| `siting_correlation` | R | Which wind or solar sites are correlated or complementary: site-by-site correlation matrix (Pearson or Spearman) of a screening dataset on… |
| `siting_lagged_correlation` | R | Lagged cross-correlation of one site against others, lags -N..+N hours (weather fronts moving between sites) |
| `siting_optimise_portfolio` | R | Choose the best mix of complementary wind / solar sites: long-only portfolio optimiser over the chosen sites (weights >= 0, sum 1) |
| `siting_portfolio_metrics` | R | How complementary are wind and solar sites: complementarity metrics of a weighted portfolio of sites (weights {site: w}, normalised to sum… |
| `siting_profiles` | R | Mean-CF profiles per site: diurnal (24 hour-of-day values), monthly (12) and seasonal (DJF/MAM/JJA/SON or season_map), optionally a down-sa… |
| `siting_region_series` | R | The region series in use at region level: each region's members and normalised weights (when aggregated from a site dataset: CF_region = su… |
| `siting_region_structure` | R | Does spreading capacity across regions buy diversification? On a site dataset: the distribution (n, mean, median, std, min, q1, q3, max) of… |
| `upload_siting_dataset` | W+confirm | Store a siting-screening dataset server-side for this session (survives reload |
| `upload_siting_potential` | W+confirm | Upload a renewable potential to Siting |
| `validate_siting_dataset` | R | Validate an upload WITHOUT storing it |

Recipes:

- add a renewable potential from a file as plants: upload_siting_potential(confirm=true) -> get_siting_potential -> set_siting_plan -> preview_siting_potential -> apply_siting_potential(confirm=true)
- add a renewable potential from a raster, best cells first: upload_siting_potential(confirm=true) -> add_siting_files(confirm=true) -> set_siting_plan -> apply_siting_potential(confirm=true)
- pick complementary wind and solar sites: validate_siting_dataset -> upload_siting_dataset -> siting_correlation -> siting_optimise_portfolio -> promote_siting_sites -> set_siting_plan -> apply_siting_potential(confirm=true)

**`plugins`** - Plugins and tab modules. Backend plugins (analysis, contribute, transform, action hooks, uploaded data files) and third-party tab modules: list, install, run, remove.

| Tool | Mode | What it does |
|---|---|---|
| `delete_plugin_file` | W+confirm | Delete one uploaded data file from a backend plugin |
| `get_plugin` | R | One backend plugin's manifest: hooks, GUI config schema, actions and options sources |
| `get_plugin_options` | R | Ask a backend plugin for the choices of one of its dropdowns ('name' = the options source in its manifest), given the current config |
| `install_frontend_plugin` | W+confirm | Add a FRONTEND plugin to the working project from a .zip or a directory on disk holding module.json and its JavaScript entry file (docs/plu… |
| `install_plugin` | W+confirm | Install (or update) a BACKEND plugin from a .zip or a directory on disk holding manifest.json + plugin.py |
| `install_tab_module` | W+confirm | Install a third-party tab-module from a DIRECTORY on this machine  |
| `install_tab_module_zip` | W+confirm | Install a third-party tab-module from a .zip on disk (the zip form of install_tab_module, which takes a directory) |
| `list_frontend_plugins` | R | List the frontend plugins of the working project (JavaScript that runs in the browser, Plugins tab): id, name, version, description, entry… |
| `list_plugin_files` | R | List the data files uploaded to a backend plugin (referenced by name in its config) |
| `list_plugins` | R | List installed backend plugins (Python, run in the backend) and their ids/config |
| `list_tab_modules` | R | List third-party tab-modules installed on the server: id, label, area and order in the top menu, whether the tab is shown, and the package'… |
| `refresh_plugins` | R | Re-scan the plugins directory (picks up a plugin copied in by hand) and list the loaded backend plugins |
| `remove_tab_module` | W+confirm | Uninstall a third-party tab-module: deletes its package directory on the server and removes its tab |
| `run_plugin_action` | W+confirm | Run a backend plugin's named action hook (a manifest 'action' button, e.g. 'Fill table') with a config |
| `run_plugin_analysis` | R | Run an installed plugin's read-only analyze(result, config) hook and return its output  |
| `run_plugin_contribute` | W+confirm | Run an installed plugin's contribute(model, config) hook and MERGE its produced sheets + DSL constraints into the working model (additive,… |
| `run_plugin_transform` | W+confirm | Run an installed plugin's transform(model, config) hook, which rewrites the working model and persists it |
| `set_tab_module_enabled` | W+confirm | Show or hide an installed tab-module's tab |
| `uninstall_frontend_plugin` | W+confirm | Remove a frontend plugin from the working project |
| `uninstall_plugin` | W+confirm | Uninstall a backend plugin: deletes its directory and its uploaded data files |
| `upload_plugin_file` | W+confirm | Upload a data file from disk into a backend plugin's server-side store (e.g. the workbook a dashboard importer reads) |

Recipes:

- run a plugin analysis on a run: list_plugins -> get_plugin -> run_plugin_analysis
- install a plugin and use it: install_plugin -> install_plugin(confirm=true) -> get_plugin -> run_plugin_action(confirm=true)
- install a third-party tab module: install_tab_module -> install_tab_module(confirm=true) -> set_tab_module_enabled -> list_tab_modules

**`session`** - Session, journal, server. Undo and journal of edits, revert, clear the session, the project's app settings (run controls, plugin settings), server health and log, reload the schema, and tool_catalogue (this routing).

| Tool | Mode | What it does |
|---|---|---|
| `clear_session` | W+confirm | Clear this session: deletes its whole project (the model, every app and run setting, the scenarios, the edit journal), so undo_journal_entr… |
| `get_app_state` | R | Read every app setting the working project holds (its app state): {key: value} with values as the browser stores them (JSON strings) |
| `get_data_folder` | R | Working folders: the folder (RAGNAROK_DATA_DIR) of the backend this agent talks to, this agent's session and the folder remembered for it,… |
| `get_journal` | R | The mutation journal — newest-first entries of every edit made to the session (by you or the user), with actor, kind and a summary. Read it… |
| `get_journal_diff` | R | The detailed before/after diff for one journal entry (cell-level or sheet-level), every changed cell |
| `get_server_info` | R | Which Ragnarok this is and whether it is ready: health checks (store, queue, solver, disk), warm-up status, checkout root + data dir, optim… |
| `get_server_log` | R | Recent backend log lines (HTTP access, errors, backend loggers), newest last |
| `list_backends` | R | List every Ragnarok backend running on this machine (the app's own and any a host started for an agent on another port with its own data fo… |
| `list_sessions` | R | List the working-model sessions on this server that hold a project, newest first: id, file name, scenario, saved time, snapshot count, comp… |
| `open_data_folder` | W+confirm | Set the working folder of a session (default: this agent's, RAGNAROK_SESSION_ID): find the Ragnarok backend whose working folder (RAGNAROK_… |
| `reload_config` | W+confirm | Rebuild the cached PyPSA schema/config bundle (after the PyPSA package changed) without restarting the backend |
| `revert_session` | W+confirm | Revert the session to a past version by undoing EVERY entry newer than to_version (newest first) |
| `set_app_state` | W+confirm | Change the working project's app settings (see get_app_state for the keys) |
| `set_default_data_folder` | W+confirm | Make `path` the working folder a plain start of Ragnarok uses from now on (writes RAGNAROK_DATA_DIR into backend/.env |
| `stop_backend` | W+confirm | Shut down a backend that was opened from Ragnarok (open_data_folder or Settings -> Sessions), by port (list_backends) |
| `tool_catalogue` | R | Find the right Ragnarok tool for a task |
| `undo_journal_entry` | W+confirm | Undo my last edit: undo a single journal entry by id (self-correct a bad edit) |

Recipes:

- undo a bad edit: get_journal -> get_journal_diff -> undo_journal_entry -> undo_journal_entry(confirm=true)
- read or change the app settings the project carries: get_app_state -> set_app_state -> set_app_state(confirm=true)
- is the server healthy and which build is it: get_server_info -> get_server_log

<!-- tool-catalogue:end -->

---

## 3. LLM provider abstraction

One interface, several backends. Tool-calling is the hard part — strong models do it natively; local models need help.

```python
class LLMProvider(Protocol):
    async def chat(self, messages, tools, *, system, max_tokens) -> LLMTurn: ...
    # LLMTurn = { text: str, tool_calls: list[ToolCall], stop_reason, usage }
    capability: Literal["strong", "medium", "weak"]
```

| Adapter | How | Tool-calling | Tier |
|---|---|---|---|
| **Claude API** (Anthropic SDK) | `claude-opus-4-8` / `claude-sonnet-5` | native tool use (best) | strong |
| **Claude Code / CLI** | subprocess or the Agent SDK, pointed at the **MCP server** | native; Claude Code already *is* an agent loop | strong |
| **Local — Hermes** (Ollama / llama.cpp OpenAI-compat) | OpenAI-style function calling; Hermes-3 / Hermes-2-Pro have strong FC | normalise OpenAI `tool_calls` ↔ our schema | medium |
| **Local — generic** | JSON/ReAct protocol with a strict grammar + repair loop | constrained decoding, retry-on-malformed | weak |

**Capability tiers change the strategy, not the tools:**
- *strong* — hand it the full tool catalog and the goal; let it plan freely.
- *medium* — a **narrower** catalog per phase (only data tools during data-in), structured JSON, and a validate-and-repair wrapper on every tool call.
- *weak* — a **scripted skeleton** where the LLM only fills slots (pick country, pick carriers, choose carbon price) and the orchestrator owns control flow. Bifrost degrades gracefully instead of failing.

Model choice is a **user setting** (BYOK keys already live in the secrets store; local endpoint URL is config). The orchestrator is model-agnostic.

---

## 4. The agent loop

A bounded **plan → act → observe → reflect** cycle. The session store is working memory, so the agent stays small in context — it *reads state back* each step instead of carrying the whole model.

```
1. UNDERSTAND  parse goal → a checklist (region, year, tech mix, run mode, questions to answer)
2. PLAN        order the steps; identify confirmation gates & missing inputs (→ ask user, L2)
3. ACT         call one tool
4. OBSERVE     read the result + refreshed world-state summary
5. REFLECT     on error/infeasible → diagnose (Q2) → repair; else advance
6. REPORT      when the checklist is done: narrate results, cite the numbers, offer next steps
```

**Guardrails (hard limits):** max iterations, token/cost budget per session, wall-clock cap, and a "no repeated identical tool call" circuit-breaker. Exceeding a budget pauses and asks the user.

**Grounding each turn:** a compact *world-state* block (loaded sheets, carriers, snapshot window, run status) + retrieval tools for the schema (never dump the full PyPSA registry — it's huge; fetch `describe_component` on demand). Few-shot exemplars of good sessions.

**Self-correction is a first-class path, not an exception:** Ragnarok already computes infeasibility diagnoses (Q2) and calibration references (Ember I7, adequacy A2). On a failed or implausible solve, feed those back verbatim so the agent fixes the model (raise a starved `e_sum_max`, add capacity, relax a constraint) and re-solves.

---

## 5. Verification & trust (the part that makes it usable, not a toy)

An agent that silently builds a *wrong* model is worse than none. Layers:

1. **Validate before solve** — schema-check every edit against the PyPSA registry (reject hallucinated attributes at the tool boundary, not at solve time); check the model has buses/loads/generators and a snapshot window.
2. **Infeasibility repair loop** — Q2 diagnosis → agent fix → re-solve, capped at N attempts, then hand back to the human with the diagnosis.
3. **Sanity vs reality** — after a solve, compare carrier mix / total generation against **Ember** (I7) for that country and flag order-of-magnitude divergences; check adequacy (A2).
4. **Numeric narration is cited, not vibes** — every claim in the final report links to the analytics field it came from (the report is generated *from* `get_analytics`, not free-composed).
5. **Full audit trail** — reuse the provenance-log pattern: every tool call, its args, and its result are logged, so a session is replayable and reviewable.

---

## 6. UI — the Bifrost surface

A new **Assistant** tab (top bar), consistent with the existing view shell:
- **streaming chat** with tool-call **cards** ("Importing OSM network for KOR…", "Solving — 40s…") so the user sees *what* and *why*, not a black box;
- **confirmation prompts** inline (Approve / Edit / Skip) for gated tools, with a preview/diff;
- **inline results** — render the model diff and the actual analytics **cards** (reuse the dashboard cards) in the chat, plus "jump to Model / Analytics";
- **per-step undo/redo** (the session store already versions edits) and "explain this step";
- **autonomy slider** — Manual (confirm everything) → Guided (auto cheap tools) → Auto (only gate money/destructive).

---

## 7. Build sequence (phased, each phase shippable)

| Phase | Deliverable | Leans on |
|---|---|---|
| **0 · MCP prototype** ✅ *shipped* | An MCP server (`backend/mcp/`) — 328 tools spanning the full surface (§2.7 lists the ones added after the first set): introspect + **schema** (`list_components`/`describe_component`/`describe_run_options` over the live PyPSA registry) · data-in · edit · **generic component CRUD** (`add_component`/`set_component`/`remove_component` cover every PyPSA component + attribute) + typed `add_*` conveniences · series transforms · solve (all modes via free-form scenario/options) · analyse · plugins. Drivable from any MCP client with any model. See §10 to connect a client. | existing API |
| **1 · Embedded agent (L1 shell)** | `LLMProvider` abstraction + Claude API adapter + the plan/act/observe loop + a minimal Assistant chat tab (stream + tool cards). Happy path: "build a country, solve, report." | Phase 0 tools |
| **2 · Guardrails & grounding** | confirmation gates, budgets, world-state summarisation, schema retrieval tools, exemplars. | pypsa_schema_builder |
| **3 · Verification loop** | validate-before-solve, Q2 repair loop, Ember/adequacy sanity, cited report generator. | Q2, I7, A2 |
| **4 · Local models** | Hermes/Ollama adapter + capability tiers + the eval harness (a benchmark of scored tasks). | Phase 1 |
| **5 · L2 data-ask + scenarios** | agent asks for missing inputs conversationally; multi-scenario sweeps; scenario comparison via X6 multi-run plugins. | L2, X6 |

**Evaluation harness** (built alongside Phase 1, run every phase): a fixed set of goals with checkable outcomes — *"a 2030 country model solves feasibly"*, *"renewable share within X of Ember"*, *"report cites cost & emissions"* — scored per provider/tier so we can measure whether a change (or a weaker local model) still passes. This is the equivalent of the parity/analytical tests that already gate the numeric code.

---

## 8. Key risks → mitigations

| Risk | Mitigation |
|---|---|
| Hallucinated schema fields / bad edits | validate at the tool boundary against the live PyPSA registry; reject before it reaches the model |
| Silently wrong analytics | reports are generated from `get_analytics` fields with citations; Ember/adequacy sanity flags |
| Runaway cost / infinite loops | per-session token+wall-clock budgets, no-repeat circuit breaker, confirmation gates |
| Long solves block the loop | solves are already **async/queued** — the agent submits and polls; the UI stays live |
| Weak local-model tool-calling | capability tiers: narrow catalog + JSON grammar + repair for medium, scripted slot-filling for weak |
| Destructive/expensive actions | never auto-run; preview + Approve; autonomy level opt-in |
| Secret leakage | BYOK keys stay server-side (existing secrets store); never sent to the model or logged |

---

## 9. Why this is low-risk to start

- **No solver/importer changes** for Phases 0–3 — the tool layer is the existing, tested API.
- **Phase 0 is days, not weeks** — an MCP wrapper + Claude Code gives a real, drivable agent immediately, and de-risks the tool design before any UI is built.
- **Each phase is independently useful** and testable, matching the repo's "feature branch → tests → merge" rhythm and the analytical-verification bar in `CLAUDE.md`.

---

## 10. Connecting a client (Phase 0)

The MCP server (`backend/mcp/`) is a thin HTTP client of the **running** Ragnarok
backend. It's model-agnostic: any MCP-capable agent drives it, with any model.

### Install as a connector (one click)

For Claude Desktop (including Cowork), the Ragnarok tools install as a **desktop
extension** (`ragnarok.mcpb`) rather than through the JSON config below:

1. Build it once on a machine that has the checkout: `scripts/build_connector.sh`
   → `dist/ragnarok.mcpb`. (Or take the file from whoever built it.)
2. Double-click `dist/ragnarok.mcpb`. Claude Desktop opens its install dialog.
3. Set **Ragnarok folder** to your checkout (default `~/github/ragnarok`). Keep
   **Session** at `default` to watch Claude's work live in the web app. Leave
   **Remote backend address** empty to run the backend on this computer.
4. The connector starts the backend itself on port 8000 (or the port you set)
   and stops it when Claude closes. The first launch installs the Python packages
   into `.venv-pypsa` (about 5–15 minutes); until then tools answer "still starting"
   with the log path.

Requirements: Python 3.11+ on the machine (python.org or Homebrew); macOS or
Windows. Logs: `<checkout>/.connector/logs/connector.log` (launcher) and `backend.log`
(backend). Details and the design: [`connector/README.md`](../connector/README.md).
The `RAGNAROK_MCP_AUTOSTART` flag that the connector sets is documented in
`backend/mcp/autostart.py`; it is off for every other launch path.

### Prerequisites

```bash
# 1. The Ragnarok backend must be running (the server talks to it over HTTP):
uvicorn backend.app.main:app --host 127.0.0.1 --port 8000

# 2. Install the MCP server's deps (kept separate from the backend's):
.venv-pypsa/bin/python -m pip install -r backend/mcp/requirements-mcp.txt
```

### Configuration (environment variables)

| Var | Default | Purpose |
|---|---|---|
| `RAGNAROK_API_BASE` | `http://127.0.0.1:8000` | URL of the running backend |
| `RAGNAROK_SESSION_ID` | `bifrost` | Working-model session. Defaults to a **dedicated agent session** so it won't touch the web UI's `default` session. Set to `default` to share (and watch live in) the UI — see "Watching it live". |
| `RAGNAROK_MCP_AUTONOMY` | `guided` | `guided` (gate imports/transforms/solves) · `manual` (gate every edit) · `auto` (no gating) |
| `RAGNAROK_MCP_TRANSPORT` | `stdio` | `stdio` (local agents) or `streamable-http` (networked, e.g. LibreChat) |
| `RAGNAROK_MCP_PORT` | `8765` | Port for `streamable-http` (not 8000 — the backend uses that) |

The launch command for stdio clients is the **venv Python** running
`-m backend.mcp` with `PYTHONPATH=<repo>`:

- macOS/Linux: `<repo>/.venv-pypsa/bin/python`
- Windows: `<repo>\.venv-pypsa\Scripts\python.exe`

The examples below use the macOS path; on Windows swap in `Scripts\python.exe`
and backslash the `PYTHONPATH`. Example Windows `claude_desktop_config.json` /
LM Studio `mcp.json` entry:

```json
{
  "mcpServers": {
    "ragnarok": {
      "command": "C:\\path\\to\\project-Ragnarok\\.venv-pypsa\\Scripts\\python.exe",
      "args": ["-m", "backend.mcp"],
      "env": {
        "PYTHONPATH": "C:\\path\\to\\project-Ragnarok",
        "RAGNAROK_API_BASE": "http://127.0.0.1:8000",
        "RAGNAROK_MCP_AUTONOMY": "guided"
      }
    }
  }
}
```

Paths are **per-machine** — use each box's real repo/venv path. Install the MCP
deps once (`.venv-pypsa\Scripts\python -m pip install -r backend\mcp\requirements-mcp.txt`);
they're separate from the backend's, so `serve`/`run` don't install them. To
drive a backend on another host, point `RAGNAROK_API_BASE` at `http://<host-ip>:8000`.

### stdio clients

**Claude Code:**
```bash
claude mcp add ragnarok \
  --env PYTHONPATH=<repo> \
  --env RAGNAROK_API_BASE=http://127.0.0.1:8000 \
  --env RAGNAROK_MCP_AUTONOMY=guided \
  -- <repo>/.venv-pypsa/bin/python -m backend.mcp
```

**Claude Desktop / Gemini CLI** (`claude_desktop_config.json` · `~/.gemini/settings.json`) — same JSON shape:
```json
{
  "mcpServers": {
    "ragnarok": {
      "command": "<repo>/.venv-pypsa/bin/python",
      "args": ["-m", "backend.mcp"],
      "env": {
        "PYTHONPATH": "<repo>",
        "RAGNAROK_API_BASE": "http://127.0.0.1:8000",
        "RAGNAROK_MCP_AUTONOMY": "guided"
      }
    }
  }
}
```

**Codex CLI** (`~/.codex/config.toml`):
```toml
[mcp_servers.ragnarok]
command = "<repo>/.venv-pypsa/bin/python"
args = ["-m", "backend.mcp"]
env = { PYTHONPATH = "<repo>", RAGNAROK_API_BASE = "http://127.0.0.1:8000", RAGNAROK_MCP_AUTONOMY = "guided" }
```

**Goose** (`~/.config/goose/config.yaml`, or `goose configure` → Add stdio extension):
```yaml
extensions:
  ragnarok:
    type: stdio
    cmd: <repo>/.venv-pypsa/bin/python
    args: ["-m", "backend.mcp"]
    envs:
      PYTHONPATH: <repo>
      RAGNAROK_API_BASE: http://127.0.0.1:8000
      RAGNAROK_MCP_AUTONOMY: guided
```

### Unified single-tool mode (`RAGNAROK_MCP_MODE`)

By default, the MCP server runs in `unified` mode: it exposes a single
unrestricted read/write `call` tool to keep client context compact, and
advertises `capabilities.tools.listChanged = True` so individual tools can be
expanded or collapsed dynamically at runtime without restarting.

Set `RAGNAROK_MCP_MODE` (or pass `--unified`, `--both`, `--full`, or
`--mode <unified|both|full>`) to choose the startup mode:
- `unified` (default) — single `call` tool only (with runtime exposure switching).
- `both` — all 389 individual tools plus `call`.
- `full` — all 389 individual tools without `call`.

```json
{
  "mcpServers": {
    "ragnarok": {
      "command": "<repo>/.venv-pypsa/bin/python",
      "args": ["-m", "backend.mcp"],
      "env": {
        "PYTHONPATH": "<repo>",
        "RAGNAROK_API_BASE": "http://127.0.0.1:8000",
        "RAGNAROK_MCP_MODE": "unified"
      }
    }
  }
}
```

Inside `call`, gated write/import/solve tools auto-apply (`confirm=true`) unless
you explicitly pass `preview=true` or `arguments={"confirm": false}`:
- Discover: `call(action="catalogue", area="run")` or `call(action="search", query="carbon")`
- Describe schema: `call(action="describe", tool="submit_solve")`
- Execute one tool (read or write): `call(tool="adjust_carrier_capacity", arguments={"carrier": "solar", "target_mw": 150})`
- Dry-run preview: `call(tool="adjust_carrier_capacity", arguments={"carrier": "solar", "target_mw": 150}, preview=true)`
- Batch pipeline: `call(steps=[{"tool": "load_example", "arguments": {"example_id": "three_bus"}}, {"tool": "submit_solve", "arguments": {"wait": true}}])`

Runtime exposure switching (emits `notifications/tools/list_changed` when supported by the client):
- Inspect current mode and exposed tools: `call(action="mode")`
- Expand all individual tools alongside `call`: `call(action="expose", mode="both")`
- Expose one area (comma-separated allowed): `call(action="expose", area="run")`
- Expose specific tools (pass `arguments={"replace": true}` to replace existing selective tools): `call(action="expose", tools=["submit_solve", "get_analytics"])`
- Hide specific tools or an area (always keeps `call`): `call(action="hide", area="run")`
- Collapse back to `call` only: `call(action="expose", mode="unified")`
- Switch to individual tools only (removes `call`; reconnect to return to `unified`/`both`): `call(action="expose", mode="full")`

Clients that handle `notifications/tools/list_changed` refresh their tool list
immediately. Clients that cache `tools/list` at connect time may need a manual
reconnect to show newly exposed tools, while `call` itself always remains able
to invoke all 389 tools.

### Networked client — LibreChat (the near-term GUI)

Run the server in HTTP mode (still pointing at the backend):
```bash
RAGNAROK_MCP_TRANSPORT=streamable-http RAGNAROK_MCP_PORT=8765 \
RAGNAROK_API_BASE=http://127.0.0.1:8000 \
PYTHONPATH=<repo> <repo>/.venv-pypsa/bin/python -m backend.mcp
```
Then in `librechat.yaml` (use `host.docker.internal` when LibreChat runs in Docker):
```yaml
mcpServers:
  ragnarok:
    type: streamable-http
    url: http://host.docker.internal:8765/mcp
```
LibreChat gives a self-hosted web chat with model selection (OpenAI / Anthropic /
Gemini / local Ollama) driving the Ragnarok tools.

### Local models

A raw local model (Ollama / llama.cpp) is not an MCP client — it needs an
MCP-aware harness. Point **Goose** or **LibreChat** at your local model
(Ollama provider) and connect them to this server exactly as above; the server
is identical regardless of the model.

### Watching it live

By default the server uses a dedicated `bifrost` session, isolated from the web
UI's `default`. To watch the agent work, open **Settings → Sessions** in the
browser: it lists every Ragnarok backend running on this machine (the app's own
and any a host started for an agent on another port with its own data folder,
e.g. VOID) and the sessions each holds. **Connect** opens that session in the tab
(`?api=<backend>&session=<id>` in the address): its model, data, settings, runs
and queue, then every later change live. **Disconnect** goes back to the app's
own backend and `default`; **Find sessions** looks again; **Stop** cancels a
backend's running and queued solves (the backend keeps running, so the agent
stays connected). MCP `list_backends` and `list_sessions` give the same lists.

Live, without a reload: the model and data (`session.version` from the journal),
the project's settings (`session.appState`) and everything else an agent can
change — tab modules, plugins, runs and the queue — through `server.changed`,
which the backend publishes after every successful write
(`backend/app/events/change_events.py`). A change in a session the tab is not showing
raises a notice naming it.

Connecting writes the tab's view settings (open section, panel sizes) into that
project's settings, as for any project the browser shows; a project with no
settings of its own takes the browser's. Setting `RAGNAROK_SESSION_ID=default`
instead makes the agent share the UI's working model, and it can overwrite
unsaved work there.

### Split setup — backend on a server, agent on a client (e.g. LM Studio)

Run Ragnarok on one machine and drive it from another with **nothing installed
client-side** — `serve` starts the MCP bridge over HTTP automatically, and the
client (LM Studio, Claude Desktop, …) just points at a URL.

**On the server** (hosts the model + solves) — one command:
1. `./serve.command` (macOS) / `serve.bat` (Windows). Server mode binds the app
   on `0.0.0.0:8000` **and** the MCP bridge on `0.0.0.0:8765/mcp` (it installs
   `requirements-mcp.txt` on first run). It prints both URLs.
2. Note the machine's LAN IP; allow inbound **TCP 8000 and 8765** on the firewall.
   (Set `RAGNAROK_MCP=off` to skip the bridge, or `RAGNAROK_MCP_PORT` to move it.)

**On the client** (runs LM Studio / the agent) — nothing to install:
1. In LM Studio's `mcp.json` (or any client that supports **remote** MCP
   servers), add a URL entry pointing at the server's MCP port:
   ```json
   {
     "mcpServers": {
       "ragnarok": { "url": "http://<SERVER-IP>:8765/mcp" }
     }
   }
   ```
2. Restart LM Studio, load a tool-capable model → the tools drive the model on
   the server. Sanity check from the client:
   `curl http://<SERVER-IP>:8000/api/session/meta?session_id=bifrost` → JSON.

> If your client only supports **local/stdio** MCP servers (not URLs), fall back
> to running the bridge on the client instead: clone Ragnarok there, install
> `requirements-mcp.txt` (self-contained — `mcp` + `httpx`, no PyPSA), and use a
> `command`/`args` entry (`-m backend.mcp`) with
> `RAGNAROK_API_BASE=http://<SERVER-IP>:8000`.

To watch changes live in the server's web UI, run the client with
`RAGNAROK_SESSION_ID=default` (share the UI session — but on the URL setup that
env lives on the *server's* MCP process, so set it before `serve`) and open
`http://<SERVER-IP>:8000`; otherwise the agent uses the isolated `bifrost` session.

### Mjolnir note

`backend/mcp/` is subtree-vendored into Mjolnir (the serve wrapper) on the next
pull but isn't needed there — exclude it from Mjolnir's build (or leave it
unused; it imports nothing from `backend.app`, so it's inert without an explicit
launch).
