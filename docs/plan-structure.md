# Plan: the structure of the program

State of the talk with the owner, 2027-01-02. **A plan: no code has been changed for it.** Sections 1 to 11 are agreed, or follow directly from what is. Sections 12 and 13 are the work itself, laid out so that it can be done in one go. Section 14 has the basic rules for what was still open, confirmed by the owner.

Earlier ideas of the same day that no longer hold: an `interface.py` for each module, a register of what modules offer each other, a Build button, one list of steps per project that the user reorders, and a Flow made from the log.

## 1. The idea in short

1. **The project database is the centre.** It holds a base, and every change is laid on top. Nothing in it is overwritten.
2. **Modules never call each other.** A module reads its inputs from the database and writes there. Who wrote a value, the user, another module or Flow, makes no difference to it.
3. **The user decides by Apply.** What is applied acts on the model at once, in the order in which the user applied it.
4. **Run does the last preparation**: it puts model and rules together, checks them and hands them to the engine (PyPSA, mago).
5. **Flow is the user's own process**, with its own order and its own cases. It does not touch the project.

```
typed --Apply--> log on top of the base = the model --Run: put together, check--> engine --> results
```

## 2. What a project holds

```
project (one file)
  base
    original           the model and settings as they came; never overwritten
    log                every change, only ever added to
  scenarios
    A, B, ...          each its own log, on top of the base; independent of each other
  flows
    1, 2, ...
      boxes, order, branches, loops
      cases            @ 1, @ 2: variations of one box of this Flow
      results
  results              each with the name and the state of what it was solved from
```

| | Scenario | Case |
|---|---|---|
| What it is | a variation of the whole project | a variation of one box of a Flow |
| Belongs to | the project | that Flow alone |
| Holds | only what differs from the base | only what differs from the base |
| Edited | on the normal pages, with the scenario open | in the window of the box in Flow, with the real page of the module |
| Solved | by Run, one at a time | by the Flow, in the order of its boxes |

Both are stored and applied by the same code.

Between the two only on the user's word: a scenario taken into a Flow is copied into cases, and later edits there leave the scenario alone. A path through a Flow can be saved as a new scenario.

## 3. Base and scenario

A scenario lies on the base and holds only what it changes. **When the base changes, every scenario changes with it.**

The value of a cell in a scenario: original, then the log of the base, then the log of the scenario.

Example, a capacity of 100 in the base, which is later set to 200:

| The scenario has | Before | After |
|---|---|---|
| no change of this cell | 100 | 200 |
| times 1.5 | 150 | 300 |
| set to 120 | 120 | 120 |

- Only a value that the scenario itself has set stays, because it was chosen there.
- So a scenario must hold the operation ("times 1.5"), not its outcome (150).
- **Back to the base**: a value, or a whole scenario, can drop its change and follow the base again.
- When the base loses a row that a scenario changes, the change stays in the scenario, acts on nothing, and is named at the next dry run or run.
- A scenario does not lie on another scenario.
- **Save as**: the present state becomes a new scenario, or a new project whose original has all changes worked in.

## 4. What is open: base or scenario

It must be plain at every moment what an edit will change. One selector at the top, beside the name of the project, on every page:

```
Three-bus example  >  [ Base v ]              [ Apply to Base ]         [ Run ]
Three-bus example  >  [ High demand v ]       [ Apply to High demand ]  [ Run ]
```

- The list has Base first, then the scenarios, then *New scenario*.
- With a scenario open the selector has another colour.
- The Apply button carries the name of what it will change.
- Values that differ from the base are marked, with the value of the base beside them and a way back to it.
- Run solves what is open. The result carries its name.
- A project opens with what was open last.
- Run > Scenarios stays the place to make, delete and compare scenarios.

## 5. Apply

One button for the whole program, at the top, directly before Run: *Apply*, then *Run*. No page and no table has an Apply of its own. Its state follows the page that is open:

| State of the page | Button |
|---|---|
| has values that are not applied | active |
| applied, or nothing was changed | grey |
| changed again after applying | active again |
| takes no input (results) | grey |

- **Before Apply no number changes.** Only what is seen on the page is different. The model in the database, the other pages, the results, a run and MCP all still have the old value. Apply is what updates the database. This holds for the tables as well, which today save each cell at once.
- Values typed and not applied are a draft, apart from the model and the log, and are never calculated with. They are kept on their page, also when the user goes elsewhere, and belong to the base or the scenario they were typed in. They do not move along when the selector is changed.
- One Apply is one entry of the log, also when it changes many cells.
- The entries act **in the order in which they were applied**. All gas plants times 1.5, then a new gas plant: the new one keeps the capacity that was typed.
- **Every Apply comes on top of the one before.** Times 1.5 and then times 1.2 is times 1.8. An Apply never replaces an earlier one, also not one of the same function. (Today the log does replace it, unless *on top* is chosen.)
- A value that is missing can be applied; it is named at a dry run or a run, not by a standing warning on the page.
- When values are left unapplied, Run names the pages. They are not in the run.
- The Apply buttons inside pages today (Forge, EV, demand response, maintenance, siting, line rating, chain capacities, plugins) become this one button.

### By the button, or by itself

A setting of the project, *Apply*, with two choices:

| Choice | A value is applied | One entry of the log | Revert takes back |
|---|---|---|---|
| **By the button** (at first) | when Apply is pressed | all that was typed since the last Apply | all of it |
| **When leaving a cell** | as soon as the cell is left with another value | that one cell | that one cell |

- Leaving a cell without a change applies nothing.
- A function that carries out an operation from several inputs (times 1.5 on all gas plants, clustering) always waits for the button; otherwise it would act before its inputs are complete.
- After a Revert the value stands in its cell as a draft in both cases. It is applied when it is changed and the cell is left, or by the button.
- Changing the setting applies nothing that is still a draft.
- MCP has its own setting (section 11).

### Revert

One button **at the top of the log**, not beside Apply, so that it is not pressed by mistake. It takes back **the last Apply, and only that one**.

- It acts on what is open: the last Apply of the base, or of the scenario.
- It is in the log panel at the right of a function, and in File > Log. In the panel of a function it is active only when the last Apply was made by that function; otherwise it is grey and names the one that was.
- It names what it takes back: *Revert: generators, carrier gas, times 1.5*.
- After a Revert the button is grey until something is applied again. Going further back is done in the log.
- **The values it took back stand on their page again, as a draft**: seen, but not applied. To put another value in the place of one just applied: Revert, change the number, Apply.
- The entry it took back stays readable in the log, and becomes a side branch with the next Apply (section 6).

### Two kinds of input

| Kind | Examples | On Apply | Acts |
|---|---|---|---|
| **changes the model** | plants, lines, demand, times 1.5, clustering | the model changes and is shown at once | in the order of Apply |
| **states a rule** | market structure, carbon price, reserves, limits, constraints, support, contracts | the rule is saved | when a run starts, on the model as it is then |

So it does not matter whether the market was stated before or after a plant was added. The user has no order to think about for rules, and the model has just the order in which they worked.

## 6. The log

The log is for going back and for knowing exactly what was done. It is detailed, and it is not turned into a Flow. **It records only what was applied**, and what was taken back by Revert; what was typed and never applied leaves no trace in it.

That changes are laid on top of the base records the **values** by itself. The **function** has to be recorded as well: from "100 became 150" nobody can tell times 1.5 from 150 typed in, and only the first can be worked out again when the base changes.

Each entry holds:

| Field | Example |
|---|---|
| number, time, who (screen, MCP, which user) | 17, 2027-01-02 14:05, screen |
| where | base, or the name of the scenario |
| module and function | Forge, adjust |
| what was given | times 1.5 |
| what was chosen, as a condition | generators with carrier = gas |
| what it acted on | Gas 1, Gas 2 |
| values before and after | 100 to 150, 200 to 300 |

- **Going back** to any earlier point is done in the log. What came after is kept as a branch, as it is today. The last Apply alone is taken back by Revert (section 5).
- **The main branch is the one that acts now.** After a Revert, or after going back, nothing branches yet. With the next Apply the line goes on from there as the main branch, and what was taken back becomes a side branch at that point. Nothing is lost: choosing the side branch makes it the main one again, and the other goes to the side.
- In the drawing the main branch is always the straight line at the left, and the side branches stand to its right. (Today a new branch is drawn at the side although it is the one that acts.) A run uses the main branch only.
- A row has a number of its own that never changes, so a new name does not cut it off from its entries.
- A series is stored as the operation, not as 8760 new values, unless the values themselves were given.

### Where the log is shown

Today the log of everything is on one page, File > Log, and only Forge shows a little of it beside its inputs.

- **On the page of each function, at the right**: the entries of that function alone, newest first, for the base or the scenario that is open. In a scenario the entries of the base stand below its own, marked as such. From an entry one can see what it changed and go back to the point before it, with a word on what else came after and is left as well.
- It is a panel that opens and folds away, with Revert at its top, as several pages have a table or a map at the right already. It is the same panel on every page, filled by the program from the log; no module makes its own.
- **File > Log stays** as the log of everything, with its branches.

### What is there and what is missing

`backend/app/log` ([backend.md](./backend.md)) already records every edit of the model, typed or by a function, keeps the first values, works out the present ones from them, and goes back and forward by branches. A function adds its own operation from its own folder. To be added:

| Missing | Today |
|---|---|
| the condition of what was chosen | only in words; the names of the rows are stored |
| rules and settings | not in the log |
| clustering, slicing, sampling, merging | a full copy of the project, without the settings they were made with |
| functions that rewrite rows of their own: fuel prices, composites, power-to-X, siting, plans of the chain | not in the log |
| plugins | not in the log |
| one log each for base and scenarios | one for the project; a scenario holds its run settings whole and some cells as differences |
| a number of its own for each row | rows are known by name |

## 7. Dry run and Run

Both do the same preparation. The dry run stops before the solve.

1. Work out the model: original, log of the base, log of the scenario.
2. Lay the rules on it: prices and costs that follow from others, policy, market.
3. Let the modules add their conditions: reserves, limits, constraints. They are solved together with the rest, so they cannot be passed on as a result.
4. Check.
5. Translate into the form of the chosen engine.
6. *Run only*: solve, write the results.

**What the check finds**: missing inputs, unknown names and words, units and time steps that do not fit, rules that exclude each other, two modules that change the same limit, entries that act on nothing, and errors of the program while the conditions are added. Each is named with its place: page and value, or the number of the entry in the log.

**What it cannot find**: that there is no solution, that a figure is wrong, or what happens in a later year of the actor market. What depends on a result that is not there yet is checked by name, unit and time step, and reported as not checked further.

- Run solves **one thing**, chosen in the run window. Several things in a row are a Flow.
- When it needs the result of another module that is not there, it says which one to run first. It takes nothing from elsewhere and fills in nothing.
- **Calculations from results** (settlement, company finance) are started on the page of the module, when the user wants them.
- A run keeps the inputs it started with. What is applied meanwhile counts for the next one.
- A result whose inputs have changed since is marked as such, beside the result.

### An input that can be typed or come from a result

The price for procurement may be typed or taken from a run. Such an input states its source: **typed**, or **the result of** a named module and run. Results never overwrite what was typed, so the user can always go back to it. Where several modules give the same value (a price from the grid, the day-ahead market, the chain, the actor market) the user chooses; without a choice it is an error.

That also settles whether a settlement price comes before or after a solve: typed, or worked out beforehand, it is an input of the solve; taken from the result, it is worked out afterwards.

## 8. Flow

- The user builds it: groups on the left, boxes on the right, + opens a search over all functions.
- **Its order is the order of its boxes**, not that of any log.
- A box is a module with its inputs, or a run, or a calculation from results. Single edits are not boxes. Chain and actor market are one box each, however many steps they have inside.
- It starts from the base. What is changed in a Flow stays in that Flow.
- Cases are variations of a box. Which case goes with which is drawn by the user; they are not combined by themselves.
- What one box writes and the next one reads is joined by what the modules state (section 10). If several fit, the user chooses.
- Modules that need each other's result (procurement changes the price, the price changes procurement) are a loop, and loops exist only here.
- A dry run of a Flow prepares every path in the order of its boxes.
- A project can have several Flows; today it has one.

## 9. Folders

```
backend/
  registry.py   the one door to app, calc and engines
  app/          the program and the shared code: database, log, runs, Flow, units, checks
  engines/      links to the programs that solve; those are installed outside
    pypsa/
    mago/
  calc/         calculations that several modules use, one folder for each subject
    project_finance/  market_day/  adequacy/  contract_terms/  ...
  modules/      the functions, side by side, no groups
    chain/  actor_market/  procurement/  day_ahead/  reserves/
    project_finance/  support/  reliability/  ...
  mcp/
```

- Directly below `modules/` there are only modules, directly below `engines/` only engines.
- **A module is the smallest unit of function that can be run by itself**: a user who wants only this gets an answer, when the values from elsewhere are typed in. What has no meaning without another one is a part of that one. It may have many files and several pages.
- **Groups exist only in the menu**: menu > submenu > function. A page states its place in the menu and the module it belongs to. Moving a page moves no folder.
- **What PyPSA does itself belongs to `engines/pypsa`**, and its pages are option pages of the engine, wherever the menu shows them: rolling, multi-year planning, stochastic, CVaR, MGA, security-constrained, iterative line expansion. Window, sampled blocks and two-stage still have to be looked at.
- All engines have the same form: take a model and options, solve, return results, and state which options they support. A module asks for a solve and does not know which engine does it.

### Who may use what

| From | To | How |
|---|---|---|
| module | another module | never; through the database |
| file of a module | file of the same module | direct import |
| module | `app/`, `calc/`, `engines/` | only by the registry: `from backend import registry` |
| engine | `app/`, `calc/` | direct import |
| calculation | another calculation | direct import, never in a circle |
| calculation | module, engine, database | never; it gets values and returns values |
| shared code | module | never by name, only through what its `hooks.py` states |
| module | engine | asks the shared code to solve |

`app/` holds only the program itself. `calc/` holds only **calculations that take values and return values**, divided by subject. A function that reads the tables of one module belongs to that module. Otherwise these two would only be a new place for the same tangle.

### The registry of the core

`backend/registry.py` has the core in it, and only the core: `app`, `calc` and `engines`. **Modules are never in it**, so no module can reach another one by it.

```python
from backend import registry

registry.calc.project_finance.wacc(...)
registry.app.database.read(...)
registry.app.run.solve(...)
```

- A module imports the registry and its own files, nothing else of the program.
- **One line for each folder, not for each function.** What a folder offers stands in its own `__init__.py`; its other files are its own. So the registry stays short, and a new function in `calc/` needs no entry.
- They are ordinary names, not words in quotes: a wrong name is found by the editor and by the tests, and one can go from the call to the code.
- A folder is loaded when it is used for the first time, so a long registry costs nothing at the start.
- When a folder of the core is moved or an engine exchanged, the registry changes and no module does.
- A module asks for a solve by `registry.app.run`; which engine does it is the choice of the run.
- Inside the core (calculation to calculation, app to calculation) the import is direct, as the registry would otherwise load itself.
- The screen has the same: `src/registry.ts` for its shared code.

The old register was something else: 975 single functions, mostly of modules that called each other.

A calculation and a module may have the same name: `calc/project_finance` is the formula, `modules/project_finance` is the function with its page, inputs, results and log.

## 10. `hooks.py`: what a module states about itself

One in each module. The program finds them by going through the folders at the start, as it does today. The list of modules for the menu, Flow and MCP is made from them at that moment, so **modules stand in no list and in no registry**. Only the web app gets a list when it is built, because a browser cannot look into folders.

It states:

1. **reads**: its inputs, each with unit, time step, required or optional, and its kind (changes the model, or states a rule);
2. **writes**: its results, each with unit and time step *(new)*;
3. **its functions**: for each, how it changes a value and its words in the log;
4. **its conditions** for the solve, and which values or limits they touch;
5. **its checks** for the dry run;
6. **its calculation**, where it can be started alone;
7. its routes.

- Reading a value that is not stated is an error. Otherwise an old result could be used without anyone noticing.
- A writer and a reader fit when name, unit and time step agree. A difference is an error that names both, never a silent conversion.

### Four kinds of module

| Kind | Examples | How it works |
|---|---|---|
| changes the model | demand, EV, expansion, Forge | on Apply, as entries of the log |
| adds to the solve | carbon price, reserves, limits, constraints | when a run is prepared |
| calculates from results | settlement of contracts, company finance | reads results, writes results |
| solves many times | chain, actor market | reads at the start and writes after every step; see below |

A module can be of more than one kind: with emissions typed in, carbon only works out the cost; in a run it is a price or a limit in the problem.

### Modules that solve many times

These cannot go through the database for every value that passes inside them.

- They read the model once at the start.
- **After each step** (a window, a day, a year) the results are written and the memory is emptied. Only the last state goes on: storage level, cash, debt, capacity.
- What the actor market needs every year of companies, contracts and support is a calculation with values in and values out, so it is in `calc/`. It calls none of these modules.

## 11. MCP

Everything that can be done on the screen can be done by MCP, with the same rules, the same checks and the same log. Both call the same code; a tool has no way of its own into the model. A step of the work is done only when its MCP part is there too.

| On the screen | By MCP |
|---|---|
| the selector: base or scenario | list them, say which is open, open one; make, copy and delete a scenario |
| type values and Apply | **one call of a tool is one Apply**: one entry of the log, also for many cells; only a draft when *MCP applies by itself* is off |
| look before Apply | the same call as a preview: which rows, values before and after, nothing written |
| Revert | take back the last Apply |
| the log of a function, and File > Log | read the log: all, of one function, of one entry with its values |
| go back or forward in the log | go to a point |
| marks of what differs from the base | list what a scenario differs in; give a value back to the base |
| Dry run | the same check, with every problem named by page and value, or by the number of the entry |
| Run, and its progress | choose what is solved, start, follow, cancel |
| a calculation from results | start it for a module, with the run it reads |
| where an input comes from: typed, or a result | read and set it |
| Flow: groups, boxes, cases, loops | build, change, check and run a Flow; cases by the same addresses |
| the functions there are | list them with what they read and write, with units; made from `hooks.py`, so a new module has its tools without an entry by hand |

- **Where a call writes**: a tool takes *base* or the name of a scenario. Without one it writes to what is open. The answer always says where it was applied, and the number of the entry.
- **Screen and MCP at the same time**: both write to the same log, in the order in which their changes arrive. The screen shows at once what came by MCP. Values typed on the screen and not applied stay as they are. The log says for each entry whether it came from the screen or by MCP.
- **Revert by MCP** is given the number of the entry it means. When something else was applied since, it refuses and names it, so that it never takes back what the user did in between.
- **Apply by itself**: a setting of the project, *MCP applies by itself*, **on at first**.
  - On: a call is applied at once, as one entry of the log.
  - Off: a call leaves its values as a draft on the page of the function, as if they had been typed there. Apply becomes active, the page says that the values came by MCP, and the user applies them or not. The answer of the tool says that nothing is applied yet, and MCP cannot apply them itself.
  - A preview writes nothing in either case, not even a draft.
  - It takes the place of the `confirm` that some tools ask for today.
- Errors are the same sentences as on the screen. A name or a word that does not exist is an error and lists what there is.
- Experimental functions follow the same switch as on the screen.

What is there: reading the log and its tree, going to a point, taking an entry out, undoing an entry of the journal, scenarios, runs, dry run of a Flow, cases by address. What is missing: the setting *MCP applies by itself*, base or scenario as the target of every tool, one Apply for one call everywhere, Revert, the differences of a scenario, results as the source of an input, and what a function writes.

## 12. Where everything goes

The same names are used in the screen (`frontend/Ragnarok_default/src/modules/<name>`) and in the tests (`backend/tests/modules/<name>`). Names of pages, settings, sheets and MCP tools do not change, so old projects and habits are not touched.

### Modules

A module is the smallest unit of function that can be run by itself. Two questions decide: does a part give an answer with nothing but its own inputs? Then it is a module of its own. Does it give none? Then it is a part of the module that needs it. Ways of calculating the same answer, or stages of one run, are not modules.

**Demand and plants**

| `modules/` | From | What it answers or does |
|---|---|---|
| `forecast` | `component/demand/forecast` | demand of later years |
| `ev` | `component/demand/ev` | electric vehicles |
| `flexible_demand` | `component/demand/flexible` | demand that can move, and its value |
| `power_to_x` | `component/demand/p2x` | hydrogen, ammonia, methanol, e-fuels |
| `plants` | `component/generation/plants`, `component/storage/plants`, `app/composites` | plants built as one unit, with storage and hydro |
| `expansion` | the `expansion` folders of generation, renewables, storage and network; `app/expansion_view` | what may be built |
| `outages` | the `outages` folders of generation, renewables, storage and network | maintenance and forced outages |
| `retirement` | the `retirement` folders of generation, renewables and storage; `app/retirement_view` | closing of plants |
| `siting` | `component/renewables/siting` | plants from a renewable potential |
| `screening` | `component/renewables/siting/screening` | comparison of sites and regions by their series |

**Network**

| `modules/` | From | What it answers or does |
|---|---|---|
| `line_rating` | `component/network/line_rating` | ratings of lines by season or weather |
| `clustering` | `component/network/reduction`: `cluster_model`, `extras` | fewer buses |
| `slicing` | `component/network/reduction`: `slice_model` | a window of time or a set of buses |
| `contingency` | `component/network/security`: `contingency` | loading of lines when one is out |

**Market and fuel**

| `modules/` | From | What it answers or does |
|---|---|---|
| `fuel_prices` | `market/market/fuel` | what fuel costs each plant |
| `fuel_contracts` | `market/market/fuel`: `contracts`, `contract_solve` | quantities under contract, take-or-pay |
| `market_simulation` | `market/market/rules` | clearing by stated rules |
| `day_ahead` | `market/market/day_ahead`, `run/engine/day_ahead` | day-ahead and real time |
| `reserves` | `market/market/reserves` | operating reserve |
| `capacity_market` | `market/market/capacity` | requirement and price of capacity |
| `procurement` | `market/procurement` | buying of energy by a site |
| `chain` | `structure/stages/chain` | LT, PASA, MT, ST |

**Policy**

| `modules/` | From | What it answers or does |
|---|---|---|
| `carbon_price` | `market/policy/carbon/carbon_pricing` | price of emissions |
| `emissions` | `market/policy/carbon/emissions` | pollutants: factors, prices, limits |
| `limits` | `market/policy/limits` with `annual_budgets` | limits on energy and emissions over a stated time |
| `constraints` | `market/policy/constraints` | the user's own constraints |
| `control_panel` | `market/policy/constraints/control_panel` | attributes switched off for chosen components |
| `support` | `market/policy/support` without `policy_choice` | what a policy pays, and to whom |

**Market through the years**

| `modules/` | From | What it answers or does |
|---|---|---|
| `actor_market` | `structure/stages/market_clock`, `market_optimise`, `market_pasa` | the market through the years |
| `market_day` | `structure/stages/market_dispatch` | one day of a market |
| `price_outlook` | `structure/stages/market_price_outlook` | expected price from costs and market rules |
| `least_cost_plan` | `structure/stages/market_baseline` | what an optimiser would decide, and the ways side by side |
| `bidding_game` | `structure/stages/market_game` | offers of a day as a game |
| `project_finance` | `market/market/companies/project_finance` | return and needed price of one project |
| `contract_matching` | `market/market/contracts/market_contracts` | who would sign a contract with whom |

Parts of `actor_market`, because they give no answer without it: the accounts (`market_ledger`), the rules by which companies decide (`rules_*`), `build_limits`, tariffs that follow cost, grid finance and refunds (`market_tariffs`, `tariff_rules`, `refund_rules`), and `policy_choice`.

**Analysis of results**

| `modules/` | From | What it answers or does |
|---|---|---|
| `company_results` | `results/analysis/company` | figures and statement of each owner |
| `asset_swap` | `results/analysis/company/asset_swap` | one plant in the place of another |
| `battery_case` | `results/analysis/company/ess` | whether a battery pays |
| `ppa_value` | `results/analysis/contracts` | value of one contract |
| `merchant` | `results/analysis/bidding/merchant` | best operation for an owner who takes the price |
| `bid_strategy` | `results/analysis/bidding` | offers above cost |
| `lmp` | `results/analysis/prices/lmp_decomposition` | energy and congestion in a nodal price |
| `price_formation` | `results/analysis/prices/price_formation` | what sets the price |
| `reliability` | `results/analysis/reliability` | loss of load, by several ways of sampling |
| `capacity_credit` | `results/analysis/reliability/elcc` | what a plant adds to adequacy |
| `physical_risk` | `results/analysis/climate_risk`, `physical_risk_worker` | damage from climate |
| `transition_risk` | `results/analysis/climate_risk/transition` | cost of carbon for a portfolio |

**Tools**

| `modules/` | From | What it answers or does |
|---|---|---|
| `forge` | `tools/forge` | changes of many values |
| `data_import` | `tools/data` with `databases/openmeteo_renewable` | databases and country packs |
| `master` | `tools/master` | a working model cut from a large one |

To be checked in part 0: `support` and `contract_matching` use much of project finance today. If they give no answer when those values are typed in, `support` becomes a part of `project_finance` and `contract_matching` a part of `actor_market`.

The `log` folders of demand, generation, network, renewables, storage and policy disappear: each module states its own functions. The pages keep their places in the menu.

### Calculations: `calc/`

| `calc/` | From | Used by |
|---|---|---|
| `project_finance` | `app/finance`, `app/discounting`, cash flow, debt, WACC and risk of `project_finance` | project_finance, actor_market, least_cost_plan, price_outlook, support, contract_matching, company_results, battery_case |
| `market_day` | from `market_dispatch`: the problem of one day before the solve, and its prices after it; the module that uses it asks the program to solve in between | market_day, actor_market, price_outlook, bidding_game |
| `contract_terms` | `contract_terms.py`, `tariffs.py` | contract_matching, actor_market, procurement, ppa_value |
| `support_payment` | instruments and payments of `support`, certificates and obligations | support, project_finance, actor_market |
| `carbon_cost` | `market/policy/carbon/carbon.py` | carbon_price, actor_market, project_finance |
| `adequacy` | sampling, region cuts and loss of load of `reliability` | reliability, capacity_credit, chain, actor_market |
| `outages`, `retirement`, `expansion` | `app/outages`, `app/retirement`, `app/expansion`: what only calculates | the modules of the same name, chain, actor_market, least_cost_plan |
| `limits` | shares of a yearly amount by period | limits, chain, actor_market |
| `time`, `units` | hours, weights, periods; `app/units` | all |

The list is completed in part 2.

### Engines

| `engines/` | From |
|---|---|
| `pypsa` | the files of `run/engine` that build, solve and read a network; `pypsa/`; `structure/horizon/stochastic`; iterative line expansion; rolling, multi-year, CVaR, MGA, security-constrained |
| `mago` | the link in `app/project_settings/mago_gate.py` and what belongs to it |

### The program and shared code: `app/`

| `app/` | From |
|---|---|
| `database`, `log` | `app/session`, `app/log`, `app/journal` |
| `run` | preparation, checks and queue: the rest of `run/engine`, `run/queue`, `app/required_inputs` |
| `scenarios`, `flow` | `run/scenarios`, `run/flow` |
| `files`, `settings`, `plugins` | `file/files`, `settings`, `app/project_settings`, `plugins` |
| `model` | `model/build`, `model/editor`, `model/time`, `model/check`, `model/log` |
| `results` | `results/results` with `history` and `reporting` |
| `app` itself | `experimental.py`, `paths.py`, `env_file.py`, `scripts/` |
| stays | `app/events`, `app/exchange`, `app/server`, `app/selectors`, `app/upstream`, `app/utils`, `app/setting_defaults` |
| removed at the end | `app/hook_registry/table.py`, `use()`, `module_register.py`, `data/config/modules.json` |

`app/outages`, `app/retirement` and `app/expansion` are looked at file by file: what reads the tables of the function goes to its module, what only calculates to `calc/`.

### Calls between modules

Today 113 pairs of folders, 335 names. For each of them one of three: read the value from the database; move a pure calculation to `calc/`; or it is inside one module after the new division.

| Heaviest | How it is untied |
|---|---|
| companies with the clock, contracts, support | accounts, rules of companies, tariffs and policy choice are parts of `actor_market` |
| project finance with support, least-cost plan, price outlook | the formula is `calc/project_finance`; payments of a policy are `calc/support_payment` |
| clock and optimised stages with the dispatch of a day | `calc/market_day` |
| chain and reliability, reserves, plants, limits | values from the database, `calc/adequacy`, `calc/limits` |
| day-ahead, market simulation and reserves, bidding | requirements and offers from the database |
| ev and forecast | `calc/time` |

## 13. The work, in one go

### How it is carried out

- Each piece below is one sub-session with its own branch. Central reads the change, tries it in the real app with a small model, merges to `main` and starts the next piece without asking, up to the end.
- **The program is usable after every part.** A part is complete only with screen, MCP, tests and documents.
- Pieces in the same part touch different files and run at the same time.
- A piece commits after each finished bit, so that a usage limit in the middle loses nothing and the same piece goes on afterwards.
- Opus 5.6 for what needs design, Sonnet 5.6 for moving, tests and documents.
- Central asks the user only when a result would change, when something of the user's would be deleted, or when a rule of this plan turns out not to work.

### Safety of projects

- The user's projects are never the ones that are tried on. Trials use the small examples and a data folder of their own.
- A project of the old form is opened as a copy in the new form; the old file stays as it is. Before the new form is switched on, model, settings and scenarios of the copy are compared with the old one.
- Before part 1 the results of the small models are saved. Every later part must give the same ones.
- The server of the user is only replaced when nothing runs on it.

### The parts

**Part 0. Before anything moves**
- Save the results of the small models: grid, market simulation, chain, actor market, procurement.
- Divide one year of the actor market on paper: what is read at the start, what is calculated, what is written. It settles which formulas go to `calc/`, and whether `support` and `contract_matching` stand alone.
- Done when: the results are stored as a test, and the page on the actor market is in this folder.

**Part 1. Folders** (first, so that all later work is done in its final place)
- 1a. Backend and tests moved by script to section 12. Calls stay as they are for now; only addresses change.
- 1b. The same for the screen. Starts after 1a, because both share the list of names.
- 1c. `run/engine` divided between `engines/pypsa` and `app/run`, file by file.
- Done when: nothing lies outside `app`, `calc`, `engines`, `modules`, `mcp`, `data` and `tests`; results equal; no name of a page, setting or MCP tool has changed.

**Part 2. Log and links** (at the same time)
- 2a. Complete the log: rules and settings, clustering and the like, fuel, plants, power-to-X, siting, plans of the chain, plugins; conditions of a choice; a number for each row; every Apply on top of the one before.
- 2b. Calculations that several modules use to `calc/`, one folder for each subject; `registry.py` for the core, and modules changed to it.
- 2c. Each `hooks.py` states reads and writes with units and time step; reading what is not stated is reported.
- Done when: every function leaves an entry; neither `app/` nor `calc/` imports a module.

**Part 3. The database as the centre**
- 3a. Original kept, model worked out from original and log; both ways side by side until equal, then the new one is used.
- 3b. Base and scenarios with a log each; old scenarios carried over; *Back to the base*.
- 3c. Drafts: what is typed and not applied, apart from the model.
- Done when: the three cases of section 3 hold; Apply and Revert give the same model as before; an old project opens as a copy and is equal.

**Part 4. Apply on the screen and by MCP** (at the same time)
- 4a. Selector, the one Apply before Run with its setting (button, or when leaving a cell), marks of what differs; tables and all pages with their own Apply changed to the one button.
- 4b. Log panel at the right of each function with Revert at its top; main branch as the straight line in File > Log.
- 4c. MCP: base or scenario for every tool, one call one entry, Revert, differences, *MCP applies by itself*.
- Done when: the same change by screen and by MCP gives the same model and the same entry; nothing acts before Apply.

**Part 5. Run from the database**
- 5a. One preparation for dry run and run; the browser no longer sends the model; checks named by page and value or by entry.
- 5b. Inputs typed or from a result; calculations from results started on their own page.
- 5c. Rolling runs write and empty each window.
- Done when: results equal; a dry run finds each planted error of a small set; the memory of a rolling run does not grow with the number of windows.

**Part 6. Modules on their own** (at the same time)
- 6a. Demand, plants, network, fuel, limits, constraints, reserves, chain.
- 6b. Market through the years with support and carbon, day-ahead, market simulation, capacity market.
- 6c. Siting, screening, procurement, analysis of results, tools.
- Done when: no module calls another; each runs with all others removed and its inputs typed in.

**Part 7. Flow**
- Boxes joined by reads and writes; several Flows; cases by the same code as scenarios; loops; dry run of a whole Flow.
- In the window of a case the buttons for the project file (Open, Save, Import Project) are not shown.
- Done when: a Flow with grid, procurement and two cases solves and the project is as it was.

**Part 8. Clearing up**
- The old register (`table.py`, `use()`), old folders and the list of modules removed. Documents, user manual, training and tour in step with the new screen.
- Once, at the very end: all tests, the browser test, and a real project opened as a copy.
- Plans that this one replaces are closed: [plan-module-needs.md](./plan-module-needs.md), [plan-confirm.md](./plan-confirm.md), [module-register.md](./module-register.md).

```
0 --> 1a --> 1b
        \--> 1c --> 2a, 2b, 2c --> 3a --> 3b, 3c --> 4a, 4b, 4c --> 5a --> 5b, 5c --> 6a, 6b, 6c --> 7 --> 8
```

### Not part of it

PPA from a place found in Siting (step 7 of [plan-procurement.md](./plan-procurement.md)), what is left in [plan-values-cleanup.md](./plan-values-cleanup.md), combined heat and power, gas networks, and faster solving. They come afterwards and are easier then.

### Checked by tests

- a module imports only the registry and its own files; the registry has no module in it, and a line for each folder of the core; neither `app/` nor `calc/` imports a module; `calc/` reads no database and has no circle;
- each folder in `modules/` and `engines/` has a `hooks.py`, and no other code lies beside them;
- a module reads and writes only what it states;
- each module runs with all others removed and its inputs typed in;
- typing without Apply leaves the model and the log as they were;
- a change of the base reaches every scenario, by the three cases of section 3;
- going back and forward in the log gives the same model, and so does Apply followed by Revert;
- the same change by the screen and by MCP gives the same model and the same entry;
- each function that `hooks.py` states can be reached by MCP;
- results before and after a part are equal.

Tests stay small: one snapshot where that is enough, never over 24 snapshots and 3 buses. Each part runs the tests of what it touched; everything together only once, in part 8.

### Where it can go wrong

- **An input that is not stated** gives an old or wrong result. That is why reading it is an error.
- **Names, units and time steps** between modules: hourly prices read as a yearly mean.
- **Two modules that change the same limit**, each right alone and wrong together.
- **`app/` as a dumping ground** for calls that were hard to remove.
- **The actor market**: how companies, contracts and support are divided decides whether it stays one clear module.
- **Memory**: a rolling run keeps the results of all its windows in one network until the end. It has to write and empty each window, as the actor market does already. Preparing a run must go table by table, so that original and model are not both in memory. What a whole year solved at once needs is mostly the solver's own memory, and this structure does not reduce it (measured 19.2 GB, and 10.7 GB with `fixedLimitsAsBounds`).
- **The file grows** with scenarios, Flows and results; the user needs a way to clear them.

## 14. Basic rules for what was open

Confirmed by the owner on 2027-01-02.

1. **Rows that come later**: an entry acts on the rows it was applied to, in a scenario as well. The log shows which newer rows would fit the same condition, and it can be applied to them.
2. **Clustering and the like**: one entry of the log as any other, with its settings, so Revert takes it back. In a scenario it is worked out again when the base has changed, at the next opening or run.
3. **Outages, retirement, expansion**: one module each. Their pages stay in the menu below generation, renewables, storage and network.
4. **Carbon price and emissions**: two modules, as each is of use alone.
5. **Run and Flow**: the same preparation and the same queue, but a run is not turned into a Flow.
6. **Engine and solver options**: values as any other, in the base, and a scenario may differ.
