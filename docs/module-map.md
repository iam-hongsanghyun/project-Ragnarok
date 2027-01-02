# Module map

This map says where every file goes. Section 1 is current and guarded: `backend/tests/app/test_module_map.py` reads it and fails when a file stands
outside it. The plan behind it is [structure-map.md](./structure-map.md).

To add a feature, see [Where does a new feature go](#where-does-a-new-feature-go).

**Sections 2 to 7 are history.** They record the first move (stages M1 to M5, approved on 2026-12-22), from one flat folder into the groups `core`, `model`,
`modules`, `run`, `studies`, `risk` and `market`. On 2026-12-24 every file moved again, to the tree of section 1; [structure-map.tsv](./structure-map.tsv) has
the group folder of each file in the column `present` and its folder now in `target`. So a path in sections 2 to 7 leads nowhere today.

Contents:
[1 Where every file is](#1-where-every-file-is) ·
[2 Every file and its target](#2-every-file-and-its-target) ·
[3 main.py and the MCP tools](#3-mainpy-and-the-mcp-tools) ·
[4 Split and duplicated features](#4-split-and-duplicated-features) ·
[5 What makes a move risky](#5-what-makes-a-move-risky) ·
[6 Order of moves](#6-order-of-moves) ·
[7 Open questions](#7-open-questions)

## 1. Where every file is

### The rules

1. Ragnarok is one tool. A folder is one function; the folders below it are its sub-functions.
2. The top folders, the **parts**, are the parts of a power system in the order a user works. `app/` holds what no part owns.
3. One function has the same `<part>/<function>` name for its calculation, its screen, its MCP tools and its tests, so one name finds all four. The backend, its
   tests and the screen have the folder of the menu above the part: `component`, `market` or `results`. Unit names, as in the tables below, leave it out.
4. The folder holds the function's calculation, its `hooks.py`, its `routes.py` (API) and its settings code. Any function may have a `hooks.py`.
5. A function that applies to several parts (outages, expansion limits, retirement, composite plants) is calculated once, in `app/`; a part holds only what is its own.
6. When several modules end in one function, each keeps a folder of its own below it (`structure/stages/market_clock/`).
7. `run/engine` is the engine: build the network, solve it, read it. It imports no part. Every part may import it.
8. These never change in a move: MCP tool names, API addresses, saved-project keys, sheet names, setting names, hook ids, tab ids.

### Backend

The first level is the part, the second the function, the third the sub-function. A part that shares a menu with others stands in the folder of that menu
(`market/policy/`); its name is the last word. A screen folder may use any of these names, and stands in the same folder of the menu.

```
backend/
  app/                       what no part owns; not in the menu
    session/                 the working model: session store, project.db store, series windows, sheet statistics, merge of a fragment
    project_settings/        app state, config files, data folder, dates, limits
    setting_defaults/        the defaults of the project settings as every part reads them: thresholds, run settings
    required_inputs/         the inputs a run option needs while it is in use, each stated once: what it is, where to enter it, when it is needed; the words an option may hold, which its module hands over (hook kind `option_choices`); and the one error message
    journal/                 history of edits, diff and undo
    log/                     the log of what was applied to the model: originals, entries, the values computed from them; each part registers its rows
    events/                  live messages to open screens, and who made a change
    server/                  health, start-up status, log, other backends on this machine
    hook_registry/           how a part plugs into a run
    exchange/                the tables that market, policy and stages hand to each other, and their look-ups
    composites/              the one builder of composite plants: register of types, technology values, results
    retirement/              the one retirement calculation: who may close, age, fixed cost per year, stated closings; each part registers its assets
    retirement_view/         the units of each part and why one may not retire, for the screens and the MCP tool
    outages/                 the one outage and maintenance calculation: rates, sampler, placement, schedule; each part registers its assets
    expansion/               what may be built: which part owns an asset, and the three rules. The projects and limits of the market simulation are in `market/companies/build_limits`
    expansion_view/          what each part can still expand, for the screens and the MCP tool
    finance/                 list of the finance formulas and their references
    discounting/             present value, annuity, level loan, rate of return, payback, WACC: the one place of these formulas
    selectors/               choose rows of the model by a rule
    units/                   fuel prices per MMBtu, tonne or barrel as currency per MWh
    upstream/                requests to public services: HTTP client, weather of a point and its conversion to availability
    utils/                   small readers of a network: electric buses, renewables, load shedding, weightings, fixed plus variable MW
  model/                     only what a run needs
    editor/                  edits to sheets and components
      piecewise/             piecewise cost and efficiency curves
      series_transform/      scale, offset, shift, clip, grow, set or fill a time series, on the log
    build/                   snap to buses, conversion templates, merge of two networks
    time/                    snapshots, weightings, time units, sampling, temporal clustering
    check/                   checks before a run, reasons after a failed one, repairs
    log/                     whose entries stand in the log of this part: what no other part claims
  file/                      files a model comes from and goes to
    files/                   files a model comes from and goes to
      project_file/          project workbook, project.db, template, examples
      pypsa_io/              netCDF, HDF5, PyPSA Excel and CSV, MATPOWER, pandapower
  component/network/         lines, transformers and buses
    reduction/               clustering and slice
    line_rating/             seasonal line rating
    security/                power flow, N-1 study, AC check of a dispatch, phase shifters
    outages/                 which lines and links the outage calculation counts as the network's
    expansion/               its lines, transformers and links; solve in rounds, because a line that grows changes its impedance
    log/                     whose entries stand in the log of this part: lines, transformers, links between electric buses, buses
  component/generation/      power plants
    plants/                  the plant types that generate; configurations, part load, start costs, hydro cascade
    outages/                 which plants can fail; the companion step of Force-LP: planned outages of generators
    retirement/              which assets of generation may close
    expansion/               which plants may be expanded, and their room
    log/                     whose entries stand in the log of this part: plants that are not wind or solar, and their carriers
  component/renewables/      wind, solar and their sites
    siting/                  renewable potentials as plants, and the best mix of places
      screening/             statistics of candidate sites and regions
    outages/                 which wind and solar units have maintenance
    retirement/              which wind and solar units may close
    expansion/               which wind and solar plants may be expanded, and their room
    log/                     whose entries stand in the log of this part: wind and solar plants and carriers
  component/storage/         what stores energy
    plants/                  the plant types that store: battery, pumped hydro
    outages/                 which storage units, stores and their links the outage calculation counts
    retirement/              which storage units may close
    expansion/               which storage may be expanded, and its room
    log/                     whose entries stand in the log of this part: storage units and stores
  component/demand/          what uses electricity
    forecast/                future demand: growth and drivers
    flexible/                shiftable and price-sensitive load, and its value
    ev/                      electric vehicles as storage, EV movement between regions
    p2x/                     power-to-X chains, hydrogen rules, results
    log/                     whose entries stand in the log of this part: loads
  market/market/             prices, money and the companies
    fuel/                    fuel prices, fuel contracts and variable O&M
    rules/                   market design and clearing by rule: auction, simulation, the market sheet
    companies/               what each company decides by
      project_finance/       WACC and needed price of a project, loan terms from risk, who pays, projects and lines under construction
      build_limits/          MW left and room of a project, the queue, the limits on new capacity and their edits, MW added to a line
      market_ledger/         settlement and the accounts of the actors, tariffs from cost, refunds
    reserves/                operating reserves: products and regions
    capacity/                capacity requirement with its price, or a stated payment per MW
    contracts/               terms of contracts and tariffs
      market_contracts/      PPAs: price range of each pair of seller and buyer, who signs, and the edits of their sheets
      market_tariffs/        the sheets of grid finance, tariffs that follow cost and refunds, and edits of them
    day_ahead/               day-ahead plan on a forecast, then real time with the actual values
  market/policy/             what the state asks for
    carbon/                  the carbon price of the market simulation
      carbon_pricing/        declares the carbon price of a run as an objective term, and its preview
      emissions/             pollutants other than CO2: yearly limits, results, preview
    limits/                  budgets over a period, limits by investment period, output cap and floor
      annual_budgets/        yearly energy and emission budgets
    support/                 certificates, obligations and the instruments of a policy
      market_policies/       policy sets: which row holds for a project, how each applies and its limits, and edits
      policy_choice/         combinations of policies a project may have, their finance, and sharing out the yearly limits
    constraints/             user constraints and the constraint language
      control_panel/         switch PyPSA limits off by rule
    log/                     whose entries stand in the log of this part: global constraints
  market/procurement/        what one buyer of energy signs: its site, offers, tariffs and bill
  structure/                 how the problem is solved
    horizon/                 the window and what is uncertain in it
      stochastic/            weighted scenarios inside one solve
    stages/                  linked stages LT, PASA, MT, ST
      chain/                 the stages optimised one after another
      market_clock/          market simulation: years, months, days and the state between them
      market_dispatch/       one day of dispatch for a decided demand, and the price rule
      market_pasa/           whether the decisions of a year or month can serve the load
      market_optimise/       LT, PASA, MT and ST solved for least cost in the place of the simulated ones
      market_baseline/       optimisation in the place of the actors, and the three ways side by side
      market_price_outlook/  the price a yearly decision expects from costs, where no day was simulated
      market_game/           the offers of a day as a game between companies
  run/                       send, follow and keep runs
    scenarios/               saved scenarios, their overrides, carbon library, constraint sheet, run settings
    flow/                    graphical project process, layered scenario tree, modules with cases (what a module offers comes from its hook `flow_module` and, on the screen, from `flow` in its `menu.tsx`), yearly feedback loops, import/export
    engine/                  build, solve, read
      engines/               the solve engine behind one interface (PyPSA)
      network/               the workbook as a PyPSA network
      emission_charges/      emissions of a run and their price
      results/               a solved network as the result of a run
    queue/                   queue, solve worker, payload preparation
      options/               list of run options, guards, solver options
      progress/              live progress, time estimate, parts solved side by side
  results/results/           a stored run read back
    history/                 stored runs, their import and export
    analytics/               the result cards
      stored_run/            the run itself: one period, weighted totals; loaded once for all cards
      statistics/            one n.statistics metric
      kpis/                  the KPI strip
      assets/                details of each asset, chart metrics
      pivot/                 the pivot table
      comparison/            runs side by side
      analysis/              load, carriers, transition risk, duration curves, duals, totals
    reporting/               reports by perspective
  results/analysis/          needs a finished run
    reliability/             LOLE and EUE, ELCC, correlated sampling, region cuts
    prices/                  price formation, LMP decomposition
    company/                 owner views, statement, asset swap, storage business case
    bidding/                 merchant, bid strategy, optimal bid, strategic bidding
    contracts/               value of a PPA
    climate_risk/            climate damage, finance, outage uplift
      libraries/             bundled tables of the method
  tools/                     help around the model
    data/                    external data, profiles, PyPSA-Earth
      databases/             one folder for each public source
      demand_store/          the hourly demand database
      starter_packs/         recipes of a country model
    forge/                   query and bulk edit, scale carrier capacity
    master/                  the stored full model and the working model cut from it
  settings/                  addresses of the app settings, stored keys
  plugins/                   plugins and installed tab modules
```

The parts of this tree are `PART_FOLDERS` of `backend/paths.py`, in the same order.

### Screen

`frontend/Ragnarok_default/src/` has the parts of the tree above, and these folders that only the screen has.

```
src/
  app/                       code that many functions use
    shell/                   app frame: menu bar, panels
      tabs/                  the menu bar: order of the parts, list of the functions, old tabs, external modules
    register/                how functions reach each other, written from the folders
    runs/                    the shown run, the stored runs, the cards with a result
    run_settings/            the settings of a run, scenarios, the payload
    market_cards/            the cards of the actor market
    place/                   where a page writes: the project, or a case of a Flow
    components/              UI parts
      primitives/            the smallest of them: buttons, fields, cards
    hooks/                   React hooks
    charts/                  chart theme and options
      echarts/               the chart component
    map/                     map parts
    constants/               constants, PyPSA schema and standard types
    config/                  default settings and currencies
    types/                   types
    utils/                   small pure functions
    validation/              the shape of a model issue
    workbook/                workbook and CSV text, names of sheets, merge of a fragment
    styles/                  tokens and shared styles
    testing/                 helpers of the tests
  file/                      File menu
    files/
    log/                     File / Log: the log of every part and the journal on one page
  model/
    editor/                  the Model view
      grid/                  the sheet grid
      sld/                   map and single-line diagram
  component/                 Component menu: what stands beside its parts
    composites/              Component / All composites: the composite builder without a filter
  market/market/
    rules/
      market_rules/          the cards that edit the rules of the market and of the companies
  results/results/
    analytics/
      dashboard/             the dashboard
  training/                  tutorials and tours; no server code
    tour/                    the steps of a tour
  run/
    flow/
      cases/                 the popup of a case: pages of the module, compare table, row editor
```

Inside a function of the screen, these folders say what kind of code they hold and are no sub-functions: `api`, `cards`, `sections`, `logic`, `__fixtures__`.

### Parts that are one function

Their files are directly in the folder of the part.

| Part | What it holds |
|---|---|
| `settings` | addresses of the app settings, stored keys, the Settings view |
| `plugins` | plugins and installed tab modules |
| `training` | tutorials and tours, on the screen only |
| `procurement` | the purchases of one buyer: site, offers, tariffs, the run of the site and its bill |

### The other places

| Folder | What it holds |
|---|---|
| `backend/mcp` | the light MCP program; its tools are in `backend/mcp/tools/<part>/<name>.py` |
| `backend/tests` | `backend/tests/[<menu>/]<part>/test_*.py`, the folder of the part as in `backend/`; also `mcp`, and `interaction` for what one part hands to another, with its lists in `handovers`. Helpers and `fixtures` are directly in it |
| `backend/pypsa` | only files that forward to `run/engine`: [plugin.md](./plugin.md) tells plugins to import this address |
| `backend/config` | default settings |
| `backend/data` | examples and the data of the server |
| `backend/scripts` | programs started by hand |
| `backend/physical_risk_worker` | the CLIMADA program, which runs in an environment of its own |

### Where does a new feature go

1. Choose the part by what the feature is about, in the order a user works. Only what no part owns goes to `app`.
2. Is it part of a function that exists? Then it goes in that folder. A second route file is `routes_<name>.py`.
3. A new function: add its line to the tree under [Backend](#backend), or under [Screen](#screen) when only the screen has it, with one name in `snake_case`.
   A new sub-function gets a line too, one level deeper. The test then accepts these places, and no other:

   | Side | Place | Needed |
   |---|---|---|
   | Backend | `backend/[<menu>/]<part>/<function>/`: calculation, `hooks.py`, `routes.py` | always; an empty `__init__.py` too |
   | MCP | `backend/mcp/tools/<part>/<function>.py` | when Claude can use it |
   | Screen | `frontend/Ragnarok_default/src/[<menu>/]<part>/<function>/`: `*View.tsx`, `use*.ts`, `menu.tsx`, `sections/`, `cards/`, `api.ts`, `logic/` | when it has a screen |
   | Tests | `backend/tests/[<menu>/]<part>/test_<name>.py`; a screen test is beside the file it tests | always |

4. Add its router to the list in `main.py`, and run `node scripts/generate-register.mjs` for its `menu.tsx` ([module.md](module.md#9-adding-a-function-to-the-app)). `main.py` defines
   no route, and `App.tsx` makes no server call and has no effect: both only join the functions.
5. If it imports a function of another part, add a row to [Imports between parts](#imports-between-parts) with the reason. `app` and `run/engine` can be
   imported from everywhere.
6. Run `pytest backend/tests/app/test_module_map.py`. Its message names the place a file belongs in.

### Files with a name of their own

| File | Belongs to | Reason |
|---|---|---|
| `backend/__init__.py` | `app` | process start: loads `.env`, sets the pandas option for every part |
| `backend/experimental.py` | `app` | the register of the experimental functions (options, sheets, routes, tools) and the message of a refused run; the app and the MCP server read it, and the MCP server never imports `backend.app` |
| `backend/module_register.py` | `app` | reads the register of the modules (`backend/data/config/modules.json`) and the address of an input; the app and the MCP server read it. See [module-register.md](./module-register.md) |
| `backend/env_file.py` | `app` | reads `.env`; needs only the standard library, so the light MCP install can import it |
| `backend/paths.py` | `app` | the folders of the program and the list of parts; never moves |
| `backend/app/main.py` | `app` | starts the app: middleware, list of routes, web client. `backend.app.main:app` is its published address |
| `backend/app/security.py` | `app` | HTTP security guards: loopback-default CORS, optional bearer-token auth middleware, and plugin/module install guard |
| `backend/app/_pandas_compat.py` | `app` | the pandas option itself: it must run before anything else |
| `backend/app/run_store.py` | `results/history` | forwards: an example plugin imports this address |
| `backend/app/sqlite_store.py` | `app/session` | forwards: a script in another repository imports this address |
| `backend/pypsa/__init__.py` | `run/engine` | forwards: plugins import this address |
| `backend/pypsa/network/__init__.py` | `run/engine` | forwards: plugins import this address |
| `backend/pypsa/network/serialize.py` | `run/engine` | forwards: plugins import this address |
| `backend/pypsa/results/__init__.py` | `run/engine` | forwards: plugins import this address |
| `backend/mcp/tools/catalogue.py` | `app` | the `tool_catalogue` tool is about all tools |
| `frontend/Ragnarok_default/src/App.tsx` | `app` | calls the hooks and hands their values to the views |
| `frontend/Ragnarok_default/src/ConfigBootstrap.tsx` | `app` | loads the config before the app |
| `frontend/Ragnarok_default/src/index.tsx` | `app` | start of the screen, fixed by the build tool |
| `frontend/Ragnarok_default/src/index.css` | `app` | the order of the style files |
| `frontend/Ragnarok_default/src/setupTests.ts` | `app` | start of the screen tests, fixed by the build tool |
| `frontend/Ragnarok_default/src/app/README.md` | `app` | the rule for pure code |

### MCP tool files with another name

A tool file has the name of a function or sub-function of its part. These have another one:

| File | Function | Tools |
|---|---|---|
| `analysis/physical_risk.py` | `analysis/climate_risk` | physical climate risk |
| `analysis/studies.py` | `analysis` | the index and the reader of all studies |
| `app/capacity_limits.py` | `market/companies` | limits on new capacity |
| `demand/demand_forecast.py` | `demand/forecast` | growth and drivers |
| `demand/demand_response.py` | `demand/flexible` | demand response |
| `demand/ev_demand.py` | `demand/ev` | EV movement between regions |
| `demand/ev_fleet.py` | `demand/ev` | EV fleets |
| `demand/flexibility_value.py` | `demand/flexible` | the value of flexible demand |
| `generation/maintenance.py` | `generation/outages` | maintenance of a unit |
| `market/auction.py` | `market/rules` | inputs of the auction |
| `market/company_rules.py` | `market/companies` | what each company decides by |
| `market/fuel_costs.py` | `market/fuel` | fuel prices, contracts, variable O&M |
| `market/procurement.py` | `procurement` | site, offers, tariffs and bill of a buyer |
| `model/model_check.py` | `model/check` | checks and the fixes they point to |
| `model/project_file.py` | `file/files` | open, save, export a project; the tool files of `file` stay in `model` |
| `model/pypsa_io.py` | `file/files` | PyPSA, MATPOWER and pandapower files |
| `model/sheets.py` | `model/editor` | columns and time-series sheets |
| `model/temporal.py` | `model/time` | snapshots, weightings, time units |
| `model/temporal_cluster.py` | `model/time` | fewer snapshots |
| `model/workbook.py` | `model/editor` | components, sheet edits, the `add_*` tools |
| `plugins/extensions.py` | `plugins` | plugins and tab modules |
| `renewables/siting_screening.py` | `renewables/siting` | statistics of candidate sites |
| `results/results.py` | `results/analytics` | KPIs, comparison, statistics |
| `results/store.py` | `results/history` | stored runs |
| `run/live.py` | `run/scenarios` | the run controls of the project |
| `run/run_settings.py` | `run/scenarios` | the run settings |
| `tools/importers.py` | `tools/data` | external data, starter packs, demand database |

### Files still in an old folder

None. A file that holds more than one function and has to wait for its cut gets a row here (file, the function it counts as, the item of the checklist in
[structure-map.md](./structure-map.md#4-work-that-is-more-than-a-move)); the cut deletes the row.

### Imports between parts

A part may import another one only by a row of this table; a row that nothing uses fails too. A name without `/` is the whole part.
`app` and `run/engine` are not in the second column because every part may import them. `app` is not in the first either: it imports no part, on the server and on
the screen. A part registers with it, or hands over what it needs. Three files join the parts and are left out: `backend/app/main.py`, `backend/app/run_store.py` and
`src/app/register/generated.ts`, which a script writes ([screen-register.md](./screen-register.md)).

| From | To | Reason |
|---|---|---|
| `analysis/bidding` | `market/rules` | strategic bidding clears the market by its rule |
| `analysis/company` | `results/analytics` | its routes read a stored run |
| `demand/flexible` | `market/reserves` | flexible demand holds reserve |
| `demand/flexible` | `results/analytics` | its value at the prices of a stored run |
| `demand/p2x` | `results/history` | result tables of a stored run |
| `generation/plants` | `market/fuel` | the O&M of a plant is told apart from a fuel price on its Link |
| `market/companies` | `policy/carbon`, `policy/support` | a project and the ledger count the carbon price, certificates and support |
| `market/companies` | `structure/stages` | the ledger and the limits on new capacity read the state and settings of a market run; the rules name the parts that decide |
| `market/contracts` | `policy/carbon`, `policy/support` | the price range of a PPA counts the carbon price, certificates and obligations |
| `market/contracts` | `structure/stages` | its routes read the state of a market run |
| `market/day_ahead` | `structure/stages` | reads the price cap share of the chain settings |
| `market/fuel` | `policy/limits` | hours of a year, for the yearly amount of a contract |
| `market/fuel` | `structure/horizon`, `structure/stages` | fuel prices by scenario; contracts over the windows of a rolling run |
| `market/rules` | `analysis/bidding`, `analysis/contracts`, `analysis/prices` | loads the hooks of the studies that were cut from this module; the simulation gives the strategic bids |
| `market/rules` | `demand/flexible`, `network/security`, `structure/stages` | the auction leaves out links of flexible demand; the simulation empties the fields of a power flow; the sheet shows the reserve of a day |
| `model/build` | `results/history`, `tools/forge` | merges a stored run; the cell helpers of Forge |
| `model/check` | `demand/flexible`, `policy/constraints`, `policy/limits` | checks of flexible demand, constraints and output limits |
| `model/check` | `run/scenarios`, `tools/forge` | which run modes fit together; the cell helpers of Forge |
| `file/files` | `plugins` | a plugin can read a file format |
| `file/files` | `results/history`, `run/scenarios` | a file with results becomes a stored run; the template states run settings |
| `plugins` | `results/history` | a plugin can read a stored run |
| `procurement` | `analysis/contracts` | the one formula of a settlement |
| `procurement` | `results/history`, `run/scenarios` | the market price of a stored run; whether the run settings solve the site |
| `procurement` | `run/flow` | the price loop is a loop of Flow, which it writes and reads |
| `procurement` | `run/queue` | the number of solves for the progress of a run that compares tariffs |
| `network/expansion` | `run/scenarios` | the project setting of the iterative expansion |
| `policy/limits` | `results/analytics` | its report reads a stored run |
| `policy/limits` | `structure/stages` | a limit is carried over from stage to stage |
| `policy/support` | `market/companies`, `market/contracts` | the finance of a project under each choice of policies, the MW left of it, and its PPA partners |
| `policy/support` | `structure/stages` | its routes read the settings of a market run |
| `renewables/siting` | `results/history`, `run/scenarios` | screening takes the price of a stored run as a reference; siting reads the run settings |
| `results/history` | `file/files` | export of a run |
| `run/queue` | `structure/stages` | the solve worker runs the chain |
| `run/queue` | `results/history` | a finished run is stored; the time estimate reads past runs |
| `results/reporting` | `procurement` | the cases of a buyer side by side |
| `run/flow` | `results/analytics` | an extract box reads the KPIs of a stored run |
| `run/flow` | `results/history` | Flow reads stored runs to extract duals/KPIs and cache solved branches |
| `results/history` | `run/queue` | the files of the queue |
| `run/scenarios` | `market/reserves`, `policy/constraints` | which run modes fit together; the constraint sheet |
| `structure/stages` | `analysis/reliability` | PASA measures reliability, and uses the cuts between regions |
| `structure/stages` | `model/time`, `network/reduction` | a stage cuts its window out of the model and takes longer time steps |
| `structure/stages` | `generation/plants` | plans and inflow scenarios of dams in a cascade |
| `structure/stages` | `market` | the stages hold reserve, use fuel contracts, and in the market simulation follow projects, contracts, tariffs and rules |
| `structure/stages` | `policy` | the stages keep budgets, limits on emissions and constraints, and in the market simulation apply policies |
| `structure/stages` | `results/history`, `run/scenarios` | a stage is a stored run, with the run settings of the project |
| `tools/data` | `settings` | the stored keys of the importers |
| `tools/master` | `file/files` | the project workbook of the full model |
| `demand/p2x`, `file/files`, `market/day_ahead`, `market/fuel`, `model`, `policy`, `structure` | `run/queue` | they describe their run options, submit runs or use the run guards |

## 2. Every file and its target

Sections 2.1 and 2.3 are done, with the exceptions named in the tables. The first column names the old place.

Targets under `backend/app` are written without that prefix: `core/session/` means `backend/app/core/session/`.
A folder moves with everything in it unless the table says otherwise.

### What changed from the draft, and why

| Draft | First move | Reason in the code |
|---|---|---|
| MCP tools inside the feature folder | `backend/mcp/tools/<group>/<feature>.py` | The MCP server is a separate, light program that talks to the backend over HTTP. On a remote setup only `requirements-mcp.txt` is installed (`connector/server/index.js:59`). Importing anything under `backend.app` loads pandas through `backend/app/__init__.py`, so tools stored there would fail to start. |
| Demand forecast in `modules` | `model/demand_forecast` | It has no hook. It edits the demand series in the workbook before a run. |
| Siting and screening beside physical risk | Kept in `risk` | They share no code with physical risk. Since 2026-12-24 screening is a part of Siting (`risk/siting/screening/`), by decision of the user: only Siting uses its output, and a part that one module uses is no module. Tables and series are read by `siting/tables.py` for both. |
| Hooks mean "module" | Hooks are allowed in every group | Plants, P2X, chain, model check, scenario overrides, company, adequacy, market studies and physical risk all have hooks. |
| `reporting` only | Added the group `results` | `results_derived.py` (1,712 lines) and `run_collection.py` had no place. First `studies/results`; a group of its own since 2026-12-22, by decision of the user. |
| Not named | Added `run/scenarios`, `run/options`, `modules/control_panel`, `core/extensions`, `core/engines`, `core/server`, `model/forge` parts | These exist in the code and are features of their own. |
| `backend/pypsa` split up | Kept whole | The build and the solve import these files directly. `docs/plugin.md` also tells plugin authors to import `backend.pypsa.network`. |

### 2.1 `backend/app`

| Current | What it does | Target |
|---|---|---|
| `__init__.py` | Loads `.env`, sets the pandas option | stays |
| `_pandas_compat.py` | Keeps pandas text columns readable for PyPSA | stays |
| `main.py` | App start, queue, worker, runs, import and export (2,515 lines; 339 after M3) | stays; see 3.1 |
| `actor_context.py` | Who is changing the session, through which address | `core/events/` |
| `adequacy/` | Reliability Monte Carlo studies | `studies/adequacy/` |
| `analysis.py` | Column statistics for one sheet | `core/session/sheet_stats.py` |
| `annual_budgets/` | Yearly budgets as horizon totals | `modules/annual_budgets/` |
| `app_state.py` | Every saved setting as key and text | `core/settings/` |
| `backends/` | Registry of solve engines | `core/engines/` |
| `backends_registry.py` | Finds running Ragnarok servers and their sessions | `core/server/running_backends.py` |
| `carbon_pricing/` | Declares the carbon price as an objective term, and its preview. The price and the term: `backend/pypsa/emission_charges/` | `modules/carbon_pricing/` |
| `chain/` | Linked LT, PASA, MT, ST stages | `run/chain/` |
| `change_events.py` | Tells open screens that something changed | `core/events/` |
| `company/` | Owner views and what-ifs | `studies/company/` |
| `config.py` | Loads the default config files | `core/settings/` |
| `config_provider.py` | Config bundle sent to the screen at start | `core/settings/` |
| `constraints/` | Custom constraints and their language | `modules/constraints/` |
| `control_panel/` | Switch rules for PyPSA limits | `modules/control_panel/` |
| `data_root.py` | Where work files are kept | `core/settings/` |
| `demand/` | Demand growth and retargeting | `model/demand_forecast/` |
| `demand_drivers.py` | Demand forecast from drivers | `model/demand_forecast/drivers.py` |
| `demand_response/` | Shiftable and price-sensitive load | `modules/demand_response/` |
| `emissions/` | SOx, NOx, dust: limits, results, preview. Factors, prices, abatement and the CO2 accounting: `backend/pypsa/emission_charges/` | `modules/emissions/` |
| `ev_demand.py` | Moves EV demand between regions in the demand series | `model/demand_forecast/ev_movement.py` (question 5) |
| `ev_fleet/` | EVs at a bus as storage | `modules/ev_fleet/` |
| `events_bus.py` | Live message channel per session | `core/events/` |
| `forge_clustering/` | Extra clustering around PyPSA's own | `model/forge/clustering/` |
| `forge_helpers.py` | Snap, adjust, conversions, discount rate, placeholder bounds | `model/forge/`: `snap.py`, `helpers.py`, `conversions.py`, `repairs.py` |
| `forge_resolver.py` | Query and edit of rows | `model/forge/resolver.py` |
| `fragment_merge.py` | Merges a built fragment into the model | `model/workbook/` |
| `fuel_costs/` | Fuel price series to marginal cost | `modules/fuel_costs/` |
| `importers/` | External data sources, demand database | `model/importers/` |
| `journal.py` | Edit history, diff, undo | `core/journal/` |
| `limits.py` | The user's limits | `core/settings/` |
| `log_capture.py` | Keeps the log for the Log screen | `core/server/` |
| `market_studies/` | Market analyses | `studies/market_studies/` |
| `model_check/` | Checks and diagnosis | `model/model_check/` |
| `model_derive.py` | Cuts a working model from the master | `model/master/derive.py` |
| `model_store.py` | Chooses the session store | `core/session/` |
| `models.py` | Request shapes: run and export payload | `core/session/payloads.py` |
| `module_hooks.py` | Hook registry and discovery | `core/hook_registry/`: a package called `core/hooks` would be read by discovery as the hooks of a module `core` |
| `p2x/` | Power-to-X | `model/p2x/` |
| `parallel_parts.py` | Solves parts of one run side by side | `run/progress/` |
| `physical_risk/` | Climate risk | `risk/physical_risk/` |
| `physical_risk_uplift.py` | Climate damage to outage rate | `risk/physical_risk/uplift.py` |
| `plants/` | Plant templates | `model/plants/` |
| `plugins.py` | Backend plugin system | `core/extensions/` |
| `procurement/` | Purchase portfolio optimiser | `studies/procurement/` |
| `project_template.py` | Empty project template | `model/project_file/template.py` |
| `project_workbook.py` | Reads and writes the project Excel file | `model/project_file/workbook.py` |
| `pypsa_schema_builder.py` | Builds the component schema from PyPSA | `backend/pypsa/pypsa_schema_builder.py`: about PyPSA only, and the engine already imports it |
| `reporting.py` | Report documents | `studies/reporting/__init__.py` (the code stays one file, like `procurement`) |
| `reserves/` | Operating reserves | `modules/reserves/` |
| `result_mappers.py` | Reads other tools' result layouts | `model/project_file/` |
| `results_derived.py` | KPIs, comparison, asset tables | split: `results/assets/` (`details.py`, `metric_options.py`), `results/kpis/`, `results/comparison/`, `results/analysis/`; the company comparison to `studies/company/comparison.py` |
| `routers/` | API addresses | **Done**, the folder is gone. Split by feature; see 2.2 |
| `run_collection.py` | Compares runs with PyPSA | `results/comparison/collection.py` |
| `run_estimate.py` | Time estimate from past runs | `run/progress/estimate.py` |
| `run_guards.py` | Refuses a run that cannot work | `run/options/guards.py` |
| `run_options_reference.py` | List of every run option | `run/options/reference.py` |
| `run_settings.py` | Run settings sheet and tools | `core/settings/` |
| `run_store.py` | Stored runs | `run/store/`, plus a forwarding file at the old path (question 4) |
| `scenario_overrides/` | Cell changes per scenario | `run/scenarios/overrides.py` and `run/scenarios/hooks.py` |
| `scenario_presets.py` | Scenarios, carbon library, constraint sheet | `run/scenarios/presets.py` |
| `screening/` | Statistics of sites | `risk/screening/` |
| `secrets_store.py` | API keys on the server | `core/settings/` |
| `session_store.py` | Working model in files | `core/session/` |
| `siting/` | Renewable potentials as plants | `risk/siting/` |
| `solve_progress.py` | Phase and solver progress | `run/progress/` |
| `sqlite_store.py` | Working model in `project.db` | `core/session/`, plus a forwarding file at the old path (question 4) |
| `starter_packs.py` | Reads the starter-pack recipes | `model/importers/starter_packs/__init__.py` |
| `starter_packs/` | The recipes (data only: `KOR`) | `model/importers/starter_packs/recipes/` |
| `startup_status.py` | What the server does before it is ready | `core/server/` |
| `stochastic/` | Weighted scenarios in one solve | `modules/stochastic/` |
| `tab_modules.py` | Installed tab modules | `core/extensions/` |
| `timeseries.py` | Window and thin out a series | `core/session/` |

### 2.2 `backend/app/routers`

Done in steps 3.1 and 3.4. Each file became `routes.py` in its feature folder; a second route file of a feature is `routes_<part>.py`. Files
with several features are split. The order of the routes did not change, so a split file can hold several routers, one per place in `main.py`.

| Current | Target |
|---|---|
| `__init__.py` | deleted when the folder is empty |
| `chain.py` | `run/chain/` |
| `config.py` | `core/settings/` |
| `control_panel.py` | `modules/control_panel/` |
| `demand_db.py` | `model/importers/routes_demand_db.py` |
| `ev_fleet.py` | `modules/ev_fleet/` |
| `events.py` | `core/events/` |
| `examples.py` | `model/project_file/routes_examples.py` |
| `forge_build.py` | **Done.** **split**: snap, adjust, conversions to `model/forge/`; `/api/session/merge-fragment` to `model/workbook/`; fill discount rate and clean placeholder bounds to `model/model_check/` (they fix what the check reports) |
| `forge_query.py` | `model/forge/routes_query.py` |
| `fuel_costs.py` | `modules/fuel_costs/` |
| `importers.py` | `model/importers/` |
| `journal.py` | `core/journal/` |
| `master.py` | `model/master/` |
| `operations_modules.py` | **Done.** **split**: demand response to `modules/demand_response/`; time units, weightings, sample, non-cyclic, relax maintenance to `model/temporal/` |
| `optimise.py` | **Done.** **split**: options and LP export to `run/options/`; consistency and network analysis to `model/model_check/`; statistics query to `results/statistics/`; temporal, slice, merge to `model/forge/` |
| `p2x.py` | `model/p2x/` |
| `physical_risk.py` | `risk/physical_risk/` |
| `piecewise.py` | `model/piecewise/` |
| `plants.py` | `model/plants/` |
| `plugins.py` | `core/extensions/routes_plugins.py` |
| `policy_modules.py` | **Done.** **split**: carbon price to `modules/carbon_pricing/`; annual budgets to `modules/annual_budgets/` |
| `procurement.py` | `studies/procurement/` |
| `project_file.py` | `model/project_file/` |
| `pypsa_earth.py` | `model/importers/routes_pypsa_earth.py` |
| `pypsa_io.py` | **Done.** `model/pypsa_io/`; `/api/transform/seasonal-rating` to `model/forge/` |
| `reports.py` | `studies/reporting/` |
| `results_derived.py` | **Done.** split over the features of `results/`, the loader is `results/stored_run/stored_run.py`; `/api/runs/{name}/companies` to `studies/company/`; `/api/runs/{name}/annual-budgets` to `modules/annual_budgets/` |
| `scenarios.py` | **Done.** `run/scenarios/`; `/api/run-options` to `run/options/` |
| `screening.py` | **Done.** `risk/screening/` |
| `session.py` | **Done.** `core/session/`; forecast, driver forecast and EV demand to `model/demand_forecast/`; retarget to `model/temporal/`; run settings and app state to `core/settings/`; backends and data folder to `core/server/` |
| `siting.py` | `risk/siting/` |
| `tab_modules.py` | `core/extensions/routes_tab_modules.py` |
| `transforms.py` | **Done.** `model/forge/`; renewable profiles and hydro inflow to `model/importers/` (their code is in `importers/databases/openmeteo_renewable`) |

### 2.3 `backend/pypsa`

The engine stays at its path. "Core" means the build or the solve imports the file, directly or through another file.

| Current | What it does | Core | Target |
|---|---|---|---|
| `__init__.py` | Package start | yes | stays |
| `adapter.py` | Connects the engine to the app | entry point | stays |
| `constants.py` | Colours and constants | yes | stays |
| `fixed_limits.py` | Fixed capacity limits as variable bounds | yes | stays |
| `maintenance_schedule.py` | Applies planned outages in the build | yes | stays; belongs to `run/chain` |
| `network_ops.py` | Slice, merge, temporal reduction | yes, through `sampling.py` | stays; belongs to `model/forge` |
| `ac_feasibility.py` | AC check of an optimised dispatch on a copy | no | used by `modules/network_security` |
| `iterative_expansion.py` | Line expansion in rounds | no | used by `modules/line_expansion` |
| `optimise_extras.py` | Two-stage solve, LP export | yes | stays |
| `optimise_options.py` | Reads solver and run options | yes | stays |
| `pathway.py` | Investment periods | yes | stays |
| `progress.py` | What a run tells while it goes on; the caller passes the listener | yes | stays |
| `pypsa_schema.py` | Component schema | yes | stays |
| `rolling.py` | Rolling windows | yes | stays |
| `sampling.py` | Test-run sampling | yes | stays; belongs to `model/temporal` |
| `stochastic_config.py` | Reads the settings of a stochastic run | yes | stays |
| `tz_highs.py` | Optional second HiGHS build | yes | stays |
| `chain/__init__.py`, `chain/outages.py` | Outage samples used by the build | yes | stays; belongs to `run/chain` |
| `chain/handoff.py`, `pasa.py`, `paths.py`, `periods.py`, `sddp.py`, `sddp_model.py`, `water_cuts.py`, `water_values.py` | Rules of the linked stages | no | stays; used by `run/chain` and `modules/constraints` |
| `network/__init__.py` | `build_network` | yes | stays |
| `network/README.md` | Notes | - | stays; update its paths |
| `network/components.py`, `network_sheet.py`, `serialize.py`, `snapshots.py`, `validators.py` | Build steps, checks, network back to sheets | yes | stay |
| `network/cost_basis.py`, `legacy_window.py` | Upgrade old projects and old runs | yes | stay |
| `network/load_shedding.py`, `ramp.py` | Load shedding, ramp results | yes | stay |
| `network/piecewise.py` | Piecewise curves | yes | stays; belongs to `model/piecewise` |
| `network/time_units.py` | Ramps and commitment times in hours | yes | stays; belongs to `model/temporal` |
| `network/force_lp.py` | Relaxes maintenance for an LP | no | stays; belongs to `model/temporal` |
| `network/placeholders.py` | Finds "no limit" placeholder numbers | no | stays; used by forge and model check |
| `network/pypsa_io.py`, `pandapower_env.py` | File formats, pandapower environment | no | stay; belong to `model/pypsa_io` |
| `results/__init__.py` | `run_pypsa` (1,600 lines) | yes | stays |
| `results/commitment.py`, `contingency.py`, `cost_breakdown.py`, `dispatch.py`, `energy_balance.py`, `expansion.py`, `full_outputs.py`, `market.py`, `mga.py`, `pathway_periods.py`, `phase_shift.py`, `power_flow.py`, `stat_metrics.py`, `statistics.py`, `summaries.py` | Reading the solved network | yes | stay |
| `results/derive_outputs.py`, `derived_series.py`, `from_outputs.py`, `run_statistics.py`, `statistics_query.py` | Reading a stored run | no | stay; used by several features |
| `utils/__init__.py`, `coerce.py`, `series.py`, `shedding.py`, `weightings.py`, `workbook.py` | Small helpers | yes | stay |

These **31 files were old shims**. Each only pointed to a module that had already moved. Step 0.3 deleted them (question 4):

- `model_check.py`, `stochastic.py`, `utils/emissions.py`
- `network/`: `cofiring.py`, `constraint_checks.py`, `constraint_dsl.py`, `custom_constraints.py`, `demand_response.py`, `reserves.py`, `rfnbo.py`
- `results/`: `adequacy.py`, `asset_swap.py`, `bid_strategy.py`, `company.py`, `company_statement.py`, `convergence.py`, `correlated_sampling.py`, `diagnostics.py`, `elcc.py`, `emissions.py`, `ess.py`, `finance.py`, `lmp_decomposition.py`, `merchant.py`, `optimal_bid.py`, `outage_mc.py`, `ppa.py`, `ppa_explorer.py`, `price_formation.py`, `simulation.py`, `strategic.py`

**The core rule today.** No file of the engine imports a part: `backend/tests/test_engine_imports_no_part.py` checks every file below `backend/pypsa`, and its list of
exceptions is empty. The engine asks the hook registry instead (`backend/app/core/hook_registry/engine_hooks.py`). `backend/tests/test_module_hooks.py` names what the
build and the solve may import from `backend/app` besides: the hook registry and the limits.

The import from a router was the wrong way round. Step 0.3 moved `_preserved_config_sheets` to the engine as `backend.pypsa.network.serialize.preserved_config_sheets`, beside `network_to_model`; the router imports it from there, and no engine file imports a route.

### 2.4 `backend/mcp`

| Current | What it does | Target |
|---|---|---|
| `__init__.py`, `__main__.py` | Start of the MCP server | stay |
| `autostart.py` | Starts the backend when it is not running | stays |
| `catalogue.py` | Areas and recipes of the tools | stays |
| `tool_order.py` | New in step 3.5: the order in which the server lists the tools, so that it does not depend on the files | stays |
| `client.py` | HTTP client (1,346 lines) | stays as one file |
| `requirements-mcp.txt` | Light install list | stays: the connector names this path |
| `server.py` | Shared server object, client, annotations, confirm guard, file paths, imports of the tool files. Held 131 tools (2,840 lines) before step 3.6 | stays; see 3.2 |
| `tools_catalogue.py` | The `tool_catalogue` tool | `tools/catalogue.py` |
| `tools_analysis.py`, `tools_chain.py`, `tools_components.py`, `tools_control_panel.py`, `tools_demand_db.py`, `tools_ev_fleet.py`, `tools_operations_modules.py`, `tools_optimise.py`, `tools_p2x.py`, `tools_piecewise.py`, `tools_plants.py`, `tools_policy_modules.py`, `tools_results_extra.py`, `tools_runspec.py`, `tools_screening.py`, `tools_studies.py` | Tools by topic. Gone since step 3.5 | `tools/<group>/<feature>.py`; see 3.2 |

Not in this plan: `backend/physical_risk_worker`, `backend/scripts`, `backend/config`, `backend/data` and `backend/tests` stay where they are. Only their imports change.

### 2.5 Screen: `features`

All screen targets are under `frontend/Ragnarok_default/src/`. `F/` means `features/`.
Sections 2.5 to 2.9 are done (steps 4.1 to 4.3). The first column of each table names the old place.

Every feature folder on the screen has the same inner layout. A part that is not needed is left out.

| In the feature folder | What it holds |
|---|---|
| `*View.tsx`, `*Panel.tsx` and other files | the screen |
| `manifest.tsx` | the entry in the tab registry |
| `sections/` | its sections in Settings (for `physical_risk`: the sections of its own screen) |
| `cards/` | its cards in Analytics |
| `api.ts`, or `api/` when there are several files | the API client; in `api/` the files keep their old names |
| `logic/` | pure code. The lint rule of `lib` applies here too: no React, and from other features only `logic` and `api` |

| Current folder | What it does | Target |
|---|---|---|
| `features/analytics` | Analytics screen, comparison, maps | `F/results`: `dashboard/`, `cards/`, `comparison/`; split of the cards, see 2.9 |
| `features/build` | Build screen | `F/model/workbook/build`; `TimeUnitsPanel` to `F/model/temporal`; `ConversionPicker` to `F/model/forge` |
| `features/carbon` | Carbon price preview and schedule | `F/modules/carbon_pricing` |
| `features/constraints` | Constraint editors | `F/modules/constraints` |
| `features/data` | Data import screen | `F/model/importers` |
| `features/fuelCosts` | Fuel cost preview | `F/modules/fuel_costs` |
| `features/input` | Sheet grid and column statistics | `F/model/workbook/grid` (its own `grid/` subfolder is merged into it) |
| `features/log` | Log screen | `F/core/server` |
| `features/map` | Map parts used by many screens | `shared/map` |
| `features/modules` | List of tab modules in Settings | `F/core/extensions` |
| `features/physicalRisk` | Risk map and charts | `F/risk/physical_risk` |
| `features/plugins` | Plugin panels | `F/core/extensions` |
| `features/run` | Run dialog | `F/run/queue` |
| `features/scenario` | Scenario fields, run payload | `F/run/scenarios`; `scenarioFields.ts` and `buildRunPayload.ts` to its `logic/` |
| `features/screening` | Screening panels and maps | `F/risk/screening` |
| `features/settings` | Settings hook | `F/core/settings` |
| `features/siting` | Siting map | `F/risk/siting` |
| `features/sld` | Single-line diagram | `F/model/workbook/sld` |
| `features/tour` | Guided tour | `F/training/tour` |
| `features/training` | Highlight overlay | `F/training` |
| `features/validation` | Model check panels | `F/model/model_check`; `RelaxMaintenancePanel` to `F/model/temporal` |

`F/training` exists only on the screen. It is a group of its own: it teaches the app and is not part of its foundation. Training has no backend code.

### 2.6 Screen: `views`

| Current | Target |
|---|---|
| `AnalyticsView.tsx`, `AnalyticsView.features` | `F/results` |
| `DataView.tsx` | `F/model/importers` |
| `ForgeView.tsx`, `ForgeView.features` | `F/model/forge`; `PiecewiseCurveEditor` to `F/model/piecewise`; `WriteSamplePanel` to `F/model/temporal` |
| `HistoryView.tsx`, `HistoryView.test.ts` | `F/run/store` |
| `JournalView.tsx` | `F/core/journal` |
| `ModelView.tsx`, `ModelView.features` | `F/model/workbook`; `MasterModelDialog` to `F/model/master`; `PypsaIoDialog` to `F/model/pypsa_io`; `FileToolbar` to `F/model/project_file` |
| `PhysicalRiskView.tsx`, `PhysicalRiskView.test.tsx`, `PhysicalRiskView.sections` | `F/risk/physical_risk` |
| `PluginsView.tsx` | `F/core/extensions` |
| `QueueView.tsx`, `QueueView.test.tsx` | `F/run/queue` |
| `ReportingView.tsx`, `ReportingView.features` | `F/studies/reporting` |
| `ScreeningView.tsx` | `F/risk/screening` |
| `SettingsView.tsx`, `SettingsView.sections` | `F/core/settings`; sections split, see 2.9 |
| `SitingView.tsx` | `F/risk/siting` |
| `TrainingView.tsx`, `TrainingView.test.tsx`, `TrainingView.features` | `F/training` |
| `WelcomeView.tsx` | `shell/` |

### 2.7 Screen: `modules`

| Current | What it does | Target |
|---|---|---|
| `registry.ts`, `registry.test.ts`, `types.ts` | List of module tabs | `shell/tabs/` |
| `external` | Loads installed tab modules | `shell/tabs/external` |
| `chain` | Chain tab | `F/run/chain` |
| `composites` | Composites tab: plants and P2X | `F/model/plants`; `P2XResultsPanel`, `RfnboPanel`, `p2x.css` to `F/model/p2x` |
| `control-panel` | Control Panel tab | `F/modules/control_panel` |
| `data`, `forge` | Tab entry only | `F/model/importers`, `F/model/forge` |
| `physical-risk`, `screening`, `siting` | Tab entry only | `F/risk/physical_risk`, `F/risk/screening`, `F/risk/siting` |
| `post-analysis` | Tab entry only: shows the analysis sections of Settings | `F/core/settings/postAnalysisManifest.tsx` |
| `reporting` | Tab entry only | `F/studies/reporting` |
| `training` | Tab entry only | `F/training` |

### 2.8 Screen: `lib`

`lib` keeps only pure code that several features use. Code of one feature moves to `logic/` in its folder.

| Current folder | Target |
|---|---|
| `lib/README.md` | stays; update (it still names `lib/importers`, which is gone) |
| `lib/embedHost.ts` | `shell/` |
| `lib/sessionEvents.ts` | `F/core/events` |
| `lib/charts`, `lib/constants`, `lib/map`, `lib/types`, `lib/utils`, `lib/validation`, `lib/workbook` | stay, without the files that one feature uses: `attributeHints`, `csvFolder`, `mergeFragment`, `mergeSeriesRows`, `temporalSeed` to `F/model/workbook/logic`; `scenarioFilename` to `F/run/scenarios/logic` |
| `lib/export`, `lib/input` | `exportChart.ts` (was `chart.ts`) to `F/results/logic`; `range.ts`, `tsv.ts` to `F/model/workbook/logic` |
| `lib/api` | split by feature, next table |
| `lib/appState` | `F/core/settings/logic` |
| `lib/build` | `F/model/workbook/logic`; `plants.ts` to `F/model/plants/logic` |
| `lib/constraints` | `F/modules/constraints/logic` |
| `lib/dashboard` | `F/results/logic/dashboard` |
| `lib/data` | `F/model/importers/logic` |
| `lib/forge` | `F/model/forge/logic`; `piecewise*.ts` to `F/model/piecewise/logic` |
| `lib/physicalRisk` | `F/risk/physical_risk/logic`; its `api.ts` to `F/risk/physical_risk/api.ts` |
| `lib/plugins` | `F/core/extensions/logic` |
| `lib/reporting` | `F/studies/reporting/logic` |
| `lib/results` | `F/results/logic`; `pathway.ts`, `rolling.ts`, `sampling.ts`, `resolution.ts`, `snapshotWindow.ts` to `F/run/options/logic`; `scenarios.ts` and `carbonLibrary.ts` to `F/run/scenarios/logic` |
| `lib/screening` | `F/risk/screening/logic` |
| `lib/settings` | `F/core/settings/logic` |
| `lib/storage` | `F/core/session/logic` |
| `lib/training` | `F/training/logic` |

Files of `lib/api` (a test file goes with its source). One file becomes `api.ts` in the feature folder; several go to `api/`:

| Target | Files |
|---|---|
| `F/core/session` | `session.ts`, `sessionAdoption.ts`, `sessionUrl.test.ts`, `seriesSheet.test.ts` |
| `F/core/journal` | `journal.ts` |
| `F/core/settings` | `config.ts`, `secrets.ts` |
| `F/core/extensions` | `plugins.ts` |
| `F/model/workbook` | `analysis.ts` |
| `F/model/forge` | `forge.ts`, `adjust.ts`, `build.ts`, `repairsApi.ts`, `networkAnalysisApi.ts`, `slice.ts`, `merge.ts`, `sample.ts`, `temporal.ts`, `seasonalRating.ts` |
| `F/model/plants`, `F/model/p2x` | `plants.ts`, `p2x.ts` |
| `F/model/importers` | `databases.ts`, `importerStatus.ts`, `starterPacks.ts`, `pypsaEarth.ts` |
| `F/model/pypsa_io` | `pypsaIo.ts` |
| `F/model/project_file` | `examples.ts` |
| `F/model/master` | `master.ts` |
| `F/model/model_check` | `modelCheck.ts` |
| `F/model/temporal` | `timeUnits.ts`, `operationsModules.ts` as `api/relaxMaintenance.ts` (its demand response part to `F/modules/demand_response/api.ts`) |
| `F/modules/...` | `controlPanel.ts`, `evFleet.ts`, `fuelCosts.ts` each to its feature; `policyModules.ts` split into `carbon_pricing` and `annual_budgets` |
| `F/run/chain`, `F/run/store` | `chain.ts`, `runs.ts` |
| `F/run/options` | `runOptions.ts`, `optimise.ts` |
| `F/results` | `derivedSeries.ts`, `resultsDerived.ts`, `statistics.ts` |
| `F/studies/reporting`, `F/studies/procurement` | `reports.ts`, `procurement.ts` |
| `F/risk/screening`, `F/risk/siting` | `screening.ts`, `siting.ts` |

Outside the four folders: `layout/` goes to `shell/`. From `shared/`, `MapPane` goes to `F/model/workbook/sld`, `RunProgressStatus` to `F/run/queue`, `SummaryCards` to `F/studies/reporting`, `pluginOptionsContext` to `F/core/extensions`, `useSessionSync` to `F/core/session`, `ErrorBoundary` and `RagnarokLogo` to `shell/`. The rest of `shared/`, `config/`, `styles/`, `App.tsx`, `index.tsx` and `ConfigBootstrap.tsx` stay.
`App.tsx` had 4,880 lines. The state and handlers of each feature are now in hooks (`use*.ts`) in the feature's folder; `App.tsx` calls them and hands the values to the screens (about 700 lines). The list is in `docs/frontend.md`, section 2.

### 2.9 Settings sections and analytics cards

**`views/SettingsView.sections`**: each file goes to `sections/` in its feature folder.

| Target | Sections |
|---|---|
| `F/core/settings` | `Appearance`, `ProjectDefaults`, `ApiKeys`, `Limits`, `OptionRow`, `RunOptionSections.test` |
| `F/core/session` | `Sessions` |
| `F/core/extensions` | `Modules` |
| `F/model/plants` | `Cofiring` |
| `F/modules/...` | `AnnualBudgets`, `Carbon`, `Constraints` (file and folder), `DemandResponse`, `DemandResponseApply`, `EvFleets`, `Reserve`, `Stochastic` (folder), each to its feature |
| `F/run/options` | `Solver`, `SolverAdvanced`, `Window`, `Rolling`, `Ramp`, `Planning`, `IterativeExpansion`, `RiskTwoStage`, `Mga`, `PowerFlow`, `Sclopf`, `Contingency` |
| `F/run/scenarios` | `Scenarios` |
| `F/studies/adequacy` | `Elcc`, `OutageMc`, `Convergence`, `CorrelatedSampling` |
| `F/studies/market_studies` | `Bidding`, `Merchant`, `MarketSimulation`, `Auction`, `LmpDecomposition`, `Ppa` |
| `F/studies/company` | `Company`, `AssetSwap`, `Ess`, `Decisions` |
| `F/studies/procurement` | `Procurement` |

**`features/analytics/cards`**: each file goes to `cards/` in its feature folder.

| Target | Cards |
|---|---|
| `F/studies/adequacy` | `AdequacyCard`, `OutageMcCard`, `ElccCard`, `ConvergenceCard`, `CorrelatedSamplingCard` |
| `F/studies/market_studies` | `AuctionCard`, `AuctionBookCard`, `BidStrategyCard`, `LmpDecompositionCard`, `MarketParticipantsCard`, `MarketSimulationCard`, `MerchantCard`, `OptimalBidCard`, `PpaCard`, `PpaExplorerCard`, `PriceFormationCard`, `StrategicBiddingCard` |
| `F/studies/company` | `CompanyBreakdownCard`, `CompanyComparisonCard`, `CompanyFinanceCard`, `CompanyStatementCard`, `AssetSwapCard`, `EssCard`, `TransitionRiskCard` |
| `F/modules/...` | `AnnualBudgetsCard`, `EmissionsBreakdownCard`, `EvFleetsCard`, `ReserveCard`, `StochasticScenariosCard`, each to its feature; `DemandResponseCard` and `PriceElasticCard` to `demand_response` |
| `F/model/plants`, `F/model/piecewise` | `CompositesCard`, `PiecewiseCard` |
| `F/results/cards` | every other card |

## 3. main.py and the MCP tools

### 3.1 Routes in `main.py`

There are 274 routes. `main.py` holds 38 of them. Every address stays the same.

| Target | Routes and code in `main.py` today |
|---|---|
| `core/server` | **Done**, with `client_dist.py` (where the built web client is). `/api/health`, `/api/status`, `/api/identity`, `/api/log` (get, delete) |
| nowhere: delete | `GET /api/backends`. This one never runs, see section 4 |
| `model/model_check` | **Done.** `/api/validate`, `/api/model-check` |
| `run/queue` | `/api/queue` (get, post), `/api/queue/concurrency`, `/api/queue/{item_id}` (delete) and its `cancel`, `rerun`, `import` |
| `run/scenarios` (choices) | `/api/session/run-choices` (get): `run_choices.py`, what a run can solve, with the reasons of the run. Each part registers its rows (hook kind `run_choice`) |
| `app/hook_registry` (register) | `/api/module-register` (get): `routes.py`, every function of the program with its place, pages and inputs, from `backend/module_register.py` |
| `run/queue` (screen) | `RunDialog.tsx` (the run box), `ChoicePage.tsx` (its first page, the one thing to solve), `ConditionRows.tsx` and `FlowConditions.tsx` (second page), `useRunBox.ts` (the draft), `RunningMenu.tsx` (the Running chip of the top bar), `logic/runChoice.ts`, `api/runChoices.ts` |
| `run/queue` (code) | **Done.** `files.py`: what is on disk (names, payload, outcome), shared by the queue and the worker. `queue.py`: queue items, pump, orphan watch. `worker.py`: `_solve_worker`, `log_to_terminal`. `submit.py`: `_resolve_payload_model`, `_refuse_invalid_model`, `_model_with_session_series`, `_session_series_only`, `app_state_sheet_missing` |
| `run/store` | **Done**, with `export_jobs.py`, `import_results.py` (an imported result becomes a run) and `media_types.py`. `/api/runs`, `/api/runs/{name}` (get, delete) and its `rename`, `promote`, `series`, `model/sheet`, `xlsx`, `package`; `/api/exports` (post), `/api/exports/{job_id}`, its `download`, and the export jobs; `/api/import/result` |
| `results/stored_run` | **Done.** `/api/runs/{name}/analytics`, `/api/runs/{name}/derived/{metric}` |
| `model/project_file` | **Done**, `routes_workbook.py`. `/api/export/project`, `/api/export/workbook`, `/api/import/project`, `/api/import/project/load` |
| `model/pypsa_io` | **Done**, with `network_files.py` (the conversion). `/api/export/netcdf`, `/api/export/hdf5`, `/api/import/netcdf`, `/api/import/hdf5`, and `_model_payload_to_network` |
| stays in `main.py` | the `app` object, middleware, start and stop, the list of routes, the web client mount (must be last), the poll-log filter, and `_network_to_model_json` (`docs/plugin.md` names it) |

`_store_bundle_as_run`, `_bundle_has_results` and `_content_hash` serve both project import and result import. Put them in `run/store`; the project import then calls them.

### 3.2 MCP tools

Targets are under `backend/mcp/tools/`. Done in steps 3.5 and 3.6. The second column is what came from `server.py`. The third is what came from the `tools_*.py` files.

| Target | From `server.py` | From other files |
|---|---|---|
| `core/session` | `get_world_state`, `get_sheet_page`, `get_sheet_stats`, `get_series_window`, `get_distinct_values`, `derive_series`, `transform_series`, `list_sessions`, `clear_session` | |
| `core/journal` | `get_journal`, `get_journal_diff`, `undo_journal_entry`, `revert_session` | |
| `core/settings` | `get_run_settings`, `set_run_settings`, `get_app_state`, `set_app_state`, `reload_config`, `list_import_secrets`, `set_import_secret`, `delete_import_secret` | |
| `core/server` | `get_server_info`, `get_server_log`, `list_backends`, `stop_backend`, `get_data_folder`, `open_data_folder`, `set_default_data_folder` | |
| `core/extensions` | `list_plugins`, `get_plugin`, `install_plugin`, `uninstall_plugin`, `list_frontend_plugins`, `install_frontend_plugin`, `uninstall_frontend_plugin`, `refresh_plugins`, `list_plugin_files`, `upload_plugin_file`, `delete_plugin_file`, `get_plugin_options`, `run_plugin_action`, `run_plugin_analysis`, `run_plugin_transform`, `run_plugin_contribute`, `list_tab_modules`, `install_tab_module`, `install_tab_module_zip`, `set_tab_module_enabled`, `remove_tab_module` | |
| `model/workbook` | `list_components`, `describe_component`, `edit_sheet`, `add_bus`, `add_generator`, `add_load`, `add_line`, `add_storage`, `add_component`, `set_component`, `remove_component` | `merge_fragment`, `set_maintenance` |
| `model/forge` | `forge_query`, `cluster_network`, `adjust_carrier_capacity` | `cluster_network_hac`, `temporal_cluster`, `slice_model`, `merge_models`, `apply_seasonal_rating`, `snap_to_buses`, `adjust_values`, `revert_adjustments`, `list_conversions`, `add_conversion` |
| `model/plants` | | all 12 in `tools_plants.py`: `list_plant_types`, `list_plants`, `add_plant`, `edit_plant`, `remove_plant`, `get_plant_results`, `place_composite`, `detach_composite`, `list_composite_templates`, `save_composite_template`, `delete_composite_template`, `sync_composites` |
| `model/p2x` | | all 7 in `tools_p2x.py`: `get_p2x_chain_defaults`, `preview_p2x_chain`, `build_p2x_chain`, `get_p2x_results`, `get_rfnbo_config`, `set_rfnbo_config`, `check_rfnbo` |
| `model/importers` | `list_importers`, `source_health`, `import_dataset`, `one_click_model`, `list_starter_packs`, `build_starter_pack`, `list_import_databases`, `list_import_countries`, `get_import_provenance`, `attach_renewable_profiles`, `attach_hydro_inflow`, `pypsa_earth_status`, `pypsa_earth_configure`, `pypsa_earth_build`, `pypsa_earth_build_status`, `pypsa_earth_stop`, `pypsa_earth_apply` | `list_demand_db`, `get_demand_db_slice`, `import_demand_db` |
| `model/pypsa_io` | `import_network` | `import_pypsa_native`, `export_pypsa_native`, `pypsa_io_capabilities` |
| `model/project_file` | `describe_project_file`, `build_project_file`, `export_project_file`, `get_project_template`, `import_project`, `export_model`, `export_workbook`, `list_examples`, `load_example` | |
| `model/master` | `get_master_meta`, `import_master`, `derive_from_master`, `clear_master` | |
| `model/model_check` | `validate_model`, `check_model` | `fill_discount_rate`, `clean_placeholder_bounds`, `consistency_check`, `network_analysis` |
| `model/demand_forecast` | `forecast_demand`, `driver_forecast`, `ev_reshape_demand` | |
| `model/temporal` | `set_snapshots`, `retarget_snapshots` | `get_time_units`, `preview_time_units`, `set_time_units`, `set_weightings_from_spacing`, `sample_workbook`, `make_noncyclic_for_rolling`, `relax_maintenance` |
| `model/piecewise` | | all 5 in `tools_piecewise.py`: `describe_piecewise`, `get_piecewise_curve`, `set_piecewise_curve`, `clear_piecewise_curve`, `check_piecewise_options` |
| `modules/carbon_pricing` | | `get_carbon_price`, `set_carbon_price` |
| `modules/annual_budgets` | | `get_annual_budgets`, `set_annual_budget`, `apply_annual_budgets` |
| `modules/emissions` | | `get_pollutants`, `set_pollutants` |
| `modules/fuel_costs` | | `get_fuel_costs`, `get_fuel_inputs`, `set_fuel_price`, `set_vom`, `set_fuel_price_scenario`, `get_fuel_contracts`, `set_fuel_contracts` |
| `modules/constraints` | | `set_custom_dsl`, `set_carrier_growth_limit` |
| `modules/demand_response` | | `get_demand_response`, `apply_demand_response` |
| `modules/ev_fleet` | | `get_ev_fleets`, `apply_ev_fleets` |
| `modules/control_panel` | | `get_control_switches`, `preview_control_switches`, `get_column_values`, `set_control_switches` |
| `run/queue` | `submit_solve`, `get_queue`, `cancel_solve`, `rerun_queue_item`, `delete_queue_item`, `load_queue_item`, `set_queue_concurrency` | |
| `run/options` | `describe_run_options` | `describe_optimise_options`, `export_lp` |
| `app/hook_registry` | | `get_module_register` |
| `run/scenarios` | | `list_run_choices`, `list_scenarios`, `describe_scenario`, `submit_scenario`, `submit_scenarios`, `save_scenario`, `set_active_scenario`, `delete_scenario` |
| `run/chain` | | all 24 in `tools_chain.py`: `get_chain_paths`, `set_chain_path`, `delete_chain_path`, `set_chain_settings`, `build_chain_paths`, `get_built_chain_paths`, `apply_chain_paths`, `get_chain_definition`, `set_chain_definition`, `preview_chain`, `submit_chain`, `list_chain_runs`, `get_chain_run`, `rerun_chain_st`, `apply_chain_capacities`, `get_maintenance_plan`, `get_pasa_regions`, `place_maintenance`, `set_maintenance_schedule`, `get_partial_outages`, `set_partial_outages`, `get_inflow_scenarios`, `set_inflow_scenarios`, `get_water_values` |
| `run/store` | `list_runs`, `rename_run`, `delete_run`, `promote_run`, `export_run`, `import_result`, `get_run_series`, `get_run_model_sheet` | |
| `results` (one file, `results/results.py`) | `get_analytics`, `get_derived`, `describe_analytics` | `compare_runs`, `get_kpis`, `get_asset_details`, `get_statistics`, `compare_run_statistics`, `get_metric_options`, `get_run_pivot`, `get_period_results`, `get_run_analysis`, `get_run_totals`, `describe_studies`, `get_study_result` |
| `studies/reporting` | `list_report_perspectives`, `get_report` | |
| `studies/company` | | `compare_companies` |
| `studies/procurement` | `optimize_procurement` | `value_flexible_demand` |
| `studies/market_studies` | | `get_auction_inputs`, `set_auction_inputs` |
| `risk/physical_risk` | `physical_risk_libraries`, `physical_risk_seed`, `physical_risk_get_portfolio`, `physical_risk_set_scenario`, `physical_risk_run`, `physical_risk_get_run`, `physical_risk_transition`, `physical_risk_finance`, `physical_risk_report` | |
| `risk/siting` | `list_siting_potentials`, `get_siting_potential`, `upload_siting_potential`, `set_siting_availability`, `fill_siting_availability`, `set_siting_plan`, `preview_siting_potential`, `apply_siting_potential`, `remove_siting_plants`, `delete_siting_potential` | |
| `risk/screening` | | all 14 in `tools_screening.py`: `list_siting_datasets`, `get_siting_dataset`, `validate_siting_dataset`, `upload_siting_dataset`, `delete_siting_dataset`, `siting_correlation`, `siting_lagged_correlation`, `siting_profiles`, `siting_portfolio_metrics`, `siting_optimise_portfolio`, `siting_cluster_sites`, `siting_region_series`, `siting_region_structure`, `promote_siting_sites` |
| `catalogue.py` | | `tool_catalogue` |

Reserves, stochastic, adequacy and market studies have no tools of their own.
They are switched on through run options and read through `get_study_result`. That does not change.

`server.py` keeps the shared server object, the client, the annotations, the confirm guard, the file paths and the imports of the tool files. A new tool file needs one import there. Each tool file declares its own area.

- The order of the tool list is written in `tool_order.py`. A new tool that it does not name is listed last.
- A tool file may use another one: `run/chain` and `run/scenarios` take `submit_solve` (and `follow_job`) from `run/queue`.
- `tools/__init__.py` loads `server.py`, so any tool file can be imported first.
- Tests set the client with `monkeypatch.setattr(server, "_client", ...)`, which works for all tool files. Replacing `get_client` works only for the tool file it is replaced in.
- The descriptions and docstrings of the tools are as before. Backend paths in them are corrected when the backend moves are complete.

## 4. Split and duplicated features

| Today | Finding | What to do |
|---|---|---|
| `ev_demand.py` and `ev_fleet/` | Two different things. One moves demand between regions in the workbook. The other adds EVs as storage in the solve. They share no code. | Keep apart: `model/demand_forecast/ev_movement.py` and `modules/ev_fleet/` |
| `starter_packs.py` and `starter_packs/` | Code and its data under one name. The folder has no `__init__.py`, so Python loads the file. | Join: `model/importers/starter_packs/` with the data in `recipes/` |
| `physical_risk_uplift.py` and `physical_risk/` | One feature. Only `physical_risk/hooks.py` uses the file. | Join |
| `demand/` and `demand_drivers.py` | Two ways to make a future demand series | Join in `model/demand_forecast` |
| `importers/demand_db/` and `importers/databases/demand_db/` | The database itself, and the importer that reads it | Keep both. Rename the first to `demand_store/` |
| `scenario_presets.py` and `scenario_overrides/` | One feature | Join in `run/scenarios` |
| `forge_helpers.py`, `forge_resolver.py`, `forge_clustering/`, and routes in five files | One feature in many places | Join in `model/forge` |
| `backends/` and `backends_registry.py` | Not related: solve engines, and running servers | Keep apart, rename the second to `running_backends.py` |
| `GET /api/backends` in `main.py` and in `routers/session.py` | **Same address twice.** The session one is registered first and answers. The one in `main.py` never runs. The screen and the MCP client use the session one. | Delete the one in `main.py` (question 6) |
| `backend/app/chain/` and `backend/pypsa/chain/` | On purpose: the feature, and its rules on PyPSA objects | Keep |
| `routers/operations_modules.py`, `policy_modules.py`, `optimise.py`, and the matching `tools_*.py` | Named after a work stage, not a feature | Split by feature |
| `siting_*` tools in `tools_screening.py` | Screening tools with the old siting name | Move the file, keep the names |
| P2X and plants | Two backend features, one Composites tab. `plants` uses `p2x`. | Keep two folders (question 7) |
| 31 shims in `backend/pypsa` | Left from an earlier move. No production code imported them; 39 test files did. Production code did name 19 of their file paths as text: the `reader` of run options (`run_options_reference.py`, and `_CF`/`_RF` in `routers/plants.py` and `routers/p2x.py`), which `describe_run_options` shows | Deleted in step 0.3; tests and those texts now name the real modules |
| `lib/physicalRisk/api.ts` | An API client outside `lib/api` | Fixed by the M4 move |

## 5. What makes a move risky

| # | Risk | Where | What to do |
|---|---|---|---|
| 1 | **Modules silently disappear.** Hook discovery looks only one folder deep. A module moved into a group is not found, and the run goes on without it. | `module_hooks.py:191`; tests `test_module_hooks.py` (two `*/hooks.py` searches) and `test_mcp_coverage.py:237` | Step 0.2, done: discovery finds `<feature>/hooks.py` and `<group>/<feature>/hooks.py`; a `hooks.py` it cannot reach is logged as a warning and listed in `module_hooks.diagnostics()`, which the hook test requires empty. The pinned hook list (`REGISTERED_SURFACE_ANCHOR`) must stay the same; it catches a module that is reached but registers nothing. |
| 2 | **Data written to the wrong folder.** Files find the repository by counting folders up. One level deeper gives a wrong place and no error: runs and sessions would look lost. | `Path(__file__)...parents[N]` in `backends_registry.py` (2), `config.py`, `config_provider.py`, `data_root.py`, `main.py`, `parallel_parts.py`, `physical_risk/store.py`, `physical_risk/worker.py`, `plugins.py`, `run_store.py`, `secrets_store.py`, `session_store.py`, `tab_modules.py`, `routers/examples.py`, `routers/project_file.py`, `routers/pypsa_earth.py` (2): 18 places | Step 0.1, done: `backend/paths.py` holds `REPO_ROOT` and `BACKEND_DIR`; `test_paths.py` fails if `backend/app` counts parent folders again |
| 3 | **Tests that stop testing.** 77 test files use `backend.app.main`; at least 7 of them replace parts of it with `setattr`. If the code leaves `main.py` and `main` only re-exports it, the replacement no longer takes effect. | `backend/tests` | Change those tests to the new module in the same step |
| 4 | Imports by text | `backend.app.main:app` in `run.ps1`, `run.command`, `serve.ps1`, `serve.command`, `.claude/launch.json`, `backends_registry.py:40` and `:322`, `mcp/autostart.py:229` and `:376`. `backend.app.chain.one_period` in `chain/runner.py:329`. `backend.app.pypsa_schema_builder` in `frontend/.../scripts/generate-support-matrix.mjs:114` | `main.py` stays. `one_period` is changed (2.8). The schema builder is now `backend.pypsa.pypsa_schema_builder` (2.10); the `.mjs` script is changed with the screen files |
| 5 | Core rule reads a fixed position in the path | `test_module_hooks.py`: `m.split(".")[2]` would give the group, not the module | Step 0.2, done: `_feature_of` gives `group/feature` for a grouped module, so step 2.4 writes the allowlist rows as `modules/carbon_pricing` and so on |
| 6 | Data files beside the code | `physical_risk/libraries/`, `importers/databases/osm/line_types.json`, `importers/databases/wri_gppd/carrier_map.json`, `starter_packs/` | Move with the folder. The starter-pack path needs an edit |
| 7 | Circular imports | `routers/chain.py`, `routers/pypsa_io.py` and `chain/one_period.py` import `main`, which imports them | `chain` and `one_period` no longer import `main` (step 3.2) and `pypsa_io` (3.3) |
| 8 | Code outside the app uses these paths | `example_plugins/ragnarok-region-analyzer` imports `backend.app.run_store`. `docs/plugin.md` names `backend.pypsa.network`, `backend.pypsa.network.serialize` and `main._network_to_model_json`. Plugins a user installed may do the same. | Keep those paths working |
| 9 | Plugin loader | `plugins.py:225` loads a plugin by file path from the data folder | Not affected, except by risk 2 |
| 10 | Installed tab modules | `tab_modules.py:46` finds them by counting folders. On the screen, `registry.ts` and `registry.test.ts` pin the tabs | Risk 2, and keep tab ids |
| 11 | Route order | The first matching route answers. `/api/scenarios/dsl` and `/carbon-schedules` must come before `/api/scenarios/{id}`. The web client must be last. | Keep those routes in one file. Step 0.4, done: `test_route_list.py` compares the route list (method, address, matching order) and the MCP tool names with `tests/fixtures/route_list.json`, and checks these orders. Note: FastAPI 0.165 keeps included routers nested, so `app.routes` alone does not list the routes; the test uses `fastapi.routing.iter_route_contexts` |
| 12 | MCP checks read one folder only | `_mcp_reach.py` read `backend/mcp/*.py`. `test_mcp_settings_reach.py` read `server.py` as text. 22 test files imported `tools_*` files. | Steps 3.5 and 3.6, done: `_mcp_reach.py` reads the subfolders and follows names that one tool file imports from another |
| 13 | Connector | `connector/server/index.js` starts `python -m backend.mcp` and reads both requirements files. `scripts/connector_manifest.py` and `scripts/gen_mcp_catalogue_doc.py` import `backend.mcp.server`. `test_connector_bundle.py` checks the tool list. | Keep these paths. `backend.mcp` must not import `backend.app` |
| 14 | Scripts | `scripts/restamp_examples.py` (also imports a router), `backend/scripts/make_examples.py`, `migrate_example_cost_basis.py` | Change in the same step. They are rarely run, so check that each one imports |
| 15 | Runs in progress | Workers import the code by module name while a run is going. Side-by-side parts pass data that names the classes. | Merge a move only when the queue is empty |
| 16 | Backend tests that read screen files | `test_limits.py:65`, `test_mcp_settings_reach.py`, `test_run_options_reference.py` | Change in the matching M4 step. The last two skip only if `src` is missing |
| 17 | Screen imports | About 910 imports start with `lib/`. About 28 `jest.mock` calls name a path as text; the compiler does not check those. | Search for the old path after each step |
| 18 | Screen lint rule | `package.json` forbids React and `features/*` in `src/lib` | Add the same rule for `features/**/logic` |
| 19 | Folder name clash | `src/features/modules` and `src/features/run` exist today and are also new group names | Move their files first |
| 20 | The built web app | `build/` in the repository is what server mode shows | Rebuild once at the end of M4 |
| 21 | Paths in text | `docs/*.md`, comments, `.claude/agents`, `.codex/agents` | One docs step at the end of each stage |

I found no Python path in the saved data, so old projects should open as before. Step 0.4 includes one test that opens the `three_bus` example through the API and validates it.

## 6. Order of moves

Rules for every step:

- One step, one commit. Move files with `git mv`. Change no behaviour.
- Change all imports in the same step, also in tests and scripts. Leave no shim, except the two in question 4.
- **Guard tests**: `test_module_hooks.py`, `test_mcp_coverage.py`, the route-list test of step 0.4, and `python -c "import backend.app.main"`.
- **Related tests**: the test files that name the moved module. Find them by searching `backend/tests` for the old name. Do not run the whole suite.

### Stage 0: prepare (no file moves)

| Step | Work | Related tests |
|---|---|---|
| 0.1 | One constant for the repository and backend folders, used in the 18 places of risk 2 | `test_run_store.py`, `test_session_store.py`, and those for physical risk, plugins and tab modules |
| 0.2 | Hook discovery and its tests accept `<group>/<feature>/hooks.py` as well as `<feature>/hooks.py` | hook and MCP coverage tests |
| 0.3 | Move `_preserved_config_sheets` out of the router, so the engine imports no route. Delete the 31 shims and correct the tests that use them | those 39 test files |
| 0.4 | New test: the list of routes (method, address, order) and MCP tool names is unchanged. The stored list is taken after 0.3: 278 routes (279 before, less the dead `GET /api/backends`) and 259 tools | itself |

### Stage M2: backend code (routes moved later, in M3)

Done on 2026-12-22, all steps. The feature tests run once, after the last step.

| Step | Move | Note |
|---|---|---|
| 2.1 | `risk`: screening, siting, physical risk with uplift | Few users, a good first try |
| 2.2 | `studies`: procurement, reporting, company, market studies, adequacy, results | Chain imports adequacy |
| 2.3 | `modules` without core imports: reserves, demand response, EV fleet, control panel, fuel costs, constraints | `constraints` imports `chain`, which still sits at its old path until 2.8 |
| 2.4 | `modules` the core imports: carbon pricing, annual budgets, emissions, stochastic | Changes the core allowlist. Alone |
| 2.5 | `model`, part 1: demand forecast, master, forge, workbook, model check | |
| 2.6 | `model`, part 2: P2X, then plants | Plants imports P2X |
| 2.7 | `model`, part 3: importers with starter packs, project file | Longest list of data files |
| 2.8 | `run`: scenarios, options, progress, chain, store | Change the text path of `one_period`. Alone |
| 2.9 | `core`: extensions, engines, server, events, journal | |
| 2.10 | `core`: settings, session, hook registry; `pypsa_schema_builder.py` to the engine | Used almost everywhere (`model_store` in 30 app files and 33 tests). Last and alone |
| 2.11 | Docs: new paths in `architecture.md`, `backend.md`, `module.md` | |

Steps with several features are done one feature per commit.

### Stage M3: API and MCP

| Step | Move | Note |
|---|---|---|
| 3.1 | Router files that hold one feature become `routes.py`, one feature per commit | Done. Order of the list in `main.py` stays |
| 3.2 | Queue, worker and submit code out of `main.py` | Done |
| 3.3 | The other routes out of `main.py` | Done. One feature per commit |
| 3.4 | Split the mixed routers | Done. One router per commit. After it, `results` became a group of its own. Two generated OpenAPI schema names, both of a `ClusterRequest`, contain the module path and changed with it |
| 3.5 | MCP: make `tools/<group>/`, let `_mcp_reach.py` read subfolders, move the `tools_*.py` files | Done |
| 3.6 | MCP: move the tools out of `server.py`, one group per commit | Done. Name, description, schema, marks and order of the 259 tools compared after each commit |
| 3.7 | Docs | Routes: done |

### Stage M4: screen

| Step | Move | Note |
|---|---|---|
| 4.1 | Lint rule for `logic/`; `layout/` and the tab registry to `shell/`; empty `features/modules` and `features/run` | First |
| 4.2 | `risk`, then `studies`, then `modules`, then `model`, then `run`, then `core` | One feature per commit: its screen, `lib/api` file, logic and tab entry together |
| 4.3 | Analytics cards and settings sections to their features | The card list and `SettingsView.tsx` change each time, so one after another |
| 4.4 | Docs; rebuild `build/` once | Look at each tab once in the browser |

Checks for each M4 step: `npx tsc --noEmit`, and Jest for the moved folder only.

### Stage M5: guard test

Done on 2026-12-22: `backend/tests/test_module_map.py`. It reads its lists from section 1 and fails when:

- a file in `backend/app`, `backend/mcp/tools` or `src/features` is in no group and feature of the map, so also when a feature has
  another name on one side;
- the map names a feature, a file or an allowed import that is gone;
- one group imports another, or `core` imports a group, without a row in a table "Imports between groups";
- `backend/mcp` imports `backend.app`;
- `main.py` defines a route, or `App.tsx` calls the server, imports an API client or runs an effect.

It does not catch:

- code of one feature in the folder of another: it reads places and names, not meaning;
- a feature without MCP tools or without a screen (see `test_mcp_coverage.py` and [mcp-coverage.md](mcp-coverage.md));
- imports between features of one group, imports on the screen, and imports by text (`importlib`);
- feature code in `main.py` that is no route, and state or handlers in `App.tsx`;
- `backend/pypsa`, and `shared/`, `lib/` and `shell/` of the screen.

### What must not run at the same time

- No two steps of stage 0, M2 and M3 together. They all change the same routers and tests.
- M4 can run beside M2 or M3, in its own session, with one exception: M4 steps that change the three backend tests of risk 16.
- M4 steps run one after another. All of them change `App.tsx`.
- No feature work in a folder while it moves. Steps 2.4, 2.8, 2.10 and 3.2 need a time with no other backend work.
- M5 comes last.

The tool can be used after every step. It is safe to stop between any two.

## 7. Open questions

| # | Question | Recommendation |
|---|---|---|
| 1 | MCP tools: inside the feature folder, or in `backend/mcp` with the same folder names? | **`backend/mcp`, same names.** Inside the feature folder, the MCP server cannot start on a remote setup without installing the whole backend. |
| 2 | Screen code: inside the backend feature folder, or in `frontend` with the same names? | **`frontend`, same names.** The screen build reads only its own `src`. |
| 3 | Keep `backend/pypsa` as one engine package? | **Yes.** Then piecewise curves, time units and the chain rules stay partly in the engine. Turning them into hooks would change behaviour, so it is later work, not a move. |
| 4 | Old import paths: keep small forwarding files? | **Two**: `backend/app/run_store.py`, because an example plugin imports it, and `backend/app/sqlite_store.py`, because a script in the `oep` repository calls its `build_file`. Delete the 31 old ones. Do you have plugins of your own that import `backend.app...`? If so, those paths are kept too. |
| 5 | `ev_demand.py`: with the demand forecast, or with the EV fleet? | **Demand forecast.** It edits the demand series and shares no code with the fleet. If you look for everything about EVs in one place, choose the fleet. |
| 6 | Delete the `GET /api/backends` code in `main.py` that never runs? | **Yes.** The address keeps working as now. |
| 7 | Plants and P2X: two folders, or one called `composites` like the tab? | **Two.** P2X has its own rules and results. The Composites tab goes with plants. |
| 8 | Is the group name `modules` clear? "Module" also means an optional tab in Settings. | **Keep it** in the code. The screen's tab list moves to `shell/tabs`, so the word is used once per place. |
| 9 | Keep siting and screening in `risk`? | **Yes**, as you proposed. `model` would also fit, since both add plants to the model. |
| 10 | Keep `backend/tests` as one flat folder? | **Yes, for now.** Moving 249 files together with the code makes each step harder to check. |
