# Structure map: one tool, folders in the order of use

The plan for the folder structure agreed on 2026-12-24. **It is carried out:** every item of [the checklist](#4-work-that-is-more-than-a-move) is done.
[module-map.md](./module-map.md) describes the code as it is and is guarded by a test; this file keeps the plan, the reasons and the decisions.

[structure-map.tsv](./structure-map.tsv) is the table of the bulk move. It has one row for each of the 1,953 files tracked before it under `backend/app`,
`backend/pypsa`, `backend/mcp`, `backend/tests` and `frontend/Ragnarok_default/src`.

| Column | Meaning |
|---|---|
| `present`, `target` | path from the repository root. A `split` row lists its targets with ` \| ` between them |
| `action` | `move`: whole file to one place. `split`: more than one function, cut first. `merge`: joins the file named in `target`. `stay`: does not move |
| `what goes where` | for `split`, one text for each target in the same order |

| | move | split | merge | stay | files |
|---|---:|---:|---:|---:|---:|
| `backend/app` | 574 | 10 | 6 | 5 | 595 |
| `backend/pypsa` | 85 | 1 | 1 | 0 | 87 |
| `backend/mcp` | 49 | 0 | 0 | 34 | 83 |
| `backend/tests` | 356 | 0 | 0 | 70 | 426 |
| `frontend/Ragnarok_default/src` | 755 | 2 | 0 | 5 | 762 |
| **Total** | **1,819** | **13** | **7** | **114** | **1,953** |

The 13 split files become 35 targets. Two targets are never the same, not even when capitals are ignored (Windows). A file that came later has no row.

Contents:
[1 Rules](#1-rules) ·
[2 Target tree](#2-target-tree) ·
[3 The menu bar](#3-the-menu-bar) ·
[4 Work that is more than a move](#4-work-that-is-more-than-a-move) ·
[5 What makes the move risky](#5-what-makes-the-move-risky) ·
[6 Not sure](#6-not-sure) ·
[7 What was not read](#7-what-was-not-read)

## 1. Rules

1. Ragnarok is one tool. A folder is one function; the folders below it are its sub-functions.
2. The top level follows the parts of a power system in the order a user works. The menu bar and the folders are the same tree.
3. The same `<part>/<function>` name is used for the calculation, the screen, the MCP tools and the tests.
4. A function that applies to several parts (retirement, outages, expansion limits, composite plants) has a folder in each part, with
   that part's settings, screen and list, showing only that part's assets. The calculation exists **once**, in `app/`; the parts
   register with it.
5. `app/` and `run/engine/` import no part. A part may import `app/`, `run/engine/` and, where it needs a result, another part.
   `main.py` (list of routes) and the list of screens are the only places that name every part.
6. There is no top-level `shared/`. Code that several parts use is in `app/` under the name of what it does.
7. When several of today's modules end in one sub-function, each keeps its own folder below it (`structure/stages/market_clock/`).
   When only one does, its files are directly in the sub-function (`market/fuel/`).
8. `run/engine/` keeps everything the build-solve-read loop itself calls. The part holds the settings, hooks and screen of it.
   Example: the rolling loop is in the engine, the screen section "Rolling horizon" in `structure/horizon/`.
9. A move never changes: API addresses, MCP tool names, saved-project keys, sheet names, setting names, hook ids, tab ids.
10. No on/off switch for a built-in part, no special case for one company, English only.

## 2. Target tree

The parts are folders beside `app/`, directly in `src/`. In `backend/` a part that shares a menu with others stands in the folder of that menu
(since 2026-12-25: `component/`, `market/`, `results/`, and `file/` for `files`); its name does not change. The screen has the same folders of the menu. So `backend/app/` **is** the agreed `app/`, and
`backend.app.main:app` keeps its address (see [Not sure 1](#6-not-sure)).

### Backend

```
backend/
  app/                    not in the menu
    main.py, __init__.py, _pandas_compat.py      start of the program; stay where they are
    run_store.py, sqlite_store.py                old addresses that plugins and outside scripts import; stay
    session/              the working model, project store, merge of a built fragment
    project_settings/     app state, config, data folder, dates, limits: what the session store and every part read
    journal/  events/     history of edits; live messages to open screens
    server/               health, start-up, log, other running servers
    hook_registry/        how a part plugs into a run
    exchange/             the tables that market, policy and stages hand to each other, and their look-ups
    composites/           the one composite builder: registry, build, edit, place, templates, results
    retirement/           the one retirement calculation; retirement_view/ lists the units of each part for the screens and the MCP tool
    outages/              the one outage and maintenance calculation: rates, sampler, placement, schedule
    expansion/            the one calculation of limits on what may be built; expansion_view/ lists the room of each part for the screens and the MCP tool
    finance/              list of the finance formulas and their references
    discounting/          present value, annuity, loan, rate of return
    selectors/  units/    choose rows by a rule; fuel units
    upstream/             requests to public services
    utils/                small readers of a network: electric buses, renewables, load shedding, weightings
  model/                  only what a run needs
    editor/piecewise/     piecewise and quadratic cost and efficiency curves
    build/                snap to buses, conversion templates, merge of two networks
    time/                 snapshots, time units, weightings, samples, temporal clustering
    check/                model check, repairs, topology analysis
  file/                   files a model comes from and goes to
    files/                project_file/ (open, save, template, examples), pypsa_io/ (PyPSA, MATPOWER, pandapower)
    log/                  File / Log: the log of every part and the journal on one page (screen only)
  component/              beside its parts
    composites/           Component / All composites: the composite builder without a filter (screen only)
  component/network/
    reduction/            clustering, slice
    line_rating/          seasonal line rating
    security/             power flow, phase shifters, N-1, AC feasibility
    outages/              lines, transformers and DC links; a line has nothing to set yet
    expansion/            iterative line expansion; limits on new lines
  component/generation/
    plants/               generator, CCGT, OCGT, gas+H2 co-firing, hydro cascade, start costs, configurations
    outages/              outages and maintenance of generators
    retirement/           its assets and screen; settings and calculation in app/retirement
    expansion/            NEW: settings, screen and list; calculation in app/expansion
  component/renewables/
    siting/               potential, best mix, screening, attach to buses
    outages/  retirement/  expansion/            NEW, as in generation
  component/storage/
    plants/               BESS, pumped hydro
    outages/  retirement/  expansion/            NEW, as in generation
  component/demand/
    forecast/             growth and driver forecast
    flexible/             demand response, flexible demand, value of flexibility
    ev/                   EV fleets and EV demand
    p2x/                  power-to-X chains, RFNBO rules, results
  market/market/
    fuel/                 fuel prices, fuel contracts, variable O&M
    rules/                market design and clearing by rule: auction, simulation, market sheet
    companies/            company rules, project_finance/, market_ledger/
    reserves/             reserve products and regions
    capacity/             capacity market
    contracts/            market_contracts/ (PPA), market_tariffs/, their rules
    day_ahead/            day-ahead and real time
  market/policy/
    carbon/               carbon_pricing/, emissions/ (pollutant limits and report), carbon price of the market simulation
    limits/               annual_budgets/, period budgets, limits by investment period, output cap and floor
    support/              certificates, instruments, market_policies/ (policy sets), policy_choice/
    constraints/          user constraints and the constraint language; control_panel/
  structure/              how the problem is solved
    horizon/              stochastic/ and, on the screen, window, multi-year, rolling
    stages/               chain/ (LT, PASA, MT, ST) and the stages of the market simulation: market_clock/, market_dispatch/,
                          market_pasa/, market_optimise/, market_baseline/, market_price_outlook/, market_game/
  run/
    scenarios/            scenarios and the run settings they store
    engine/               build, solve, read: all that is left of backend/pypsa, and engines/ (the registry)
    queue/                queue, progress/, options/ (solver options, reference of run options)
  results/results/
    history/              stored runs
    analytics/            stored_run/, statistics/, kpis/, assets/, pivot/, comparison/, analysis/
    reporting/            reports
  results/analysis/       needs a finished run
    reliability/          LOLE and EUE, outage Monte Carlo, ELCC, convergence, correlated sampling
    prices/               price formation, LMP decomposition
    company/              owner views, statement, asset swap, storage business case
    bidding/              merchant, bid strategy, optimal bid, strategic bidding
    contracts/            PPA value, procurement/
    climate_risk/         physical climate risk
  tools/
    data/                 importers, demand database, starter packs
    forge/                query and bulk edit, scale carrier capacity
    master/               master model
  settings/               addresses of the app settings, stored keys (secrets)
  plugins/                plugins and installed tab modules
  training/               no server code
  mcp/                    the light MCP program; stays
  tests/                  see below
  config/ data/ scripts/ physical_risk_worker/ paths.py env_file.py     not part of this map; stay
```

### Screen

`frontend/Ragnarok_default/src/` has the same parts, without a `features/` folder above them. `index.tsx`, `setupTests.ts` (both fixed by
the build tool), `index.css`, `App.tsx` and `ConfigBootstrap.tsx` stay. The differences from the server tree:

| Folder | What it holds |
|---|---|
| `app/shell/` | menu bar, tabs, list of views (today `shell/`) |
| `app/components/`, `hooks/`, `charts/`, `map/`, `testing/` | today `shared/` and the chart and map parts of `lib/` |
| `app/constants/`, `types/`, `utils/`, `validation/`, `workbook/`, `config/`, `styles/` | the rest of `lib/`, `config/`, `styles/` |
| `app/composites/`, `retirement/`, `outages/`, `expansion/` | the shared cards; each part shows them with its own assets |
| `model/editor/` | the Model view: sheet tree, grid, map, single-line diagram, cost curves |
| `model/build/` | the Build view |
| `results/analytics/` | dashboard, cards, comparison |
| `training/` | tutorials and tours |

Style files of one part move to that part; the tokens and two mixed files stay together in `app/styles/`.

### MCP tools

The program files (`server.py`, `client.py`, `catalogue.py`, ...) stay. Tool files are `backend/mcp/tools/<part>/<name>.py`. Tool names do not change.
Parts with tools: `app model network generation renewables demand market policy structure run results analysis tools settings plugins`.
The area register in `mcp/catalogue.py` can then follow the same parts; its order (`tool_order.py`) must be kept.

### Tests

`backend/tests/<part>/test_*.py`, with the folder of the menu above the part as in `backend/`, placed by what the test checks. Helpers (`_*.py`), `conftest.py` and `fixtures/` stay in
`backend/tests/`. File names do not change. Screen tests stay beside the file they test.

### New files the move needs

55 folders have no `__init__.py` coming with a moved file and need a new one (39 without the tests). They are not rows of the table.

## 3. The menu bar

Three levels since 2026-12-25: group, part, function. Structure is a group of its own since 2027-01-01, because how a problem is solved is not part of the market; Day-ahead went from it to Market / Market. The folders of `src/` are the same three levels.

| Group | Part | Functions |
|---|---|---|
| **File** | | Files, Log |
| **Model** | | Build, Check, Editor, Time |
| **Component** | Network | Reduction, Line rating, Security, Outages, Expansion |
| | Generation | Plants, Outages, Retirement, Expansion |
| | Renewables | Siting, Outages, Retirement, Expansion |
| | Storage | Plants, Outages, Retirement, Expansion |
| | Demand | Forecast, Flexible demand, EV, Power-to-X |
| | | All composites |
| **Market** | Market | Fuel, Rules, Companies, Reserves, Capacity, Contracts, Day-ahead |
| | Policy | Carbon, Limits, Support, Constraints |
| **Structure** | | Horizon, Stages |
| **Tools** | | Data, Forge, Master model |
| **Run** | | Queue, Scenarios |
| **Results** | Results | History, Analytics, Reporting |
| | Analysis | Reliability, Prices, Company, Bidding, Contracts, Climate risk |

At the right: **Training, Plugins, Settings**. File, Model, Structure, Tools and Run have no parts, so they open their functions directly.
The id of a function stays `<part>/<function>`, because saved projects hold it (`ui:menu:policy/carbon`, tab `policy/carbon`); its folder is a field of its own in `menu.tsx`.
In the tables below, "Policy / Carbon" names the part and the function, without the group.

Done with item 10. Every function folder of the screen has a `menu.tsx` that states its entry: name, hint, icon and items. An item is a whole view
or a section. `app/shell/tabs/registry.ts` lists the menus, `parts.ts` holds the order and the names of the groups and parts and nothing else.
`registry.menu.test.ts` compares the list with the folders on all three levels and in both directions, so the menu and the folders cannot differ.
`app/shell/FunctionPage.tsx` draws a function: its items beside the open one, or above it when one of them is a whole view.

Old tabs and old section keys are known by one file, `app/shell/tabs/savedPlace.ts`: it is asked for every tab that comes from a saved project, a
link, an embedding host or an agent. `savedPlace.test.ts` goes through all 46 sections and all old tabs. Day-ahead had the id `structure/day_ahead` until 2027-01-01; it is now `market/day_ahead`, and the old id opens it.

External modules name a part in `tabmodule.json`. The old words still work: `setup` goes to Structure, `risk` to Analysis, any unknown word to Tools.

Functions without an old view or section of their own, and what they show:

| Function | Shows |
|---|---|
| Component / All composites | every composite plant, whichever part it belongs to |
| Generation, Renewables, Storage / Expansion | the assets that may grow, the room left, the growth limits of the carriers (before in Standard Constraints) and the limits on new capacity (before on the LT tab of Stages); Network / Expansion has the same beside the iterative solve |
| File / Files | the file toolbar, which the Editor also keeps |
| File / Log | what is applied to each part, with a filter by part, and the journal of every edit (also in History). Until 2026-12-25 each part had a Log page: its tab `<part>/log` opens File / Log with the part chosen |
| Model / Check | Clean placeholder bounds. The findings stay where they were: Tools / Data and Forge, and Validation in Analytics |
| Network, Generation, Renewables, Storage / Outages | outages and maintenance of the assets of the part (new with item 8); Generation has Relax maintenance too, before in the Solver section |
| Market / Rules, Companies, Contracts; Policy / Support | the cards of the Actor market about them; the stage tabs name them with a button |
| Demand / Flexible | the value of flexible demand, before in Procurement strategy |
| Run / Queue | the queue, before a tab of History, and the solver settings |
| Tools / Master model | opens the dialog; the button in the top bar stays |

A function of several parts opens the screen of the part it is under: Plants, Outages, Retirement and Expansion show that part's assets only. Component / All composites is the composite builder without
a filter; a plant from a file has no type and is shown only there.

### Views

| Tab id (stays) | Today | New place |
|---|---|---|
| `Data` | Model | Tools / Data |
| `Build` | Model | Model / Build |
| `Model` | Model | Model / Editor |
| `Composites` | Model | Component / All composites; Generation / Plants, Storage / Plants and Demand / Power-to-X show their own plant types under tab ids of their own |
| `Forge` | Model | Tools / Forge keeps Round, Adjust values and Capacity target; the other 15 tools are below |
| `Market` (Market & Policy) | Setup | ended as a view; the id opens the section that was open, else Market / Fuel |
| `ControlPanel` | Setup | Policy / Constraints |
| `Chain` | Setup | Structure / Stages |
| `MarketSim` (Actor market) | Setup | Structure / Stages; its rule, contract, ledger and policy cards are shown by Market and Policy |
| `Analytics` | Results | Results / Analytics |
| `PostAnalysis` | Results | ended as a view; the id opens the section that was open, else Analysis / Company |
| `Reporting` | Results | Results / Reporting |
| `History` | Results | Results / History; its Queue is Run / Queue |
| `PhysicalRisk` | Risk & Siting | Analysis / Climate risk |
| `Siting` | Risk & Siting | Renewables / Siting |
| `Training`, `Plugins`, `Settings` | right of the bar | the same |

Tools of the Forge (`tools/forge/operations.ts`, `MOVED_TOOLS`):

| Tools | New place |
|---|---|
| Snap to nearest bus, Merge another network | Model / Build |
| Marginal cost curve | Model / Editor |
| Retarget snapshot window, Temporal clustering, Write sample | Model / Time |
| Clean placeholder bounds | Model / Check |
| Reduce / cluster network, Slice window / buses | Network / Reduction |
| Seasonal line ratings | Network / Line rating |
| Attach renewable profiles | Renewables / Siting |
| Attach hydro inflow | Storage / Plants |
| Forecast to future year, Driver-based demand forecast | Demand / Forecast |
| EV fleet demand | Demand / EV |

### Sections of the old Settings

Settings, Market & Policy and Post-analysis were one component cut three ways by groups. All 46 sections and where they are now:

| Section id | Label | Today | New place |
|---|---|---|---|
| `scenarios` | Scenarios | Setup | Run / Scenarios |
| `window` | Simulation window; sampled blocks are an item of their own (`sampling`) | Setup | Structure / Horizon |
| `planning` | Multi-year planning | Setup | Structure / Horizon |
| `rolling` | Rolling horizon | Setup | Structure / Horizon |
| `dayAhead` | Day-ahead and real time | Setup | Market / Day-ahead |
| `retirement` | Economic retirement | Setup | Generation, Renewables, Storage / Retirement: each its own units, the common values at the foot of each |
| `capacityMarket` | Capacity market | Setup | Market / Capacity |
| `demandResponse` | Demand response | Setup | Demand / Flexible |
| `evFleets` | EV fleets | Setup | Demand / EV |
| `stochastic` | Stochastic | Solve | Structure / Horizon |
| `sclopf` | Security-constrained (SCLOPF) | Solve | Network / Security |
| `riskTwoStage` | Risk (CVaR); two-stage sizing is an item of its own (`twoStage`) | Solve | Structure / Horizon |
| `iterativeExpansion` | Iterative expansion | Solve | Network / Expansion |
| `cofiring` | Gas + H2 co-firing | Solve | Generation / Plants |
| `reserve` | Operating reserve | Solve | Market / Reserves |
| `outageMc` | Outage Monte Carlo | Solve | Analysis / Reliability |
| `correlatedSampling` | Correlated sampling | Solve | Analysis / Reliability |
| `ramp` | Ramp-rate limits | Solve | Generation / Plants |
| `elcc` | ELCC / capacity credit | Solve | Analysis / Reliability |
| `convergence` | Convergence sampling | Solve | Analysis / Reliability |
| `lmpDecomposition` | LMP decomposition | Solve | Analysis / Prices |
| `powerflow` | Power flow | Solve | Network / Security |
| `marketsim` | Market simulation | Solve | Market / Rules |
| `contingency` | N-1 contingency | Solve | Network / Security |
| `mga` | Near-optimal (MGA) | Solve | Structure / Horizon ([Not sure 3](#6-not-sure)) |
| `solver` | Solver | Solve | Run / Queue |
| `carbon` | Carbon price | Policy | Policy / Carbon |
| `pollutants` | SOx, NOx and dust | Policy | Policy / Carbon |
| `annualBudgets` | Annual budgets | Policy | Policy / Limits |
| `constraints` | Standard Constraints | Policy | Policy / Constraints; its carrier growth table moved to the Expansion of each part, with buttons that lead there |
| `constraintsAdvanced` | Advanced Constraints | Policy | Policy / Constraints |
| `fuelContracts` | Fuel contracts | Market | Market / Fuel |
| `assetSwap` | Asset swap (repowering) | Market | Analysis / Company |
| `ess` | ESS business case | Market | Analysis / Company |
| `decisions` | Decisions (use cases) | Analysis | Analysis / Company |
| `procurement` | Procurement strategy | Analysis | Analysis / Contracts; the flexibility value in it to Demand / Flexible |
| `company` | Company / ownership | Analysis | Analysis / Company |
| `merchant` | Merchant (price-taker) | Analysis | Analysis / Bidding |
| `bidding` | Bid strategy (market power) | Analysis | Analysis / Bidding |
| `ppa` | PPA contract | Analysis | Analysis / Contracts |
| `apiKeys` | API keys | Data | Settings |
| `appearance` | Appearance | App | Settings |
| `projectDefaults` | Project defaults | App | Settings |
| `limits` | Limits | App | Settings |
| `modules` | External modules | App | Plugins |
| `sessions` | Sessions | App | Settings |

Studies that are stated **before** a run and carried out by it (`outageMc`, `elcc`, `convergence`, `merchant`, ...) say so at the top of their section.

The keys `ui:settings-section`, `ui:market-section` and `ui:analysis-section` are still read; the open item of a function is kept in `ui:menu:<part>/<function>`.
The attribute `data-settings-section` stays on the buttons of the items, for the tours and the list of setting problems.

## 4. Work that is more than a move

In the recommended order. "Beside" says which items can run at the same time in other sessions. Lines are those of today's files.
Steps 1 to 3 come before the bulk move, 4 is the bulk move, the rest comes after it. The agreed tree says where a file ends.

- [x] **1. Make the program ready for new roots.** The scan for hooks (`module_hooks.py`) reads the folders of `PART_FOLDERS` in `backend/paths.py` at any depth. No server file counts parent folders.
  `backend/__init__.py` loads `.env` and sets the pandas option, so a part needs no line for it. The import graph and `test_module_map.py` read `LAYOUT` in `tests/_layout.py`.
  What the move script rewrites is in [section 5](#text-the-move-script-must-rewrite). *Beside: 2, 3.*
- [x] **2. Cut the imports from the engine into the parts** (17, [list below](#imports-that-point-the-wrong-way)). The parts register a hook or a reader; the engine asks
  the registry. *Beside: 1, 3.*
- [x] **3. Cut the mixed files that need no decision**: `forge/helpers.py`, `routes.py`, `routes_transform.py`, `ForgeView.tsx`, `forgeBuild.ts`, `networkOps.ts`;
  `network_ops.py`; `optimise_extras.py` (done with 2); `market_studies/hooks.py`; `constraints/hooks.py`; `procurement/routes.py`; `demand_forecast/routes.py`; `temporal/routes.py`;
  `routes_project.py`; `market_rules/*`; the ten MCP files. The exact cuts are in the table. *Beside: 1 and 2, but `network_ops.py` belongs to one of them only.*
  Cut on 2026-12-24, each piece beside its old file with a `move` row; `constraints/hooks.py` was cut with 9. `backend/pypsa/network_ops.py` was cut last:
  `temporal_cluster` is in `model/time/temporal_cluster.py`, `slice_model` in `network/reduction/slice_model.py`, `merge_models` in `model/build/merge_models.py`, `network_analysis` in
  `model/check/network_analysis.py`. What they share (`build_plain`, `to_workbook`, `counts`) is in `run/engine/network/network_ops.py`: one folder deeper than the table says, or it closes an import cycle.
  For the same reason the run options of rolling and sampling moved from `model/time/routes.py` to `run/queue/options/stepping.py`. For the move:
  - `market_studies/hooks.py` imports `hooks_bidding.py`, `hooks_prices.py` and `hooks_contracts.py`, because the registry loads only `hooks.py` of a folder. Drop
    that import when each is the `hooks.py` of its own folder.
  - `POST /api/market/rules/plan` is one address for both sheets, so all of it is in `rules_routes.py`; the actors and their types are read in `market_view.py`.
    So `market/companies` imports `market/rules` and never the other way.
  - `ForgeView.tsx` still shows the tools for weather profiles, hydro inflow, the snapshot window and demand, which the table does not name.
  - `tools/run/chain.py` keeps `get_pasa_regions`, which the table does not name either.
  - What several pieces need is in `core/session/loaded.py`, `core/hook_registry/core_modes.py`, `forge/logic/modelChange.ts` and `lib/utils/postJson.ts`.
  - Two request bodies share their class name with another one (`PlanRequest`, `ClusterRequest`), so FastAPI writes the path of their file into the model name in
    `/openapi.json`. That name follows the file; addresses and fields do not change, and nothing in the repository reads the name.
- [x] **4. The bulk move.** One script, all `move` and `merge` rows, all import lines, in one commit. Nothing else may be open at the same time. *Beside: nothing.*
- [x] **5. One composite builder** ([4.1](#41-composite-plants)). The parts register their types. *Beside: 6, 7, 9, 10.*
- [x] **6. One expansion calculation** ([4.2](#42-expansion-limits)). Each part shows its own; the growth table and the limits card also stay in Policy / Constraints and Structure / Stages.
- [x] **7. One retirement calculation** ([4.3](#43-retirement)). `fom_cost` is money per year everywhere (the user's word). Generation, Renewables and Storage / Retirement open the three screens.
- [x] **8. One outage and maintenance calculation** ([4.4](#44-outages-and-maintenance)). One sampler and an outage rate that acts once, both decided by the user. One question stays open there: the second
  maintenance outage of the convergence study. The four parts have their screens and menu entries.
- [x] **9. Limits over a period** ([4.5](#45-limits-over-a-period)). *Beside: 5, 8, 10.*
- [x] **10. The screen: menu from the parts, `SettingsView` cut** ([section 3](#3-the-menu-bar)).
- [x] **11. Cut the imports from `app/` into the parts**, server 25 lines and screen 69 ([worklist](#imports-that-point-the-wrong-way)). `test_app_imports_no_part` in `backend/tests/app/test_module_map.py` forbids both.
- [x] **12. Rewrite the guides**: `module-map.md`, `module.md`, `plugin.md`, `mcp-coverage.md`, the agent files. *Beside: 11.*
  They follow the tree after items 3 to 11.

### 4.1 Composite plants

**Done on 2026-12-24.** The builder is one code in `backend/app/composites/`; it knows no type. Each part registers its types, and the view, the API and MCP show those of one part or all.

| Part | Registers (in its `hooks.py`) | Where |
|---|---|---|
| Generation | `generator`, `ccgt`, `ocgt`, `cofiring_simple`, `cofiring_network`, `hydro_cascade` | `backend/component/generation/plants/catalog.py`, results in `results.py` |
| Storage | `bess`, `pumped_hydro` | `backend/component/storage/plants/bess.py`, `pumped_hydro.py`, `results.py` |
| Demand | `p2x` | `backend/component/demand/p2x/plant_type.py`, `plant_results.py` |

- **The register** is `app/composites/types.py`. A `PlantType` states its fields, its build function, what to do on an edit, the time series and sheets of its own, its note on detach and its results.
  A type of the same id twice is an error. Without any part the builder still imports, lists no type, and still shows and deletes the plants of a model.
- **What the types share**: `fields.py` (fields, bus, size, cost), `registry.py` (name, tag, register rows), `registry_rows.py`, `stored_run.py` (reading a stored run), `results.py` (energy and cost of a component).
- **`part`** is an optional input of `GET /api/build/plant/types`, `/plants`, `/plant/templates`, `/plant/results/{run}`, `POST /api/build/plant` and `/plant/place`, and of the MCP tools
  `list_plant_types`, `list_plants`, `list_composite_templates`, `get_plant_results`, `add_plant`, `place_composite`. Without it they answer for every part. An unknown part is refused with the list of parts.
- **Screen**: `CompositesView` takes `part`. `GenerationPlantsView`, `StoragePlantsView` and `P2XPlantsView` mount it from `generation/plants`, `storage/plants` and `demand/p2x`; the menu (item 10) has to point at them.
  The tab id `Composites` still opens every type: old projects and the map open any plant there, and a plant from a file has no type, so it is shown only there.
- **Pumped hydro is new** and has no default value: every number is an input, and one that is missing is refused by name. It is closed-loop (no natural inflow).
- **One basis, decided by the user on 2026-12-24: MW of electricity.** `backend/model/build/conversions.py` (Build > Links, `add_conversion`) counted a gas plant per MW of fuel. Its CCGT and OCGT now come from
  this builder with the numbers of its templates; its CHP, for which there is no plant type, stays a plain Link with the same basis. Only new builds follow it; rows in a saved project or template are not rewritten.
  Its hydrogen fuel cell, a plain Link too, counts per MW of electricity as well.
- **Still in the screen's builder**: `app/composites` reads the technology data of P2X through `demand/p2x/api` (`CompositeForm.tsx`, types in `api.ts`); it goes with item 11.

### 4.2 Expansion limits

| Rule | Where | What it counts |
|---|---|---|
| Begun in one year | `project_finance/assets.py` 181-243; as constraints in `market_baseline/solve.py` 309-348 | MW that **begin** in a year; what is over waits |
| Total | `project_finance/total_limits.py` 159-260 | MW that **stand** in this and every later year; links by their electric output |
| Left of a project | `assets.py` 146-148; `policy_choice/step.py` 94-96; `market_clock/answer.py` 245-263; `project_finance/__init__.py` 139 | `max_mw` less what is not retired |
| Left of a line | `assets.py` 90-93; `market_baseline/line_answer.py` 76-77 | MW **added on top of** the sheet |
| Carrier cap, floor, share | `constraints/custom_constraints.py` 349-394; the same rule written for PyPSA in `native_routing.py` 252-280 | total MW of generators, fixed ones included |
| Growth | columns of `carriers`, applied by PyPSA; checks in `constraint_checks.py` 42-126 | new MW per investment period |
| Site | `risk/siting/hooks.py` 57-72 | copies of one plant in one period against its potential |

- **True differences, to be kept**: flow in a year, stock over all later years and growth per period are three rules. A full market limit makes a project wait; a limit in the solve can
  make the run infeasible. `max_mw` frees the place of a retired plant for a project, but not for a line. Links count by output in the totals and by input in `p_nom_max`.
- **The one calculation**: in `market/companies/build_limits/`, `building.py` (`mw_left`, `room`, `used_in`, the queue), `lines.py` (`line_added`) and `total_limits.py`; in `app/expansion/`, `rules.py` with the three rules by name:
  `begins_in_year`, `stands_in_later_years`, `growth_in_period`; `growth.py` holds a solve to the third. The table above names the places of before.
- **Fixed plus variable MW** was written five times (`constraint_dsl.py` too). It is once in `app/utils/capacity.py`, not in `app/expansion/`: the constraints of a run call it, and they do
  not need the rest of `app/expansion/`. What the copies did differently (a blank size, weights, no variable) is an argument.
- **Each part registers** (`parts.py`, `backend/<part>/expansion/hooks.py`): which assets are its own, the size column, the factor to electric output. `app/expansion_view/` lists the room by
  part for the screens and `list_expansion_room`.
- The market simulation already calls the real queue from its solver, so that pair is not a copy.

### 4.3 Retirement

Done. The calculation is once, in `backend/app/retirement/`; the parts register with it.

| File | What it holds | Who calls it |
|---|---|---|
| `age.py` | is an asset there in a year: `build_year <= year < build_year + lifetime`, a blank `build_year` = 0, as PyPSA reads it; has a stated closing come | build of the network (a note), making a model from the master, run analysis, P2X results, the best mix, market baseline, project finance |
| `fixed_cost.py` | fixed cost per MW and year: `retirement_fixed_cost`, else `fom_cost`; the step to PyPSA's cost per run and back; the change of older workbooks | build of the network, stored results, PyPSA files, stochastic scenarios, run option, market baseline, ledger |
| `rule.py` | reads `can_retire`; says the closing rule | run option, market baseline |
| `stated.py` | carries out a stated closing | project finance |
| `units.py`, `hooks.py` | the run option: size between `p_nom_min` and `p_nom`, or whole units | a run, the chain |
| `parts.py`; `app/retirement_view/` | what each part owns; its units with the reason when one may not retire | the three screens, `list_retirement_units` |

- **`fom_cost` is money per MW and year** in every sheet (workbook schema 5). PyPSA charges it once per run, so `build_network` multiplies it by the years of the run. A stored run of before is read as it was solved.
- **Two ways to decide stay**, on the same cost: the run option finds one size for the whole run; the market simulation (`market_baseline/solve.py`) closes a whole plant in a year, with notice and no return. They
  differ on a blank cost: the run option leaves the unit out with the reason, the market simulation stops.
- **Parts**: generation has every generator but wind and solar, links and processes; renewables has wind and solar generators; storage has storage units. The keys of `retirementConfig` hold for all three;
  `retirementConfig.parts.<part>` states what one has of its own.
- `pathway_periods.py` asks PyPSA itself which assets are there. The screen has the same rule in `src/app/retirement/age.ts`.
- Lines have an age and nothing else: `network/` has no retirement folder, which fits.

### 4.4 Outages and maintenance

Done on 2026-12-24. The calculation stands once in `backend/app/outages` and imports no part.

| Calculation | Where in `app/outages` | Who calls it |
|---|---|---|
| Rates, repair times, partial state | `outage_rates.py`, `partial_outages.py` | chain, PASA, the studies in `analysis/reliability` |
| Which assets fail, as units | `units.py`, asks `parts.py`; units in a row: `outage_rates.unit_counts` | chain, PASA; the studies count the units of a row the same way |
| States from step to step | `sampler.py`: `step_chances`, `state_chances`, `walk` | the draw, below |
| The draw | `sampler.py` `states`: own random stream for each unit and sample; step from the clock; several units in one row | `samples.py` (events of ST, ranking) and `sample_outage_masks` (LOLE of PASA; `outage_mc.py`, `elcc.py`, `convergence.py`) |
| Availability before the outages of the run | `samples.py` `before_outages` | the three studies, through `maintenance_available_pmax(network, draws=...)` |
| Mean loss | `samples.py` `average_rows`, `expected_shares` | chain; no random numbers |
| Placement for the chain | `maintenance.py` with `pasa.py` | chain, `/api/chain/maintenance/place`: whole days; limits, gaps, several events, reserve, dates already set |
| Placement for the study | `placement_study.py` `place_maintenance` | `convergence.py`: snapshots; one length for all; one event; ignores dates already set |
| Applying a schedule | `maintenance_schedule.py` | every run |
| PyPSA's own maintenance | columns `maintainable`, `maintenance_*` | binaries in the solve; stays PyPSA's |

**What a part registers** (`<part>/outages/hooks.py`, `parts.register`): its assets, which of them fail, the chain settings that act on them, and one note. An asset has one part or none.

| Part | Its assets | Random outages | Maintenance |
|---|---|---|---|
| network | lines, transformers, links between two electric buses | links that state a rate; lines and transformers none | links; lines and transformers none |
| generation | generators but wind and solar; links and processes that give electricity | generators always (blank = the default rate; water of a hydro cascade only when stated), links when stated, processes none | yes |
| renewables | wind and solar generators | none | yes |
| storage | storage units, stores, links that charge or discharge a store | those links, when stated; storage units and stores none | those links |

- Electrolysers and other links without electricity at their end have no part. They are calculated as before and listed as `withoutPart`. Load shedding never fails.
- Every setting keeps its key and is one value for the whole system. A part shows those that act on it.
- The chain registers its operating reserve and its settings as readers (`parts.register_reader`); `Settings` of the chain is no longer imported.
- The routes `/api/outages` stand in `app/server/routes_outages.py`: in `app/outages` they would close an import cycle with the session.
- Screen: `app/outages/PartOutages.tsx`, shown by `src/<part>/outages/*Outages.tsx`. Placing stays in the Chain view, for all parts together. MCP: `get_outages`, `set_outages`, and `part` on the older tools.
- Proof: `tests/fixtures/outages_baseline.json` was captured before the change; `tests/app/test_outages_by_part.py` compares. The figures of the two decisions below were captured again; `_outages_case.CHANGED` names them.

**Decided by the user on 2026-12-24, and done:**

- **One way to draw**, that of the chain. The same seed and sample number give the same outages in ST, in the LOLE of PASA and in the studies; member k of a study is sample k. Before, a study drew its whole fleet from one
  stream, so another unit changed the outages of all, took the snapshot weight for the length of a step, and let a row with `outage_unit_mw` fail as one. `outageSeed`, `loleSeed` and the seed of each study stay settings.
  With `loleSeed` = `outageSeed` the LOLE is measured on the very samples that ST can solve and that are ranked; another seed keeps them apart.
- **The rate acts once.** A run keeps the `p_max_pu` from before its forced outages, and the studies draw on that. So their draw does not depend on the sample or the mean loss the run obeys. Planned outages stay in it.

**Open, for the user** (nothing changed):

- **Maintenance twice.** `place_maintenance` of the convergence study gives a unit a second outage when it already has dates. Small case: `test_check_outages_twice.py` on the branch `claude/check-faults-af2a94`.
- **Lines and storage units** have no random outage and no schedule: a new function, not part of this item.

### 4.5 Limits over a period

**Done.** `policy/limits/period_budgets.py` is the base. `investment_periods.py`, `policy/carbon/emissions/limits.py` and the market dispatch build on it.

| File | Its own rule |
|---|---|
| `policy/limits/period_budgets.py`, `investment_periods.py` | energy, emissions or dispatch over a period; unused amounts carry over between windows |
| `policy/limits/carrier_output_cap.py` | MW in **each snapshot**, not over a period; takes `refused_modes` from the base |
| `policy/limits/annual_budgets/` | yearly amount times hours / 8760, written into PyPSA columns |
| `policy/carbon/emissions/limits.py` | makes budgets for pollutants; no constraint of its own |
| `market/fuel/contracts.py`, `contract_solve.py` | not a budget: own variables and a price for fuel not taken |
| `structure/stages/market_dispatch/limits.py` | the base rule with day weights and use kept outside the network |

- **Once, in `policy/limits/shares.py`**: `annual_to_run`, `window_share`, `use_on` (used so far). `refused_modes` is in `period_budgets.py`.
- **Not united**: a share with carry-over (`window_share`) and a flat share without it, which holds for lines of the constraint language
  (`ModelContext.window_fraction`). The older hook of the annual budgets (`annual_budgets.extra_functionality`) has it too. It is still called in
  every solve but adds nothing: it needs a rolling step and a budget that is not `tracked`, and every rolling run marks all of them.
- **One call between the two `hooks.py`**: `policy/constraints/limits_link.py`. The limits register there, because they read the constraint language and an import back
  would be a cycle. It hands over `carrier_max_gen`, `carrier_min_gen` and `max_load_shed`.
- **The same limit in the constraint language does not carry over.** Known since step a1 of [optimisation-chain.md](./optimisation-chain.md), and kept.

### 4.6 The market group, folder by folder

| Today | Target | Mixed files |
|---|---|---|
| `exchange` | `app/exchange/`: the table definitions, `lookups`, `demands`, `sheet_plan`, `market_names` | to `policy/support/`: `certificate_rows`, `obligations`, `policy_bids`, `policy_instruments`, `policy_reach`, `policy_rules`. To `policy/carbon/`: `carbon`. To `market/contracts/`: `contract_terms`, `tariff_rules`, `tariffs`, `refund_rules` |
| `market_rules` | `market/rules/` and `market/companies/` | `market_*` hold the market sheet, `rules_*` the company sheets |
| `market_contracts`, `market_tariffs` | `market/contracts/` | - |
| `market_ledger` | `market/companies/` | pays certificates and refunds too, but is one ledger: whole |
| `project_finance` | `market/companies/` | `total_limits` to `app/expansion/`, `formulas` to `app/finance/`; `assets` cut in three (state, building limit, closing) |
| `market_policies`, `policy_choice` | `policy/support/` | - |
| `market_capacity_limits` | `app/expansion/` | - |
| `market_clock` | `structure/stages/` | `pack.py` asks the external actors and stays with the clock |
| `market_dispatch` | `structure/stages/` | `price.py`, `rules.py`, `settings.py` apply market rules ([Not sure 6](#6-not-sure)) |
| `market_pasa`, `market_optimise`, `market_price_outlook`, `market_game` | `structure/stages/` | - |
| `market_baseline` | `structure/stages/` | `line_answer.py` decides on lines ([Not sure 7](#6-not-sure)) |

### 4.7 Other mixed units

| Unit | Result |
|---|---|
| `studies/market_studies` | auction and simulation (clearing by rule) to `market/rules/`; merchant, bid strategy, optimal bid, strategic to `analysis/bidding/`; PPA to `analysis/contracts/`; price formation, LMP to `analysis/prices/`; `hooks.py` cut in four |
| `model/forge` | query, adjust and scale to `tools/forge/`; clustering and slice to `network/reduction/`; seasonal rating to `network/line_rating/`; snap, conversions, merge to `model/build/`; temporal clustering to `model/time/`; repairs to `model/check/` |
| `core/settings` | used by the store and by every part: `app/project_settings/`. Run settings (`run_settings.py`, `run_modes.py`): `run/scenarios/`. Addresses and secrets: `settings/`. `routes_project.py` holds both and is cut |
| `pypsa/results` | read-out stays in `run/engine/results/`; power flow, phase shifters, N-1 to `network/security/`; MGA stays, because it solves the model again |

### Imports that point the wrong way

Worklist of item 11, as import lines, without `main.py`, tests and scripts. The counts of before are those of 2026-12-24 after items 4 to 10.

| From | Into | Lines | Files |
|---|---|---:|---:|
| `run/engine` | another part | 0 (was 17), kept by `tests/run/test_engine_imports_no_part.py` | 0 |
| server `app` | a part | 0 (was 39, then 25 and one type), kept by `test_app_imports_no_part` | 0 |
| `app/run_store.py` | `results/history` | 1, stays: it only forwards an old address | 1 |
| screen `app` | a part | 0 (was 69), kept by the same test | 0 |
| screen `app/shell/tabs/sectionProps.ts` | types of the parts | 5 (was 7), stay | 1 |
| screen `app/shell/tabs/registry.ts` | the `menu.tsx` of every function | 54, stay | 1 |

`run/engine` and `app` may import each other; that is not part of this item.

**Two files of the screen stay as they are**: `registry.ts` lists what the parts show, and `sectionProps.ts` states what `App.tsx` hands to them. Both are the wiring, and the second imports types only.

**Four groups, no file in two of them.** So that this holds:

- On the screen, a file or name that moves leaves one forwarding line (`export ... from`) at its old address. Nobody edits a user of it in another group's files.
  On the server only D moves files, and it changes their users itself (`market`, `policy/support`, `structure/stages`): no other group works there.
- Only group B edits `App.tsx`. Only group A edits `backend/app/hook_registry/`.
- In `docs/module-map.md`, A deletes the import rows of `app/composites`, `app/project_settings`, `app/retirement_view`, `app/server` and `app/session`; D those of `app/expansion`, `app/expansion_view` and
  `app/finance`, and adds its new folder. The rows are neighbours, so the second merge may ask: both deletions hold.
- When all four are merged, one closing step deletes the forwarding lines and adds the test: no file of `app/` imports a part, on the server but `main.py` and `run_store.py`, on the screen but the two files above.
  **Done.** The test leaves out the screen tests (`*.test.ts`, `*.test.tsx`) that stand in `app/`: they mount the view of a part to test the shared code.

| Group | Server lines | Screen lines | Folders |
|---|---:|---:|---|
| A. Readers of the core | 8 | - | `app/session`, `app/project_settings`, `app/server`, `app/composites/routes.py`, `app/retirement_view` |
| B. Loading a project, and the frame | - | 34 | screen `app/session`, `app/shell`, `app/project_settings`, `App.tsx`, `CompositesTabs.tsx` |
| C. Composites and small types | - | 27 | screen `app/composites` but `CompositesTabs.tsx`, `app/outages`, `app/workbook`, `app/retirement`, `app/charts`, `app/types` |
| D. Expansion and finance | 17 and one type | 8 | `app/expansion`, `app/expansion_view`, `app/finance`; screen `app/expansion` |

**A. Readers of the core (server).** The core asks, the part registers, as with `register_reader` in `app/outages/parts.py`. Without the part the core still starts.

| File | Imports | Cut |
|---|---|---|
| `session/sqlite_store.py` | `run/scenarios/run_settings` | New `app/project_settings/run_settings.py` with `register(reader)`. The reader has `split_from_model`, `apply`, `window_for_model`, `read`, `payload_defaults`; `run/scenarios/hooks.py` registers it. Without it the sheet stays in the model. `snapshot_labels` and `step_hours_of` only read a model: they move there as plain functions |
| `project_settings/dates.py`, `limits.py` | the same (2) | the same reader; the name `SETTINGS_KEY` moves to `app_state.py` |
| `retirement_view/routes.py` | the same | the same reader, `payload_defaults` |
| `server/routes.py` | `run/queue`, `results/history`, `plugins` (3) | New hook kind `health`: `fn() -> (name, block, is_problem)`. Each of the three registers its block; the text of `/api/health` stays the same |
| `composites/routes.py` | `results/history/run_store` | `results/history` registers how a stored run is opened by its name |

`run_queue` and `run_store` have no `hooks.py` today; each needs one. The scan must find them before the first health request.

**B. Loading a project, and the frame (screen).** `App.tsx` is the place that joins: `app/` states an interface, `App.tsx` hands over what a part made.

| File | Imports | Cut |
|---|---|---|
| `session/useModelLoad.ts` (12), `useSessionRestore.ts` (4), `useOutsideChanges.ts` (2), `useClearModel.ts` (1) | run controls, scenarios, horizon, carbon library, constraints, shown run, setting problems, sheets | New `run/scenarios/useModelRestore.ts` holds what they set: from a model, from the saved controls, and the name of the file. `run/scenarios` imports those readers already. The four hooks take one argument `restore` of a type that `app/session` states |
| of these, `refreshSettingProblems`, `useSettingProblemsSync`; and `shell/FunctionPage.tsx` (1) | `settings` | `settingProblems.ts`, `useSettingProblems.ts` and `SettingProblems.tsx` move to `app/project_settings`: they import nothing but `app/` |
| of these, `stripSeriesSheets` | `model/editor/logic/sheets` | moves to `app/workbook/sheets.ts` (new file, made by this group) |
| `shell/TopBar.tsx` (4), `shell/useLeaveGuard.ts` (1) | queue, training | `TopBar` takes the two tutorial buttons as elements and the queue as the few values it shows; the guard takes `hasJobs` |
| `shell/WelcomeView.tsx` (2) | examples, starter packs | moves to `model/files`: it opens projects |
| `shell/tabs/savedPlace.ts` (1) | `tools/forge/operations` | the table of old tool ids (`MOVED_TOOLS`) moves to `shell/tabs/movedTools.ts`; Forge reads it there. Not into `savedPlace.ts`: that needs `registry.ts`, which loads the menus that Forge fills, a circle |
| `project_settings/logic/appState.ts` (1), `types.ts` (1) | `plugins`, `run/queue/options` | the two storage keys and the type `AdvancedSolveOptions`, with the types in it, move to `app/project_settings/logic` |

The remaining 4 lines are those of `composites/CompositesTabs.tsx`: the file moves to `model/composites`, because it only chooses among the views of the parts; `App.tsx` changes one import.

**C. Composites and small types (screen).**

| File | Imports | Cut |
|---|---|---|
| `composites/CompositeForm.tsx`, `CompositeTable.tsx`, `ConnectionSchematic.tsx`, `PlaceForm.tsx` (4) | `model/editor/logic/connections` | the file moves to `app/composites/logic`: only these four use it |
| `composites/CompositeForm.tsx`, `api.ts`, `charts.ts` (3) | `demand/p2x/api` | the types `TechParam`, `TechEntry`, `TechCatalogue`, `WaterfallStep` move to `app/composites/api.ts`; the call that fetches the P2X data is a prop, given by `P2XPlantsView` and `AllCompositesView` |
| `composites/CompositesView.tsx`, `ResultsSection.tsx` (2), `pathway.ts` (4) | `results/reporting` | `fetchReportRuns` only lists the stored runs (`GET /api/runs`): it and `ReportRunOption` move to `app/session/api/runs.ts` (new file) |
| `composites/useComposites.ts` (3) | `mergeFragment`, `WorkbookFragment`, `sheets` | `mergeFragment.ts` with its two types moves to `app/workbook`; the import of `stripSeriesSheets` changes in the closing step |
| `outages/Maintenance.tsx`, `PartialOutages.tsx`, `api.ts`, `PartOutages.tsx` (4) | `structure/stages/chain` | the calls and types of maintenance and partial outages move from `chain/api.ts` to `app/outages/api.ts`; the few `chain-*` styles they use move to a style file of `app/outages` |
| `workbook/workbook.ts` (5) | names of sheets, `isPiecewiseSheet` | the names and the test move to `app/workbook/sheetNames.ts` |
| `retirement/sections/PartRetirement.tsx`, `Retirement.tsx` (2) | `defaultRetirementConfig` | moves to `app/retirement` |
| `charts/options.ts`, `types/index.ts` (2) | `FreqCurve`, `FuelCostsResult` | the types move to `app/charts` and `app/types`; the part forwards them |

**D. Expansion and finance (server and screen).** Proposal for `app/expansion`: **move the market-table code to `market`, do not register it.** Central decided so on 2026-12-24; done.

| Server file | Lines | Cut |
|---|---:|---|
| `expansion/building.py`, `total_limits.py`, `lines.py`, `edit.py`, `view.py`, `routes.py` | 11 | move to `market/companies/build_limits/` |
| `expansion/parts.py` | 1 | stays with `rules.py`; `name_of` and `names_in` move from `policy_reach.py` to `app/exchange/lookups.py` |
| `expansion_view/listing.py`, `routes.py` | 5 | the extendable assets stay; `_projects` and the year of a market run move to `build_limits/`, which registers them as a reader in `expansion/parts.py` |
| `finance/formulas.py` | a type | `used_by`, the only user of `Setup`, moves to `project_finance/`; the list of formulas stays |

Reasons:

- The six files read `RAGNAROK_SimProjects`, `RAGNAROK_SimBuildLimits` and `state_assets`, tables of the market simulation only. Their address is `/api/market/capacity-limits`, and nobody but `market`,
  `policy/support` and `structure/stages` calls them. Without the market there is nothing for them to limit.
- To register, `app/` would need places for the cells and rows of a sheet, the reach of a policy, the opening state, the projects and the run settings, each with one registrant for good. That hides the import and cuts nothing.
- It stays one calculation. The imports it makes (`market/companies` to `policy/support` and `structure/stages`, and those two to `market`) all have a row in the map already.
- What serves every part stays in `app/expansion`: which part owns an asset, and the three rules.

| Screen file | Lines | Cut |
|---|---:|---|
| `expansion/CapacityLimitsCard.tsx` | 3 | moves to `market/companies/build_limits` |
| `expansion/sections/PartExpansion.tsx`, `CarrierGrowthEditor.tsx` | 5 | takes the limits card and the first year of the market settings as props; the four screens in `<part>/expansion` hand them over (`build_limits/useMarketLimits.tsx`). `saving.ts` moves to `app/utils`, `growthLimitHint` to `app/expansion`; the styles it uses from `market-sim.css` to a file of its own |

**Order.** A, B, C and D at the same time, then the closing step. D is the largest. A and B touch what every project load runs through: open an old project, a new one and one from an agent before the merge.

## 5. What makes the move risky

- **Paths that are text, not imports.** `backend.app.main:app` in `run.ps1`, `serve.ps1`, `run.command`, `serve.command`, `mcp/autostart.py`, `running_backends.py`, the connector and `launch.json` stays right with the chosen root.
  Modules started as programs (the workers of `market_clock` and `market_game`, `in_turn`, `run/chain/one_period`, `demand_store/refresh`) are named from the package of the code that starts them
  (`f"{__package__}.worker"`): right as long as both stay in one folder, as the table says. The other names that are text are in [the list below](#text-the-move-script-must-rewrite).
- **`market_clock/parts.py`** lets an environment variable name a function as `module:function`. The external pack may also import market modules. Its repository was not read; check it before the bulk move.
- **`backend.pypsa` is a published address**: `docs/plugin.md` tells plugin authors to import `backend.pypsa.network`, and scripts use it. Keep forwarding files there: `backend/pypsa/__init__.py`, `network`, `network.serialize`, `results`. They are new files, not rows.
- **Data files** beside their module (20 JSON files) are in the table and move with it.
- **`.env` and the pandas option** need no line in a part: `backend/__init__.py` does both, and Python runs it before any package below `backend/`.
  Programs in another Python environment (CLIMADA, pandapower, PyPSA-Earth) are started with `env_file.environ_for_other_python()`, so the option does not reach them.
- **`backend/` on the import path.** The CLIMADA worker runs with `backend/` as its folder and `scripts/physical_risk_build_hazard.py` puts it on `sys.path`. After the move every part there is a top-level name too
  (`model`, `settings`, `storage`, `tools`, `plugins`, ...) and comes before an installed package or a module of the same name. Run one real worker job after the move; no test does it.
- **MCP** must never import `backend.app`, nor a part: a light install has only `requirements-mcp.txt`.
- **Tests** find folders through `backend/paths.py` and import helpers by their full name, so one level deeper breaks neither. Tests that read files of the server or the screen by path are in the list below.
- **Screen**: `package.json` states the lint rule "logic imports no React" by path; it already holds for today's folders and for the target folders. It states no test coverage. `App.tsx` and the folder `app/` differ only in capitals and ending;
  never import the bare folder `app`. The order of the style files in `index.css` must not change.
- **Saved text in projects** does not hold folder names, so no project needs a change. The hook registry shows the folder name in its error messages only.

### Text the move script must rewrite

**General rule.** In every tracked text file but `structure-map.*` and `build/`, replace each old path (`backend/app/run/chain/runner.py`) and each old dotted name (`backend.app.run.chain.runner`) by its target in the table,
the longest first. A folder is the row of its `__init__.py`. Four cases need care:

- A group that ends as `merge` into `backend/app/__init__.py` (`core`, `modules`, `risk`, `studies`) is **no prefix**: `backend.app.modules.reserves` is not `backend.app.reserves`. Replace a folder only where a row for the whole name exists.
- A `split` file has several targets: take the one that holds the function or variable named after it.
- `backend.app.main`, `backend.app.run_store`, `backend.app.sqlite_store` and `backend.app._pandas_compat` stay.
- `docs/plugin.md` and `example_plugins/` keep `backend.pypsa`, the published address.
- `backend/tests/test_import_cycles.py` keeps its text: its paths are made-up folders, and `engine='backend/pypsa'` in it describes them, not this repository.

"Every text file" includes JSON (`technologies.json`, `supplychain_sectors.json`, the two `pypsa_schema*.fixture.json` of the screen, which repeat a text of `pypsa_schema_builder.py`) and TOML (`.codex/agents/`).

**These fail without an error message when they are missed**, so check them first:

| File | Text | What happens when it is missed |
|---|---|---|
| `backend/paths.py` | `PART_FOLDERS = ("app",)` | the hooks of a part that is not named are not loaded. New value: `app model network generation renewables storage demand market policy structure run results analysis tools settings plugins`. `test_module_hooks.py` finds a forgotten one |
| `market_clock/parts.py` | `_PATHS`, 9 entries `module:function` | the part counts as not connected. One of them, `market_clock.pack:decide`, is also compared with the path a user states |
| `tests/test_market_baseline_clock.py` | two `pytest.importorskip("backend.app.market...")`, `PARTS` | the whole file is skipped |
| `tests/test_market_policies.py`, `test_market_rules.py` | `MARKET = REPO_ROOT / "backend/app/market"`, read with `rglob` | an empty or smaller folder is searched and the test passes. The files are in `app/exchange`, `app/expansion`, `market`, `policy/support`, `policy/carbon` and `structure/stages` then: make it a list |

**The rest of the text that is used when the program or a test runs:**

| File | Text | New value or rule |
|---|---|---|
| `backend/tests/_layout.py` | `LAYOUT` | the value in its docstring; `screen_folders`: `app model network generation renewables demand market policy structure run results analysis tools settings plugins training` below `src/` |
| `backend/tests/_import_graph.py` | `SET_ASIDE = ('pypsa/utils', 'core/settings')` | `('app/utils', 'app/project_settings')` |
| `backend/tests/fixtures/import_cycles.txt`, `private_imports.txt` | unit names on every line | write them again from `_import_graph.read()` after the move. A unit is `<part>/<function>` then, so there are fewer. Compare with the old lines translated by the table: a pair that was not there before is a mistake of the move |
| `docs/module-map.md`, section 1 | the tree under `backend/app/`, the three tables | first line `backend/`, then `<part>/` and `<function>/`; the four files directly in `backend/app/` go to "Files with a name of their own". `test_module_map.py` reads it |
| `backend/tests/test_module_map.py` | the examples of `test_a_wrong_place_is_refused_with_the_right_one` | by hand: they name groups and features |
| `backend/tests/test_module_hooks.py` | `CORE_FILES`, `CORE_TO_MODULE_ALLOWLIST`, `GROUPS`, `_feature_of` and its examples, `m.startswith("backend.pypsa.")`, `"backend.pypsa.results"` | by hand. The keys are `<part>/<function>`; the engine is `backend/run/engine`. `REGISTERED_SURFACE_ANCHOR` must **not** change |
| `backend/tests/test_mcp_coverage.py` | keys of `MODULES`: the name of the folder with the `hooks.py` | `model_check` `check`, `capacity_market` `capacity`, `demand_response` `flexible`, `ev_fleet` `ev`, `fuel_costs` `fuel`, `physical_risk` `climate_risk`, `adequacy` `reliability`; new from the splits: `limits`, `rules`, `bidding`, `prices`, `contracts` in the place of `market_studies` |
| `backend/tests/test_flex_demand_reserve.py`, `test_market_game.py` (2), `test_market_runs.py`, `test_market_side_by_side.py`, `test_pasa_network.py` (2) | `monkeypatch.setattr("backend....")` | general rule. `backend.pypsa.chain.outages` becomes `backend.app.outages.samples` |
| `backend/tests/test_run_queue.py`, `test_tz_highs.py` | code for `python -c` | general rule |
| `backend/tests/test_co2_only_baseline.py`, `test_demand_response_baseline.py`, `test_market_contract_sheets.py`, `test_market_policies.py`, `test_market_tariff_sheets.py`, `test_no_contract_baseline.py`, `test_route_list.py` | `python -m backend.tests.test_...` in messages and docstrings | general rule |
| `backend/tests/test_limits.py`, `test_market_contract_sheets.py`, `test_market_policies.py` (2), `test_market_tariff_sheets.py`, `test_mcp_settings_reach.py` (`app_config.json`) | `frontend/Ragnarok_default/src/...` | general rule |
| `backend/tests/test_run_options_reference.py` (26), `test_mcp_settings_reach.py` (3: `features/core/settings/logic/types.ts`, `.../advancedSolve.ts`, `lib/types/index.ts`) | paths from `src/` on | general rule without `frontend/Ragnarok_default/src/` |
| `backend/tests/test_mcp_settings_reach.py` | `backend/mcp/tools/core/settings.py` (a `split`) | the target that holds `set_run_settings`: `backend/mcp/tools/run/run_settings.py` |
| `backend/scripts/setup_pandapower_env.sh` | `backend/pypsa/network/pandapower_env.py`, started by path | general rule |
| `scripts/gen_market_exchange_doc.py` | `backend/app/market/exchange/tables.json` | general rule |
| `frontend/Ragnarok_default/scripts/generate-support-matrix.mjs` | `from backend.pypsa.pypsa_schema_builder import ...` for `python -c` | general rule |
| `.../market_rules/RulesCards.test.tsx` | `backend/app/market/exchange/market_names.json` | general rule |
| `ContractsCard.test.tsx`, `PoliciesCard.test.tsx`, `TariffsCard.test.tsx` | `src/features/market/.../*.fixture.json` | general rule |
| screen files | names in `jest.mock('...')`, `import('...')` as a type or a call, `require('features/...')` | the same rule as for `import ... from`; relative ones too |
| `src/index.css` | 9 lines `@import "./styles/..."` | the target of each file, **in the same order** |
| `frontend/Ragnarok_default/package.json` | the patterns `features/...`, `shell/*`, `shared/...` and the files `src/lib/**` | nothing to do for the move; delete them after it |

**Text only people read**, by the general rule: `backend/app/run/options/reference.py` and `routes.py` and the `consumer` texts in the `routes.py` of features (served by `GET /api/run-options`, so the answer shows the new
file names), the text of `mcp/tools/model/importers.py`, `backend/.env.example`, `backend/requirements*.txt`, `run.ps1` and `serve.ps1` (with `\`), comments and docstrings, `README.md`, `docs/`, `.claude/agents/`, `.codex/agents/`.

**Needs no change**: the start of `main.py`, `.claude/launch.json` (now `--reload-dir backend`), the workers named above, `.gitignore` (no target path is ignored), data files read beside their module, `/api` addresses.
`backend/mcp/server.py` names the tool files in imports whose order must stay.

## 6. Not sure

The pick is what the table says.

| # | What | Candidates | Pick and reason |
|---|---|---|---|
| 1 | **Where the parts are** | (a) `backend/<part>/`, `src/<part>/`; (b) `backend/app/<part>/`, `src/features/<part>/` | (a). With (b) the agreed `app/` would be `backend/app/app/`. (a) costs a new start rule for `.env` and pandas (item 1) |
| 2 | **`control_panel`**: rules that ignore values such as ramp limits or minimum up time | `policy/constraints/`; `structure/horizon/` | `policy/constraints/`: it is about which constraints hold. But it is no policy |
| 3 | **MGA** (near-optimal alternatives) | `structure/horizon/`; `analysis/` | screen in `structure/horizon/`, calculation in the engine. The tree has no good place: it is a way of solving, not a horizon |
| 4 | **The Actor market tab** | whole in Structure / Stages; cut over Market, Policy, Structure | cut: stages and runs in Structure / Stages, the cards about rules, companies, contracts and policies at their function |
| 5 | **The loops of rolling, multi-year, sampling and day-ahead** (`pypsa/rolling.py`, `pathway.py`, `sampling.py`, `day_ahead*.py`) | `run/engine/`; `structure/` | engine: it calls them, and may not import a part |
| 6 | **`market_dispatch/price.py`, `rules.py`, `settings.py`** | `structure/stages/`; `market/rules/` | stages: they read the fleet of one solved day. The price rule itself is market design |
| 7 | **`market_baseline/line_answer.py`** (which lines are built) | `structure/stages/`; `network/expansion/` | stages: it is the LT step of the market simulation |
| 8 | **Ramp-rate limits** (`Ramp.tsx`, `pypsa/network/ramp.py`) | `generation/plants/`; `model/time/` | section in `generation/plants/`, calculation in the engine |
| 9 | **`emission_charges`** | `run/engine/`; `policy/carbon/` | engine: every run uses it, also without a policy |
| 10 | **`exchange` as a folder of `app/`** | `app/exchange/`; `structure/stages/` | `app/`: market, policy and stages all read it. `market_names` is market design, but the common look-ups need it |
| 11 | **Merge of two networks** (`merge_models`) | `model/build/`; `network/reduction/` | `model/build/`: it adds, it does not reduce |
| 12 | **Run settings** (`run_settings.py`, `run_modes.py`) | `run/scenarios/`; `app/project_settings/` | `run/scenarios/`: a scenario is a stored copy of them. The store must then stop importing them |
| 13 | **Merge of a fragment** into the model (`workbook/fragment_merge.py`) | `app/session/`; `model/editor/` | `app/session/`: the builders of three parts use it |
| 14 | **`fuel_costs` holds variable O&M** too | whole in `market/fuel/`; VOM to `generation/plants/` | whole: one plan of the marginal cost |
| 15 | **Asset swap, ESS business case, merchant**: they solve again | `analysis/`; `storage/`, `generation/` | `analysis/`, as agreed |
| 16 | **Attaching hydro inflow and weather profiles** (`importers/routes_profiles.py`) | `tools/data/`; `renewables/siting/` | `tools/data/`: it fetches external data |
| 17 | **Shared parts of the market sheets on the screen** (`Cell.tsx`, `ruleEdits.ts`) | `market/rules/`; `app/components/` | `market/rules/` for now; contracts and limits use them |

Of these, **1, 2 and 3** need the user's word; so does the change of the studies' random numbers ([4.4](#44-outages-and-maintenance)). The rest can be changed later without harm.

## 7. What was not read

- Nothing was run: no test, no solve, no server. Statements on results come from reading.
- Many files were placed by their description, public names and who imports them, not read line by line: most screen components, `lib/types/index.ts`, `index.css`, the importers.
- Tests were placed by what they import and by their first lines; 119 of them by hand. A test in a neighbouring part does no harm.
- In section 4 the main places were read again; line numbers of smaller copies come from one reading.
- Not read: the external packs `mago` and `mago-ragnarok`, the source of PyPSA, `backend/scripts` and `backend/physical_risk_worker` beyond their imports.
