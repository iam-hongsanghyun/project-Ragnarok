# Plan: what a module may need of another

Status: **agreed with the owner 2027-01-02; not built. It starts when the work on Flow ([plan-flow-cases.md](./plan-flow-cases.md)) is merged.** It builds on [hook-tree.md](./hook-tree.md) and [module-register.md](./module-register.md).

## The problem

With one function folder removed, the program starts, but for 21 folders every run is refused because another module needs the missing one. Links go through the register, so the form is right. What is wrong is what they ask for, and when.

## The rules

[plan-structure.md](./plan-structure.md) says what a module is and how modules are joined. Where this page says something else, that one holds.

1. **A function that is of use alone is a module of its own.** The question is: can a user who wants only this get an answer, when the values that come from elsewhere are typed in? If yes, it stands alone, however much the code is tied to others today. Somebody studies only the day-ahead market, only the chain, only a carbon price, only one contract. Two functions are one module only when one of them has no meaning without the other, whatever is typed in. That today's code calls back and forth is no reason to join; it is what has to be untied.
2. **An optional module is asked for only when it is switched on.** Without its folder everything else runs. A run that switches it on is refused with its name.
3. **A helper that several modules use is in the shared code**, `backend/app`, not in one of the modules.
4. **A result goes to another module as a value of an input.** The user can type that value, or fill it from a result. Flow connects the two; the modules do not call each other for it. Procurement does so already: its electricity price is typed or read from a grid run.

5. **Ragnarok is not for power systems only.** A module does not ask for a grid, a generator or a solved run where a price, a quantity or a series is all that it works with.

No formula and no result changes. Names in a project, settings and MCP tools stay as they are.

## What to change

### Untie the functions of the actor market

`market/market/companies`, `market/market/contracts`, `market/policy/support`, `market/policy/carbon` and the stages `market_clock`, `market_dispatch`, `market_baseline`, `market_price_outlook`, `market_optimise` and `market_game` call each other in both directions. They are **not** joined for that. Each is put to the question of rule 1. First view, to be checked in the code for each:

| Function | Alone, a user can | What comes from elsewhere becomes an input |
|---|---|---|
| Carbon | see what a price or a limit costs for given emissions | emissions, fuel use |
| Contracts | work out what a contract pays to each side | price series, quantity |
| Support | work out what a policy pays, and to whom | projects, prices |
| Companies (project finance) | judge a project: cash flow, debt, return | prices, yearly output, contract and support payments |
| Dispatch of a market | clear one day or one period | offers, demand |
| Price outlook | give expected prices for given plants | plants, demand, fuel prices |
| Market clock | nothing without markets to run through the years: it is the order in which the others are used | it asks only for the functions that are switched on |

What several of them compute in the same way (cash flow, terms of a loan, reading of a contract) goes to the shared code. Candidates for joining are only those that fail the question, for example a stage that is a step inside the market clock and has no input or result of its own. Each join is named with its reason.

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

- Each function folder is removed once in a copy: the program starts and a grid run of one snapshot solves. The exceptions are the base functions (file, model, run, results, settings) and folders joined with a stated reason, which go together.
- Each function is used once alone: only its own inputs, everything else off, on the screen and by MCP, and it gives its result.
- A run that switches on a missing module is refused with its name, and so is a request for its address, instead of "Not Found".
- The results of the small test models are the same as before.
