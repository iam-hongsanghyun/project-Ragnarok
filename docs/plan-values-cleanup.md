# Plan: no values of the tool's own (clean-up after the first pass)

Status: planned 2026-12-30. The first pass is on seven branches, not merged yet.

## The rule

Ragnarok is a tool. It holds formulas and empty inputs, not values.

1. A default lives in the project Settings and nowhere else. A module, an MCP tool,
   the MCP client, a preset and a screen read it from Settings; none restates it.
2. Markets, policies, technologies, analyses, builders and importers have no default
   of their own. A value a calculation needs and the user did not give is an error
   that names the input and where to enter it.
3. An input is required only while its module is in use. A model that does not use
   the module never asks for it.
4. A value that is not required is not needed: empty means the neutral meaning
   (efficiency 1, lifetime infinite, no limit, 0, off).
5. A wrong choice (an unknown name of a method, a source or a mode) is an error.
   Nothing falls back to another choice silently.
6. No label of trust on a value. A formula states its reference.
7. Training content and examples state their own values.
8. A function that no person has confirmed is experimental; with the switch off no
   path starts it.

## Step 0. Merge the first pass

Branches: `claude/values-market-208698`, `claude/values-component-3e0546`,
`claude/values-results-3ebc7d`, `claude/values-import-921e00`,
`claude/values-run-f559f9`, `claude/exp-register-d6f853`.

- Merge in an integration worktree, resolve the shared files (hook table, settings
  registry, tool order, `App.tsx`, presets, run settings, docs).
- Regenerate `backend/tests/fixtures/route_list.json`, `REGISTERED_SURFACE_ANCHOR`,
  the MCP tool count (374 to 373) and the tool list in `docs/bifrost-agent.md`.
- Run the full backend suite and Jest once. Sort every failure: relied on a removed
  default (give the test its inputs), failed before on `main` (list), new bug (fix).
- Rebuild `./build`, push.

## Step 1. What the first pass left (one session per group, after step 0)

### 1a. Run, presets and scenarios (the screen still prefills)

- `backend/run/scenarios/presets.py` and `src/**/scenarios.ts`: outage rate, repair
  time, markup, strike, costs and the storage quantiles 0.25 / 0.75 are still
  prefilled, so the new errors are never reached from the screen. Blank them
  (list of keys: `values-results-handover.md`).
- `fill_unset` fills an empty lost-load price of the market from `loadSheddingCost`.
  Remove: it hides the missing-value message.
- `partial_outages.guard` still reads the removed `defaultOutageRate`.
- `optimise_options.py`: an empty CVaR alpha means off (fine), an empty omega is
  taken as 0.5 (not fine: required while CVaR is on).
- `backend/run/queue/options/reference.py` lines 480 and 483 describe old defaults.
- Whatever the run session reports as not done.

### 1b. MCP and the client

- `backend/mcp/client.py:44` `DEFAULT_DISCOUNT_RATE = 0.05`: delete. Format-conversion
  exports read the project's discount rate from Settings through the server; with no
  project they stop and name the setting.
- Every default of an MCP tool argument that is a value: remove; the tool passes
  what the caller gave and the server decides (Settings or error).
- Tool descriptions that still quote a removed default.

### 1c. Model, Forge, conversions

- Forge screen still prefills values and has no field for inputs that are required
  now: `arimaOrder`, heat / EV / home / work profiles, heat months, from and to year
  (`values-component-needs-of-forge-screen.md`).
- `backend/model/build/conversions.py` holds its own template values;
  `/api/build/conversion` does not read the project's discount rate.
- Saved siting plans with a blank fill rule: now ask for the rule (state it in the
  message how to enter it once for the plan).

### 1d. Results and climate risk

- Merchant study: an unknown `priceSource` is used as the solved run's prices
  silently (`backend/results/analysis/bidding/hooks.py:60`, `merchant.py:78`). An
  unknown source is an error; `priceSource` itself is required, no `"lmp"` default.
  Same check for every other choice that falls back: `strategy`, `structure`,
  `settlement`, `volumeType`, `referenceMode`, `financialModel`, rating `method`,
  `repayment`, `valueBasis`.
- Market simulation screen does not require `maxAdder` and `maxWithholdPct`.
- CLIMADA worker: 100-year sampling and seed 1789
  (`backend/physical_risk_worker/physical.py:249`) become settings.
- `region_cuts.py` not checked yet.
- `docs/ALGORITHM.md` not updated for the removed libraries.

### 1e. Experimental switch

- `submit_scenario`, `submit_scenarios` and options already saved in the project
  settings must be refused with the switch off (in work on `exp-register`).
- REST routes stay open by design (`docs/plan-experimental.md`): decide whether the
  server refuses them too.

### 1f. Rows of the search not reached

- Screen folders that were only searched by pattern: `src/app`, `src/component`,
  `src/file`, `src/market`, `src/model`, `src/plugins`, `src/settings`. Read them
  through for prefilled fields (`useState(<number>)`, `defaultValue`, first option
  applied).
- Backend folders only scanned for numbers: `backend/market/structure`,
  `backend/run`, `backend/app`, `backend/file`, `backend/plugins`,
  `backend/settings`, `backend/tools`, `backend/mcp`.
- The 106 rows of the list whose line was not confirmed.
- Kind 4 (245 rows: tolerances, iteration limits, seeds, windows, caps): each is a
  Setting or is listed with the reason it is part of the method. The market session
  turned none into a setting; check its 'already settings' claim.
- 8760 h written as a constant where the snapshots give the hours.

## Step 2. Training and examples state their own values

Put the value that was the tool's default into the lesson itself, so each lesson
gives the same result as before.

| Module | Value it relied on |
|---|---|
| 12 | forced outage rate 5 %, repair time 48 h ('leave at their defaults'), ELCC the same |
| 13 | built-in heat and EV day shapes, heat months, from / to year (result 220.4 MW) |
| 15 | storage quantiles 0.25 / 0.75 |
| 16 step 2 | prefilled 2030 and 2040 rows (weight 1, years 5 and 10), 'Add period' giving 2050 |
| 18 | P2X technology file (alkaline electrolyser, tank, water price) |
| 19 | plant technology file (CCGT values, gas price 28.4158, H2 price 100) |
| 2, 5, 6, 8, 11, 14 | mention these tools: run each lesson and fix what stops |

Examples: `docs/market-exchange/two_regions.json` (market words missing),
`training_m18`, `training_m19` (old plant spec, blank technology values),
`training_m7`, `company_view` (asset lifetimes for company finance: check).

Run every lesson's check once at the end.

## Step 3. Required and optional, shown

- One table per function: input, required when (always / while feature X is on),
  neutral meaning when optional. Error messages, the screen and MCP `describe` read
  it.
- Screen: a mark on required fields, a red outline while empty, a count on the menu
  and tab; an optional field shows its neutral meaning in grey.
- Before a run: one list of every required input that is empty, each a link to its
  field (stage 1 of `docs/plan-confirm.md`).

## Step 4. Formulas state their reference

- Project finance: 14 of 36 formulas have none (`backend/app/finance/formulas.py`):
  `default_rate`, `fixed_point`, `equity_return`, `certificate_income`, `ppa_price`,
  `avoided_rec`, `line_widening`, `public_connection`, `carbon_cost`,
  `present_value`, `policy_loan_cost`, `tariff_deficit`, `refund`, `debt_limit`.
  A reference is found and read, never invented; a formula that is Ragnarok's own
  says so in one plain line.
- The same registry for the other modules that compute (market settlement,
  reliability, climate risk, P2X levelised cost, Flow's annuity and extract steps):
  none has one today.

## Step 5. Open bugs found on the way

- Flow evaluate step never runs on real results: a queued solve stores no summary
  (`backend/run/flow/engine.py:706-716`); `docs/plan-flow.md` says it works.
- `test_function_check` fails (55 lines on the component branch; it failed on `main`
  before as well).
- `test_engine_parts_baseline` 8 cases; `test_fuel_02` (a variable cost of -3 is
  accepted): find out whether they fail on `main`.
- Module 14 training checks ran out of time at 15 minutes.
- `backend/market/structure/stages/chain/stages.py:170-171` still calls the old
  window functions, so `rollingWindowAnchor` and `rollingMonthStartDay` have no
  effect in the stages chain.
- `backend/run/run_modes.py:125-145` still refuses constraints in stochastic runs.

## Order

0 merge, then 1a to 1f in parallel (no shared files between groups), then 2, then 3,
then 4 and 5. Each step ends usable: screen, MCP and one check on the smallest model
(1 bus, 1 generator, 1 load, 1 hour): missing value gives the named error; module
not in use gives no error; only required values given runs with neutral defaults.
