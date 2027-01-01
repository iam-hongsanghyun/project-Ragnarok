# Project file format (SQLite)

A Ragnarok project is one SQLite file, `project.db`: the model, and every app
setting. Opening it restores the app exactly as it was saved. Each solved run is
a second file, `<run>.db`. This document is the format, and the guide for
building a project file from another tool or MCP server (§7). How the stores
behave at run time is in [backend.md](./backend.md) §11–12.

| File | Where | Role |
|---|---|---|
| `project.db` | `backend/data/session/<session_id>/project.db` | The working project (input). One per session. |
| `<run>.db` | `backend/data/runs/<run>.db` | One solved run: the input model and settings as solved, plus the results (output). |
| `project.db` | `backend/data/examples/<id>/project.db` | A bundled starter project, same format. |

`backend/data` moves to `RAGNAROK_DATA_DIR` when that variable is set.

The cases of a Flow are in the project too, as part of the Flow (`ragnarok:flow:definition`). While the popup of a case is open there are two more folders beside the project,
`session/flowcase-<id>` and `session/flowcase-<id>-start`: working copies for the pages of the module. They are not projects, are in no list, and go when the popup closes (or after a day, if the
browser was closed). Only *Save* keeps something of them, in the case.

## 1. What a project holds

| In the project | Not in the project |
|---|---|
| Every PyPSA component and time series | API keys (`ragnarok:secret:*`): never leave the browser |
| Ragnarok and module input sheets (`RAGNAROK_*`) | Caches and build markers (`ragnarok:config:*`, `ragnarok:build-id`) |
| **Every app setting** (`_app_state`, §5): Settings, each module's options, installed frontend plugins and plugin settings, the live run controls, view state | Which plugin code this browser may run (`ragnarok:fe-plugins:trusted`): a consent, which a project must not give itself |
| | Training and tour progress (`ragnarok:training:*`, `ragnarok:tour:*`): per learner, or opening a tutorial's project would roll it back |
| | Solved results: the run `.db` (§6) |
| The states each part of the model was in, with their branches (`RAGNAROK_LogTree`) | The list of edits with who made them: `backend/data/journal/<session>/journal.jsonl` |

## 2. Layout (format version 2)

```sql
CREATE TABLE _project   (k TEXT PRIMARY KEY, v TEXT NOT NULL);       -- project facts, v is JSON
CREATE TABLE _sheets    (position INTEGER NOT NULL, name TEXT PRIMARY KEY, tbl TEXT NOT NULL UNIQUE,
                         section TEXT NOT NULL, kind TEXT NOT NULL,
                         row_count INTEGER NOT NULL, columns TEXT NOT NULL);  -- the sheet catalog
CREATE TABLE _app_state (key TEXT PRIMARY KEY, value TEXT NOT NULL);  -- every app setting, verbatim
CREATE TABLE pypsa_0    (__row INTEGER PRIMARY KEY AUTOINCREMENT, d TEXT);  -- one table per sheet,
CREATE TABLE config_0   (...);                                              -- d is one row as JSON
```

**`_sheets`**: one row per sheet, in workbook order (`position`). `tbl` is the
table holding its rows. A table not listed here is ignored.

| `section` | Sheets | Table prefix |
|---|---|---|
| `pypsa` | `snapshots`, `network`, PyPSA component lists, `<component>-<attr>` series, `<component>-<attr>-pw` | `pypsa_<i>` |
| `ragnarok` | `RAGNAROK_*` app and module sheets | `config_<i>` |
| `other` | anything else (kept, never used by the solve) | `other_<i>` |

`kind` is `series` (one row per snapshot) or `static`. `columns` is a JSON list.

Rows are JSON, not columns, because a series sheet has one column per asset:
SQLite caps a table at 2000 columns, and asset names would need quoting.

**`_project` keys** (JSON values): `format_version` (2), `filename`,
`scenarioName`, `savedAt`, `snapshotCount`, `snapshotStart`, `snapshotEnd`,
`scenarioYear`, `componentCounts`; `cost_basis_migration` (only after an old
model was migrated on load); `example` (`{label, description, order}`, bundled
examples only).

**Older files.** A version-1 file (one `_kv` table and `sheet_<i>` tables) is
reorganised in place on first read: tables move into their sections, an empty
sheet that is neither PyPSA nor Ragnarok is dropped, and the retired `controls`
value goes (run controls are in the app state now).

## 3. Sheets

Sheet names and columns follow PyPSA: a sheet is a component list, and a column
is a PyPSA attribute in PyPSA's units (MW, MWh, currency/MWh, t/MWh).

| Name | Kind | Row shape |
|---|---|---|
| `snapshots` | static (the time axis) | `{"snapshot": "2030-01-01 00:00"}`, one row per time step, in order |
| `network` | static | `{"name": …}` and network-level attributes |
| `<list>` (`buses`, `carriers`, `generators`, `loads`, `lines`, `links`, `transformers`, `stores`, `storage_units`, …) | static | One row per component: `{"name": "gas", "bus": "zone", "p_nom": 100, …}`. On `carriers`, `renewable` (`true` \| `false` \| blank = `Not classified`) classifies renewable carriers explicitly |
| `<list>-<attr>` (`generators-p_max_pu`, `loads-p_set`, …) | series | One row per snapshot: `{"snapshot": …, "<component name>": value, …}` |
| `<list>-<attr>-pw` | static | Piecewise curve breakpoints ([backend.md](./backend.md) §5.7) |
| `RAGNAROK_FuelPrices`, `RAGNAROK_CarrierOutputCap`, `RAGNAROK_FlexDemandMin`, `RAGNAROK_FlexDemandMax`, `RAGNAROK_ForecastLoad`, `RAGNAROK_ForecastAvailability`, `RAGNAROK_InflowSeries`, `RAGNAROK_LogSeries` | series | One row per snapshot |
| `RAGNAROK_LogTree`, `RAGNAROK_LogBranches`, `RAGNAROK_LogChanges` | series | Stored as a series so that the screen does not hold them; their rows are no snapshots |
| any other `RAGNAROK_*` | static | Module or app configuration (below) |

A column that only some rows carry is still a column. A missing attribute takes
PyPSA's default.

| Sheet | Holds |
|---|---|
| `RAGNAROK_Schema` | `{"ragnarok_schema_version": 5}`. **Without it, Ragnarok treats the model as an old file and rewrites its cost columns on first open.** The builders in §7 add it. |
| `RAGNAROK_Assumptions` | Universal project assumptions table (`config_<i>`, static): `key`, `value`, `unit`, `category`, `source`, `notes`. Referenced by Flow nodes (`assumptionKey`, `assumptionBindings`, `${assumption:<key>}`, or `@assumption:<key>`) and edited in `Run → Flow → Assumptions` or via `GET`/`PATCH /api/session/sheet/RAGNAROK_Assumptions`. |
| `RAGNAROK_Scenarios` | One row per saved scenario: `id`, `label`, `active`, `notes`, `json` (its run options) |
| `RAGNAROK_Pathway`, `RAGNAROK_PathwayPeriods`, `RAGNAROK_Rolling` | Multi-period and rolling-horizon set-up |
| `RAGNAROK_CustomDSL` | Custom constraints |
| `RAGNAROK_CarbonSchedules` | Carbon price schedules |
| `RAGNAROK_PLANTS`, `RAGNAROK_StartCosts`, `RAGNAROK_P2X` | Plant registry, start costs, power-to-X chains |
| `RAGNAROK_Composites`, `RAGNAROK_CompositeTemplates` | Composite assets |
| `RAGNAROK_FuelPrices`, `RAGNAROK_FuelPriceScenarios`, `RAGNAROK_VariableOM` | Fuel prices and VOM → marginal cost at run time |
| `RAGNAROK_BuySites` | Procurement, the sites: `site`, `buses` (the first has the meter), `market_price`, `export_price` (currency/MWh: a number or a series of `RAGNAROK_BuySeries`), `price_run`, `price_bus` (the price of a stored run instead; `price_bus` alone: the bus at which a site without a line to the model draws in the price loop), `gas_bus`, `gas_market_price` (currency/MWh: a number or a series), `resampled` (`yes` when Model > Time averaged or thinned out the hours) |
| `RAGNAROK_BuyOffers` | Procurement, one row for each offer: `offer`, `site`, `energy` (`power`, `gas`), `kind` (`delivered`, `settled`, `certificate`), `seller`, `signed`, `choose_one` (group of which at most one is signed), `structure` (`fixed`, `index`, `floor`, `cap`, `collar`), `price`, `cap_price`, `margin`, `premium`, `delivery_charge` (currency/MWh), `min_mw`, `max_mw`, `lot_mw` (MW), `max_mwh` (MWh/year, of a certificate), `profile`, `take_share`, `excess_share` (0 to 1), `in_grid` (`yes`, `no`: whether the grid model makes its energy, for the price loop), `fixed_cost` (currency/MW/year), `renewable`, `start_from`, `start_to`, `price_year` (years), `term_years`, `indexation` (change a year, 0.02 = 2 %), `side` (`buy`, `sell`). Every table of Procurement but the series has `active` (`no` = the row stays and does not count) |
| `RAGNAROK_BuyTariffs` | Procurement, one row for each line of a tariff: `tariff`, `line`, `site`, `choose_one` (group of which one is taken), `energy` (`power`, `gas`), `part` (`energy` per MWh, `demand` per MW and month, `fixed` per month, `levy` a share), `months`, `days`, `hours`, `price`, `from_mwh`, `to_mwh` (MWh a month), `demand_of` (`tariff`, `meter`: the power that counts), `demand_basis` (`month`, `last_months`, `contracted`), `look_back_months`, `floor_share` (0 to 1), `earlier_peaks` (MW), `levy_on`, `from_year`, `to_year`, `price_year` (years), `change` (a year, 0.02 = 2 %) |
| `RAGNAROK_BuyTargets` | Procurement, renewable targets: `target`, `site`, `share` (0 to 1), `matching` (`year`, `month`, `hour`), `counts` (`offers`, `own`, `certificates`, `sold`), `shortfall_price` (currency/MWh), `year` |
| `RAGNAROK_BuyPrograms` | Procurement, programs that pay own equipment: `program`, `site`, `available_price` (currency/MW for each `available_per`: `hour`, `month`, `year`), `delivered_price`, `penalty` (currency/MWh), `max_mw`, `months`, `days`, `hours`, `call_hours`, `rest_hours` (h), `calls` (a series, share of the promised power), `most_calls`, `equipment` |
| `RAGNAROK_BuyRisk` | Procurement, how the risk is worked out: `risk`, `scenarios` (number to draw), `seed`, `block_hours` (h), `draws` (`price`, `all`), `price_spread`, `gas_price_spread`, `load_spread`, `volume_spread` (standard deviation as a share, 0.2 = 20 %), `cvar_level` (0 to below 1), `risk_weight` (0 to 1, one or a list), `cvar_most` (currency, one or a list) |
| `RAGNAROK_BuyScenarios` | Procurement, one row for each scenario the user states: `scenario`, `price_factor`, `price_adder`, `gas_price_factor`, `gas_price_adder` (adders in currency/MWh), `load_factor`, `volume_factor` |
| `RAGNAROK_BuySeries` | Procurement, `snapshot` and one column for each named series: prices (currency/MWh), the output of an offer (share of its MW) or the calls of a program (share of its MW); also `period` where the model has the same times in several investment periods |
| `RAGNAROK_FuelContracts` | Fuel contracts: `name`, `carrier`, `from_year`, `to_year`, `price`, `transport`, `unused_price` (currency per MWh of fuel), `quantity`, `take_or_pay` (MWh of fuel per year), `beyond` (`spot` or `none`) |
| `RAGNAROK_SimActors`, `SimRules`, `SimRuleValues`, `SimSites`, `SimDemands`, `SimShapes`, `SimMoves`, `SimProjects`, `SimFinance`, `SimContracts`, `SimTariffs`, `SimTariffRules`, `SimTariffGroups`, `SimRefunds`, `SimLines`, `SimLinePlan`, `SimGridFinance`, `SimGridAssets`, `SimDebtLimits`, `SimPpaOffers`, `SimObligations`, `SimCertificates`, `SimPolicies`, `SimPolicyRules`, `SimPolicyPairs`, `SimPolicyLimits`, `SimMarket` (each with the prefix `RAGNAROK_`) | Market simulation with companies that decide. Columns, units and keys: [market-exchange.md](market-exchange.md) §3 |
| `RAGNAROK_Sim_<state table>`, such as `RAGNAROK_Sim_state_accounts` | Market simulation: opening rows of a state table, with its columns ([market-exchange.md](market-exchange.md) §3) |
| `RAGNAROK_Sim_decisions` | Market simulation: decisions written down beforehand, by step number (`check_market_inputs(include_plan=true)` lists the numbers) |
| `RAGNAROK_SitingPotential` | What Siting added from a renewable potential: a row for each generator, project and limit, with `application`, `potential`, `fingerprint`, `way`, `sheet`, `name`, `piece`, `bus`, `carrier`, `class`, `mw`, `year`. A run reads it to hold the potential of a plant over its building years |
| `RAGNAROK_AuctionOffers` | Auction: hourly offer steps. `generator`, `price` (currency/MWh), `quantity` (MW), `from`, `to` (snapshots, blank = always), `basis` (`cost` = price is added to the cost) |
| `RAGNAROK_AuctionBlocks` | Auction: block offers. `name`, `generator`, `price` (currency/MWh), `quantity` (MW), `from`, `to`, `repeat` (`daily`), `min_accept` (0 to 1, blank = all or nothing), `parent`, `group` |
| `RAGNAROK_AuctionLimits` | Auction: limits between zones. `from_zone`, `to_zone`, `capacity`, `capacity_back` (MW, blank = the same) |
| `RAGNAROK_AuctionReserves` | Auction: reserve offers. `product` (name in `reserveConfig`), `unit` (generator or storage unit), `price` (currency per MW and hour, 0 or more), `quantity` (MW, blank = all it can hold), `from`, `to` |
| `RAGNAROK_CarrierOutputCap` | Per-snapshot output cap by carrier |
| `RAGNAROK_ForecastLoad`, `RAGNAROK_ForecastAvailability` | Day-ahead forecast: MW per load, share of capacity per generator. Used by `dayAheadConfig` |
| `RAGNAROK_InflowScenarios` | Inflows MT is solved for (chain setting `inflowScenarios`): `name` (without `:`), `probability` (a weight, blank in every row = equal), `source` (`model`, `year`, `series`), `year` (the rows of that year in `storage_units-inflow` may lie outside the time axis), `factor` (blank = 1) |
| `RAGNAROK_WaterCuts` | Future cost of stored water from SDDP, one row per cut and storage: `time`, `group`, `probability` of the group, `cut`, `cost` (currency, of everything after `time` at the levels of the row), `name`, `level` (MWh, or 1000 m3 in a cascade), `value` (currency per unit), `unit`, `period`. Used by storage plans with the method `cuts`; made by MT |
| `RAGNAROK_InflowSeries` | Inflow of the scenarios with source `series`: one column `<scenario>:<asset>` per storage unit (MW) or inflow generator of a dam (1000 m3/h) |
| `RAGNAROK_AnnualBudgets` | Annual budgets (`year_hours`: hours of the year the yearly amount is for; a number, `calendar`, or blank = 8760) |
| `RAGNAROK_FlexDemand`, `RAGNAROK_FlexDemandMin`, `RAGNAROK_FlexDemandMax` | Flexible demand resources, one row each, and their power limits by hour in MW ([flexible-demand.md](./flexible-demand.md)) |
| `RAGNAROK_Pollutants` | SOx, NOx, dust ...: `name`, `year` (holds from this year on, blank = always), `price` (currency/t), `limit` (t per year, all generators) |
| `RAGNAROK_EmissionFactors` | `pollutant`, `carrier` or `generator`, `factor` (before abatement), `unit` (`g`, `kg` or `t` followed by `/MWh_fuel` or `/MWh_electric`). No row or a blank factor: not counted |
| `RAGNAROK_Abatement` | `equipment`, `carrier` or `generator`, `pollutant`, `removal` (0-1), `variable_cost` (currency per MWh of electricity), `efficiency_loss` (0-1, part of the output) |
| `RAGNAROK_Log` | The log of what was applied to the model ([backend.md](./backend.md) `app/log`), one row per entry: `id` (number, in order of time), `function` (whose log), `kind` (`set`, `multiply`, `add`, `derive`, and those of the demand functions: `forecast`, `ev_load`, `ev_fleets`, `demand_response`, `with_peak`; `weather_profile` and `hydro_inflow` of the attached series), `sheet`, `column` (blank for a series sheet), `target` (the rows, in words), `parameters` (JSON), `time` (UTC), `actor`, `source` (the tool) |
| `RAGNAROK_LogCells` | The cells of each entry: `entry`, `name` (of the row, `#3` = third row where names repeat, and always in `snapshots`), `amount`, `dropped` (`typed`: changed afterwards outside the log; `gone`: no such row) |
| `RAGNAROK_LogOriginals` | `sheet`, `column`, `name`, `original`: the first original, which stays (blank = the cell was absent). With `at` (row of the series, from 0; 0 for a static cell) and `after` (number of the last entry then): a value typed over it. `of`: number of snapshots then, for a cell of `snapshots` |
| `RAGNAROK_LogSeries` | The first original series: `snapshot` and one column `<sheet>:<asset>` each; `<after>:<sheet>:<asset>` is a series typed over whole after that entry, `given <entry>:<sheet>:<asset>` a series that came with an entry |
| `RAGNAROK_LogTree` | The points of the log, one row each, never changed: `point` (number), `part`, `parent` (0 = the start), `branch`, `kind` (`applied`, `typed`, `taken out`, `undone`, `follows`, `rebuilt`), `text`, `time`, `actor`, `source`, `op` (first point of the same operation), `last` (number of the last entry then) |
| `RAGNAROK_LogBranches` | `branch`, `part`, `name`, `start` (the point it leaves from), `tip` (its last point), `here` (the present point of the part, on the branch it is on) |
| `RAGNAROK_LogChanges` | What each point did: `point`, `piece` (from 0), `data`: JSON, gzip, base64, in pieces that fit a cell of a workbook |
| `RAGNAROK_LogRows` | The snapshots an entry took away (a trend forecast keeps one year): `entry`, `sheet`, `at` (place, from 0), `of` (number of rows before), `row`, `original`, `typed`, `given`, `cells` (JSON). They come back when the entry is taken out |
| `RAGNAROK_TimeUnits` | Time units of time-based columns |
| `RAGNAROK_MarketRules`, `RAGNAROK_MarketParameters` | Not read. The market of the engine mago, gone since 2026-12-23; kept in an old project as sheets Ragnarok does not know |
| `RAGNAROK_PeriodBudgets` | Energy or CO2 limits over a month, a year or any range (§8) |
| `RAGNAROK_ChainPaths` | A plan that a rolling run follows: use of a limit, or level of a storage, over time (§8) |
| `RAGNAROK_MaintenanceSchedule` | Planned outages on fixed dates; every run obeys them (§8) |
| `RAGNAROK_MaintenanceRules` | Limits for placing maintenance (§8) |
| `RAGNAROK_OutageSamples` | Forced outages of a chain's ST run; written into the run, not the project (§8) |
| `RAGNAROK_RunSettings` | How the run is solved, as `setting` / `value` rows (§8). Read on open and folded into `_app_state`; never stored as a sheet |

The column contract of each module sheet lives with its module: see
[module.md](./module.md), or the MCP tools (`describe_run_options`,
`get_fuel_inputs`, …).

## 4. Where the settings come from

The browser keeps every setting as a `localStorage` key → string. Every write
to a project key is stored into `_app_state` (debounced), so the project always
holds the screen's current settings. When a project is opened, its set becomes
the browser's exactly and the page reloads once so every view reads it. A
project that carries no settings (a plain PyPSA workbook, an importer's model)
takes the current ones. Code: `frontend/…/src/app/project_settings/logic/appState.ts`.

When the browser's storage is full, a setting it refuses is used from memory and still saved in the project, and a
message says so. What is not part of a project (an API key, the permission to run a plug-in, training progress), or
cannot reach one, lasts until the page is closed; the message says that too.

## 5. `_app_state`

`key` and `value` are the browser's strings, verbatim; most values are JSON.

| Key | Holds |
|---|---|
| `project_ragnarok_settings` | Settings: solver, currency (`currencyCode`, `currencySymbol`), discount rate, load shedding, … |
| `ragnarok:session:controls` | Live run controls: window, carbon price and schedule, constraints, pathway, rolling, sampling, and the full live scenario |
| `ragnarok:fe-plugins:installed` | Installed frontend plugins, manifest and code. A project saved before this key existed keeps the browser's plugins and takes them with the next change |
| `ragnarok:fe-plugins:configs`, `ui:be-plugin-cfg:<plugin>`, `ui:be-plugin-runs:<plugin>` | Plugin settings |
| `ragnarok:market:settings` | Market simulation: `stages` (`LT`, `PASA`, `MT`, `ST`: each `off`, `optimise` or `simulate`; one not stated = `simulate`), `order` (`loop` / `once`, not stated = `loop`), `ltPlan` (of an optimised LT: `yearly` / `whole`, not stated = `whole` with `once`, else `yearly`), `timing` (by stage: `every`, `ahead` in years for LT, months for PASA and MT, days for ST, and `hours`; not stated = LT 1 year, MT 1 month, ST 1 day, the snapshots of the project), `years` (`year`, `standsFor`: the years between two LT decisions that are run; not stated = all), `fromYear`, `toYear`, `days` (`all` / `periods`), `periods` (`from`, `to` as MM-DD, `weight` in days), `seriesYear`, `policy` (one policy set) or in its place `policies` (two or more, `""` = no policy: a start makes one run for each), `seed`, `actors` (both only where LT, MT or ST is simulated). No defaults. A stage that is off has no tab, and its settings stay. The runs are not in the project: they are files in `<data>/market_runs` |
| `ui:market:policies` | Card *Policies*: the set that is shown, a set named before it has rows, the year of the decision, and what it is compared with. The sets themselves are in `RAGNAROK_SimPolicies` |
| `ui:market:contracts` | Card *Contracts, PPAs and RPS*: the year partners are looked for in. The rows themselves are in their sheets; partners that were found are not kept until they are added to the contracts |
| `ragnarok:market:game` | The offers of a day as a game: `ask`, `turn`, `order`, `gain`, `mostRounds`, `ties`, `starts`, `randomStarts`, `seed`, `roundTo`. A blank one is left to Mago. The games are files in `<data>/market_games` |
| `ui:market:tab` | Tab of the market screen that is open: `run`, `policies`, `LT`, `PASA`, `MT` or `ST` |
| `ui:market:side-by-side` | Names of the stored runs that are compared side by side |
| `ui:market:*` | Inputs of the market cards, such as `ui:market:price-outlook` (`year`, `years`) and `ui:market:capacity-limits` (`year` whose room is shown; the limits are in `RAGNAROK_SimBuildLimits`). The days of the price outlook are model data: sheet `RAGNAROK_SimOutlookDays` |
| `ui:forge:solar-carriers`, `ui:forge:wind-carriers`, `ui:forge:hydro-carriers`, `ui:forge:renew-offset` | The carriers that get a weather profile or inflow, and the UTC offset. `null` = nothing picked: the names and the longitude of the fleet suggest it. A list is the user's pick (`[]` = none) and is never replaced |
| `ragnarok:p2x:rfnbo` | RFNBO matching settings (P2X) |
| `ragnarok:data-import:*`, `ragnarok:pypsa-earth:*`, `ragnarok.screening.*`, `ui:screening:*`, `ui:forge:*`, `ui:forge-*`, `ui:procurement:*`, `ui:carbon:*`, `ui:composites:*`, `ui:physical-risk:*`, `ui:snapshot-builder:*`, `ui:pypsa-earth:*`, `ui:network-analysis:*`, `ui:input-analyser:*`, `ui:tables:*` | Each module's and tool's inputs |
| `ui:siting:*` | Siting: `ui:siting:potential` (id of the open potential) and `ui:siting:plan:<id>` (columns, sharing, plant sizes, the best mix with its totals, weights and tables by month and hour (`mix`), costs and way of each) and `ui:siting:view` (`potential` or `screening`). A plan without `mix` is one with the mix off. What was added is in the sheet `RAGNAROK_SitingPotential` |
| `ragnarok:dashboard:*`, `ui:card:*`, `ui:comparison:*`, `ui:reporting:*`, `ui:history:*`, `ui:scenario-diff:*` | Analytics layouts, chart choices, compared runs, reports |
| `ui:app:*` (`tab`, `active-run-name`, `chart-sections`, `dry-run`), other `ui:*`, `pypsa.*` | Where the screen was: open tab, shown run, panel sizes, column widths, hidden columns, map layers |

Not carried (by design, and **enforced server-side** by `app_state.FORBIDDEN_KEY_PREFIXES` in `sqlite_store.build_file`, `import_file`, `set_app_state`, `_write_app_state`, and `save_model`): API keys (`ragnarok:secret:*`) — a security boundary; caches and build markers (`ragnarok:config:*`, `ragnarok:build-id`); which plugin code a browser may run (`ragnarok:fe-plugins:trusted`); files uploaded to a plugin (a config keeps the file name, the user re-picks the file); training and tour progress (`ragnarok:training:*`, `ragnarok:tour:*`, per learner). Any forbidden key submitted via API, `RAGNAROK_AppState`, or an imported `project.db` is stripped and logged (key name only, never its value). Data the server keeps per installation — uploaded Screening datasets and Siting potentials, physical-risk portfolios, the PyPSA-Earth folder, the run History — stays on that machine; the project keeps the reference (its id).

A run refuses a field that a block of its options does not have. Four fields that older versions wrote and nothing reads are therefore dropped when a
project is opened (`app_state.OLD_NAMES`, from `_app_state` and the sheet `RAGNAROK_Scenarios`): `pathwayConfig.overridePolicy` and
`rollingConfig.stepPolicy`, `preserveTerminalState` and `selectedWindow`. Nothing else is dropped.

Outside `project.db` the same pairs travel as a `RAGNAROK_AppState` sheet
(`key`, `part`, `value`; a value longer than one Excel cell is split across
`part` 0, 1, …): in an exported workbook or package, in a run's model snapshot,
and in any model sent to the server. The server takes that sheet out and stores
it in `_app_state`, so it is never a model sheet.

## 6. Run `.db` (output)

Each solve writes `backend/data/runs/<label>_<UTC timestamp>.db`:

| Part | Holds |
|---|---|
| `_kv.meta` | The History entry: `savedAt`, `label`, `filename`, `origin`, `snapshotStart`, `snapshotEnd`, … |
| `_kv.head` | The run's `scenario` and `options` |
| `_kv.result_light` | The result without its series: `summary`, `carrierMix`, `costBreakdown`, `expansionResults`, `meritOrder`, `statistics`, study payloads, …, and `outputs.static` (`{list: {component: {attr: value}}}`) |
| `_kv.analytics` | The small bundle the Analytics view opens first |
| `_kv.model_tables` → `m_<i>` | The input model exactly as solved, including `RAGNAROK_AppState`: the settings it was solved with |
| `_kv.series_tables` → `o_<i>` | Each output series `<list>-<attr>` (`generators-p`, `buses-marginal_price`, …), one row per snapshot. `generators-r` and `storage_units-r` are the operating reserve held (MW), for the assets that held any |

```sql
SELECT json_extract(d, '$.snapshot'), json_extract(d, '$.gas')
FROM o_0 ORDER BY __row;   -- o_0 from _kv.series_tables["generators-p"]
```

## 7. Building a project file (VOID, scripts, other MCP servers)

Assemble the model as `{sheet: rows}` (§3), optionally with settings
`{key: value}` (§5; copy the keys from a project set up in the GUI with
`get_app_state`), then let Ragnarok's own writer produce the file: it stamps
`RAGNAROK_Schema`, fills the catalog and sections, and stores the settings.

**From an MCP client** (Ragnarok's MCP server):

| Step | Tool |
|---|---|
| Read this format | `describe_project_file` |
| Write a `.db` from a model, without touching the working project | `build_project_file(model, dest, app_state)` |
| Open a `.db` as the working project | `import_project(path)` |
| Save the working project as a `.db` | `export_project_file(dest)` |
| Start from the empty template | `get_project_template(dest, format)` (§9) |
| Read or change how it runs | `get_run_settings`, `set_run_settings` (§8) |
| Read or change any other setting | `get_app_state`, `set_app_state` (every key of §5) |
| Run it with its own settings | `submit_solve` with no options |

**Over HTTP:**

| Endpoint | Does |
|---|---|
| `POST /api/project-file/build` `{model, appState?, filename?, scenarioName?, example?}` | Returns the built `.db` |
| `POST /api/project-file?session_id=…` (multipart `file`) | Opens a `.db` as the session's project |
| `GET /api/project-file?session_id=…` | Downloads the session's project |
| `GET` / `PUT /api/session/app-state` | Reads / writes the settings |
| `GET /api/project-file/guide` | This document |
| `GET /api/project-file/template?format=xlsx\|db` | The template (§9) |
| `GET` / `PUT /api/session/run-settings` | Reads / writes the run settings (§8) |

**In Python** (from the repo root, `.venv-pypsa/bin/python`):

```python
from pathlib import Path
from backend.app import sqlite_store

snaps = [f"2030-01-01 {h:02d}:00" for h in range(24)]
model = {
    "snapshots": [{"snapshot": s} for s in snaps],
    "buses": [{"name": "zone", "v_nom": 380, "carrier": "AC"}],
    "carriers": [{"name": "AC"}, {"name": "gas", "co2_emissions": 0.2}, {"name": "solar"}],
    "generators": [
        {"name": "gas", "bus": "zone", "carrier": "gas", "p_nom": 100, "marginal_cost": 60},
        {"name": "solar", "bus": "zone", "carrier": "solar", "p_nom": 80},
    ],
    "generators-p_max_pu": [{"snapshot": s, "solar": max(0.0, 1 - abs(h - 12) / 6)} for h, s in enumerate(snaps)],
    "loads": [{"name": "demand", "bus": "zone"}],
    "loads-p_set": [{"snapshot": s, "demand": 70} for s in snaps],
}
sqlite_store.build_file(
    model, Path("my_model.db"),
    app_state={"project_ragnarok_settings": '{"currencyCode": "EUR", "currencySymbol": "€"}'},
    filename="my_model",
)
```

**Opening it in the app:** Model → **Import Project** takes the `.db`; **Save
Project File** writes one. A folder `backend/data/examples/<id>/` holding a
`project.db` with an `example` key in `_project` appears in the examples list.

## 8. Run settings and period limits

**`RAGNAROK_RunSettings`**: one row per setting (`setting`, `value`; `unit` and `description` are for people and
ignored on read). A blank value keeps the app default. Opening a file applies the sheet on top of the project's
settings; an exported workbook writes it back, so an edited workbook round-trips. The same table is
`GET`/`PUT /api/session/run-settings` and the MCP tools `get_run_settings` / `set_run_settings`. In `PUT`, a `null`
value leaves a setting as it is; `reset` lists settings to put back to their default, or to blank where they have none.

| Setting | Unit | Meaning |
|---|---|---|
| `backend` | pypsa | The engine. An old project can still say `mago`: it opens as it is, and a run is refused until this is set to `pypsa` |
| `windowStart`, `windowEnd` | snapshot label | The snapshots the run solves (inclusive); blank = all |
| `carbonPrice` | currency/tCO2 | Carbon price |
| `discountRate` | fraction | Annualises overnight cost |
| `loadShedding`, `loadSheddingCost` | true/false, currency/MWh | Unserved load and its value |
| `runChoice` (option of one run, not stored) | `{"solve": name, "with": [names]}` | What the run solves, by the names of `GET /api/session/run-choices`. It switches the options of the other rows off and its own on. A switch stated against it, an unknown name, or more than one thing to solve is a 400. Without it the switches decide, and two things to solve switched on are a 400 as well. The queue and History keep `solved` = `{id, label, with}` |
| `forceLp`, `dryRun` | true/false | LP relaxation of unit commitment; build and check without solving: `POST /api/queue` then queues nothing and answers `status: "checked"` with what was built, or 400 with the reason the run would fail |
| `rolling`, `rollingWindowHours`, `rollingOverlapHours`, `rollingTerminalSoc` | true/false, h, h, true/false | Rolling horizon. With `rolling` on the window and the overlap (0 = none) are needed: there is no default |
| `solverName` | highs, tz-highs or another installed solver | Solver |
| `crossover` | on/off/auto | Crossover after an interior-point solve (Run → Queue → Solver) |
| `fixedLimitsAsBounds` | true/false | Limits of fixed capacity as variable bounds, less solver memory (Run → Queue → Solver) |
| `transmissionLosses`, `linearizedUnitCommitment`, `committableBigM`, `cycleBasisMethod`, `computeInfeasibilities`, `twoStage` | true/false; MW; bfs-refined/paton | Run → Queue → Solver → Advanced |
| `flexDemandFixed` | true/false | Run → Queue → Solver → Advanced: flexible demand uses no flexibility, the system to compare with |
| `adequacyReadout` | true/false, starts true | Run → Queue → Solver → Advanced: the LOLE / EENS readout of every run |
| `riskPreference`, `iterativeExpansion`, `cofiringConfig`, `piecewiseOptions` | JSON | CVaR, iterative expansion, co-firing limits, piecewise formulation; `{}` / `[]` = off |
| `pathwayConfig`, `stochasticConfig`, `reserveConfig`, `dayAheadConfig`, `retirementConfig`, `capacityMarketConfig`, `procurementConfig`, `marketSimConfig`, `essConfig`, `securityConstrainedConfig` | JSON | The run modes pathway, stochastic, reserve (with the list `products` of further reserve products, when there are any, and `includeFlexDemand`, `flexDemandNames` for reserve from flexible demand), day-ahead with real time, economic retirement, capacity market, procurement (the run solves the sites of the buyer), storage business case and N-1. The stated fields are written over the stored ones, `{}` = off. Checked against the model when written through `PUT /api/session/run-settings`, as a run checks them (also `rolling`). What the screen saves and a project that is opened are never refused or changed: `GET /api/session/run-settings/problems` states what a run would refuse and why; the screen says it when a dry run or a run is started and in the run box, and on no page before that; `get_world_state` has it as `settingProblems`, `check_model` as a finding. An exported workbook does not write these rows: the blocks travel in `RAGNAROK_AppState` |
| `queuePollSeconds` | s | Queue screen refresh |
| `solverType`, `solverThreads`, `solveAcceptance`, `objectiveAutoScale` | auto/simplex/ipm/pdlp/hipo, threads, lenient/strict, true/false | Solver |
| `limitSitingCandidates`, `limitEssSteps`, `limitBidSteps`, `limitFinanceYears`, `limitCompareRuns`, `limitDemandYears`, `limitDatasetSites`, `limitMatrixSites`, `limitStructureSites`, `limitLagHours`, `limitMatrixBranches`, `limitMgaCarriers`, `limitResultRows`, `limitStatisticsTimes`, `limitChartSeries`, `limitUploadMb`, `limitRunFileMb`, `limitJournalEntries`, `limitJournalMb`, `limitUndoSteps` | whole number | Settings → Limits; blank = no limit, 0 clears one |
| `thresholdSupplyGapShare`, `thresholdSupplyGapMw`, `thresholdSocPenaltyFactor`, `thresholdSocPenaltyShedShare`, `thresholdSocPenaltyNoCost`, `thresholdCongestedPct`, `thresholdValueMax`, `thresholdValueMin` | share, MW, times, share, currency/MWh, %, -, - | Settings > Thresholds: where a check speaks up, and the terms of the automatic price of stored energy; blank = the start value |
| `currencyCode`, `currencySymbol` | text | The project's one currency (*Currency* below). Stating one of the two sets the other with it |
| `dateFormat` | text | How dates are read |

The time resolution is the model's: the `snapshots` sheet's `objective` / `generators` / `stores` columns give the
hours each snapshot stands for (6 for 6-hourly); rolling hours are converted with it.

A run submitted without options (an agent's `submit_solve`, a script) takes the project's own settings key by key;
what the submitter states wins. A saved scenario run by an agent (`submit_scenario`, `submit_scenarios`) takes its solver settings from
there too, as the screen's scenario batch does.

**Currency.** A project has one currency, and every amount of it is in that currency; nothing converts. On the server
`backend/app/project_settings/currency.py` is the only reader: no route, MCP tool or function takes a currency or has a default of
its own. The code decides: a symbol that belongs to another currency gives way to the one of the code, a symbol of the user's own
stays. A project that states none shows USD and `$`. A run is given the symbol when it is submitted and keeps it as a record of what
it was solved with; that record is read by `backend/app/utils/currency.py`, the part the engine may import. The list of currencies is `backend/data/config/currencies.json`, equal to the screen's
`app/config/currencies.json` (a test holds them equal).

**`RAGNAROK_PeriodBudgets`**: one row per limit.

| Column | Meaning |
|---|---|
| `name` | Label (optional) |
| `measure` | `energy` (MWh of generator output, default) `emissions` (tCO2: carrier `co2_emissions` / efficiency) or `dispatch` (MWh a storage unit discharges) |
| `carrier` / `generator` | Carrier(s) or generator name(s), comma separated; blank `carrier` = every generator (emissions only) |
| `storage_unit` | With `dispatch`: the storage unit(s) |
| `period` | `YYYY-MM` (a month) or `YYYY` (a year); or leave blank and use `start` (inclusive) / `end` (exclusive) |
| `sense` | `<=` (default), `>=`, `==` |
| `value` | The period total |
| `investment_period` | Only for *Run chain* with a pathway: the investment period(s) the row limits, comma separated; blank = every period with snapshots in its dates. One period: the total of the modelled year. Several: one total over all their years, divided between them |

A single solve keeps each limit exactly. A rolling run gives each window what is left of the limit for the period
hours it sees, so the run never overspends and monthly windows reproduce the single solve. Under rolling the
model's own whole-run limits (a CO2 `GlobalConstraint`, a carrier `operational_limit`, a generator's
`e_sum_max` / `e_sum_min`) are tracked the same way instead of being applied in full to every window
([backend.md](./backend.md), *Period budgets*).

**`RAGNAROK_MaintenanceSchedule`**: one row per outage. `component` (`generators`, `links`, `processes`), `name`, `start` and `end`
(days, `end` included; with a time of day, the instants), `share_out` (above 0 to 1, blank = 1), `source` (`placed`, `series` and
`none` are written by the placement and made anew; blank or anything else is the user's and stays), `period` (optional: the investment period
of the outage in a pathway; blank = every one). A run multiplies `p_max_pu` and `p_min_pu`
by the share that is left and switches `maintainable` off for every unit in the sheet. A row without dates only does the second.

**`RAGNAROK_MaintenanceRules`**: one row per limit. `rule` (`group`, `crew`: `max_units` and / or `max_mw`; `gap`: `min_days`;
`allowed`, `excluded`: `start`, `end` as `MM-DD` or `YYYY-MM-DD`), `column` + `values` (which units, blank = all), `per` (one limit for
each value of that column). Only the placement reads it. The optional component column `maintenance_source` is `series`, `place` or `none`.

**`RAGNAROK_OutageSamples`**: one row per forced outage. `sample` (from 1; 0 = the average loss), `component` (`generators`, `links`), `name`,
`start` and `end` (instants, `end` not included; both blank = the whole run), `share_out`. *Run chain* writes it into its own runs. A run obeys the rows of
one sample, named by the run option `outageSample`; without it the sheet does nothing. The rates come from the optional columns
`forced_outage_rate` (share of time), `mean_time_to_repair` (h) and `outage_unit_mw` (MW of one unit, for a row that stands for several). A third state, partly out: `partial_outage_rate` (share of time, below 1
together with `forced_outage_rate`), `partial_outage_capacity_pu` (share of the capacity left, above 0 and below 1) and `partial_outage_repair_hours` (h; blank =
`mean_time_to_repair`). On `generators` (not wind or solar) and `links`; anything that cannot be used stops the run.

**Columns for retirement and the capacity market** (optional, on `generators`, `storage_units`, `links`, `processes`): the fixed cost that ends when the unit retires is
`fom_cost` (currency per MW and year); the older column `retirement_fixed_cost` is read where `fom_cost` is blank or 0, and is not used where both state a cost. `can_retire` (true = may retire, false = never, blank = as `retirementConfig` says), `capacity_credit` (0 to 1, before the credit of the carrier in `capacityMarketConfig`).

**`RAGNAROK_ChainPaths`**: a plan for a rolling run, one row per point in time. A rolling window cannot see the rest of
the year; the plan tells it how much of a limit to use, or how much energy to keep. A single solve does not use it.

| Column | Meaning |
|---|---|
| `kind` | `yearly_limits` or `storage_level` |
| `name` | The limit (a `RAGNAROK_PeriodBudgets` name, a global constraint, `<generator>-e_sum_max`, a custom energy constraint's label) or the storage unit / store |
| `time` | Date-time. The plan is linear between rows and must reach the end of the run |
| `value` | Use since the start of the limit's period (MWh or tCO2), or the stored energy (MWh) |
| `unit` | Optional check: `MWh` or `tCO2` |
| `price` | What one unit is worth (currency per MWh or tCO2), >= 0. Not needed for `hard` |
| `method` | `target` (default): leaving the plan has a price. `hard`: never use more, or store less, than planned. `price`: only the price counts. `cuts` (storages, made by SDDP): the future cost in `RAGNAROK_WaterCuts` counts. One per name |
| `band` | For `target`: share around the price, 0 or more. Blank: the setting on the Chain tab. A unit off the plan costs price x (1 + band) |
| `period` | Optional: the investment period (year) the plan belongs to; a name may have one plan per period. *Run chain* over a pathway gives each period its own plans. Blank: for a run of one year only |

Settings for every plan that states no method or band of its own are in `_app_state` under `ragnarok:chain:settings`
(`method`, `band`, `priceFloor`, `priceCapShare`, `priceCap`, `unusedLimit`, `splitLimits`, `negativeWaterValues`; for making the plans again during the run `mtUpdate`, `mtUpdateWindows`, `mtUpdatePct`, `mtUpdateOutPct`; for an MT run `stepHours`, `commitment`, `minStorageHours`, `inflowScenarios`, `cascadePlans`, and for SDDP `sddpStageHours`, `sddpWindowEnds`, `sddpPersistence`, `sddpSamples`, `sddpIterations`, `sddpTolerancePct`, `sddpStableIterations`, `sddpSimulations`, `sddpConfidencePct`, `sddpSeed`, `sddpPenalty`; for an LT run `ltStepHours`, `ltCommitment`; for forced outages `outages`, `outageSamples`, `outagePick`, `outageRankBy`, `outageShown`, `outageSeed`, `largeUnitWarnPct`; for building to a reliability target `adequacyLoop`, `reliabilityMeasure`, `loleTarget`, `eueTarget`, `loleSamples`, `loleSeed`, `maxRounds`, `toleranceMw`, `tolerancePct`, `creditSteps`; for placing maintenance `placeMethod`, `placeSeconds`, `zeroRunHours`; whether PASA keeps the operating reserve free `pasaReserve`; its transmission limits `pasaNetwork`, `pasaRegionColumn`, `pasaRegions`, `pasaPowerFactor`; `gapWarnPct` and `planWarnPct`, in %, are where the comparison of MT and ST warns). A run keeps the values it
used in `options.chainSettings`. `carryLimits` and `carryStorage` (`off` / `on`) say what one investment period of a chain hands to the next. MCP:
`get_chain_paths`, `set_chain_path`, `delete_chain_path`, `set_chain_settings`.

The rows can be typed, or made by an MT run (*Make plans* on the Chain tab, MCP `build_chain_paths`). That run keeps its
plans in `result.chainPlan`; *Apply* (MCP `apply_chain_paths`) writes them here.

*Run chain* (MCP `submit_chain`, run option `options.chainRun`) makes plans and follows them in one run, without writing them
here. A plan of this sheet that MT also makes gets the new points in that run and keeps its method and band; other plans of the
sheet act as in any rolling run. What passes from MT to ST, and the ST windows, are in `_app_state` under
`ragnarok:chain:definition` (schema: `docs/optimisation-chain.md` §3.3, stage kinds `invest`, `adequacy`, `dispatch` and `rolling`). Without it the
standard chain is used: both quantities, and the project's own settings. A stage may hold its own value of a chain setting, which goes over `ragnarok:chain:settings`.
A chain that is still being put together is stored too; a run refuses it and names what is missing.

The MT and ST runs of a chain share an id (`options.chainStage.chain`, `options.chainRun.id`, and `chain` in the run's History
entry). The ST run also keeps the name of its MT run (`mtRun`), the rolling settings before the definition (`rolling`) and the
plans of this sheet that gave way to MT's (`replaced`). *Run ST again* (MCP `rerun_chain_st`) starts from these. Capacities chosen by LT are in `options.chainRun.capacities` and in `result.chainCapacities` of the LT run;
*Apply capacities* (MCP `apply_chain_capacities`) writes them into the component sheets, through the log (`RAGNAROK_Log`). How far a rolling
run left each plan is in `result.chainFollow`, and when its plans were made again in `result.chainUpdates`.

The limit's own total stays hard with every method. The run notes say how far the run left each plan.

## 9. The template

`GET /api/project-file/template?format=xlsx` (Model → More formats… → **Project template**, or MCP
`get_project_template`) has every sheet a person fills in, with its columns and without a row: the model
sheets and `RAGNAROK_PeriodBudgets`. `RAGNAROK_RunSettings` lists the run settings with the values of the project
Settings, `RAGNAROK_Schema` the format, and `README` says what each sheet is for. Enter the data and settings, then
**Import Project** and **Run**: the run uses exactly what the file states. `format=db` gives the same empty project
as a project file.

## 10. Other file formats

Only the project file holds everything. What another format leaves out is said, on the screen and over MCP:

- **netCDF, HDF5, PyPSA Excel, PyPSA CSV** (export): no settings, no `RAGNAROK_*` sheets, no sheet or column PyPSA does not know. The
  answer names what this project has of them in the header `X-Ragnarok-Left-Out` (percent-encoded, parts split by `; `); over MCP `leftOut`.
- **Workbook** (import): a sheet that no sheet of a model is named like is not read into the model; `notes` of the answer names it.
- **MATPOWER** (import): generator costs, minimum output and the state out of service are not taken over; `notes` says which the case has.
