# Plan: the structure of the program

State of the talk with the owner, 2027-01-02. **A plan: no code has been changed for it.** Section 14 lists what is not decided; everything else is agreed, or follows directly from what is.

Earlier ideas of the same day that no longer hold: an `interface.py` for each module, a register of functions, a Build button, one list of steps per project that the user reorders, and a Flow made from the log.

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
Three-bus example  >  [ Base v ]              [ Revert ]  [ Apply to Base ]         [ Run ]
Three-bus example  >  [ High demand v ]       [ Revert ]  [ Apply to High demand ]  [ Run ]
```

- The list has Base first, then the scenarios, then *New scenario*.
- With a scenario open the selector has another colour.
- The Apply button carries the name of what it will change.
- Values that differ from the base are marked, with the value of the base beside them and a way back to it.
- Run solves what is open. The result carries its name.
- A project opens with what was open last.
- Run > Scenarios stays the place to make, delete and compare scenarios.

## 5. Apply

One button for the whole program, to the left of Run. Its state follows the page that is open:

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

### Revert

One button beside Apply. It takes back **the last Apply, and only that one**.

- It acts on what is open: the last Apply of the base, or of the scenario.
- It names what it takes back: *Revert: generators, carrier gas, times 1.5*.
- After a Revert the button is grey until something is applied again. Going further back is done in the log.
- To put another value in the place of one just applied: Revert, change, Apply.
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
- It is a panel that folds away, as several pages have a table or a map at the right already. It is the same panel on every page, filled by the program from the log; no module makes its own.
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
  app/          the program and the shared code: database, log, runs, Flow, units, checks
  engines/      links to the programs that solve; those are installed outside
    pypsa/
    mago/
  modules/      the functions, side by side, no groups
    chain/  actor_market/  procurement/  day_ahead/  reserves/  contracts/
    companies/  support/  reliability/  ...
  mcp/
```

- Directly below `modules/` there are only modules, directly below `engines/` only engines.
- **A module is one whole function**: a user who wants only this gets an answer, when the values from elsewhere are typed in. What has no meaning without another one is a part of that one. It may have many files and several pages.
- **Groups exist only in the menu**: menu > submenu > function. A page states its place in the menu and the module it belongs to. Moving a page moves no folder.
- **What PyPSA does itself belongs to `engines/pypsa`**, and its pages are option pages of the engine, wherever the menu shows them: rolling, multi-year planning, stochastic, CVaR, MGA, security-constrained, iterative line expansion. Window, sampled blocks and two-stage still have to be looked at.
- All engines have the same form: take a model and options, solve, return results, and state which options they support. A module asks for a solve and does not know which engine does it.

### Who may use what

| From | To | How |
|---|---|---|
| module | another module | never; through the database |
| file of a module | file of the same module | direct import |
| module, engine | shared code in `app/` | direct import |
| shared code | module | never by name, only through what its `hooks.py` states |
| module | engine | asks the shared code to solve |

Shared code holds only the program itself and **calculations that take values and return values**. A function that reads the tables of one module belongs to that module. Otherwise `app/` would only be a new place for the same tangle.

## 10. `hooks.py`: what a module states about itself

One in each module. The program finds them by going through the folders at the start, as it does today. The list of modules for the menu, Flow and MCP is made from them at that moment, so **no register is needed**. Only the web app gets a list when it is built, because a browser cannot look into folders.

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
- What the actor market needs every year of companies, contracts and support is a calculation with values in and values out, so it is shared code. It calls none of these modules.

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

## 12. Where the code is now

| Now | To |
|---|---|
| `app/hook_registry/table.py` (975 names), `use()` | removed |
| `data/config/modules.json` | made at the start, not kept in a file |
| `run/engine` | PyPSA's part to `engines/pypsa`, preparation and running to `app` |
| connection to mago (`app/project_settings/mago_gate.py` and the package outside) | `engines/mago`, the link only |
| `run/queue`, `run/scenarios`, `run/flow`, `file/`, `settings/`, `results/results/history` | `app`: the program itself |
| `market/`, `component/`, `structure/`, `results/analysis`, `tools/` | `modules/<name>` |
| seven `structure/stages/market_*` folders | one module `actor_market` |
| `structure/horizon` | removed; `stochastic` to `engines/pypsa` |
| model tables overwritten, first values and log beside them | original kept, the model worked out from it |
| the browser holds a copy of the model and writes it back whole before a run | a run reads the database |
| tables save each cell at once, settings after a moment, procurement by its own button | Apply everywhere |

Calls between modules today: 113 pairs, 335 names. The heaviest: companies and support (55 names), actor market and companies (53), companies and contracts (29), support and carbon (9), companies and carbon (7).

For each of them one of three: read the value from the database; move a pure calculation to `app`; or find that the two are one function and join them.

## 13. Order of the work

The program stays usable after every step. Each step includes the screen and MCP (section 11), and is compared with the results from before.

1. **Complete the log** (section 6, *What is missing*). The model is still written as today, so no project is at risk.
2. **Work out the model from original and log**, and compare it with the stored one until both are equal.
3. **Apply, Revert and the selector at the top**, with base and scenario, and the log at the right of each function. Scenarios of today are carried over into logs of their own.
4. **Run and dry run read from the database** by the preparation of section 7. An old project is carried over as a copy when it is opened; its file stays as it is.
5. **reads and writes in `hooks.py`**, first for one line: fuel, grid, procurement. If it holds, the others.
6. **Flow**: joined by reads and writes, several Flows, cases by the same code as scenarios.
7. **Engines** to their folders.
8. **Modules**, a few at a time: calls replaced and folder moved together. The easy ones first. Companies, support, contracts and actor market last, after one year of the actor market has been divided on paper.
9. **Remove** the register, `use()` and the old folders.

### Checked by tests

- no module imports another one, and no shared code imports a module;
- each folder in `modules/` and `engines/` has a `hooks.py`, and no other code lies beside them;
- a module reads and writes only what it states;
- each module runs with all others removed and its inputs typed in;
- typing without Apply leaves the model and the log as they were;
- a change of the base reaches every scenario, by the three cases of section 3;
- going back and forward in the log gives the same model, and so does Apply followed by Revert;
- the same change by the screen and by MCP gives the same model and the same entry;
- each function that `hooks.py` states can be reached by MCP;
- results before and after a step of the work are equal.

### Where it can go wrong

- **An input that is not stated** gives an old or wrong result. That is why reading it is an error.
- **Names, units and time steps** between modules: hourly prices read as a yearly mean.
- **Two modules that change the same limit**, each right alone and wrong together.
- **`app/` as a dumping ground** for calls that were hard to remove.
- **The actor market**: how companies, contracts and support are divided decides whether it stays one clear module.
- **Memory**: a rolling run keeps the results of all its windows in one network until the end. It has to write and empty each window, as the actor market does already. Preparing a run must go table by table, so that original and model are not both in memory. What a whole year solved at once needs is mostly the solver's own memory, and this structure does not reduce it (measured 19.2 GB, and 10.7 GB with `fixedLimitsAsBounds`).
- **The file grows** with scenarios, Flows and results; the user needs a way to clear them.

## 14. Not decided

1. **A change for rows that come later.** At present by section 5: it acts on the rows that were there. Possibly a choice at the entry.
2. **Clustering and the like**: an entry of the log as any other, or a new project.
3. **Outages, retirement, expansion** have a folder in each of generation, renewables, storage and network, and one calculation. One module each, or one per part.
4. **Carbon**: price and emissions as one module or two.
5. **Run and Flow by the same engine inside**, a run being a Flow without branches.
6. **Engine and solver options**: whether they are a part of a scenario, as today, or of the project.
7. **After a Revert**: whether the values it took back stand on their page again, not applied, so that they can be corrected, or the page is as it was before they were typed.
