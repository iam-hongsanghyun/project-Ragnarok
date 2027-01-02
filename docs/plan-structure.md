# Plan: the structure of the program

Agreed with the owner in talk, 2027-01-02. Status: **a plan. No code has been changed for it.** It replaces the earlier rule of that day (one `interface.py` per module and a register), which was wrong: modules do not call each other. Points marked *(proposed)* are not decided.

## 1. The idea

Everything goes through the project database. A module reads its inputs there and writes its results there. It does not know who wrote a value: the user, another module or Flow.

```
user, screen, MCP --> project database --> module --> results --> next module
```

So there is no `interface.py`, no register of functions and no `use("...")`.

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
| module | another module | not at all; through the database |
| file of a module | file of the same module | direct import |
| module, engine | shared code in `app/` | direct import |
| shared code | module | never by name; only through what its `hooks.py` states |
| module | engine | asks the shared code to solve; the project setting says which engine |

A calculation that several modules need is shared code.

## 4. `hooks.py`: what a module states about itself

Each module has one. The program finds the files by going through the folders at the start, as it does now. The list of modules for the menu, Flow and MCP is made from them at that moment; no list is kept in a file. Only the web app needs one made at build time, because a browser cannot look into folders.

It states:

1. **reads**: the inputs, with unit, time step, and required or optional;
2. **writes**: the results, with unit and time step *(new)*;
3. **how it takes part in a run**, one or both of
   - **computes alone**: a function that reads, calculates and writes (procurement, contracts, company finance);
   - **adds a condition**: goes into the problem that the engine solves (reserves, limits, constraints). Such modules cannot be joined through results, as they must be solved together;
4. its checks for the dry run;
5. its routes.

A reader and a writer fit only when name, unit and time step agree. A difference is an error that names both, never a silent conversion.

## 5. The project database

```
project (one file)
  base              the original model and settings; not overwritten
  changes           what was changed, when and by whom; only ever added to
  scenarios         A, B ...: each only its differences from the base, independent of each other
  flows             1, 2 ...
    boxes, order, loops
    cases           @ 1, @ 2: differences from the base, for one box
    results
  results           each with the scenario and the state of the inputs it came from
```

- **The present value** = base + changes + differences of the chosen scenario.
- **Every edit is saved at once**, without a save button, also when a required value is still missing.
- **Undo** goes back to an earlier point of the changes. What came after stays.
- **Save as** makes a new scenario from the changes, or a new project whose base has them merged in.
- Scenarios and cases are stored and applied by the same code. A scenario covers the whole project and is run from Run. A case covers one box and belongs to its Flow.
- Between the two only on the user's word: a scenario copied into a Flow becomes cases; a path through a Flow can be saved as a scenario.
- Base and scenario both changed the same value: the scenario's holds. The base lost a row that a scenario changes: the dry run says so.
- An operation that rebuilds the model as a whole (clustering buses) makes a new project *(proposed)*.
- **Results never overwrite inputs.** An input states its source: typed, or the result of a module.

## 6. Running

- **One module alone**: a button on its page. Reads, calculates, writes.
- **Run**: one choice. The order of what it needs follows from *reads* and *writes*. A step whose inputs have not changed is not solved again. The order is shown before the start.
- **Flow**: the user's own order, cases and loops. Two modules that need each other's result have no first one; Run says so, and the loop is made in Flow.
- **Dry run**: all steps, without solving. It finds missing inputs, unknown names, units that do not fit, conditions that exclude each other, and program errors while the conditions are added. It cannot find what only a solve shows: no solution, or a wrong figure.
- A run keeps the inputs it started with. Edits during the run count for the next one.
- A result whose inputs have changed since is marked as such beside the result.
- **Exception for speed**: while a module solves many times (chain, actor market), what passes between it and the engine stays in memory. Only finished results are written.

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
| model tables overwritten, log beside them | base kept, changes laid over it |
| a scenario holds its run settings whole and some model values as differences | differences only |
| one Flow per project, among the settings | several, in a place of their own |

Calls between modules today: 113 pairs, 335 names. The heaviest: actor market and companies (53 names), companies and support (55), companies and contracts (29), companies and carbon (7), support and carbon (9).

For each call one of three: read the value from the database; move the shared calculation to `app`; or find that the two are one function and join them. Companies, support and contracts hold most of them and are decided one call at a time.

## 8. Order of the work

Each step leaves a working program with the same results, and is merged before the next.

1. **List**: every function with its module, what it reads, what it writes, and its kind (alone, condition). Shown to the owner before any folder moves.
2. **Database**: base, changes, differences for scenarios and cases by one code, save at once. Old projects are carried over when opened; the original file stays.
3. **`writes` in `hooks.py`**, and the order of a run from it. First with a short row: fuel, grid, procurement.
4. **Engines**: `engines/pypsa`, `engines/mago`.
5. **Modules**: a few at a time, calls replaced and folder moved together. The easy ones first; companies, support, contracts and actor market last.
6. **Remove** the register, `use()` and the old folders.
7. **Dry run over all steps**, Flow joined by *reads* and *writes*, several Flows.

Every step includes the screen and MCP.

## 9. Limits

- Names, units and time steps must be stated with care; this is where such a structure goes wrong.
- The actor market passes values between companies, contracts and support every year of a run. How much slower it gets through the database has to be measured before step 5 reaches it.
- Scenarios and results add up, so the project needs a way to clear them.

## 10. Checked by tests

- no module imports another one, and no shared code imports a module;
- each folder in `modules/` and `engines/` has a `hooks.py`, and nothing else lies beside them;
- what a module reads and writes is what it states;
- each module runs with all others removed, its inputs typed in;
- results before and after a step are equal.
