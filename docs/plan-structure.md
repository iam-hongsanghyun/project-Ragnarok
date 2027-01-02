# Plan: the structure of the program

Agreed with the owner in talk, 2027-01-02. Status: **a plan. No code has been changed for it.** It replaces the earlier rule of that day (one `interface.py` per module and a register), which was wrong: modules do not call each other. Points marked *(proposed)* are not decided.

## 1. The idea

Everything goes through the project database, and every change of the model is an entry of the log. The model that is solved is built from the two:

```
base + log --Build--> built model --Run--> results
```

A module never calls another one. It adds entries to the log, or reads the built model and the results and writes results. It does not know who wrote a value: the user, another module or Flow.

So there is no `interface.py`, no register of functions and no `use("...")`.

Most of the log is there (`backend/app/log`, [backend.md](./backend.md)): every edit of the model, typed or by a function, is a point of it; the first values are kept and the present ones are computed from them; going back keeps what came after. A function adds its own kind of operation from its own folder (`on_log.py`), and nothing of the log names a module. Not in it: the settings; what replaces or reshapes the whole model (import, clustering, slicing, sampling, merging), which keeps a full copy; functions that rewrite rows of their own (fuel prices, composites, power-to-X, siting, plans of the chain); plugins.

## 2. Folders

```
backend/
  app/         the program and the shared code: database, runs, Flow, units, checks
  engines/     links to the programs that solve; the programs themselves are installed outside
    pypsa/
    mago/
  modules/     the functions, side by side, no groups
    chain/  actor_market/  procurement/  day_ahead/  reserves/  contracts/
    companies/  support/  carbon_price/  emissions/  reliability/  ...
  mcp/
```

- Directly below `modules/` there are only modules, directly below `engines/` only engines.
- **A module** is one whole function: a user who wants only this gets an answer, when the values from elsewhere are typed in. What has no meaning without another one is a part of that one.
- **Groups exist only in the menu**: menu > submenu > function. A page states its place in the menu and the module it belongs to. Moving a page in the menu moves no folder.
- What PyPSA does itself is a part of `engines/pypsa`, and its pages are option pages of the engine, wherever the menu shows them: rolling, multi-year planning, stochastic, CVaR, MGA, security-constrained, iterative line expansion. Window, sampled blocks and two-stage are still to be looked at.

## 3. Who may use what

| From | To | How |
|---|---|---|
| module | another module | not at all; through the log, the built model and the results |
| file of a module | file of the same module | direct import |
| module, engine | shared code in `app/` | direct import |
| shared code | module | never by name; only through what its `hooks.py` states |
| module | engine | asks the shared code to solve; the project setting says which engine |

Shared code holds only: the database, the log, Build, running, Flow, and **calculations that take values and return values**. A function that reads the sheets of one module is a part of that module and does not go there. Otherwise `app/` would only be a new place for the same tangle.

Four kinds of module:

| Kind | Examples | How |
|---|---|---|
| changes the model | fuel, demand, EV, expansion | entries of the log, applied by Build |
| adds a condition | reserves, limits, constraints | Build puts it into the model; the engine solves it together with the rest |
| calculates from results | company finance, settlement of contracts | reads results, writes results |
| solves many times | chain, actor market | reads the built model at the start; after **every step** writes the results of the step and empties the memory; only the last state (storage level, cash, debt, capacity) goes on to the next |

What the actor market needs each year of companies, contracts and support is a calculation with values in and out, so shared code.

## 4. `hooks.py`: what a module states about itself

Each module has one. The program finds the files by going through the folders at the start, as it does now. The list of modules for the menu, Flow and MCP is made from them at that moment; no list is kept in a file. Only the web app needs one made at build time, because a browser cannot look into folders.

It states:

1. **reads**: the inputs, with unit, time step, and required or optional;
2. **writes**: the results, with unit and time step *(new)*;
3. **how it takes part**: its operations of the log, its conditions, its calculation, by the kinds of section 3;
4. its checks for Build;
5. its routes.

Reading a value that is not stated is an error, so that no old result is taken for a new one. Where several modules write the same value (a price), the reader's input says which; not said is an error. Two modules that change the same value or limit are named by Build.

A reader and a writer fit only when name, unit and time step agree. A difference is an error that names both, never a silent conversion.

## 5. The project database

```
project (one file)
  base              the original model and settings; not overwritten
  log               what was changed, when and by whom; only ever added to
  scenarios         A, B ...: each its own entries on top, independent of each other
  built model       made from the above; can be thrown away and made again
  flows             1, 2 ...
    boxes, order, loops
    cases           @ 1, @ 2: differences from the base, for one box
    results
  results           each with the scenario and the state of the inputs it came from
```

- **The present value** = base + log + entries of the chosen scenario. An entry holds the operation (times 1.1), not the 8760 values it gives.
- A row keeps a number of its own, so that a new name does not lose the entries of a scenario.
- **Every edit is saved at once**, without a save button, also when a required value is still missing.
- **Undo** goes back to an earlier point of the changes. What came after stays.
- **Save as** makes a new scenario from the changes, or a new project whose base has them merged in.
- Scenarios and cases are stored and applied by the same code. A scenario covers the whole project and is run from Run. A case covers one box and belongs to its Flow.
- Between the two only on the user's word: a scenario copied into a Flow becomes cases; a path through a Flow can be saved as a scenario.
- Base and scenario both changed the same value: the scenario's holds. The base lost a row that a scenario changes: Build says so.
- An operation that rebuilds the model as a whole (clustering buses) makes a new project *(proposed)*.
- **Results never overwrite inputs.** An input states its source: typed, or the result of a module.

## 6. Build and Run

- **Build** (a button, at any time): applies the log in the order of the stages below, puts the conditions in and assembles the problem up to just before the solve. It names the entry that is wrong: "change 17: there is no generator Gas 1". It works sheet by sheet, so base and built model are never both in memory. It takes the place of the dry run *(proposed)*.
- **Run**: one choice. Builds first when the log has changed since. What it needs of other modules follows from *reads* and *writes*; a step whose inputs have not changed is not solved again. The order is shown before the start.
- **One module alone**: a button on its page.
- **Flow**: the user's own order, cases and loops. Two modules that need each other's result have no first one; Run says so, and the loop is made in Flow.
- A typed value shows at once. A value that follows from others (a cost from a fuel price) changes with Build, and is marked until then.
- A run keeps the inputs it started with. A result whose inputs have changed since is marked as such.
- Build cannot find what only a solve shows: no solution, a wrong figure, a later year of the actor market. What needs a result that is not there yet is checked by name, unit and time step, and reported as not checked further.

### The order of Build

The time of an entry says when it was made, not when it is applied. Stating the market first and a plant afterwards gives the same model as the other way round. Build goes by stage *(the stages are proposed)*:

1. time axis and network: snapshots, buses, lines;
2. assets: plants, storage, demand, expansion, retirement, outages;
3. values: fuel prices, costs, load and weather series;
4. policy and market: carbon price, support, contracts, market rules;
5. conditions: reserves, limits, constraints.

Then the solve, then what calculates from results.

- Each operation states its stage in `hooks.py`. Within a stage, what a module reads comes before it.
- The time of the log decides only between entries of the same stage that change the same value: times 1.1 and then set to 50 is 50.
- An entry acts on the rows it was made for. A plant that is added later is not multiplied by an earlier "all gas plants times 1.1"; whether an entry is to hold for later rows too is a choice at the entry.
- The user can change the order, for the project or for one entry. It is saved in the project, and Build shows the order it used. An order that cannot work, such as a value for a plant before the plant is there, is an error that names both.

## 7. Where the code is now

| Now | To |
|---|---|
| `app/hook_registry/table.py` (975 names), `use()` | removed |
| `data/config/modules.json` | made at the start, not kept in a file |
| `run/engine` | PyPSA's part to `engines/pypsa`; running and the order of steps to `app` |
| connection to mago (`app/project_settings/mago_gate.py` and the package outside) | `engines/mago`, the link only |
| `run/queue`, `run/scenarios`, `run/flow`, `file/`, `settings/`, `results/results/history` | `app`: the program itself |
| `market/`, `component/`, `structure/`, `results/analysis`, `tools/` | `modules/<name>` |
| seven `structure/stages/market_*` folders | one module `actor_market` |
| `structure/horizon` | removed; `stochastic` to `engines/pypsa` |
| outages, retirement, expansion: a folder in each part and one calculation in `app` | one module each; its pages appear under each part of the menu *(proposed)* |
| `market/policy/carbon` (price, emissions) | `carbon_price`, `emissions` *(proposed)* |
| model tables overwritten, log and first values beside them | base kept, model built from it |
| a scenario holds its run settings whole and some model values as differences | differences only |
| one Flow per project, among the settings | several, in a place of their own |

Calls between modules today: 113 pairs, 335 names. The heaviest: actor market and companies (53 names), companies and support (55), companies and contracts (29), companies and carbon (7), support and carbon (9).

For each call one of three: read the value from the database; move the shared calculation to `app`; or find that the two are one function and join them. Companies, support and contracts hold most of them and are decided one call at a time.

## 8. Order of the work

Until step 3 is done the program works as today beside it, and no project changes its form.

1. **The log takes in what it lacks**: settings, and the functions that rewrite rows of their own.
2. **Build**: makes the model from base and log. Compared with the present model until both are equal.
3. **Run reads the built model.** Old projects are carried over when opened, as a copy.
4. **One line by *reads* and *writes***: fuel, grid, procurement. If it holds, the others.
5. **Scenarios and cases as entries of the log**, several Flows.
6. **Engines**, then the modules a few at a time: calls replaced and folder moved together. Before the actor market, companies, support and contracts, one year of the actor market is divided on paper.
7. **Remove** the register, `use()` and the old folders.

Every step includes the screen and MCP, and leaves the same results.

## 9. Limits

- Names, units and time steps must be stated with care; this is where such a structure goes wrong.
- A rolling run keeps the results of all its windows in one network until the end. It has to write each window and empty it, as the actor market does already.
- The memory of a whole year solved at once is mostly the solver's; this structure does not reduce it (19.2 GB measured, 10.7 GB with `fixedLimitsAsBounds`).
- Clustering and the like change everything after them: they make a new base *(proposed)*.
- Scenarios and results add up, so the project needs a way to clear them.

## 10. Checked by tests

- no module imports another one, and no shared code imports a module;
- each folder in `modules/` and `engines/` has a `hooks.py`, and nothing else lies beside them;
- what a module reads and writes is what it states;
- each module runs with all others removed, its inputs typed in;
- results before and after a step are equal.
