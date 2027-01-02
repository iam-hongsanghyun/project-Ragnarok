# What the MCP tools reach

Audit of 2026-12-23. Everything a person can set, run, read or undo in Ragnarok was listed from the code (routes, run settings and options, input sheets, screen actions, studies, result cards) and compared with the MCP tools. A gap is something the screen can do and an agent cannot, or a tool text that leads to a wrong call.

366 tools reach 349 of 360 API operations; the other 11 have a reason (section 4). 277 tools were called for real on a separate server with small models. The market simulation came after that count.

The tool list is in [bifrost-agent.md](bifrost-agent.md). An agent finds its way with `tool_catalogue`: areas, recipes, and with `area='sheets'` every `RAGNAROK_` sheet and the tools for it.

These tests fail when something new has no tool and no stated reason:

| New | Test |
|---|---|
| API route | `test_mcp_coverage.py` (`EXCLUDED`) |
| Run option, module, study | `test_mcp_coverage.py` |
| Run setting or run-mode block | `test_mcp_settings_reach.py` |
| `RAGNAROK_` sheet | `test_mcp_catalogue.py` (`catalogue.SHEETS`) |

A new button that works only in the browser is not seen by a test.

## 1. Features and tools

"Called" counts tools that gave a real result. Writes were previewed first, then confirmed.

¹ Preview only: the real call fetches a lot of data. ² Called, answered with the reason why it cannot run here. ³ Not called.

### Model

| Feature | Screen | Routes start with | Tools | Called |
|---|---|---|---|---|
| Components, lines, maintenance columns | Model: Build, Editor | `/api/config`, `/api/session` | `list_components`, `describe_component`, `list_standard_types`, `edit_sheet`, `add_bus`, `add_generator`, `add_load`, `add_line`, `add_storage`, `add_component`, `set_component`, `remove_component`, `merge_fragment`, `set_maintenance` | all 14 |
| Tables: columns, clear, CSV series | Model: Editor; Tools: Forge (Round) | `/api/forge/round`, `/api/session` | `edit_columns`, `clear_sheet`, `round_values`, `import_series_file`, `seed_series_sheet` | all 5 |
| Loaded model, sheets, sessions | Model: Editor; Settings: Sessions | `/api/session`, `/api/sessions` | `get_world_state`, `get_sheet_page`, `derive_series`, `list_sessions`, `transform_series`, `clear_session`, `get_sheet_stats`, `get_series_window`, `get_distinct_values` | all 9 |
| Checks of the model | Results: Analytics (Validation); Model: Check | `/api/analysis/consistency`, `/api/analysis/network`, `/api/forge/clean-placeholder-bounds`, `/api/forge/fill-discount-rate`, `/api/model-check`, `/api/scenarios/resolve`, `/api/validate` | `validate_model`, `check_model`, `fill_discount_rate`, `clean_placeholder_bounds`, `consistency_check`, `network_analysis` | all 6 |
| Forge: change values, cluster, slice, merge, conversions | Tools: Forge; Network: Reduction; Model: Build | `/api/build/conversion`, `/api/build/conversions`, `/api/forge/adjust`, `/api/forge/query`, `/api/forge/snap`, `/api/session`, `/api/transform/cluster`, `/api/transform/merge`, `/api/transform/scale-carrier-capacity`, `/api/transform/seasonal-rating`, `/api/transform/slice`, `/api/transform/temporal` | `cluster_network`, `adjust_carrier_capacity`, `forge_query`, `list_conversions`, `snap_to_buses`, `adjust_values`, `revert_adjustments`, `add_conversion`, `apply_seasonal_rating`, `temporal_cluster`, `slice_model`, `merge_models`, `cluster_network_hac` | all 13 |
| Snapshots, time units, sampling | Model: Build, Time; Structure: Horizon | `/api/model/make-noncyclic`, `/api/model/relax-maintenance`, `/api/model/set-weightings-from-spacing`, `/api/session`, `/api/time-units`, `/api/time-units/preview`, `/api/time-units/set`, `/api/transform/sample` | `retarget_snapshots`, `set_snapshots`, `get_time_units`, `preview_time_units`, `set_time_units`, `set_weightings_from_spacing`, `sample_workbook`, `make_noncyclic_for_rolling`, `relax_maintenance` | all 9 |
| Demand forecast | Demand: Forecast | `/api/session` | `forecast_demand`, `driver_forecast`, `ev_reshape_demand` | all 3 |
| Piecewise and quadratic costs | Model: Editor | `/api/forge/adjust`, `/api/piecewise/catalog`, `/api/piecewise/check`, `/api/piecewise/options`, `/api/piecewise/quadratic-fit`, `/api/session` | `describe_piecewise`, `get_piecewise_curve`, `set_piecewise_curve`, `clear_piecewise_curve`, `check_piecewise_options` | all 5 |
| Composite plants; six of the tools take an optional `part` | Generation: Plants; Storage: Plants; Demand: Power-to-X | `/api/build/composite`, `/api/build/plant`, `/api/build/plants`, `/api/session` | `list_plant_types`, `list_plants`, `add_plant`, `edit_plant`, `remove_plant`, `get_plant_results`, `place_composite`, `detach_composite`, `list_composite_templates`, `save_composite_template`, `delete_composite_template`, `sync_composites` | all 12 |
| Power-to-X, RFNBO | Demand: Power-to-X | `/api/p2x/chain`, `/api/p2x/results`, `/api/p2x/rfnbo` | `preview_p2x_chain`, `get_p2x_results`, `build_p2x_chain`, `get_p2x_chain_defaults`, `get_rfnbo_config`, `set_rfnbo_config`, `check_rfnbo` | all 7 |
| Master model | Tools: Master model | `/api/session` | `get_master_meta`, `derive_from_master`, `import_master`, `clear_master` | all 4 |
| Data import, PyPSA-Earth, demand database | Tools: Data; Renewables: Siting (weather profiles) | `/api/demand-db/coverage`, `/api/demand-db/slice`, `/api/import/countries`, `/api/import/databases`, `/api/import/health`, `/api/import/location-model`, `/api/import/provenance`, `/api/import/run`, `/api/import/sources`, `/api/import/starter-packs`, `/api/pypsa-earth/available`, `/api/pypsa-earth/build`, `/api/pypsa-earth/builds`, `/api/pypsa-earth/configure`, `/api/session`, `/api/transform/hydro-inflow`, `/api/transform/renewable-profiles` | `list_importers`, `source_health`, `attach_renewable_profiles`, `attach_hydro_inflow`, `import_dataset`¹, `one_click_model`¹, `build_starter_pack`¹, `list_import_databases`, `list_starter_packs`, `list_import_countries`, `get_import_provenance`, `pypsa_earth_status`, `pypsa_earth_configure`, `pypsa_earth_build`¹, `pypsa_earth_build_status`², `pypsa_earth_stop`², `pypsa_earth_apply`², `list_demand_db`, `get_demand_db_slice`², `import_demand_db`¹ | 11 of 20 |
| Open, save, examples, template | Model: Files | `/api/examples`, `/api/examples/{example_id}`, `/api/export/project`, `/api/export/workbook`, `/api/import/project`, `/api/project-file`, `/api/project-file/build`, `/api/project-file/guide`, `/api/project-file/template`, `/api/session` | `export_model`, `import_project`, `describe_project_file`, `build_project_file`, `export_project_file`, `get_project_template`, `export_workbook`, `list_examples`, `load_example` | all 9 |
| PyPSA, MATPOWER, pandapower files | Model: Files | `/api/import/pypsa-io`, `/api/session` | `import_network`, `import_pypsa_native`, `export_pypsa_native`, `pypsa_io_capabilities` | all 4 |

### Policy and demand modules

| Feature | Screen | Routes start with | Tools | Called |
|---|---|---|---|---|
| Carbon price and schedules | Policy: Carbon | `/api/carbon-price/preview`, `/api/scenarios/carbon-schedules`, `/api/scenarios/{scenario_id}`, `/api/session` | `get_carbon_price`, `set_carbon_price`, `set_carbon_schedule`, `delete_carbon_schedule` | all 4 |
| Yearly budgets | Policy: Limits | `/api/annual-budgets`, `/api/annual-budgets/apply`, `/api/annual-budgets/preview`, `/api/annual-budgets/set`, `/api/runs/{name}` | `get_annual_budgets`, `set_annual_budget`, `apply_annual_budgets` | all 3 |
| Constraint text, growth limits | Policy: Constraints; growth limits in Expansion of each part | `/api/forge/query`, `/api/scenarios/dsl`, `/api/session` | `set_custom_dsl`, `set_carrier_growth_limit` | all 2 |
| Switches by group of units | Policy: Constraints (Control Panel) | `/api/control-panel`, `/api/control-panel/preview`, `/api/control-panel/set`, `/api/control-panel/values` | `get_control_switches`, `preview_control_switches`, `get_column_values`, `set_control_switches` | all 4 |
| Demand response, flexible demand F1-F6 | Demand: Flexible demand | `/api/demand-response/apply`, `/api/demand-response/preview`, `/api/flex-demand`, `/api/flex-demand/preview`, `/api/flex-demand/remove`, `/api/flex-demand/set` | `get_demand_response`, `apply_demand_response`, `list_flex_demand`, `set_flex_demand`, `remove_flex_demand`, `preview_flex_demand` | all 6 |
| EV fleets | Demand: EV | `/api/ev-fleet/apply`, `/api/ev-fleet/defaults`, `/api/ev-fleet/preview`, `/api/session` | `get_ev_fleets`, `apply_ev_fleets` | all 2 |
| SOx, NOx, dust, abatement | Policy: Carbon (SOx, NOx and dust) | `/api/pollutants`, `/api/pollutants/preview`, `/api/pollutants/set` | `get_pollutants`, `set_pollutants` | all 2 |
| Fuel prices, contracts, O&M | Market: Fuel; Policy: Carbon | `/api/fuel-costs/contracts`, `/api/fuel-costs/inputs`, `/api/fuel-costs/preview`, `/api/fuel-costs/price`, `/api/fuel-costs/scenario-price`, `/api/fuel-costs/vom` | `get_fuel_costs`, `get_fuel_inputs`, `set_fuel_price`, `set_vom`, `set_fuel_price_scenario`, `get_fuel_contracts`, `set_fuel_contracts` | all 7 |

### Run

| Feature | Screen | Routes start with | Tools | Called |
|---|---|---|---|---|
| Every run setting, app state, API keys | the function of each setting; Settings | `/api/config/reload`, `/api/import/secrets`, `/api/session` | `get_run_settings`, `set_run_settings`, `get_app_state`, `set_app_state`, `reload_config`, `list_import_secrets`, `set_import_secret`, `delete_import_secret` | all 8 |
| Run controls as the screen shows them | the function of each setting | `/api/session` | `get_run_controls` | all 1 |
| The register of the modules: every function and what it takes in | not on the screen yet | `/api/module-register` | `get_module_register` | all 1 |
| What a run can solve, and why not | Run (the run box) | `/api/session/run-choices` | `list_run_choices` | all 1 |
| Run options, solver options, LP file | Run: Queue (Solver) | `/api/config`, `/api/optimise/export-lp`, `/api/optimise/options`, `/api/run-options`, `/api/scenarios/resolve` | `describe_run_options`, `describe_optimise_options`, `export_lp` | all 3 |
| Queue | Run: Queue | `/api/queue`, `/api/queue/concurrency`, `/api/queue/{item_id}`, `/api/runs`, `/api/runs/{name}`, `/api/session` | `get_queue`, `submit_solve`, `cancel_solve`, `rerun_queue_item`, `delete_queue_item`, `set_queue_concurrency`, `load_queue_item` | all 7 |
| Scenarios | Run: Scenarios | `/api/queue`, `/api/runs`, `/api/runs/{name}`, `/api/scenarios`, `/api/scenarios/carbon-schedules`, `/api/scenarios/dsl`, `/api/scenarios/resolve`, `/api/scenarios/{scenario_id}`, `/api/session`, `/api/validate` | `list_scenarios`, `describe_scenario`, `submit_scenario`, `submit_scenarios`, `save_scenario`, `compare_scenarios`, `set_active_scenario`, `delete_scenario` | all 8 |
| LT-PASA-MT-ST chain, maintenance, outages, inflows, water values | Structure: Stages (Chain); outages and maintenance also Network, Generation, Renewables, Storage: Outages | `/api/chain`, `/api/chain/capacities`, `/api/chain/definition`, `/api/chain/inflow-scenarios`, `/api/chain/maintenance`, `/api/chain/partial-outages`, `/api/chain/pasa-regions`, `/api/chain/paths`, `/api/chain/plan`, `/api/chain/preview`, `/api/chain/runs`, `/api/chain/settings`, `/api/chain/water-values`, `/api/outages`, `/api/queue`, `/api/runs`, `/api/runs/{name}` | `get_chain_paths`, `set_chain_path`, `delete_chain_path`, `set_chain_settings`, `build_chain_paths`, `get_built_chain_paths`, `apply_chain_paths`, `get_chain_definition`, `set_chain_definition`, `preview_chain`, `submit_chain`, `list_chain_runs`, `get_chain_run`, `rerun_chain_st`, `apply_chain_capacities`, `get_maintenance_plan`, `get_pasa_regions`, `place_maintenance`, `set_maintenance_schedule`, `get_partial_outages`, `set_partial_outages`, `get_outages`, `set_outages`, `get_inflow_scenarios`, `set_inflow_scenarios`, `get_water_values` | 24 of 26 |
| History | Results: History | `/api/import/result`, `/api/runs`, `/api/runs/{name}`, `/api/session` | `list_runs`, `get_run_series`, `promote_run`, `rename_run`, `delete_run`, `export_run`, `import_result`, `get_run_model_sheet` | all 8 |

### Results and studies

| Feature | Screen | Routes start with | Tools | Called |
|---|---|---|---|---|
| Results, statistics, every study | Results: Analytics | `/api/results/compare`, `/api/runs/{name}`, `/api/statistics/query` | `get_analytics`, `get_derived`, `describe_analytics`, `compare_runs`, `get_kpis`, `get_asset_details`, `get_statistics`, `compare_run_statistics`, `get_metric_options`, `get_run_pivot`, `get_period_results`, `get_run_analysis`, `get_run_totals`, `describe_studies`, `get_study_result` | all 15 |
| Market simulation: check, settings, runs, tables, statements | Structure: Stages (Actor market) | `/api/market/check`, `/api/market/runs`, `/api/market/runs/{run}`, `/api/market/settings` | `check_market_inputs`, `get_market_settings`, `set_market_settings`, `start_market_run`, `list_market_runs`, `get_market_run`, `stop_market_run`, `continue_market_run`, `delete_market_run`, `get_market_table`, `get_market_state`, `get_market_statement`, `get_market_ledger` | 9: start, follow, stop, continue, tables, statements |
| Market simulation: rules of the market and of each company | Market: Rules, Companies | `/api/market/rules`, `/api/market/rules/companies`, `/api/market/rules/plan` | `list_market_rules`, `set_market_rule`, `list_company_rules`, `set_company_rule`, `set_company_rule_values` | not called on a server; tested with a stand-in client |
| Market simulation: policy sets | Policy: Support | `/api/market/policies`, `/api/market/policies/plan`, `/api/market/policies/options`, `/api/market/runs/{run}/table` | `list_policy_sets`, `set_policy_values`, `switch_policy_instrument`, `move_policy_instrument`, `change_policy_set`, `set_policy_rules`, `order_policies`, `set_policy_pair`, `set_policy_limit`, `list_policy_options`, `get_policy_results` | not called on a server; tested with a stand-in client |
| Economic retirement: units of generation, renewables and storage | Generation, Renewables, Storage: Retirement | `/api/retirement/units` | `list_retirement_units` | not called on a server; tested with a stand-in client |
| Room for expansion, by part | Generation, Renewables, Storage, Network: Expansion | `/api/expansion/room` | `list_expansion_room` | not called on a server; tested with a stand-in client |
| Market simulation: limits on new capacity | Generation, Renewables, Storage: Expansion | `/api/market/capacity-limits`, `/api/market/capacity-limits/plan` | `get_capacity_limits`, `set_capacity_limit` | not called on a server; tested with a stand-in client |
| Market simulation: contracts, partners for PPAs, RPS | Market: Contracts | `/api/market/contracts`, `/api/market/contracts/plan`, `/api/market/contracts/partners` | `list_market_contracts`, `set_market_contract`, `remove_market_contract`, `find_ppa_partners`, `add_ppa_contracts` | not called on a server; tested with a stand-in client |
| Market simulation: grid finance, tariffs that follow cost, refunds | Market: Contracts | `/api/market/tariffs`, `/api/market/tariffs/plan` | `list_market_tariffs`, `set_market_tariff`, `remove_market_tariff` | not called on a server; tested with a stand-in client |
| Market simulation: the offers of a day as a game | Structure: Stages (Actor market) | `/api/market/games`, `/api/market/games/{game}` | `check_market_game`, `set_market_game_settings`, `start_market_game`, `get_market_game`, `stop_market_game`, `continue_market_game`, `delete_market_game` | not called on a server; tested with a stand-in client |
| Auction inputs (offers, blocks, limits, reserves) | Market: Rules | `/api/market/auction-inputs` | `get_auction_inputs`, `set_auction_inputs` | all 2 |
| Procurement of a site: site, heat, offers, tariffs, targets, programs, risk, scenarios, series, check, result, cases side by side, price loop with the grid | Market: Procurement | `/api/procurement/tables`, `/api/procurement/site`, `/api/procurement/heat`, `/api/procurement/rows`, `/api/procurement/series`, `/api/procurement/compare`, `/api/procurement/loop` | `get_procurement`, `make_procurement_site`, `add_procurement_heat`, `set_procurement_rows`, `set_procurement_series`, `compare_procurement_cases`, `set_procurement_loop`, `get_procurement_loop`; `run_flow`, `submit_solve`; `get_study_result(study='procurement')`, `get_report(perspective='procurement')` | all 8 |
| Flow: modules and their cases | Run: Flow | `/api/flow/modules`, `/api/flow/cases/add`, `/api/flow/cases/change`, `/api/flow/cases/compare`, `/api/flow/cases/delete`, `/api/flow/cases/apply` | `list_flow_modules`, `add_flow_module`, `add_flow_case`, `change_flow_case`, `compare_flow_cases`, `delete_flow_case`, `apply_flow_case` | all 7 |
| Value of flexible demand | Demand: Flexible demand | `/api/procurement/flexibility`, `/api/runs/{name}` | `value_flexible_demand` | all 1 |
| Market simulation: finance of candidate projects, policies side by side | Structure: Stages (Actor market) | `/api/market/project-finance`, `/api/market/project-finance/compare`, `/api/market/project-finance/formulas` | `get_project_finance`, `compare_project_policies`, `get_finance_formulas` | all 3 |
| Market simulation: one day of dispatch and its price | Structure: Stages (Actor market) | `/api/market/dispatch` | `try_market_day` | all 1 |
| Market simulation: price expected from costs, without a daily market | Structure: Stages (Actor market) | `/api/market/price-outlook` | `get_price_outlook` | not called on a server; tested with the example |
| Market simulation: optimisation in the place of the actors, three ways and any runs side by side | Structure: Stages (Actor market) | `/api/market/baseline/decide`, `/api/market/baseline/compare`, `/api/market/baseline/side-by-side` | `decide_market_baseline`, `compare_market_ways`, `compare_market_runs` | all 2 |
| Companies | Analysis: Company | `/api/runs/{name}` | `compare_companies` | all 1 |
| Reports | Results: Reporting | `/api/reports/perspectives`, `/api/reports/{run_name}` | `list_report_perspectives`, `get_report` | all 2 |

### Risk and sites

| Feature | Screen | Routes start with | Tools | Called |
|---|---|---|---|---|
| Physical climate risk | Analysis: Climate risk | `/api/physical-risk/libraries`, `/api/physical-risk/seed-from-model`, `/api/physical-risk/session` | `physical_risk_libraries`, `physical_risk_seed`, `physical_risk_get_portfolio`, `physical_risk_set_scenario`, `physical_risk_edit_assets`, `physical_risk_run`², `physical_risk_get_run`², `physical_risk_transition`, `physical_risk_finance`², `physical_risk_report` | 7 of 10 |
| Renewable potential to plants | Renewables: Siting | `/api/siting/potentials`, `/api/siting/potentials/{id}`, `/api/siting/potentials/{id}/plan`, `/api/siting/potentials/{id}/files`, `/api/siting/potentials/{id}/availability`, `/api/siting/potentials/from-screening`, `/api/siting/weather`, `/api/siting/preview`, `/api/siting/apply`, `/api/siting/remove` | `list_siting_potentials`, `get_siting_potential`, `upload_siting_potential`, `add_siting_files`, `set_siting_availability`, `fill_siting_availability`, `set_siting_plan`, `preview_siting_potential`, `apply_siting_potential`, `remove_siting_plants`, `delete_siting_potential`, `promote_siting_sites` | all 12 |
| Screening of sites | Renewables: Siting (Screening) | `/api/screening/cluster`, `/api/screening/correlation`, `/api/screening/datasets`, `/api/screening/lagged`, `/api/screening/metrics`, `/api/screening/optimise`, `/api/screening/profiles`, `/api/screening/regions`, `/api/screening/validate` | `list_siting_datasets`, `get_siting_dataset`, `validate_siting_dataset`, `upload_siting_dataset`, `delete_siting_dataset`, `siting_correlation`, `siting_lagged_correlation`, `siting_profiles`, `siting_portfolio_metrics`, `siting_optimise_portfolio`, `siting_cluster_sites`, `siting_region_series`, `siting_region_structure`, `promote_siting_sites` | all 14 |

### App

| Feature | Screen | Routes start with | Tools | Called |
|---|---|---|---|---|
| Plug-ins, browser plug-ins, tab modules | Plugins | `/api/modules`, `/api/modules/install`, `/api/modules/install-path`, `/api/modules/{module_id}`, `/api/plugins`, `/api/plugins/install`, `/api/plugins/{plugin_id}`, `/api/runs/{name}`, `/api/session` | `list_plugins`, `list_tab_modules`, `install_tab_module`, `set_tab_module_enabled`, `remove_tab_module`, `run_plugin_analysis`, `run_plugin_transform`, `run_plugin_contribute`, `get_plugin`, `install_plugin`, `uninstall_plugin`, `list_frontend_plugins`, `install_frontend_plugin`, `uninstall_frontend_plugin`, `refresh_plugins`, `list_plugin_files`, `upload_plugin_file`, `delete_plugin_file`, `get_plugin_options`, `run_plugin_action`, `install_tab_module_zip` | all 21 |
| Log of what is applied to the model | File > Log, by part (Model, Network, Generation, Renewables, Storage, Demand, Policy) | `/api/function-log` | `get_function_log`, `remove_log_entry`, `go_back_in_log`, `take_back_typed_value`, `get_log_tree`, `get_log_point`, `go_to_log_point`, `name_log_branch` | all 8 |
| Journal, undo | Results: History (Edits) | `/api/session` | `get_journal`, `get_journal_diff`, `undo_journal_entry`, `revert_session` | all 4 |
| Servers, data folder, log | Settings: Sessions; Results: Analytics (Log) | `/api/backends`, `/api/backends/open-folder`, `/api/backends/stop`, `/api/config/build-id`, `/api/data-folder`, `/api/health`, `/api/identity`, `/api/log`, `/api/session-folders`, `/api/status` | `get_data_folder`, `open_data_folder`, `set_default_data_folder`³, `stop_backend`, `list_backends`, `get_server_info`, `get_server_log` | 6 of 7 |
| Which tool for what, list of sheets | - | - | `tool_catalogue` | all 1 |

## 2. Tools not called, or not to the end

| Tool | Reason |
|---|---|
| `one_click_model`, `build_starter_pack`, `import_dataset`, `import_demand_db` | Large downloads. Preview only; an earlier audit ran the first three with live data |
| `pypsa_earth_build`, `pypsa_earth_build_status`, `pypsa_earth_stop`, `pypsa_earth_apply` | Need an installed PyPSA-Earth and a long build. Adding a finished build is tested with a stand-in |
| `get_demand_db_slice` | The demand database is not downloaded in a new data folder |
| `physical_risk_run`, `physical_risk_get_run`, `physical_risk_finance` | Need CLIMADA, which is not installed. The run refuses with the reason. An earlier audit ran them with CLIMADA |
| `set_default_data_folder` | Writes `backend/.env` of the checkout |

## 3. Built and corrected in this audit

### New for an agent

| Feature | Now |
|---|---|
| Run modes and studies in the project settings | `set_run_settings` takes every block the screen has: sampling, ramps, demand response, contingency, power flow, MGA, outages, ELCC, convergence, prices, merchant, bids, asset swap, PPA, finance, custom constraints, carbon schedule, owner column |
| Quadratic cost from points | `set_piecewise_curve(fit='quadratic')` |
| Values that are likely wrong (sign, unit, size, sense, unknown type) | `check_model` |
| Sheets and their tools | `tool_catalogue(area='sheets')` |
| Notes on Ragnarok's own columns | `describe_component` (`notes`) |
| Constraint text as it is now | `list_scenarios` (`text`) |
| EV fleets as entered | `get_ev_fleets` (`config`) |
| Growth limit off again | `set_carrier_growth_limit(clear)` |
| Clustering: conflicting values | `cluster_network_hac(resolve_conflicts, conflict_strategy)` |
| Physical risk: another climate or year for one run | `physical_risk_run(climate, horizon_year)` |

### Faults fixed

| Fault | Now |
|---|---|
| A time series of whole numbers stopped clustering, stochastic runs and chain plans | Series are read as decimals |
| Undo of the first edit of a new sheet was not possible | It empties the sheet |
| `revert_session` did not say how far back it can go | It names the earliest version |
| `pypsa_earth_apply(replace=true)` failed | It loads the build as the model |
| A vulnerability override wiped the other fields of its class | Merged field by field |
| `physical_risk_seed`, `physical_risk_set_scenario` wrote without a preview | They preview first |
| `compare_run_statistics` read another session | It reads the agent's own |
| `add_conversion` ignored the project's discount rate | It is the default |
| A plug-in that does not load gave no reason | The reason is in the answer |
| Defaults of load shedding and objective scaling were listed wrong | As in the app: off, 2000 per MWh, on |

Tool texts were wrong or silent on: constraint text syntax, units of yearly budgets (MWh) and yearly capital costs, what a PyPSA export holds (the workbook's costs, no run settings), merchant price sources, columns of `RAGNAROK_PeriodBudgets`, and the resistance a line needs.

## 4. Only on the screen, and why

| Feature or route | Reason |
|---|---|
| Training: the course text | The user's decision |
| `POST /api/data-folder/pick` | Opens a folder window; `open_data_folder` takes the path |
| `GET /api/events` | A stream for open browsers; `get_queue` answers the same question |
| `/api/exports` (three routes) | Background export for the browser; `export_run` writes the same file |
| `GET /api/import/boundaries/countries.geojson` | Outlines for the map; `list_import_countries` has the countries |
| `GET /api/optimise/export-lp/file` | Download of a file whose path `export_lp` returns |
| `GET /api/runs/{name}` | The whole run at once; the result tools read it in parts |
| `DELETE /api/session/journal` | The record of what an agent changed; it must not erase it |
| `DELETE /api/log` | The person's log view |
| `POST /api/session/migration/ack` | The person confirms having read a notice; `get_world_state` shows it |
| Showing a stored API key | `set_import_secret` stores a key; no tool shows one |
| Sign-in of the built-in assistant | A credential of the assistant itself; it should not pass through an assistant |
| Allowing a browser plug-in to run | A safety question to the person |
| Navigation, panels, card layout, chart images | Display only; the layout is in `get_app_state` |
| "System" on a chart card | The same numbers are in `get_run_pivot` and `get_derived` |
| Cancel all jobs at once | One `cancel_solve` per job |

Neither side can redo an undone step or rename a session.
