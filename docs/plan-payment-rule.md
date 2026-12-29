# Plan: payment rules the user writes

Status: **designed, not started** (2026-12-29). Nothing here is built.

A payment rule is a formula, written by the user, that says who pays whom, for what, and how much. It runs after the
physical delivery of a day is known and only moves money. This document checks an earlier study of the question against
the code (part 1), gives the design (part 2), and proves it with examples, tests and steps (part 3).

Every statement about today's code is marked **[read]** (the code was read) or **[inferred]** (follows from what was
read, was not run). Nothing was run. Every number in an example is invented and marked so.

Contents:
[Short answer](#short-answer) ·
[1 What the code does today](#1-what-the-code-does-today) ·
[2 Design](#2-design) ·
[3 Examples, tests, steps, open decisions](#3-examples-tests-steps-open-decisions)

## Short answer

- It is possible, without solving again, for every payment that depends only on what was delivered, on prices and on
  what was paid before.
- Structured fields say who, whom, for which plants and when. A small expression language of Ragnarok's own says how much. It does not need Mago.
- One function works out the amount. The ledger calls it with the simulated hours, project finance with the hours of its forecast.
- The hard part is finance, not the ledger. Finance reduces its hourly forecast to **one price per year**, so a rule that
  looks at the price of an hour cannot be valued until those hours are kept.
- The five contract kinds stay as code beside the rules. Three of them also decide *which energy* the market settles, which a money rule cannot do.

## 1. What the code does today

### 1.1 How a ledger line is made

**[read]** `backend/market/market/companies/market_ledger/book.py`, `Book.pay(payer, receiver, reason, subject, amount, quantity, unit)`.

| Field | Meaning |
|---|---|
| `time` | the first date of the step, the month or year of a period, or the year at the end of a year |
| `payer`, `receiver` | actors, or `outside` |
| `reason` | free text, for example `energy`, `ppa`, `cfd`, `capacity`, `certificates` |
| `subject` | plant, demand, contract or loan |
| `amount` | currency, 0 or more |
| `quantity`, `unit` | what the amount is based on |

- `pay` adds up lines with the same payer, receiver, reason and subject and multiplies by the days that the day stands for (`step.weight`).
  A negative amount turns payer and receiver round. `rows()` drops lines of amount 0.
- There is no line per hour, and no column that names the rule behind a line.
- `accounts_after` in the same file moves the cash of both sides.
- `reason` is not checked against a list, so a new reason needs no change of the table. Two places give some reasons a meaning:
  `market_clock/seen.py` `record_day` counts `fuel`, `commitment` and the carbon reasons as cost and every other reason as income,
  and tariffs and refunds read reasons by name (`contracts/tariff_rules.py`, `contracts/refund_rules.py`).

### 1.2 Order of a day and of a year

**[read]** `market_clock/runner.py` `_carry_out_day` runs the dispatch first, then the ledger. The ledger never solves.

| Step of a day (`market_ledger/daily.py` `settle`) | What it does |
|---|---|
| 1 | periods of ppas that ended are charged |
| 2 | on-site ppas, then ppa, reduction, tariff, cfd, capacity |
| 3 | today's energy enters the ppa periods |
| 4 | market energy, grid limits, fuel, commitment, carbon |
| 5 | certificates, obligations, moved demand |
| 6 | accounts and balances |
| 7 | refunds, and the sums of the year by payer, receiver and reason (`market_ledger/__init__.py` `_refund`; only where a tariff rule or a refund exists) |

| Step of the end of a year (`market_ledger/yearly.py` `close`, then `__init__.py` `_follow_up`) |
|---|
| fixed and building costs, retirements, grid, loans |
| without a daily stage it ends here: nothing about earnings is known |
| interest on debt; open ppa periods, obligations and carbon are closed |
| `_follow_up`: grid fees, capacity charges, refunds, tariffs of the next year |

**Where a new rule can run.** In `market_ledger.run`: on a day after `daily.settle` and before `_refund`; at the end of a year after
`yearly.close` and before `_follow_up`. Dispatch, prices and every built-in payment are then known, and the lines still
reach refunds and tariffs that follow cost, because `money_after` takes the whole ledger. Physical delivery of the *same* day cannot change.

**What it can still change later [read / inferred].** A line whose subject is a plant enters the plant's income in `seen` (`record_day`), so a company
rule that looks at past income sees it. A tariff that follows cost can count it. So behaviour of later days or years may change, as with any other payment.

Three more callers matter:

- **Optimised days**: `market_optimise/st.py` `settle` calls the same ledger day by day. A rule works there too. The offer columns are absent there.
- **Offer game**: `market_game/day.py` values an outcome by the net payments of the day. A rule settled by hour or day counts, one settled by month or year
  does not. The rule is evaluated for every combination of offers tried.
- **Years whose days are not run**: `market_ledger/stand_in.py` copies the lines of a simulated year by month, but works out periods and refunds again. A rule with a period,
  a limit or a carried value needs the second way.

### 1.3 The rule documents of the companies

**[read]** Sheet `RAGNAROK_SimRuleDocuments`: `rule`, `document` (JSON text). `RAGNAROK_SimRules` says which actor uses which rule for which decision, and
`RAGNAROK_SimRuleValues` holds their values.

| Question | Answer |
|---|---|
| Where are they parsed, checked and evaluated? | Not in Ragnarok. `market_clock/pack.py` hands them to the power pack: `market_rules` checks and lists, `decide` evaluates |
| Where is the format defined? | Outside this repository. The table definition points to a document of the pack |
| What can they express? | From one test (`backend/tests/market/structure/test_market_pack.py`, `test_a_rule_of_the_user_runs`) and the text of the rules shipped with the pack installed on this machine: named lines (`let`), arithmetic, comparisons, `IF THEN ELSE`, `MIN`, `MAX`, sums and lookups over a set. A present value function was not found in the shipped rules; the language of the engine itself was not searched to the end |
| What do they answer? | Decisions: a build, an outage, an offer, a price asked. There is no decision "a payment" |
| How does a user write one? | By editing the sheet. `set_company_rule` chooses a rule by name and does not write a document. No editor was found on the screen |
| What if the pack is not installed or switched off (`mago_gate.py`, off by default)? | The list is empty with a reason. A run in which a company decides by rule stops with a message. Runs with a decision table or with optimised stages still work, and the ledger needs no pack |

### 1.4 How project finance values the same payments

**[read]** `project_finance/inputs.py` `contracts_of` turns contracts into yearly numbers; `project.py` puts prices and energy into a path; `cashflow.py` `cash_flow` works out the revenue.

| Payment | In the ledger | In finance |
|---|---|---|
| ppa without optional terms | the use that matched in each hour | contract price for the project's energy up to the quantity, whatever the buyer uses |
| ppa with optional terms | `contract_terms.charge` | the **same** `contract_terms.charge`, on a typical year (`coverage.py`) |
| cfd | hour by hour, contract price less market price | contract price for the covered share of a year |
| capacity | price for what was **available** | price for the **full size** (`Terms.capacity_income`) |
| certificates | certificate price × weight on energy without a contract | the same product, added to the yearly price; obligations in `certificate_income.py` |
| cost to the state | the lines | a third calculation in `policy_choice/outlay.py`, and a fourth for who pays in `project_finance/payers.py` |

So finance and the ledger share the period terms of ppas, the reach of a policy (`backend/market/policy/support/policy_reach.py`) and the terms of carbon. Everything else is written twice or more.

**The price forecast.** `project_finance/outlook.py` `look` reads simulated hours of past years, or hours worked out ahead for the start-up year
(`market_price_outlook`), or a stated yearly price (`RAGNAROK_SimOutlookValues`). In the first two cases it walks through every hour, then keeps only one
energy-weighted price, one share sold and one share curtailed. That price is held for the life of the project and grows with inflation. With `stated` no hours exist at all.

### 1.5 The earlier study, checked

| Claim | Finding |
|---|---|
| A money-only payment after delivery needs no new solve | Correct |
| Contract kinds are a closed list in the code | Correct: `KINDS` in `market_ledger/contracts.py` |
| ppa and tariff are money-only settlement | **Wrong.** A ppa and a tariff take energy out of what the market settles (`open_mw`), an on-site ppa is taken out before the dispatch, and a reduction *is* a physical delivery. Only cfd and capacity are close to pure money, and a cfd also decides which energy still earns certificates |
| Company rules are already written by the user | **Only half true.** The text is stored here, but its format and its evaluation are in the pack. Without it nothing can be written, checked or run |
| They have IF/THEN/ELSE, MIN/MAX, sums, present value | The others yes, by the shipped rules. Present value not confirmed |
| The constraint language is flat and linear | Correct (`backend/market/policy/constraints/constraint_dsl.py`). Its errors with line numbers are worth copying as a pattern |
| The hour price is `smp` from `price.py` | **Incomplete.** With zonal pricing it is `zone` at the bus, and in optimised days it comes from the cost of one more MWh at each bus. A rule must ask for "the price at this plant" and never for `smp` |
| Policy arithmetic is in `cashflow.py`, the ledger and `outlay.py` | **Incomplete.** Also in `inputs.py`, `payers.py` and `certificate_income.py` |
| Price caps and floors would be new | **Incomplete.** `price_cap` and `price_floor` exist in `RAGNAROK_SimMarket`. They limit offers, not the published price |
| Price caps, floors and adders are money-only | **Depends.** As a payment after delivery, yes. As a change of the published price, no: finance, tariffs, offers and what companies see all read that price |
| Finance must evaluate the same rule on its forecast | Correct, and harder than stated: the forecast has hours, but finance drops them |
| (not in the study) | Finance and ledger already disagree on capacity contracts: a plant that is available 90% of the time is valued at 100% and paid 90%. A capacity contract in currency/MWh is settled by the ledger and refused by finance |

## 2. Design

### 2.1 What a payment rule is

One row of a new sheet `RAGNAROK_SimPaymentRules`:

| Column | Need | Meaning |
|---|---|---|
| `rule` | yes | Name |
| `for_each` | yes | What gets a line of its own: `plant`, `use` (a demand at a site), `contract`, `actor`, `once` |
| `applies_to`, `region`, `leave_out` | yes, no, no | Which of them, read exactly as in `RAGNAROK_SimPolicies` (plant, project, actor, type, carrier, `all`) |
| `payer`, `receiver` | yes | An actor, `outside`, or `owner` (whoever owns the plant or the use) |
| `period` | yes | When it is worked out: `hour`, `day`, `month`, `year`. Hours and days are booked with their day; a month on the first simulated day after it and a year at its close, as the periods of ppas are today |
| `formula` | yes | The text of [2.2](#22-the-language). Its last line gives `amount`, in currency |
| `quantity`, `quantity_unit` | no | A name of the formula to show as the quantity of the line |
| `reason` | no | Reason in the ledger. Blank = the name of the rule |
| `most`, `least` | no | Limits (currency) of what the rule pays over `limit_period` |
| `limit_period` | with a limit | `day`, `month`, `year`, `whole` (the whole run) |
| `limit_over` | with a limit | `each` (every line has its own limit) or `together` |
| `limit_part` | with a limit | A period that is only partly simulated: `full` limit, or `by_hours` (the share of its hours) |
| `from_year`, `to_year` | no | First and last year |
| `policy` | no | Policy set in which it holds. Blank = every one |
| `finance` | no | How a project counts it: `no`, `as_market`, `as_contract` ([2.4](#24-one-evaluation-for-the-ledger-and-for-finance)). Blank = not counted, and said |
| `active`, `source`, `note` | no | As in the other sheets |

and a second sheet `RAGNAROK_SimPaymentValues` for the numbers: `rule`, `name`, `applies_to`, `value`, `unit`, `terms` (`real` / `nominal`, checked as in contracts), `from_year`, `to_year`, `source`.
Numbers stay outside the formula, so a rate can change by year or by carrier and the formula stays. Ragnarok supplies no value; a missing one is a problem in the check.

How the parts of a payment map to this:

| Part | Where |
|---|---|
| energy, availability, capacity, a share, a fixed amount | the names used in `formula` |
| condition, such as a price below zero | `if(...)` in `formula` |
| limit over a period | `most`, `least` |
| something carried to the next period | `before(name)` in `formula`, with its first value in `RAGNAROK_SimPaymentValues` |
| reason name | `reason` |

**The limit.** With the amounts $a_1, a_2, \dots$ of a rule in a limit period, each with the days its day stands for:

$$ C_k = \sum_{j \le k} a_j, \qquad P_k = \min(\max(C_k, L), U), \qquad pay_k = P_k - P_{k-1}, \quad P_0 = 0 $$

ASCII: `C[k] = sum(a[1..k]);  P[k] = min(max(C[k], least), most);  pay[k] = P[k] - P[k-1]`

$C$: due so far, $P$: paid so far, $L$: `least`, $U$: `most` (all in currency). A blank limit is left out. The total is always the limited sum of what was due, in whatever
order the days come and however many days one of them stands for. $L$ is applied only when the limit period closes (until then $P_k = \min(C_k, U)$), so nobody is paid a guaranteed
minimum before it is known to be missing. With `together`, $C$ and $P$ are of all lines, and the payment is divided over the lines in proportion to their amounts of the
period; if these have different signs the check asks for `each`.

### 2.2 The language

Three ways were compared.

| | A: the pack's rule documents | B: a small language of Ragnarok | C: fields only |
|---|---|---|---|
| Hours, plant, conditions, MIN/MAX | yes | yes | only the forms foreseen |
| Sum over a period, reading a state | no time index was seen in the rules read; a decision is asked at one moment | yes, `sum(...)` and `before(...)` | limits only |
| Works without Mago | **no** | yes | yes |
| Safety | depends on another program | a fixed list of functions; no Python is run | nothing to run |
| Errors with line and column | those of the pack | ours | not needed |
| Units | not Ragnarok's to check | checked before a run | by column |
| Speed for every day | a call to another program for each day and offer combination | array arithmetic on the hours of a day | the same |
| Work to build | small, plus a change in another repository | medium | small, but each new idea needs new code |

**Pick: C with B inside.** Fields for who, whom, which and when, because these need lists, checks and help on the screen. B for the amount, because that is where a fixed list of kinds
always runs out. A is refused for one reason that no work here can remove: the ledger must run without Mago. The word order follows ordinary spreadsheet formulas, so nobody has to learn the pack's format for a payment.

**The text.** One assignment on each line, read from top to bottom. `#` begins a remark. The last line sets `amount`.

```text
gap     = max(strike - price, 0)       # currency/MWh, every hour
premium = min(gap, most_premium)
amount  = premium * energy             # currency
```

| Element | Allowed |
|---|---|
| Values | numbers without a unit; names of [2.3](#23-what-a-rule-can-read); names of `RAGNAROK_SimPaymentValues`; names set above |
| Arithmetic | `+ - * / ^`, brackets |
| Comparison | `< <= > >= = <>`, `and`, `or`, `not` |
| Every hour | `min(a, b, ...)`, `max(a, b, ...)`, `abs(a)`, `if(test, then, else)` |
| Over the period | `sum(x)`, `lowest(x)`, `highest(x)`, `mean(x)` (by hours), `mean(x, by)` (by a quantity) |
| State | `before(name)`: the value that `name` had at the end of the period before |
| Ledger | `got("reason")`, `paid("reason")` |

There are no loops, no attributes, no imports, no calls of anything else and no text except a reason inside `got` and `paid`. The parser is hand-written, like that of the constraint language, and
builds a tree of these elements only. `eval` is never used.

**Checks when the text is read**, before any number is known:

1. *Hourly or single.* Every line is known to be a value per hour or one value for the period. With `period = hour` the amount may be per hour and the ledger books the sum of a day.
   With another period it must be single: `line 3, column 11: amount has a value for every hour, and the rule is paid by month. Put it in sum(...)`.
2. *Units.* Every name has a unit made of currency, MW, h, t and year (MWh is MW × h). Adding or comparing different units is an error; multiplying combines them;
   `amount` must be currency: `line 1, column 14: currency/MWh and MWh cannot be added`. The number 0 fits every unit. An unknown unit is refused and not guessed.
3. *Sums can be kept day by day.* What stands inside `sum`, `lowest`, `highest` and `mean` uses only hourly names and values, no other sum and no `before`. A month is then kept as a few numbers, never as 744 hours.
4. *Order.* A rule that reads the reason of another rule runs after it. A circle is an error that names the rules in it.

**While running**, a division by zero or a missing value stops the run with rule, line, plant and hour. It is never read as 0. `if` works out only the branch that is needed, so `if(x > 0, y / x, 0)` is safe.

**Speed [inferred].** A text is parsed once per run. An evaluation is a few array operations for each plant and day. The offer game multiplies that by the combinations tried, so step 1 of the build measures it there.

### 2.3 What a rule can read

| Name | Unit | Per | Ledger | Finance |
|---|---|---|---|---|
| `price` | currency/MWh | hour | market price at the bus, uniform or zonal | hours of the outlook |
| `energy` | MWh | hour | delivered (`dispatch.mw` × hours, not below 0) | available in the hour, if sold, less the curtailed share |
| `market_energy` | MWh | hour | accepted before grid limits (`market_mw`) | the same, before the curtailed share |
| `open_energy` | MWh | hour | delivered and under no contract | from the covered share |
| `available` | MWh | hour | `available_mw` × hours | availability of the project |
| `used` | MWh | hour | use of a demand (`for_each` = `use`) | - |
| `matched` | MWh | hour | energy a contract covers (`for_each` = `contract`) | from the covered share; exact with optional terms |
| `offer`, `cost` | currency/MWh | hour | `offer_price`, `cost` | -, variable cost |
| `co2` | t | hour | emissions, where the dispatch has them | from the emission factor, where stated |
| `hours` | h | hour | length of the snapshot | same |
| `size` | MW | single | size of the plant | size of the project |
| `hour`, `weekday`, `month`, `year` | - | hour | calendar | calendar of the outlook, moved to the year valued |
| `hours_in_year` | h/year | single | 8760 or 8784 | same |
| `contract_price`, `contract_quantity` | of the contract | single | the contract, or the bid it was selected at | same |
| `got("r")`, `paid("r")` | currency | single | what the receiver / payer of this rule got / paid under reason `r` for the same subject in the period | only reasons that finance itself works out |

A name that is not available where it is asked for is a problem with a reason, for example `offer` with optimised days, or `price` in finance with a stated outlook. The list is one table in the code. The check, the screen, the MCP answer and the help text all read it.

### 2.4 One evaluation for the ledger and for finance

```text
evaluate(rule, hours, singles, state) -> amount before limits, quantity, new state
limit(rule, amounts, state)           -> payment, new state
```

Both are pure: no tables, no files, no clock. `hours` are the arrays of the names above with a weight (days stood for).

| | Ledger | Finance |
|---|---|---|
| `hours` from | `dispatch`, `prices` and what the contract kinds matched | the hours that `outlook.look` already walks through |
| called | every simulated day, and when a period closes | for every operating year of a candidate, at its size |
| prices in a later year | as simulated | the hours of the outlook grown with inflation, as the yearly price is today |
| values | of the year (`from_year`, `to_year`) | of each operating year |
| result | lines of the ledger | income per MW by operating year, beside `capacity_income` in `cashflow.py` |

**What finance needs first.** `Expected` keeps its hours: price, energy sold and days stood for, for each year looked at. The one yearly price stays as it is, so results without rules do not change.
When the outlook looks at several years, the rule is worked out for each and the mean is taken, as for the price.

**When there are no hours** (outlook `stated`):

- a rule that reads neither `price` nor the calendar, and in which the hourly names appear only multiplied by single values, is exact with yearly energy, so it is worked out;
- any other is **not counted**, with the text `rule X reads the price of each hour, and the outlook of project P states one price for a year`. It is not approximated with the mean price: a condition such as `price < 0` would then always be false.

**How a project counts it** (`finance`):

- `as_market`: in the cash flow; in the risk of the loan, on the side of uncontracted income;
- `as_contract`: in the cash flow; on the contracted side;
- `no`: the ledger pays it and the project does not expect it.

There is no starting value, because lenders differ on this. Blank means not counted, and the check, the finance table and the results say so for each project the rule reaches.

**The needed price.** `needed_price` searches for the market price at which a project just pays. A rule that reads the price would change along the way, and could make more than one answer true. So its income is held at the forecast
and the answer is labelled "with the payments of X at the expected price". The equity value at the expected price needs no such reservation.

**What finance does not count**: rules with `for_each` = `actor` or `once` belong to no single project. The answer names them.

**Until finance reads rules** (steps 1 to 3 of the build), the check before a run says for every rule that reaches a project: "paid in the ledger, not expected by project finance: a company does not build because of it".
The same text stands in the notes of `project_finance` and on the rule's card.

`policy_choice/outlay.py` compares what policies cost. Until it calls the same function, it names the rules of the policy it leaves out.

### 2.5 The present payments written as rules

Written out to test the language, not to replace the code. Names not in 2.3 are values of `RAGNAROK_SimPaymentValues`.

**The five contract kinds**

```text
# tariff: for_each use, payer owner, period hour
amount = rate * used

# ppa: for_each contract, period hour. The energy it takes from the market is NOT in the rule
amount = contract_price * matched

# ppa with take-or-pay and carry-over: period month, first value of credit stated
offered = sum(open_offered)
taken   = sum(matched)
least   = min(share * min(offered, sum(stated_mw * hours)), offered)
unused  = max(least - taken, 0)
makeup  = min(before(credit), max(taken - least, 0))
credit  = before(credit) + unused - makeup
amount  = contract_price * (taken + unused - makeup)

# cfd on output: for_each plant, period hour
amount = (strike - price) * energy

# cfd on a fixed quantity
amount = (strike - price) * fixed_mw * hours

# capacity per MWh available, then per MW and year
amount = rate * min(available, most_mw * hours)
amount = yearly_rate * min(available, most_mw * hours) / hours_in_year

# reduction that was called: for_each plant, on the reductions
amount = rate * energy
```

**Running policy payments**

```text
# certificates at a stated price: payer rec_payer, period hour
amount = certificate_price * weight * max(open_energy - cfd_energy, 0)

# carbon price on emissions: payer owner, period hour
amount = carbon_price * co2

# carbon with a benchmark allocation: period year (the code books it day by day)
amount = carbon_price * max(sum(co2) - benchmark * sum(energy), 0)

# grid support, a fixed amount a year
amount = yearly_amount
```

What this shows:

| Payment | As a rule? | Why |
|---|---|---|
| cfd, capacity | the money, yes | the cfd also marks energy that then earns no certificates, and selected bids give each plant its own price |
| ppa, tariff | the bill only | they decide which energy the market still settles, which users are served first and what counts towards a yearly quantity. The take-or-pay text also needs names (`open_offered`) that only the allocation knows |
| reduction | the bill only | the reduction is dispatched |
| certificates at a price | nearly | needs energy under a cfd as a name (`cfd_energy`) |
| carbon | price: yes. With free allowances: simplified above | the code also returns unused allowances, prorates a part year and splits a floor price |
| renewable obligation | no | certificates are cleared between all actors at the end of a year |
| investment subsidy, interest support, guarantee | no | they are in the loan and the investment of a project, not in daily delivery |

**Pick: they stay as code beside the rules.** No kind is removed and no existing payment is turned into a rule. Later, and only as an internal step with a test of equal results, cfd and capacity can call the same `evaluate`. That
would remove the difference between ledger and finance for them, and it would then change finance results of existing projects with capacity contracts. That is why it is an open decision and not part of this plan.

**Existing projects.** Nothing changes: no name of a sheet, column, MCP tool or saved key. A project without the two new sheets gives the same ledger, line by line. That is a test ([3.2](#32-tests)).

**Paying twice.** A cfd and a rule that does the same are both paid. This is not blocked. The check says: "plant P has contract C (cfd) and rule X; both are paid".

### 2.6 Storage, MCP and screen

**Storage.** The two sheets are ordinary sheets of the model in `project.db`, so opening, saving, the log and Excel export need nothing new **[inferred]** from how `RAGNAROK_SimContracts` is held. A run keeps a copy of its inputs, so an old run keeps its rule.
During a run one new state table, `state_payment_rules`, belongs to `market_ledger`:

| Column | Meaning |
|---|---|
| `rule`, `subject`, `period`, `name` | key. `name` is a sum of the formula, a carried value, `due` or `paid` |
| `value`, `unit` | the number |
| `charged` | as in `state_contract_periods`: the row stays until the year closes, for a year this one stands for |

It joins the tables that `stand_in.py` keeps (`KEPT`). For a year whose days are not run, rules settled by hour or day without a limit are copied with the days; all others are worked out again from the sums, with the values of that year.
If a value of a copied rule changes between the two years, the note that contracts already give for this case names the rule too.

Code: one folder `backend/market/market/contracts/payment_rules/` (language, evaluation, sheets, check, routes). The ledger and finance reach it through the hook table. Without the folder there are no rules and the ledger runs as today.

**MCP** (each route with its tool, and an entry in `experimental.json`, because the actor market is experimental):

| Tool | Does |
|---|---|
| `list_payment_rules` | rules, values, problems, and the names and functions that can be used, with units |
| `set_payment_rule` | adds or changes one rule with its values; a preview of the change first, as for contracts |
| `remove_payment_rule` | removes it with its values |
| `check_payment_rule` | reads a text without saving: units, hourly or single, errors with line and column |
| `preview_payment_rule` | works a rule out on one day and answers hour by hour |

`check_market_inputs`, `get_market_ledger` and `get_market_statement` need no new arguments: a rule is a reason there.

**Screen.** A card "Payment rules" in *Contracts of the actor market*, below contracts and tariffs, and a link to it from *Policies of the actor market*.

- Left: the list of rules with payer, receiver, period, and a mark for "not counted in finance".
- Right: the fields as lists; the formula in a text field; below it the values as a small table that gets a row for each name the text uses and nobody has stated.
- While writing: under each line its unit and whether it is hourly or single, or the error at its column. Beside it the names that can be used; a click inserts one.
- "Try on a day": the user chooses a day of a stored run, or a trial day (the trial dispatch that writes nothing). A table shows each hour with every line of the formula, then the amount, the limit and the ledger line that would be written. For a rule by month or year it shows what the day adds
  to each sum, and the user can choose a whole month of a stored run. Nothing is saved.

### 2.7 Checks before a run, and results

`check_market_inputs` gets these problems (the run would stop) and notes:

| Problem | Note |
|---|---|
| text cannot be read; units do not fit; `amount` missing | reaches no plant in any year of the run |
| a name has no value in some year of the rule | not counted by finance, with the reason |
| payer or receiver is no actor | the same plant has a contract or policy that pays on the same energy |
| limit without `limit_period`, `limit_over` or `limit_part` | a day stands for several and the rule carries a value from day to day |
| `least` above `most` | an outlook without hours |
| circle of rules; `before` without a first value | the run has no simulated days, so no rule is settled |
| `reason` is a word the code uses itself (for example `fuel` would count as a cost of the plant) | payer and receiver are the same actor for some plant: nothing is booked for it |

Results:

- **Ledger**: one line for each payer, receiver, rule and subject, with the quantity the user chose. The subject is the plant when `for_each` is `plant`, so its income holds the payment.
- **Statement of an actor**: a line for each reason, as today **[read]** `statement.py`.
- **New table "Payment rules" of a run**: rule × year: due, paid, cut by the limit, quantity, number of plants; opened, the lines by actor. It comes from the ledger and the state, and adds no second calculation. The sum of a rule over all actors is 0.
- **Finance**: income by operating year for each rule, and the rules not counted, with the reason.

### 2.8 The other layers

| Layer | Same mechanism? | What is needed |
|---|---|---|
| Cap, floor or adder **as a payment** ("users get back what they paid above X", "sellers pay back income above X") | **yes, with this plan** | a rule with `for_each` = `use` or `plant`: `amount = max(price - x, 0) * energy` |
| Cap, floor or adder **on the published price** | the language yes, the place no | the formula runs between dispatch and ledger and writes the price that everyone reads, in simulated and optimised days, in the price outlook, and in the offer game. The price before the change must be kept beside it. Existing `price_cap` / `price_floor` on offers stay |
| A rule that changes offers (a payment per MWh makes a plant offer lower) | no | the offer is made before the dispatch by a company rule or by cost. The rule here does not change it, and the card says so |
| **Yearly tariff step** | the language yes, the rest later | today `supply_tariff.py` spreads what is missing over years, by groups, with a greatest change. The sum of the year is available as `got` and `paid`, and the carried deficit as `before`. New are an output that is a *price of next year* and not a payment, and groups solved together. It is a separate kind of rule with the same text |
| Payment by many (a levy on all users) | partly | `for_each` = `use` with a stated rate works. A rate that recovers a sum exactly is a tariff or refund rule and exists there |

## 3. Examples, tests, steps, open decisions

### 3.1 Three examples by hand

All numbers are **invented**, chosen to be easy to follow. Snapshots are one hour.

**A. Premium over the market price, with a cap for each MWh**

`for_each` plant, payer `outside`, receiver `owner`, period `hour`. Values: `strike` 100, `most_premium` 30 currency/MWh (nominal).

| Hour | price | energy (MWh) | gap | premium | amount |
|---|---:|---:|---:|---:|---:|
| 1 | 90 | 10 | 10 | 10 | 100 |
| 2 | 60 | 20 | 40 | 30 | 600 |
| 3 | 110 | 30 | 0 | 0 | 0 |
| 4 | 80 | 10 | 20 | 20 | 200 |
| Sum | | 70 | | | **900** |

- Ledger: `outside` pays the owner 900 for 70 MWh. If the day stands for 7 days: 6,300 for 490 MWh.
- A cfd at the same price would pay 100 + 800 - 300 + 200 = 800: it has no cap and takes back 300 in hour 3. This is the kind of difference that the fixed list cannot express.
- Finance, for a plant of 40 MW whose outlook is this one day standing for 365: 900 × 365 / 40 = **8,212.50** currency/MW in the first year. With 2% inflation the prices of the second
  year are 91.8, 61.2, 112.2 and 81.6, so the premiums are 8.2, 30, 0 and 18.4 and the day pays 82 + 600 + 0 + 184 = 866: **7,902.25** currency/MW.
- With the mean price alone, (900 + 1,200 + 3,300 + 800) / 70 = 88.57, the premium would be 11.43 and the day 800, not 900. This is why finance needs the hours.

**B. A payment that stops when the price is negative**

Period `hour`. Value: `rate` 40 currency/MWh.

```text
paid_energy = if(price < 0, 0, energy)
amount      = rate * paid_energy
```

| Hour | price | energy (MWh) | paid_energy | amount |
|---|---:|---:|---:|---:|
| 1 | 20 | 50 | 50 | 2,000 |
| 2 | -5 | 50 | 0 | 0 |
| 3 | 0 | 50 | 50 | 2,000 |
| 4 | -10 | 50 | 0 | 0 |
| Sum | | 200 | 100 | **4,000** |

- Ledger: 4,000 for 100 MWh (`quantity` = `paid_energy`). The market pays 1,000 - 250 + 0 - 500 = 250 beside it. Hour 3 is paid, because 0 is not below 0; `<=` would change that, and the user writes which.
- Finance with a stated yearly price: not counted, with the reason of 2.4.
- The plant still delivers in hours 2 and 4. The rule does not switch it off.

**C. An availability payment with a yearly limit**

A plant of 100 MW, available 90% of every hour. Period `day`. Value: `rate` 3 currency/MWh available. `most` 2,000,000 currency, `limit_period` `year`, `limit_over` `each`.

```text
amount = rate * sum(available)
```

- A day: 100 × 0.9 × 24 = 2,160 MWh, due 6,480.
- A year of 365 simulated days: due 2,365,200, paid **2,000,000**. After 308 days 1,995,840 is paid; day 309 pays 4,160; later days pay nothing.
- The same year with four days standing for 91, 91, 91 and 92 days: due 589,680 three times and 596,160. Paid 589,680, 589,680, 589,680 and 230,960, together **2,000,000**. The result does not depend on the choice of days.
- Only 28 days simulated, each standing for itself (672 of 8,760 hours): due 181,440. With `limit_part` = `full` it is paid whole. With `by_hours` the limit is 2,000,000 × 672 / 8,760 = 153,424.66, and that is paid.
- Finance: 2,000,000 / 100 = 20,000 currency/MW/year, and 23,652 without the limit. The limit is an amount for the plant, so the income for one MW depends on the size, and it is worked out at the size the project would have.

### 3.2 Tests

At most three buses and a week, on models made for the test, as elsewhere in the market tests.

| Test | Proves |
|---|---|
| Examples A, B, C against the numbers above | the evaluation |
| C with 365 days, with four weighted days and with the days in another order | the limit does not depend on the choice of days |
| Every error of 2.2, with its line and column | the messages |
| Texts with `__import__`, attributes, unknown functions, very deep brackets | nothing but the listed elements is accepted, and bad text gives an error, not a crash |
| Units of every name against the table; a wrong pair for each operator | unit check |
| Every ledger still sums to 0, and cash moves by the same amounts | bookkeeping |
| A project without the sheets: ledger, accounts and finance equal to a captured baseline | existing projects do not change |
| Dispatch and prices of a day with and without a rule are equal | physical delivery is not touched |
| cfd and capacity as rules against the built-in lines, on the same day | the names mean what the ledger means |
| **The same hours given to the ledger and to finance give the same amount** (one year, no inflation, availability 1 and below 1) | one evaluation |
| Outlook `stated`: B is not counted and says why; a fixed rate on energy is counted exactly | no silent stand-in |
| Stop and continue in the middle of a month; a year that stands for another | the state |
| Zonal prices, optimised days, the offer game | the three other callers |
| The whole set with the pack absent | no dependence on Mago |
| Module map, MCP coverage and catalogue, experimental list | the guards of the repository |

### 3.3 Steps, in order

| Step | Work | Usable after it |
|---|---|---|
| 1 | Language, units, evaluation, `check_payment_rule`; speed measured in the offer game | a text can be checked by MCP, nothing is paid |
| 2 | Sheets, checks before a run, ledger for `hour` and `day` without limits, MCP tools, the card with "Try on a day" on a stored run | A and B are paid in a run. Finance says "not expected" |
| 3 | `month`, `year`, limits, `before`, state, years that stand for others, results table | C and carried values |
| 4 | Finance: hours kept in `Expected`, income by operating year, `finance` column, needed price with its label | companies build because of a rule |
| 5 | `policy_choice/outlay.py` and `payers.py` read rules | policies with rules can be compared by cost |
| 6 | Optional: cfd and capacity call the same evaluation; published price and tariff step as separate plans | one calculation less twice |

Each step can be merged alone. Steps 2 and 3 are honest without 4 only because the screen says what finance leaves out; that text is part of step 2 and not a later addition.
Step 4 touches `outlook.py`, `project.py` and `cashflow.py`. Other planned work on project finance touches the same files, so the two go one after the other.

### 3.4 Open decisions of the user

| | Question | Options | Pick |
|---|---|---|---|
| 1 | How is the amount written? | (a) fields with a small language of Ragnarok; (b) the rule documents of the pack; (c) fields only | (a): it runs without Mago |
| 2 | Is it released before finance reads it? | (a) yes, with the warning everywhere; (b) only together with step 4 | (a): past years, fixed fleets and bill studies do not need finance |
| 3 | How does a lender see the income of a rule? | (a) the user says it for each rule; blank = not counted; (b) always as market income; (c) always as a contract | (a) |
| 4 | A rule needs hours and the outlook states one price | (a) not counted, with the reason; (b) the run stops; (c) worked out with the mean price | (a). (c) is wrong for every condition on a price |
| 5 | A limit in a period that is only partly simulated | (a) the user chooses for each rule; (b) always the full limit; (c) always by hours | (a) |
| 6 | Do cfd and capacity move to the same evaluation later? | (a) leave them; (b) move them, with equal ledger results | (b) after step 4, because it removes a difference |
| 7 | A capacity contract is valued at full size and paid for what is available. Which is right? | (a) finance follows the ledger; (b) the ledger follows finance; (c) a column says it | (a), as a fix of its own. It changes results of existing projects |
| 8 | Should a change of the published price be planned next? | (a) yes, as a plan of its own; (b) no, a payment is enough | (b) until somebody needs it |

Not proposed for the first version, and easy to add as one more function when needed: "stop only after so many hours in a row below zero". It needs hours of the day before, which a day of a sample does not have.

## Sources

Only code and documents of this repository, and the text of the rule files of the installed power pack, read to check what such a rule can express. Nothing was copied from there. Not checked: the whole language of the engine behind the pack, any running time, and the behaviour on a real project.
