# Plan: no values of the tool's own (fixes after the first pass)

Status: 2026-12-30. The first pass (seven sessions) is merged on the branch
`no-shipped-values`, NOT on `main`. It goes to `main` only when the five checks
below pass.

## The rule

Ragnarok is a tool. It holds formulas and empty inputs, not values.

1. A default lives in the project Settings and nowhere else. A module, an MCP tool,
   the MCP client, a preset and a screen read it from Settings; none restates it.
2. Markets, policies, technologies, analyses, builders and importers have no default
   of their own. A value a calculation needs and the user did not give is an error
   that names the input and where to enter it.
3. An input is required only while its module is in use.
4. A value that is not required is not needed: empty means the neutral meaning
   (efficiency 1, lifetime infinite, no limit, 0, off).
5. A wrong choice (an unknown name of a method, a source or a mode) is an error.
   Nothing falls back to another choice silently.
6. No label of trust on a value. A formula states its reference.
7. Training content and examples state their own values.
8. A function no person has confirmed is experimental; with the switch off no path
   starts it.
9. A test that fails is fixed at its cause, also when it failed before the change.

## The function checks (in this order; a model is at most 24 hours)

The tests are function tests: they prove that a function works, not a number.

| # | Check | How |
|---|---|---|
| 1 | The model runs without an optional module | 1 bus, 1 generator, 1 load, 24 hours, module absent: solves, nothing asks for the module's input. Also shown in the code: the core imports and runs with the module's folder not loaded |
| 2 | A required value missing stops with an error | module on, value absent: the message names the input and where to enter it. The same error comes from a dry run, before any solve |
| 3 | An optional value may be absent | module on, required values given, every optional value empty: runs with the neutral meaning or the Settings default |
| 4 | Values given give a proper result | module on, values given: runs and the result is the one the formula gives for that small model |
| 5 | Linked values are handled | a value that one module hands to another (a price, a cost, a rate, a limit, a setting that several modules read) arrives and is used: change it at its source, the reader's result follows |
| 6 | Combined | the modules that can be on together, on together (at most 3 buses, 24 hours): no error, and the errors that only appear in combination (two modules claiming the same input, one module's missing value hidden by another's, an order of application) are each tested |

How much is required follows PyPSA in meaning, not in form: PyPSA requires almost
nothing (a generator needs a name and a bus) and leaves the rest optional with a
neutral default. An input of a module is required only when its calculation cannot
run without it; where a neutral meaning exists it is optional. No table format is
asked for.

One table drives the checks: for every module its switch, its required inputs (and
when), its optional inputs with the neutral meaning. The same table is the required
/ optional table of step 3 below. A module missing from the table fails the check.

What exists after the first pass (checks 2, part of 1 and 4, on 1 hour):
`backend/tests/market/test_market_needs_its_values.py` (25),
`backend/tests/component/test_values_component.py` (34),
`backend/tests/results/analysis/test_stated_inputs.py` (41),
`backend/tests/tools/test_missing_inputs.py` (78),
`backend/tests/run/test_no_own_values.py` (39). Missing: check 3 as a real run for
capacity market, contracts, fuel price and build limits (only their input reading
was checked); check 4 'given changes the result'; check 5 entirely.

Check 6: `backend/tests/interaction/test_function_checks_together.py`, and through the MCP
tools `backend/tests/mcp/test_mcp_together_function_checks.py`. A new combination is one
more row of `PAIRS`.

## Step 1. Fixes (from the reports of all sessions)

### 1a. Bugs the merge leaves (first)

- `backend/component/renewables/siting/weather.py:102` calls `wind_cf` without a
  turbine curve and now raises: pass cut-in, rated, cut-out from the user's input.
- `Ramp.tsx` still describes an empty rate as 'no limit' while the option is on.
- `DEFAULT_RISK_PREFERENCE` (both null): remove now that `RiskTwoStage.tsx` is in.
- `scenario_parity.json`: regenerate after the merge (`elasticTiers`).
- `MarketSimulation.tsx` must require `maxAdder` and `maxWithholdPct`.
- `/api/build/conversion` reads the project's discount rate from Settings (a test
  still passes 0.05 by hand).
- Jest and `tsc` on the merged screen; the MCP catalogue in `docs/bifrost-agent.md`;
  `./build`.

### 1b. Tests that fail (fix at the cause, none left as 'failed before')

| Test | What it shows | Fix |
|---|---|---|
| interaction `test_fuel_02` | a variable O&M of -3 is accepted, the test expects a refusal | the tool does not refuse a negative cost (owner's rule: no refusal by the builder's choice): the test is wrong, change it to expect -3 applied |
| interaction `test_demand_08` | not read yet | read, fix the cause |
| app `test_full_e2e_user_lifecycle` | queue wait of 25 s runs out | cut its model to 24 hours; if it still waits, it is a queue bug |
| run `test_engine_parts_baseline` (8) | the captured notes lack a newer note | the baseline is stale: recapture after checking the new note is right |
| training `test_module_15_scarcity` | 2373 against 2379 hours | find which side changed; the lesson states its values (step 2) |
| training `test_module_18_the_plant_picker`, `_ammonia` | `RAGNAROK_PLANTS` | the lesson states the plant values (step 2) |
| app `test_function_check` | 55 lines on the component branch, failed before as well | give the check its inputs, fix what is a real break |
| training module 12 and 14 checks | full-year solves, ran out of time | cut to 24 hours |
| edited and not re-run | market: 20 files; component: 10 files (376 tests); climate risk: 4 files; contracts card Jest | run once on the merged branch |

### 1c. Values still there

- MCP client `backend/mcp/client.py:44` `DEFAULT_DISCOUNT_RATE = 0.05`: delete; a
  format export reads the project's rate through the server, and stops naming the
  setting when there is no project.
- MCP tool arguments that default to a value; tool descriptions and
  `backend/run/queue/options/reference.py` (l. 480, 483, `essConfig.capitalCostPerMWh`
  'absent = 0', `lifetimeYears` 'absent = 15 years') that quote removed defaults.
- Forge screen: still prefills, and lacks fields for `arimaOrder`, heat / EV / home /
  work profiles, heat months, from and to year.
- CLIMADA worker: 100-year sampling and seed 1789
  (`backend/physical_risk_worker/physical.py:249`) become settings.
- Fixed map centre in `BuildNetworkMap.tsx`, `MapPane.tsx`, `PluginMap.tsx`.
- `adequacyReadout` is on when absent: a switch that is on by itself. Off.
- Numbers left with the reason 'numerical zero / advice text' (run session):
  `_STARVED_BUDGET_FRACTION`, `_BIG`, the day-ahead tolerances 1e-6 / 0.5,
  `MIN_TERM`, Flow `zero_unserved` 1e-6; `_fallback_lifetime` 20 for old projects;
  8760 mirrored from PyPSA `n.nyears`. Owner decides: setting or stays.
- Settings with non-neutral defaults: the list is
  `run-app-model-settings-defaults.md` (46 lines). Allowed by rule 1; shown to the
  owner once.
- Not reached by the search: screen folders `src/app`, `src/component`, `src/file`,
  `src/market`, `src/model`, `src/plugins`, `src/settings` (searched by pattern
  only); backend `market/structure`, `run`, `app`, `file`, `plugins`, `settings`,
  `tools`, `mcp` (numbers scanned only); 106 rows with an unconfirmed line;
  `region_cuts.py`.

### 1d. Silent fallbacks (rule 5)

- Merchant study: `priceSource` defaults to the solved run's prices and an unknown
  name is used as that too (`bidding/hooks.py:60`, `merchant.py:78`): required, and
  an unknown name is an error.
- The same for every other choice with a fallback: `strategy`, `structure`,
  `settlement`, `volumeType`, `referenceMode`, `financialModel`, rating `method`,
  `repayment`, `valueBasis`.
- Existing fallbacks between user inputs (a blank partial-outage length uses the
  unit's repair time; a blank `unused_price` uses the contract price; a missing
  asset lifetime leaves the company out with a note): say in the result what was
  applied; owner decides whether they stay.

### 1e. Experimental switch

- Closed on the branch: `submit_solve`, `submit_scenario(s)`, `export_lp`,
  `rerun_queue_item`, saved options; `POST /api/queue` with its dry run, chain, Flow
  solves, LP export and the worker, so queue items from before the change too
  (owner, 2026-12-30: the switch cannot be bypassed).
- Open: `run_plugin_*` tools; a registered sheet that already holds data does not
  block a run.

## Step 2. Training and examples state their own values

| Module | Value it relied on |
|---|---|
| 1, 6 | text says a year is 8760 h; a '1 year' axis is 8784 h in a leap year |
| 12 | forced outage rate 5 %, repair time 48 h ('leave at their defaults'), ELCC the same |
| 13 | built-in heat and EV day shapes, heat months, from / to year (result 220.4 MW) |
| 15 | storage quantiles 0.25 / 0.75 |
| 16 step 2 | prefilled 2030 and 2040 rows (weight 1, years 5 and 10), 'Add period' giving 2050 |
| 17 | storage 4 h, round trip 0.9 |
| 18 | P2X technology values (alkaline electrolyser, tank, water price) |
| 19 | plant technology values (CCGT, gas price 28.4158, H2 price 100) |
| 2, 5, 8, 11, 14 | mention these tools: run each lesson, fix what stops |

Examples: `docs/market-exchange/two_regions.json` (market words missing),
`training_m18`, `training_m19` (old plant spec), `training_m7`, `company_view`
(asset lifetimes). Every lesson's check runs once, on at most 24 hours.

## Step 3. Required and optional, shown

- The table of the five checks is the source: error messages, the screen and MCP
  `describe` read it (`backend/app/required_inputs/inputs.py` `INPUTS` is the start;
  the other parts wrote their messages by hand).
- Screen: a mark on required fields, a red outline while empty, a count on the menu
  and tab; an optional field shows its neutral meaning in grey.
- Before a run: one list of every required input that is empty, each a link to its
  field (stage 1 of `docs/plan-confirm.md`).

## Step 4. Formulas state their reference

- Project finance: 14 of 36 have none: `default_rate`, `fixed_point`,
  `equity_return`, `certificate_income`, `ppa_price`, `avoided_rec`,
  `line_widening`, `public_connection`, `carbon_cost`, `present_value`,
  `policy_loan_cost`, `tariff_deficit`, `refund`, `debt_limit`. A reference is found
  and read, never invented; Ragnarok's own formula says so in one line.
- No registry at all: market settlement, reliability, climate risk, P2X levelised
  cost, Flow.

## Step 5. Other open bugs

- Flow evaluate step never runs on real results (`backend/run/flow/engine.py:706-716`).
- An unknown merchant `priceSource`: see 1d.
- `backend/market/structure/stages/chain/stages.py:170-171`: `rollingWindowAnchor`
  and `rollingMonthStartDay` have no effect in the stages chain.
- `backend/run/run_modes.py:125-145` still refuses constraints in stochastic runs.

## Last check before `main`: two real projects

Asked by the owner. The 2025 SMP and CON projects of the OEP work are run as they
are, on a copy and on a check server with its own data folder (never the owner's
server or data): no error, and the results equal the stored results of the earlier
run (objective, dispatch by carrier, prices; `np.testing.assert_allclose` with an
explicit `rtol`). A difference is explained by name (which removed default the
project relied on), never tuned away. This is the one check that runs a full year.

## Order

1a and 1b first (the branch must run), then the five checks written from one table,
then 1c to 1e, step 2, the five checks again, the two real projects, and only then `main`. Steps 3, 4 and 5
after that.
