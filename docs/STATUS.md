# Ragnarok work status and to-do list

Updated: 2026-12-26. Kept by: the Ragnarok Central session.
Design document: [optimisation-chain.md](optimisation-chain.md) (the chain stages are in section 5). List of feature gaps to PLEXOS: [plexos-gap.md](plexos-gap.md).

## 1. Current state

- **2026-12-26 updates (all merged on `main`, `./build` synced):**
  - **Experimental functions switch** (`backend/data/config/experimental.json`, `Settings → Project defaults → showExperimental`, UI badges + MCP gating).
  - **Flow** (`run/flow`, Experimental): graphical process groups, layered scenario tree, yearly feedback loops, snapping in-group drag, obstacle-avoiding SVG connectors, `.flow.json` import/export, and 6 MCP tools (372 total MCP tools, 0 uncovered `/api` ops).
  - **Run Queue UX**: single-line horizontal-scroll rows, left-aligned metadata, right-pinned `⋮` button, multi-select + right-click single/batch context menu.
  - **Repo hygiene & CI**: `.github/workflows/ci.yml`, removed tracked Miniforge installer, synced `AGENTS.md`/`CLAUDE.md`, migrated vulnerable `xlsx 0.18.5` → `exceljs`, migrated CRA (`react-scripts 5`) + TS 4.9 → **Vite 6 + TypeScript 5.8 + Jest 29** (176/176 suites, 1,228 tests).
  - **Quality, scale, security & onboarding**: expanded Q1 native PyPSA 1.4 parity (+5 advanced cases), added fast 1,000-bus scale regression test, added `backend/app/security.py` (opt-in Bearer auth, loopback CORS, remote plugin-install guard), shipped **W1 Guided Model Wizard** on Welcome, and brought `backend/app/hook_registry/table.py` to 100% green (`test_hook_table.py`).
- GitHub has only `main`. To-do items 1–6 are all merged. The web build, server restart and check of the result screens are done too. The d upgrade ([chain-d-upgrade-plan.md](chain-d-upgrade-plan.md)) is done, U1–U8. Reserve R9–R12 done. Next is G1–G10, which narrows the gap to PLEXOS (section 2).
- Stages of the chain (LT-PASA-MT-ST) that are in main:

| Stage | Content | Status |
|---|---|---|
| 0 | Repair of the rolling and adequacy results | Done |
| a1 | Path rules (`target` / `hard` / `price`) | Done |
| a2-1, a2-2, a2-3 | MT plan, running MT and ST in one go, MT-ST comparison and ST rerun | Done |
| a3 | Chain tab: built from cards, templates | Done (order only within LT-PASA-MT-ST, section 4 below) |
| b | LT investment stage | Done |
| c1 | PASA maintenance placing | Done |
| c2 | Forced outages in ST | Done |
| c3 | LT-PASA loop (LOLE target) | Done |
| d | Multi-year | Done (U1–U8 included: reliability target, period budgets, handover between periods) |
| e | Faster ST (heuristics) | Taken out of the plan (2026-12-17) |

- Web build: rebuilt on 2026-12-17 with everything up to the d upgrade. Ports 8000 (app) and 8765 (MCP) were restarted with the new code.
- Tests: only the related files are run, with `.venv-pypsa/Scripts/python.exe -m pytest` (`uv run pytest` does not work on this PC). After merging U3, U4 and U6, 438 related backend tests, 5 tests of the 2-period model S and 32 Chain tab tests passed, and the type check passed.
- mypy has never been run (not in the environment).

## 2. To do

### 2.0 Overall order (fixed 2026-12-22)

M module tidy-up → R finishing reserve (2.2) → F flexibility → G upgrades (2.3). PyPSA is used as it is, and only Ragnarok modules are added. Every stage builds and checks the screens and MCP together.

**M module tidy-up.** Principle: one feature = one folder (calculation, hooks, API, MCP tools, settings). Groups: `core` the base, `model` building and editing models, `modules` what changes the solve, `run` running, `results` reading results, `studies` analysis after the solve, `risk` climate and siting.

| # | Work | Check |
|---|---|---|
| M1 (done) | Module map document [module-map.md](module-map.md). Approved 2026-12-22. MCP tools stay in `backend/mcp/tools` and screens in `features`, with the same group and feature names | Approved |
| M2 (done) | Move the backend group by group. Behaviour unchanged | Related tests, saved projects open |
| M3 (done) | Split the API and MCP tools into feature folders. Names and addresses unchanged | The MCP tool list is the same as before |
| M4 (done) | Give the screen code the same names | Build and screen tests |
| M5 (done) | A test that fails if a file is outside the map, documents updated | Fails when something is put out of place on purpose |

The preparation steps (0.1–0.4) were done on 2026-12-22: path base `backend/paths.py`, finding hooks in the group folders, 31 old files deleted, a test that watches the API and MCP names.

M1–M5 done (2026-12-22): backend, API, MCP tools and screens are arranged in the same groups (`core`, `model`, `modules`, `run`, `studies`, `results`, `risk`, and `training` in the screens). The left rail was replaced by a drop-down menu bar at the top. Watching test `test_module_map.py`. On 2026-12-24 every file moved again, to folders by part of the power system: [structure-map.md](structure-map.md), and [module-map.md](module-map.md) for where each file is now. The web app was rebuilt. On 2026-12-25 the backend folders were put below the folder of their menu (`component/`, `market/`, `results/`, `file/`); the screen has not moved yet.

M2–M4 only one session at a time.

Two old paths stay after the move: `backend/app/run_store.py` (example plugins) and `backend/app/sqlite_store.py` (`ragnarok_writer.py` of the `oep` repository uses `build_file`). `oep` calls it without PyPSA, putting in fake modules for `backend.run.engine.pypsa_schema` and `backend.run.engine.network.cost_basis`, so check in 2.10 that it still loads in this way.

**F flexibility framework** (built inside the demand module).

| # | Item | Check |
|---|---|---|
| F1 | Common form of flexible demand (done, 2026-12-22): upper and lower power limits, energy to move, deadline, rate of change, cost. Three kinds: shift, reduction, job with a deadline. The design is in [flexible-demand.md](flexible-demand.md) | Existing demand response results are the same |
| F2 | Stronger shifting in time (done, 2026-12-22): deadline, total per period (day, week, month, year, hours), shift cost and time window, kept over the whole horizon in rolling runs and the chain | Problems solved by hand |
| F3 | Shifting in space (done, 2026-12-22): demand sits on a virtual node and is linked from each place (`site`) (data centre clusters, EVs that charge in several places), used together with shifting in time | 2-place problem, lower transmission flow |
| F4 | Stronger demand reduction (done, 2026-12-22): number of calls, shortest and longest duration, rest time between calls, slow-down steps. Relaxed in LT, MT and Force LP, and shown in the results | Limits are not exceeded |
| F5 | Reserve from flexibility (done, 2026-12-23): `includeFlexDemand` for each product and direction. It takes on only as much as still lets the job finish after a call, and does not count the same MW twice. Equations in [ALGORITHM.md](ALGORITHM.md#reserve-from-flexible-demand) | Reserve prices are equal or lower |
| F6 | The value of flexibility and its use in procurement (single price versus LMP, PPA, hourly matching) (done, 2026-12-23): the buyer's electricity bill is in Value of flexible demand on the Procurement screen and MCP `value_flexible_demand`; the value to the system is the cost difference from a run with `flexDemandFixed`. Equations in [ALGORITHM.md](ALGORITHM.md#value-of-flexible-demand) | With flexibility 0, the difference is 0 |

### 2.1 To tidy up first (small)

| # | Work | Content |
|---|---|---|
| R1 | Project name in the header (done) | The web screen uses the working session `default`, MCP uses `bifrost`. The MCP session is seen through Sessions in Settings or `?session=bifrost`. Each session has its own project name, and a project loaded through MCP keeps its name too |
| R2 | Text length limits (done) | All text length and line count limits that had been put into tests and the MCP tool list without being asked for were removed. The tool list is no longer cut |
| R3 | Reserve and the chain (done) | Reserve is solved together in LT, MT, ST and each year of a multi-year run, and prices come out in every window. PASA counts reserve when the setting `pasaReserve` is on (`optimisation-chain.md` 1.10) |
| R4 | Screen check (done) | Multi-year reliability target table, handover between periods, progress by period in the Queue, adding and solving a hydro cascade (section 3) |
| R5 | Costs in the market simulation (done) | Bids and profits use the hourly `marginal_cost` (including values written by the fuel cost module) and the carbon cost of that hour |
| R6 | Check of screen and MCP connections of new features (done) | Chain settings, API, run options and modules were compared. Three gaps were filled: the screen and MCP description of bids by generator (fixed price, cost plus margin, withheld quantity), the screen and MCP setting to switch off the adequacy summary, and the MCP description of the reserve cap by generator |
| R7 | Fixed limits become settings (done) | 21 limits in Limits in Settings. Empty means no limit, and that is the default. When one is hit, it says that it refused or reduced. Upper limits on input fields such as the number of samples were removed. Long tables show everything by scrolling. What was kept is in the list below 2.1 |

Fixed values kept in R7, and why:
- Ranges set by mathematics, physics or data: 0–100% ratios, equity ratio 95%, storage loss 99%, CVaR level 0.5–1, maintenance 52 weeks (weeks in a year), sum of outage rates 0.95, minimum number of samples (10 for risk), KPG193 365 or 366 days (all days of the chosen year), PyPSA-Earth cost years 2020–2050, calendar years, Excel sheet names of 31 characters and cells of 30,000 characters
- Protection against zip bombs: unpacking up to 500 MB for plugins and 200 MB for tab modules. Changed by an environment variable, or switched off with 0. Whether to move them to user settings is not decided
- Only the drawn points are reduced (tables and downloads are complete): price formation scatter 2,500 points, screening time series 500 points, generation time series on the comparison screen 600 points
- Paging: MCP `get_study_result`, `get_run_totals`, `list_plants`, `get_demand_db_slice`, sheet pages. They say how many remain, and everything can be read with arguments
- About 250 terrain grid cells in the hazard preparation script (`physical_risk_worker/ingest.py`): for preparation, not called by the app. Sets the resolution and memory of the storm surge calculation

### 2.2 Next step 1: finishing reserve (R9–R12 done)

Problems left from R3. G4 (several reserve products) is built on this, so it comes before G1. R9–R11 are one session, R12 is separate.

| # | Work | Method | How to check |
|---|---|---|---|
| R8 | Remaining limits become settings (done) | Merged into R7: 21 limits; the fixed values kept and the reasons are in the list above | Screens and MCP |
| R9 | Penalty price for a reserve shortfall (done) | Setting `shortfallPrice` (per MW and hour). Empty means a constraint that must be met. The shortfall, hours and cost are shown in the LT, MT and ST results, the chain comparison table and MCP, and are part of the cost breakdown. If there is no solution without a price, it says that reserve may be the cause (rolling windows and outage samples included). Equations in [ALGORITHM.md](ALGORITHM.md#operating-reserve). Reserve could not be switched on in the screen for rolling and multi-year runs; that was lifted too | In a problem solved by hand, the shortfall and the price = the penalty price. If the price is not reached, dispatch is the same as before |
| R10 | Stop the run on a reserve error (done) | If reserve cannot be added, the run fails with the reason. Other places that passed over errors in the same way were fixed too: custom constraints with an unknown item, plant and P2X register rows that cannot be read, DSL lines that cannot be read (blocked on screen before the run), modules that did not load. The Queue card shows the reason for the failure | With an error made on purpose, single, rolling and job runs all fail, and the reason appears on screen (Queue card) and in MCP (`get_queue`) |
| R11 | Reserve calculation in LT (done) | `largestUnit` follows the capacity LT chooses: a linear expression in which a variable L is greater than or equal to every size variable, one per period ([ALGORITHM.md](ALGORITHM.md#operating-reserve)). Reserve of storage sized by LT (`storage_units`) is counted too. The spare capacity of generators whose commitment and size are decided together was also fixed. Reserve by generator and storage unit is saved hourly (`generators-r`, `storage_units-r`) and seen in the asset charts and MCP. One row counts as one unit (`outage_unit_mw` is not used) | LT, MT and ST that start from an empty system all require 200 MW, and MT solves. Multi-year is the same in every period |
| R12 | Reserve in PASA (done) | Chain setting `pasaReserve` (default `off`). When on, the reserve share is taken out of LOLE, supply shortfall, missing firm capacity, capacity value, outage sample ranking and maintenance placing. The requirement is calculated by the same single function as the run. The largest generator is counted at rated capacity even when it is out. The results (chain comparison, maintenance plan, sample ranking, run description, MCP) show whether reserve was counted and why. Equations in [ALGORITHM.md](ALGORITHM.md#operating-reserve-in-pasa) | When off or with reserve 0, results are exactly as before. LOLE and EUE equal a hand calculation that counts every outage state. When on, LOLE is equal or higher and maintenance moves to weeks with more margin after reserve |

To decide (not urgent): the default band of MT-ST `target`, 0.25 or 0.5 (section 6).

### 2.3 Next step 2: upgrades (G1–G10, done)

The methods, checks and reasons for the order are in section 8 of [plexos-gap.md](plexos-gap.md).

| Order | # | Item | Size |
|---|---|---|---|
| 1 | G1 | Partial generator outages (done: columns `partial_outage_rate`, `partial_outage_capacity_pu`, `partial_outage_repair_hours` of `generators` and `links`. Entered with Partial outages in the Chain tab and MCP `set_partial_outages`. Equations in [ALGORITHM.md](ALGORITHM.md#forced-outages-with-a-partial-state)) | Small |
| 2 | G2 | SOx, NOx and dust emissions (done): emission factors, prices, yearly limits and shadow prices, abatement equipment. Single, rolling, multi-year and chain, screens and MCP (`get_pollutants`, `set_pollutants`). A generator without a factor is shown as "not counted", not as 0 | Small to medium |
| 3 | G3 | Fuel contracts and take-or-pay (done): yearly contract quantity, contract price, transport cost, take-or-pay quantity and payment for the unused quantity, whether spot purchase is allowed. Single, rolling, multi-year and chain, screens and MCP (`get_fuel_contracts`, `set_fuel_contracts`). A rolling run without a chain plan splits by share of time, so some contract quantity can be left over | Medium |
| 4 | G4 | Several reserve products (up and down) (done: `reserveConfig.products`. Entered with More products on the Reserve screen and MCP `set_run_settings`. Also response time and a term for wind and solar forecast errors. Equations in [ALGORITHM.md](ALGORITHM.md#several-reserve-products). Reserve by region (done, 2026-12-23): `regionColumn`, `regions`, `regionSharing` for each product. Each region has its own requirement and price, and another region covers only up to the MW written down. The same MW is counted in only one region or in the whole system. The room on the lines is not checked. Equations in [ALGORITHM.md](ALGORITHM.md#reserve-by-region)) | Medium |
| 5 | G5 | Updating the MT plan during a run (done: chain setting `mtUpdate` = `off` (default), `every`, `deviation`, `both`. Entered in the Chain tab and MCP `set_chain_settings`; the update times and reasons are in `chainUpdates`. Measured values on model S are in section 6. Equations in [ALGORITHM.md](ALGORITHM.md#plans-made-again-during-a-rolling-run)) | Medium |
| 6 | G10 | Auction clearing engine (done): hourly offers, block offers (partial, linked, exclusive), zones and nodes, unit commitment and ramps, prices and settlement (make-whole payments included), reserve products (up and down) cleared together, with price and settlement by product. In the market simulation settings, choose between `stack` (default) and `auction`. Screens and MCP (`get_auction_inputs`, `set_auction_inputs`) | Medium to large |
| 7 | G6 | Day-ahead / real-time run (done: `dayAheadConfig`. Entered with Day-ahead and real time in Settings and MCP `set_run_settings`; results in `dayAhead` and a card. One rolling window is one day-ahead decision. The day-ahead stage minimises cost, and offers come after G10. Works with flexible demand (F1–F5) and its reserve, fuel contracts, emission limits and `mtUpdate`: limits and states are counted with what was actually used in real time. Cannot be used with the market simulation (G10 auction included), and is refused before the run with the reason shown. Equations and conditions of comparison in [ALGORITHM.md](ALGORITHM.md#day-ahead-and-real-time)) | Large |
| 8 | G7 | Transmission limits in PASA (done): chain settings `pasaNetwork` (default `off`, `column` is a bus column, `auto` is automatic), `pasaRegionColumn`, `pasaRegions`. LOLE, supply shortfall, missing firm capacity, capacity value and outage sample ranking count the capacity between regions. The results have the shortfall by region and the binding cut. Transmission limits in PASA in the Chain tab and MCP `get_pasa_regions`. Maintenance placing still uses one bus. Equations in [ALGORITHM.md](ALGORITHM.md#transmission-limits-in-pasa) | Medium to large |
| 9 | G8 | Water values. Step 1, scenario average (done): chain settings `inflowScenarios` (default `off`) and `cascadePlans` (default `off`, gives plans to dam systems too). Inflow scenarios are in the sheet `RAGNAROK_InflowScenarios` (model inflow × factor, another year, a series given directly) with probabilities, any number. The results are water values by storage unit and time, their average and standard deviation. Water values from inflow scenarios in the Chain tab and MCP (`get_inflow_scenarios`, `set_inflow_scenarios`, `get_water_values`). To make ST follow only the average value, set the way of the storage plan to `price`. Each scenario knows its whole future, so the value of waiting is left out. Equations in [ALGORITHM.md](ALGORITHM.md#water-values-from-inflow-scenarios). Step 2, SDDP (done): `inflowScenarios` = `sddp`. It assumes decisions are made without knowing the inflow of the next stage, builds the future cost of the remaining water as a function of the level (sheet `RAGNAROK_WaterCuts`) and attaches it to the end of the ST window (plan way `cuts`). Stage length, inflow persistence, number of samples, tolerance and so on are settings. Works with several reservoirs and dams in series, multi-year and `mtUpdate`. Cyclic storage and quadratic costs are refused before the run. The results are the convergence history, the confidence interval of the simulated cost, water values and level ranges, and future cost by level (Chain tab, MCP `get_water_values`). Equations in [ALGORITHM.md](ALGORITHM.md#water-values-when-the-next-inflow-is-not-known-sddp) | Medium, large |
| 10 | G9 | Switching operating configurations of a combined cycle plant (done): for each plant (`ccgt`, `cofiring_network`), any number of configurations (name, output range, efficiency or heat rate, variable operating cost, minimum time, ramp) and allowed transitions (cost, fuel, time, output during the transition). It is kept as one link, so capacity, fuel, emissions and reserve are counted once. Single, rolling, day-ahead/real time and chain. Operating configurations on the Plants screen and MCP (`add_plant`, `edit_plant`, `get_plant_results`). The results are the configuration by hour; hours, output, fuel and average efficiency by configuration; and the number and cost of transitions. With one configuration, same result as now. Cannot be used with plants whose size is chosen, multi-year, stochastic scenarios or the market simulation, and is refused before the run with the reason shown. Equations in [ALGORITHM.md](ALGORITHM.md#operating-configurations-of-a-combined-cycle-plant) | Medium |
| 11 | - | Economic retirement and the capacity market (done): `retirementConfig`, `capacityMarketConfig` (off by default). Decided together in one solve in a single investment run and in the chain's LT, and MT and ST receive the reduced capacity. Avoidable fixed cost is the column `retirement_fixed_cost`. The capacity market is the price of the requirement or a set capacity payment, and the payment is not put into the system cost. Entered with Economic retirement and Capacity market in Settings and MCP `set_run_settings`; results in cards, `get_study_result` (`retirement`, `capacity-market`) and `capacityIncome` in the company results. The time of retirement in a multi-year run is not chosen. Equations in [ALGORITHM.md](ALGORITHM.md#economic-retirement-and-the-capacity-market) | Medium |

### 2.4 Finished

Open points were finished first, then the rest of a3, then multi-year. One sub-session per feature; when it ends, Central reviews, merges, pushes and cleans up.

| # | Work | Content | Status |
|---|---|---|---|
| 1 | Number of bisection steps in c3 becomes a setting | The fixed value `_CREDIT_STEPS = 10` in `adequacy_loop.py` was moved to the chain setting `creditSteps` (group `loop`, default 10) | Done |
| 2 | Choose ST outage samples by PASA ranking | Now it takes the first K. The N samples of PASA are ranked by a one-bus test and K are chosen. Setting `outagePick`: `first` (default, same as now) / `middle` / `groups` | Done |
| 3 | Reservoir inflow in the adequacy calculation | The storage model ignored inflow, so hydro systems came out less reliable than they are. Inflow and spill go into the energy balance. Systems without inflow have unchanged results | Done |
| 4 | Check on model S | Real gap and reported gap on S (3 buses, 60 days hourly), LOLE after the c3 loop. It was left out in c3; earlier stages that were left out are included | Done (49 passed, section 6 below) |
| 5 | Rest of a3 | Freely arrange on screen the stages, their order, the features of each stage and the handover way of each link; LT-PASA-MT-ST templates | Done |
| 6 | d multi-year | Solve LT once as a pathway, then PASA-MT-ST on a single-year model for each period. The first version has the LT-PASA loop off | Done |
| 7 | Web build and screen check (in one go) | One build, restart of port 8000, check of the list in section 3 below | Build and restart done. Confirmed that the Chain tab (templates, stage cards, link table, forced outages, reliability target) and History open without errors. The result screens were also checked with a 20-day model S (section 3) |

## 3. Screen check

Checked on 2026-12-17 by running the chain once on a 20-day model S (3 forced outage samples, `outagePick=middle`, reliability target on, `hard`).

Confirmed:
- Queue: the running chain is shown with its stage ("LT, pass 1: ...").
- Results: MT-ST comparison table, plan tracking table, sample ranking description, table of reliability target passes, capacity chosen by LT, PASA maintenance placing, ST rerun.
- History: the runs of one chain are grouped as "Chain: 3 runs".
- No console errors.

Fixed: the message about samples without a solution wrote the sample number as if it were a count ("sample 45 of 3").

Confirmed with the 2-period model S (U2, 2026-12-17): table by period and weighted total, period buttons (Show 2030 / Show 2040), capacity columns by period, History group ("Chain: 5 runs, periods 2030, 2040"), two periods solved at the same time. LT capacity and CO2 shares equal the 4-hour measured values of U1. Fixed: a run without a window length showed "windows of None snapshots", and the window was taken as 0 hours when choosing the limits that need a plan (now set to the 168 snapshots that the solve uses).

Confirmed in R4 (2026-12-17):
- Multi-year reliability target: LOLE and firm capacity by period appear in the table for each pass, and periods that miss the target are named in the warning.
- Handover between periods: the remaining limits and storage levels appear in the run notes. Wording ("-0 MWh", is/are) was fixed.
- Queue: "Periods: 0 of 2 finished", and for each period "ST 2030, outage sample 11 of 30".
- Hydro cascade: two dams were added, solved and viewed in the Composites tab. The water balance and output of each dam equal the hand calculation.

Confirmed in the real app on the afternoon of 2026-12-17:
- LT-PASA-MT-ST with reserve on (10 % of load, thermal only): on the 20-day model all three stages keep to the requirement in every hour. ST load shedding is 11,149 MWh without reserve and 13,654 MWh with it, because reserve is held even while load is shed. If the penalty price (R9) is set below the cost of load shedding, reserve is given up first. It appears in the result screens and MCP.
- All 20 limits take effect and give a notice (`limitRiskEvents` was removed because the supply chain calculation became a single solve).
- Climate risk: `.climada-env` was installed (CLIMADA 6.2). Damage, uncertainty, cost-benefit and supply chain are really calculated. The supply chain puts the average yearly damage into the country and industry of the asset and solves once (test model: direct 1.00 million, indirect 1.47 million dollars/year). If it cannot be calculated, only the reason appears, without a number. Not confirmed: typhoon forecasts (there was no track data to receive), damage curve calibration (needs the EM-DAT file), hazards other than typhoons, the OECD23 and EXIOBASE3 tables.

Seen in this run (not defects):
- The reliability target is still missed after 5 passes (LOLE 7.9, target 3). The gas row has no `outage_unit_mw`, so this looks the same as the limitation in section 4 where the whole row fails at once.
- With `hard` and load shedding off, one sample has no solution, so the average and range do not appear. The screen advises switching load shedding on.

## 4. Known limitations (not taken as work)

- a3: the order of stages works only within LT, PASA, MT, ST (LT and PASA can be left out). Another order, two stages of the same kind, or a chain without MT or ST is refused by the check, with the reason on the card, because the runner cannot run it.
- a3: the link way (`target` / `hard` / `price`) can be chosen only for the yearly limits and storage levels that go from MT to ST. Capacity and maintenance are always fixed values.
- a3: there is no saving of your own templates by name, no dragging and no arrow drawing. The templates are 4 stage combinations × 4 levels.

- An extendable row without `outage_unit_mw` is treated as failing as a whole. Building more may not lower the LOLE, and the row is marked in the results.
- In c3, many extendable wind, solar and storage assets can make it slow, as one more search is added for each asset. Not measured.
- Water released from a dam does not pass to the dam downstream. A cascade still comes out a little less reliable than it is.
- In the adequacy study, inflow is still added as MW for a cascade made only of dams without reservoirs.
- `storageEnergyMWh` in the adequacy results adds the volume of hydro reservoirs (thousand m³) as if it were MWh (since before).
- Numbers that change because inflow is reflected: a cascade reservoir now runs its turbine only as far as it has water, so the chain's LOLE can rise; for EV fleets, driving energy reduces the stored energy, so the reliability numbers differ.
- The ranking samples of `outagePick` are drawn with `outageSeed`. The c3 loop measures the LOLE on the samples of `loleSeed`: the same ones when both seeds are equal.
- A store with links attached has a credit of 0 (it is included in the measured LOLE).
- PASA sees one bus, so it does not see a shortfall behind a line. ST does.

## 5. Limitations of d (multi-year)

- The reliability target (`adequacyLoop`) is kept in each period (U4). The LT stage is required, and all periods use the same target value. The LT-PASA passes are solved in turn.
- Settings `carryLimits` and `carryStorage` pass the remaining limits and storage levels to the next period (U6, off by default). When on, the periods are solved in turn, and it stops at a period that fails. Shares of period budgets and custom constraints are not passed on.
- In a pathway, ratio-type custom constraints (CO2 intensity, share, utilisation) are refused with a message. Period budgets, output upper and lower limits and sum-type custom constraints work (U3).
- A pathway without LT works (U8). Whole-horizon limits are split only by years, and it is refused if there are extendable assets.
- Periods are solved side by side within the Queue's parallel run setting (U5). With a setting of 1 they are solved in turn.
- A plan is used only in the period written on it (U7). Plans without a period are left out and noted in the run notes.
- Check on the 2-period model S (U1): the real gap to the whole pathway solve is 0.019 % with LT at 1 hour, 0.316 % at 4 hours and 0.501 % at 6 hours. No load shedding. The longer the LT step, the fewer batteries are built. Whole-horizon limits that LT does not fully use were not measured.
- A whole-horizon `<=` limit gives each period what LT used, and the rest is split in proportion to the years.

## 6. Findings from the check on model S

Compared with the answer of solving the whole in one go (`backend/tests/market/structure/test_chain_model_s.py`, about 6 minutes).

| Stage | Result |
|---|---|
| a2 MT→ST, `hard` | Gap 0.01–0.02 %, no load shedding |
| a2 MT→ST, `target` band 0.25 (default) | MT 3 hours 3.4 %, 6 hours 9.1 %, load shedding 498 / 1,320 MWh |
| b LT | 1 hour 0.015 %, 4 hours 0.06 %, 6 hours 0.54 % |
| c1 maintenance placing | `rule` 0.04 %, `exact` 0.29 % |
| c2 10 forced outage samples | `hard` 6.8 %, `target` 29.4 % (4,583 MWh shed on average) |
| c3 loop | LOLE 100.8 → 3.30 → 2.71 h/yr, 2.59 ± 0.27 with a new seed (target 3; one outage sampler since 2026-12-24) |

To decide:
- With the default `target` band of 0.25, a tight CO2 cap makes it use all the CO2 early and shed load at the end. With 0.5 the result is the same as `hard`.
- With forced outages, `hard` also has a large loss. The MT plan is made only once with average losses and is not changed when outages happen. Updating the plan during the run (G5) removes only part of it. Model S, 10 samples, 9 windows of 1 week:

| Way | Update | Gap | Average shedding |
|---|---|---|---|
| `hard` | None | 6.8 % | 191 MWh |
| `hard` | Every window | 5.9 % | 290 MWh |
| `hard` | `deviation`, defaults 5 % / 5 % | 7.0 % | 191 MWh |
| `hard` | `deviation`, 1 % / 1 % | 6.0 % | 263 MWh |
| `target` 0.25 | None | 29.4 % | 4,583 MWh |
| `target` 0.25 | Every window | 8.0 % | 577 MWh |
| `target` 0.25 | `deviation`, 5 % / 5 % | 27.1 % | 4,244 MWh |
| `target` 0.5 | Every window | 7.8 % | 553 MWh |

  - With `hard` updated every window, 7 of the 10 samples become cheaper, 1 stays the same and 2 become more expensive (sample 3 sheds 1,833 → 2,651 MWh), because the new plan sees future outages only as an average.
  - If MT is told the future outages (for testing; in reality they cannot be known), it falls to 2.1 %. The difference from 5.9 % comes from not knowing outages in advance.
  - The effect is large with `target`. The `deviation` default of 5 % is hardly ever triggered on this model (0–2 times per run). Updating every window takes about 3 times the run time.

## 7. Outside the chain

| Item | Status |
|---|---|
| Model build and memory | Checked (2026-12-17), no further work. build-speed added two things: (1) period budgets are built only from the snapshots of their own period; this had taken 243 of the 270 seconds of building a full-year model. (2) Run option `fixedLimitsAsBounds` (off by default): the output limits of fixed capacity are passed as variable bounds instead of constraint rows. On a full-year model 9.95 of 12.95 million rows disappear and peak solve memory goes 19.2 → 10.7 GB, at the same speed. It is off because a degenerate problem can give a different optimal point |
| Solver research (crossover, reuse of analyse) | The crossover option is merged. It was decided not to benchmark |

Taken out of the plan (2026-12-17): Ragnarok for Mago, the HIPO upgrade plan, heuristics (faster ST, UC heuristics, adding line constraints late).
