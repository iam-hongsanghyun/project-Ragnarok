# What the MCP tools reach

An audit of 2026-12-22 on branch `claude/mcp-groups-c9ca15`, on top of `d3b8c0d6`. It compares three lists with the tools: the API routes, the actions and settings on the screen, and the feature folders of [module-map.md](module-map.md). A gap is something a person can do or see in the app that Claude could not do or see through MCP, including a tool without an option the screen has.

The tool list and its routing are in [bifrost-agent.md](bifrost-agent.md). `backend/tests/test_mcp_coverage.py` checks on every run that each API route is reached by a tool or excluded with a reason.

Result: 259 tools before the audit, 280 now. Every existing tool and parameter name stays.

## 1. Gaps closed

"New" is a new tool; everything else is an option added to an existing one.

### Physical risk, screening and siting

| Feature | What was missing | Now |
|---|---|---|
| Physical risk: asset table | Add, change and remove assets of the portfolio | New `physical_risk_edit_assets` |
| Physical risk: scenario | Transition scenario, anchor years, discount rate | `physical_risk_set_scenario(transition, anchor_years, discount_rate)` |
| Physical risk: runs | Peril, discount rate and the input-output table of a run | `physical_risk_run(peril, discount_rate, mriot_type, mriot_year)` |
| Physical risk: transition and finance | Scenario, discount rate, transition cost | `physical_risk_transition(scenario, discount_rate)`, `physical_risk_finance(transition_cost)` |
| Screening: data sets | Upload and check from files on disk (series, sites, regions) | `upload_siting_dataset` and `validate_siting_dataset` (`series_path`, `sites_path`, `geojson_path`) |
| Screening: correlation | Standardised anomalies | `anomaly_standardise` |
| Siting: add the candidates shown | A scan returned no fragment, so adding it meant scanning again | `siting_scan(include_fragment)`, then `merge_fragment` |

### Results, studies and plug-ins

| Feature | What was missing | Now |
|---|---|---|
| Analytics of a run | Only the whole answer, too large for a big run | `get_analytics(fields, max_rows)` |
| Pivot table | Rows, columns and values of a stored run | New `get_run_pivot` (`POST /api/runs/{name}/pivot`) |
| Chart card: part of a run | Window and time step | `get_metric_options(start, timeframe)` |
| Procurement | Prices and load shape from a stored run, load growth | `optimize_procurement(run_name, load_shape_from_run, growth_pct)` |
| Value of flexible demand | Buyer's bill without and with flexibility by price and form of purchase, value to the system | `value_flexible_demand`, `set_run_settings(flexDemandFixed)` |
| Plug-in analysis | Only the working model | `run_plugin_analysis(run_name)` |
| Browser plug-ins | They lived in one browser only | Saved in the project; new `list_frontend_plugins`, `install_frontend_plugin`, `uninstall_frontend_plugin` (`/api/session/frontend-plugins`). The person allows new code once in the browser before it runs |

### Runs and scenarios

| Feature | What was missing | Now |
|---|---|---|
| Run controls | Read what the screen shows and the next run uses | New `get_run_controls` |
| Scenarios: load into the controls | Making a scenario active did not load it | `set_active_scenario(load)` |
| Scenarios: save the current controls | Only from values typed again | `save_scenario(from_current)` |
| Scenarios: compare | Table of differences | New `compare_scenarios` |
| Carbon-price schedule library | Save and delete | New `set_carbon_schedule`, `delete_carbon_schedule` |
| Queue: stage without starting | Every submit started at once | `staged` on `submit_solve`, `submit_scenario`, `submit_scenarios`, `submit_chain` |
| Queue and History: restore with settings | Only the model came back | `load_queue_item(restore_controls)`, `promote_run(restore_controls)` |
| Validate and export LP of a scenario | Only by copying the scenario | `validate_model(scenario_id, …)`, `export_lp(scenario_id)` |

### Model

| Feature | What was missing | Now |
|---|---|---|
| Tables: columns | Add, rename and delete a column, static and time-series | New `edit_columns` |
| Tables: clear a sheet | Only by listing every row number | New `clear_sheet` |
| Tables: filter | Rows that match, chosen columns | `get_sheet_page(where, columns)`, with row numbers for `edit_sheet` |
| Tables: import a CSV profile | Only by sending each value | New `import_series_file` (merge or replace) |
| Tables: start a time-series sheet | One row per snapshot, one column per component | New `seed_series_sheet` |
| Forge: round | Round, ceil, floor | New `round_values` |
| Build: snapshots | Start, step and count, and the weights | `set_snapshots(start, step_hours, count, weight_hours)` |
| Build: line and transformer types | The list to choose from | New `list_standard_types` |
| Forge: preview of a transform | The preview repeated the arguments | Counts before and after: `cluster_network`, `cluster_network_hac`, `temporal_cluster`, `slice_model`, `merge_models`, `adjust_carrier_capacity`, `sample_workbook`, `relax_maintenance` |
| Composites: discount rate | The tool used the technology default, the form the project's rate | `add_plant` and `place_composite` use the project's rate |
| Composites: derived values | Part-load line, start costs, dam values | `derived` in `add_plant` and `edit_plant` |
| Piecewise curve on several components | One call per component | `names` on `set_piecewise_curve`, `clear_piecewise_curve` |

### Imports, files and settings

| Feature | What was missing | Now |
|---|---|---|
| Data: look before adding | A fetch always wrote | `preview_only` on `import_dataset`, `one_click_model`, `build_starter_pack` |
| Data: add to the workbook | One-click and starter pack always replaced the model | `replace=false` on both |
| Open a project | Its run settings and the stored run were dropped | `import_project` loads the run controls and returns `run`, `runWindow`, `costBasisMigration` |
| Import a solved network | The stored run was not named | `import_network` returns `run` |
| Import an empty file | It replaced the model with nothing | Refused by `import_project`, `import_network`, `import_pypsa_native` |
| Export | The rate in the file was 5 % when none was given | `export_model` uses the project's rate |
| Large files | The call ended after 120 s | File transfers and country fetches wait until done |
| Settings: back to default or blank | Not possible | `set_run_settings(reset)`: the stated default, or blank where there is none |
| Settings: run modes | Pathway, stochastic, reserve, storage and security blocks were not checked when written | The same blocks in `set_run_settings(values)`, checked with the rules of the run |
| App state | Only all keys at once | `get_app_state(keys, prefix, names_only)` |

### Descriptions corrected

They led to a refused or wrong call: country codes are ISO-3 (`KOR`, not `KR`) in `import_dataset` and `pypsa_earth_build`; the key names in `set_import_secret`; the source of a fragment in `merge_fragment`; row numbers in `edit_sheet`; the fields of `edit` in `forge_query`; `components_to_skip` in `merge_models` takes component classes; a `capital_cost` curve is not annuitised; what `clear_session` deletes; the settings and file types of `set_run_settings`, `get_app_state`, `import_result`, `list_plugins`, `list_sessions`, `get_world_state`, `get_master_meta`, `derive_series`, `set_carbon_price`, `save_scenario` and `submit_solve`.

## 2. Gaps that need a route

None left. The five that were listed here are built and are now in section 1.

## 3. Faults found on the way

All six are fixed, each with a test (the text in the curve editor without one).

| Where | Now |
|---|---|
| `POST /api/queue` with `dryRun` | The run is built and checked, not solved or queued: `status: "checked"` with what was built, or 400 with the reason |
| `POST /api/optimise/export-lp` | What is not stated comes from the project's settings, and the file has every constraint of the run |
| Saving a model that is another project | The run window of the previous model is dropped and the whole model is solved; a window that fits its own model stays |
| Imports by an agent | Dates written as text are read with the setting `dateFormat`: whole models, fragments, plug-ins, the master and CSV series |
| `/api/validate`, `check_model` | Every row that names a missing bus (an error) or carrier (a warning) is reported |
| `PiecewiseCurveEditor.tsx` | The text says that a `capital_cost` curve is taken as written |

## 4. No gap

The routes in `EXCLUDED` of `test_mcp_coverage.py` were judged again. One was removed: `POST /api/session/model/static` is now used.

| Feature or route | Reason |
|---|---|
| `POST /api/data-folder/pick` | Opens a folder window on the person's screen; `open_data_folder` takes the path |
| `GET /api/events` | A stream for open browsers; `get_queue` answers the same question |
| `/api/exports` (three routes) | Background export for the browser; `export_run` writes the same file |
| `GET /api/import/boundaries/countries.geojson` | Country outlines for the map; `list_import_countries` has the countries |
| `GET /api/optimise/export-lp/file` | Download of a file whose path `export_lp` returns |
| `GET /api/runs/{name}` | The whole run at once; the result tools read it in parts |
| `DELETE /api/session/journal` | The record of what an agent changed; it must not erase it |
| `DELETE /api/log` | The person's log view |
| `POST /api/session/migration/ack` | The person confirms having read a notice; `get_world_state` shows it |
| API keys | `set_import_secret` stores a key the user gave; no tool shows a stored key |
| Navigation, folded panels, card layout, chart image export | Display only; the stored layout is readable with `get_app_state` |
| Import conversion options, paging of screening results | The screen has them neither |
| Delete or rename a session | The app has neither a button nor a route |
| Delete or export many runs | One call per run |
| Redo | The app has undo only |
| Training: the course text | The user does not need it |

## 5. Checked on a running backend

- `physical_risk_run` (physical, cost-benefit with own measures, uncertainty, supply-chain) and `physical_risk_finance(transition_cost)` with the real CLIMADA worker, one site in Korea, tropical cyclone.
- `run_plugin_analysis(run_name)` and `run_plugin_transform` with an installed backend plug-in.
- `merge_models` with two models that do not overlap: preview and merge.
- `import_dataset` (preview only, and written) and `one_click_model(replace=false)` with live data for Luxembourg.
- An answer that takes 150 s, for the workbook, project file, upload and data import calls: no timeout.
- A storage that is really full, in the browser, with a new plug-in and changed settings: nothing is lost.

- `build_starter_pack` for Korea with live data. KPG193 is read at a fixed commit, because the source replaced v1.5 with other data (v2.0.0) under other names.
