# Plan: what a module may need of another

Status: **agreed with the owner 2027-01-02; not built. It starts when the work on Flow ([plan-flow-cases.md](./plan-flow-cases.md)) is merged.** It builds on [hook-tree.md](./hook-tree.md) and [module-register.md](./module-register.md).

## The problem

With one function folder removed, the program starts, but for 21 folders every run is refused because another module needs the missing one. Links go through the register, so the form is right. What is wrong is what they ask for, and when.

## The rules

1. **What cannot work without each other is one module.** It may have several pages and several places in the menu.
2. **An optional module is asked for only when it is switched on.** Without its folder everything else runs. A run that switches it on is refused with its name.
3. **A helper that several modules use is in the shared code**, `backend/app`, not in one of the modules.
4. **A result goes to another module as a value of an input.** The user can type that value, or fill it from a result. Flow connects the two; the modules do not call each other for it. Procurement does so already: its electricity price is typed or read from a grid run.

No formula and no result changes. Names in a project, settings and MCP tools stay as they are.

## What to change

### One module: the actor market

`market/market/companies`, `market/market/contracts`, `market/policy/support` and the stages `market_clock`, `market_dispatch`, `market_baseline`, `market_price_outlook`, `market_optimise` and `market_game` call each other in both directions: companies read contract prices and support, contracts read the projects of companies, support works out the finance of a project. The pages stay where they are in the menu. The register says that these folders belong to one module, and they are present or absent together.

To settle when it is built: which part of `market/market/rules` belongs to it. That folder holds the rules of the actor market and the market simulation.

### Asked for only when switched on

| Who asks | For what, today while loading |
|---|---|
| `structure/stages/chain` | reserves, fuel contracts, carbon limits, constraints, annual limits, generation plants, network reduction, reliability |
| `market/market/rules` (market simulation) | reserves, bidding, contract analysis, price analysis |
| `market/market/day_ahead` | reserves |
| `market/policy/carbon` | support, annual limits |
| `demand/log`, `network/log` | the log entries of `ev`, `flexible`, `forecast`, `line_rating`: each module offers its own by a hook |

The capacity market in the chain, the company statement in bidding, and Flow in the price loop of Procurement are done (2027-01-02).

### Helpers to the shared code

| From | What |
|---|---|
| `demand/forecast` | `check_stamps`, `electric_columns`, `energy_shares`, `row_hours`, `weights` |
| `demand/flexible` | `LINK_PREFIX`, and what `forecast` and the model check use of `flex` |
| `results/analysis/reliability` | `electricity_buses`, `store_link_pairs`, the label of a snapshot, `EPS_MW` |
| `generation/plants` | `WATER_BUS_UNIT`, `INFLOW_SERIES_SHEET`, `TYPE_ID` |
| `network/reduction` | `slice_model` |
| `tools/forge` | `cell_text`, `cell_number`, `copy_rows` |
| `structure/stages/chain` | `paths`, `periods`, `settings`, as far as fuel contracts, limits and day-ahead use them |

### Results as inputs

For every module that reads a result of another: list what it reads, and whether the user can also type it. Where that is not possible, make it possible, on the screen and by MCP.

## Done when

- Each function folder is removed once in a copy: the program starts and a grid run of one snapshot solves. The exceptions are the base functions (file, model, run, results, settings) and the parts of one module, which go together.
- A run that switches on a missing module is refused with its name, and so is a request for its address, instead of "Not Found".
- The results of the small test models are the same as before.
