# Plan: the finance loop, year by year

Status: **designed, not started** (2026-12-29). Nothing here is built. The questions in section 3.6 are the user's.

The loop:

```text
policy -> income and debt of the buyer -> its borrowing rate, and the risk that it does not pay
       -> cost of capital (WACC) of a project that sells to it -> what investors build
       -> generation mix -> purchase cost and grid investment of the buyer -> back to its accounts
```

Decided by the user: the loop runs year by year. Each year is solved on its own. What year y finds feeds the inputs of year y+1.
It is never one linked multi-year optimisation.

Words used here: the **buyer** is any actor that signs a contract with a project. No rule below is for one company, one country or
one kind of actor. "Rate" is a yearly rate as a fraction unless a % sign is there.

**In short**

- The hand-over from year to year already exists in the yearly market: the closing states of year y are among the tables of the
  LT step of year y+1. Two links are missing on top of it: accounts to borrowing rate, and buyer risk to loan spread.
- The yearly market carries the loop. Flow runs whole market runs side by side; it does not carry the loop itself.
- Flow's Feedback box cannot carry a value on a real run today (section 1.5).

---

## Part 1. What exists, link by link

"Read" means the code was read. "Inferred" means concluded from other code or a document and not opened in full.
Nothing was run except `needed_price`, to check the example of section 3.2.

### 1.1 The arrows

| Arrow | Computed today by | Reads | Returns | Can the next arrow read it as it is? | Basis |
|---|---|---|---|---|---|
| Policy → project | [`inputs.setup`](../backend/market/market/companies/project_finance/inputs.py) with the 40 items of [`policy_instruments.json`](../backend/market/policy/support/policy_instruments.json) | `RAGNAROK_SimPolicies` with `from_year`, `to_year` | the terms of one project in one year | Yes | read |
| Policy → buyer's accounts | [`daily.settle`](../backend/market/market/companies/market_ledger/daily.py), [`yearly.close`](../backend/market/market/companies/market_ledger/yearly.py), [`grid.py`](../backend/market/market/companies/market_ledger/grid.py), [`supply_tariff.next_year`](../backend/market/market/companies/market_ledger/supply_tariff.py) | contracts, tariffs, refunds, grid grants and loans | rows of `ledger`; tariffs of y+1 | Yes. No item guarantees the payments of a buyer or acts on an actor's own rate | read |
| Accounts → borrowing rate | **nothing** | - | - | **Missing.** The rate is the typed column `rate` of `state_accounts` and nothing changes it | read |
| Accounts → risk of not paying | **nothing** | - | - | **Missing** | read |
| Buyer's risk → loan spread | **nothing**; [`risk.spread_of`](../backend/market/market/companies/project_finance/risk.py) knows the project's own shortfall only | - | - | **Missing.** Contracted income counts as certain | read |
| Spread → WACC, needed price | [`project.solve_needed`](../backend/market/market/companies/project_finance/project.py), [`cashflow.needed_price`, `wacc`](../backend/market/market/companies/project_finance/cashflow.py) | finance row, policy, contracts, project | `project_finance` rows: needed and expected price, WACC, loan rate, DSCR | Yes | read |
| WACC → what is built | simulated LT: the actors compare the needed and expected price in `seen`. Optimised LT: [`ways.decide_year`](../backend/market/structure/stages/market_baseline/ways.py) and [`costs.project_cost`](../backend/market/structure/stages/market_baseline/costs.py) | the terms of that year | decisions, then `state_assets`, `state_loans` | Yes, see 1.6 | read |
| Built → mix | ST days | `state_assets` | `dispatch`, `prices` | Yes, once `online_year` is reached | read |
| Mix → purchase cost, grid investment | `daily.settle`, `yearly.close` | dispatch, prices, contracts, `state_grid` | `ledger`, `state_accounts`, `state_grid_years` | Yes, but see 1.2 | read |

### 1.2 The numbers of an actor's year

| Number | Where it is | Per year? | Note |
|---|---|---|---|
| Income, purchase cost | `ledger` rows (payer, receiver, reason) | not summed by default | `state_year_money` holds the sums by payer, receiver and reason, but **only where a tariff rule or a refund exists** (`wanted`) and only for the current year ([`year_sums.py`](../backend/market/market/companies/market_ledger/year_sums.py)) |
| Cost, income, deficit carried | `state_tariff_years` | yes, all years kept | only for a seller with a cost-following tariff |
| Grid investment, its loans | `state_grid_years` | yes | only with `RAGNAROK_SimGridFinance` |
| Interest paid | `ledger`, reason `interest` | not summed | on the `debt` account (rate × balance after the last day of the year) and on each loan |
| Debt | `state_accounts` (`debt`), plus `state_loans.balance` | latest balance only | two places; [`debt.position`](../backend/market/market/companies/project_finance/debt.py) already adds them up for the debt limit |
| Everything, by reason | [`statement.py`](../backend/market/market/companies/market_ledger/statement.py), `GET /api/market/runs/{run}/statement` | yes | worked out from a **stored** run. A later step of the same run cannot read it. Its `debt` is the account without the loans |

Two facts of [`book.accounts_after`](../backend/market/market/companies/market_ledger/book.py) matter for any ratio:

- What does not fit in cash goes to `debt`, and **later cash never repays it**. The account only grows.
- This happens at every step. A day short of 5 and then a day with 5 left over ends with debt 5 and cash 5, and pays interest on 5,
  though the actor owes nothing net. A ratio on gross debt would be driven by the order of the days.

### 1.3 Loan terms of a project, and when they are fixed

- Base rate, spread, largest debt share, DSCR, tenor and return of equity are columns of `RAGNAROK_SimFinance`. **They have no year.**
  Only a policy (`from_year`, `to_year`) makes them differ by year. (read)
- With `loan_terms = stated` the spread is typed, and `contract_spread` holds for the contracted share. With `from_risk` it is
  $s = (1-\varphi)\,PD\cdot LGD + m$. (read)
- They are fixed **in the year building begins, not in the year of the decision**: `terms` in
  [`project_finance.run`](../backend/market/market/companies/project_finance/__init__.py) builds the `Case` with the year of the step
  and is called by [`begin_within_limits`](../backend/market/market/companies/project_finance/assets.py). The two years are the same
  unless a building limit or a debt limit makes the plant wait. (read)
- [`new_loans`](../backend/market/market/companies/project_finance/assets.py) then writes every payment to the end of the tenor into
  `state_loan_payments`. No code reprices them, so "existing loans keep theirs" already holds. (read)

### 1.4 The counterparty of a contract

`contracts_of` in [`inputs.py`](../backend/market/market/companies/project_finance/inputs.py) reads `RAGNAROK_SimContracts.buyer`, but its
result `Sale` keeps the buyer only for a cfd (`cfd_buyers`). For a ppa and a capacity contract the buyer is dropped, and prices and
shares are sums over all contracts. [`coverage.py`](../backend/market/market/companies/project_finance/coverage.py) knows the buyer hour by
hour, to match its use, and does not pass it on (read in part). `buyer` may be an actor or a **type** of actor. Energy sold in the
market has no named counterparty.

### 1.5 Flow

From [`engine.py`](../backend/run/flow/engine.py) (read):

- `apply_feedback_rules` reads a top-level number of the previous solve's `summary` and returns value × damping + offset. A name that
  is missing or not a number is **skipped without a word**.
- `resolve_branch` uses only `carbonPrice` and `adjustments` of what is carried. Any other target is stored and **ignored**.
- **On a real run a solve step has no summary.** `execute_flow` queues the job and stores `queued` and the job id. Nothing writes
  `summary`, `runName` or `done` back. Only a dry run has a summary, and it holds the path, the scenario and the adjustments.
  So the list of keys a Feedback rule can name on a real run is empty.
- `plan_flow` puts all iterations of one box before the next box. Every year is queued before the first Feedback, so nothing could be
  carried from y to y+1 even with a summary.
- `tolerance` and `metric` of a convergence loop are stored and never tested.
- A solve step queues a PyPSA run. It cannot start a market run, so neither ledger nor project finance results exist in it.
- No test covers a Feedback step.

`docs/plan-flow.md` states that capacity, debt and tariff are carried from year to year. That is not built.

### 1.6 Does a calculated WACC reach the next expansion solve?

| Expansion | Reached? | How |
|---|---|---|
| Market, LT solved year by year | **Yes** | `project_cost` works out the needed price at the terms of the decision year; the capital cost is $A = (p^*/x_0 - v)E$ per MW and year, less the fixed cost ($x_0$: price index of the start-up year [-], $v$: variable cost [currency/MWh], $E$: energy [MWh/MW/yr]). Worked out again each year from the tables of that year. (read) |
| Market, LT simulated | **Yes** | needed price in `seen` (read) |
| Market, `ltPlan = whole` or `order = once` | Only with terms known at the start | all LT decisions come before the first account closes (read) |
| Standard PyPSA run and pathway | **No** | the capital cost comes from `overnight_cost` and the row's `discount_rate` ([`cost_basis.py`](../backend/run/engine/network/cost_basis.py)); project finance is not used there (read; the pathway build itself is inferred) |

### 1.7 The hand-over moment exists

[`runner.py`](../backend/market/structure/stages/market_clock/runner.py): `_year_ends` closes year y, the states are carried, and
`_year_begins` of y+1 puts them among the tables it gives to project finance. Today project finance reads only `cash` and `debt`
from them, for the debt limit. (read)

### 1.8 Gaps

| # | Gap | Closed by |
|---|---|---|
| G1 | Nothing computes an actor's borrowing rate from its accounts | (a) |
| G2 | No table with the accounts of an actor per year that a later step can read; the sums exist only with a tariff rule or refund | (a) |
| G3 | Debt is never repaid from cash, so gross debt only grows | (a), question 2 |
| G4 | The buyer of a ppa or capacity contract is dropped; contracted income counts as certain | (b) |
| G5 | Loan terms of a plant that waits are those of the year it begins, not of its decision | (c), question 4 |
| G6 | New grid loans of an actor have a typed rate of their own, so a changed borrowing rate does not reach them | (c) |
| G7 | `order = once`, `ltPlan = whole`, a run without ST, or LT less often than yearly breaks or thins the loop | (d), (f) |
| G8 | Flow: no summary, no order by year, one usable target, silent skips, no convergence test, no market run | (d) |
| G9 | No policy item covers a buyer's payments | (b) |
| G10 | The standard PyPSA expansion does not know the WACC of project finance | outside this plan; stated in (f) |

---

## Part 2. The missing pieces

Rules for all of them: no default, no built-in number; a blank that is needed stops the run and names the sheet, row and column; the
values applied are shown for every year; every setting is a sheet or a run setting and so is saved in the project. With no row in the
new sheets, a run gives exactly the results of today.

### (a) The borrowing rate of an actor from its accounts

**Where.** A new module `backend/market/market/companies/actor_credit/` beside `market_ledger` and `project_finance` (one function, one
module). The clock calls it at the end of a year, after the ledger. Without the module the typed rate holds as today.

**Step 1: the accounts of a year.** New state table `state_actor_years`, one row per actor and year, all years kept:

| Column | Unit | From |
|---|---|---|
| `year`, `actor` | - | |
| `income` | currency/yr | net received for the reasons the user names as income |
| `purchases` | currency/yr | net paid for the reasons the user names as purchases |
| `other_costs` | currency/yr | net paid for the reasons the user names as other running costs |
| `grid_investment` | currency/yr | `state_grid_years.invested`; blank without grid finance |
| `interest` | currency/yr | ledger reason `interest`, on the account and on loans |
| `cash`, `debt_account`, `loans` | currency | closing balances; `loans` = principal left at the end of the year |
| `deficit_carried` | currency | `state_tariff_years.deficit`; blank without such a tariff |

The sums use `state_year_money`. `wanted` in `year_sums.py` must therefore also be true when a credit rule exists. A ledger reason
that the user put in none of the groups is listed in the notes of the run with its amount.

**Step 2: the ratio.** The user picks one:

Algorithm:

$$\rho^{D}_{a,y} = \frac{D_{a,y}}{I_{a,y}},\qquad \rho^{C}_{a,y} = \frac{I_{a,y}-P_{a,y}-O_{a,y}}{J_{a,y}},\qquad D_{a,y} = b_{a,y} + L_{a,y} - \theta_a M_{a,y}$$

ASCII: `debt_to_income = D/I;  interest_cover = (I - P - O)/J;  D = b + L - theta*M`

$a$: actor; $y$: year; $I$: income, $P$: purchases, $O$: other running costs, $J$: interest [currency/yr]; $b$: debt account, $L$:
principal of loans, $M$: cash, $D$: debt counted [currency]; $\theta$: 1 = cash is taken off (net debt), 0 = it is not (gross debt),
stated by the user [-]; $\rho^D$ [yr]; $\rho^C$ [-]. A denominator of 0 or less stops the run with the amounts; no ratio is made up.

**Step 3: the rate.** Forms, chosen per actor in `RAGNAROK_SimCredit.rule`:

| `rule` | Rate of year y+1 |
|---|---|
| no row | the typed `state_accounts.rate`, as today |
| `stated` | the user's schedule by year |
| `steps` | the value of the user's band that holds the ratio |
| `linear` | a straight line between the user's points |

Algorithm (`linear`):

$$f(\rho) = u_i + (u_{i+1}-u_i)\,\frac{\rho-\rho_i}{\rho_{i+1}-\rho_i}\ \ (\rho_i \le \rho \le \rho_{i+1}),\qquad r_{a,y+1} = r_{a,y} + \kappa_a\,\big(f(\rho_{a,y}) - r_{a,y}\big)$$

ASCII: `f(x) = u[i] + (u[i+1]-u[i])*(x-x[i])/(x[i+1]-x[i]);  r[y+1] = r[y] + kappa*(f(ratio[y]) - r[y])`

$f$: rate that follows from the ratio [1/yr]; $(\rho_i, u_i)$: the user's points [unit of the ratio, 1/yr]; $r$: rate used [1/yr];
$\kappa$: reaction speed, $0 < \kappa \le 1$ [-]. The same form gives the chance of not paying, $\pi_{a,y+1}$ [1/yr], from its own column of points.

Outside the user's points: `beyond` is `stop` or `hold` (the last value). It must be stated, and a year in which `hold` acts gets a note
with the ratio and the last point.

**New sheets.**

| Sheet | Columns |
|---|---|
| `RAGNAROK_SimCredit` (one row per actor) | `actor`, `rule`, `ratio` (`debt_to_income`, `interest_cover`), `debt_counted` (`gross`, `net`), `income`, `purchases`, `other_costs` (lists of ledger reasons), `reaction`, `beyond`, `opening_chance`, warning and end columns of (e), `source` |
| `RAGNAROK_SimCreditPoints` | `actor`, `year` (for `stated`) or `at` (the ratio), `rate`, `chance` |

The opening rate is the present `RAGNAROK_Sim_state_accounts.rate`, so nothing is stated twice.

**Outputs.** `state_actor_credit`: `year` (in which it holds), `actor`, `ratio`, `rate_found` ($f$), `rate`, `chance_found`, `chance`, `note`. The
ledger reads the rate of the year from it and falls back on `state_accounts.rate` only where the actor has no rule. `state_accounts`
keeps one writer.

**Which debt the rate is for.** The `debt` account is an open credit: its whole balance pays the rate of the year. Loans keep the rate
they were taken at (question 3).

**Repayment of the account.** A new column `surplus` in `RAGNAROK_SimCredit`: `keep` (as today) or `repay` (cash left at the end of the
year repays the account). This changes the ledger, so it is a step of its own (question 2).

**MCP.** `list_actor_credit`, `set_actor_credit`, `remove_actor_credit`, `get_actor_accounts` (the years of a run) and
`try_actor_credit` (one ratio against the rule, no run). **API:** `/api/market/actor-credit`, `/try`, and `/api/market/runs/{run}/actor-credit`.

**Screen.** Market → Market → Companies: input card "Borrowing rate of actors" with a small chart of the points, and a result card
"Accounts and rate by year" beside Statements. Both are one line each in
[`cards.ts`](../frontend/Ragnarok_default/src/market/structure/stages/market_clock/cards.ts).

### (b) The buyer's payment risk in a project's loan

**Where.** `project_finance`: `Sale` in `inputs.py` keeps the income per buyer; `risk.py` gets the term; `project.py` shows it.

**What the user states.** In `RAGNAROK_SimFinance`: `buyer_risk` = `none`, `add` or `joint`, and `buyer_loss` = share of the contracted debt
service lost when that buyer does not pay (LGD of the buyer). The chance of each buyer comes from (a). A buyer without a chance stops
the run when `buyer_risk` is not `none`. A blank `buyer_risk` with a buyer that has a credit rule also stops: the user must say `none`.

Share of the project's income that rests on buyer $b$, weighted by debt service:

Algorithm:

$$w_b = \frac{\sum_{t\le N} S_t\,R_{b,t}/R_t}{\sum_{t\le N} S_t},\qquad \beta = \sum_b (1-\varphi_b)\,w_b\,\pi_b\,\Lambda_b$$

$$\text{add:}\quad s = s_0 + \beta \qquad\qquad \text{joint:}\quad s = m + (1-\varphi)\,PD\cdot LGD + (1-PD)\,\beta$$

ASCII: `w[b] = sum(S*R_b/R)/sum(S);  beta = sum((1-phi_b)*w[b]*pi[b]*Lambda[b]);  add: s = s0 + beta;  joint: s = m + (1-phi)*PD*LGD + (1-PD)*beta`

$t$: operating year; $N$: tenor [yr]; $S$: debt service, $R$: income, $R_b$: income from buyer $b$ [currency/MW/yr]; $w_b$ [-]; $\pi_b$: chance that $b$
does not pay [1/yr]; $\Lambda_b$: share lost [-]; $\varphi_b$: guaranteed share of the buyer's payments [-]; $\beta$: buyer term [1/yr]; $s_0$: spread without it
[1/yr] (typed, or $(1-\varphi)PD\cdot LGD+m$); $PD$, $LGD$, $\varphi$, $m$: as in `risk.py`.

- `add` is the expected loss of both causes, counted one beside the other. It works with typed and with risk-based terms.
- `joint` counts the buyer only in years without an own shortfall, for independent causes. It differs from `add` by $PD\cdot\beta$ and
  needs `loan_terms = from_risk`, since only then is $PD$ known.
- The spread moves the debt service, and the service moves $w$ and $PD$. With `from_risk` this goes into the fixed point that
  `settle` already solves, with its present message when it does not settle.
- Neither form lets the buyer's risk change the DSCR or the debt share. Whether it also moves the return of equity is question 6.
- **Double counting:** a typed `contract_spread` may already hold a view of the buyer. The card shows typed spread and buyer term
  side by side, and the note says that both are applied.
- The chance of the year of decision holds for the whole tenor. That is an assumption of the method; it is registered as one
  in `backend/app/finance/formulas.py`.
- `buyer` naming a type: the shares of its actors follow their use in `coverage.py`. Until that is built it stops with a message that
  asks for a named actor.
- Energy sold in the market has no buyer term. The run says which share of the income that is.

**Policy.** One new item `buyer_guarantee` in `policy_instruments.json`: guaranteed share $\varphi_b$ and an optional fee, with who pays. The
expected cost of the guarantor in a year is $\varphi_b w_b\pi_b\Lambda_b B_t$ [currency/yr], $B_t$: principal at the start of the year [currency]; `payers.py` books it.

**Not in this plan:** the buyer actually failing to pay in the ledger. The chance changes what lenders ask; every bill is still paid.

**Outputs.** `project_finance` rows get `buyer_term`, `buyers` (name, $w$, $\pi$) and `loan_rate_without_buyer`. **MCP:** `get_project_finance`,
`compare_project_policies` and `get_finance_formulas` return them; no new tool. **Screen:** the card "Finance of projects", with the parts of
the loan rate as rows.

### (c) The hand-over from y to y+1

| Moment | What happens | Table |
|---|---|---|
| END of y, 1 | the ledger closes; interest of y at the rate that held **in y** | `ledger`, `state_accounts`, `state_loans` |
| END of y, 2 | accounts of y, ratio, rate and chance for y+1 | `state_actor_years`, `state_actor_credit` |
| LT of y+1, 1 | project finance reads the chance of each buyer for y+1: spread, WACC, needed price | `project_finance`, `seen` |
| LT of y+1, 2 | actors decide, or the solver does, at these terms | `decisions` |
| LT of y+1, 3 | plants that begin get their loan; the terms do not change again | `state_loans`, `state_loan_payments` |
| ST of y+1 … | days; the mix changes once a plant is online (`lead_years` later) | `dispatch`, `ledger` |

- Projects decided in y+1 get the terms of y+1. For a plant that has to wait, the terms of its decision must be kept. That needs the
  loan rate, share, DSCR and return of equity in a new state table `state_decided_terms` (project, actor, decided_year, ...), read by
  `terms` when the plant begins. The other possible reading is question 4.
- New grid loans: a column `rate_from` in `RAGNAROK_SimGridFinance`: `stated` (as today) or `credit` (rate of the actor in the year the line
  begins). Loans that exist keep theirs.
- Year 1 uses the opening rate and `opening_chance`.
- The tariff that follows cost already sets y+1 from y. It runs before step END 2 and needs no change.

### (d) How it runs

**The yearly market carries the loop**, because the states, the order of a year and the loans are already there. It needs
`order = loop`, `ltPlan = yearly`, LT every year and ST on. With a credit rule and any other setting the input check refuses the run and
names the setting; (f) says what is offered instead. A year whose days are not run (`like`) works, and gets a note that its ratio rests
on the days of another year.

**Flow is the outer frame**: branches of policies, each one a whole market run, compared at the end. It needs:

1. a box "Market run" that starts a market run with settings and changes of sheets, and waits for it;
2. the summary of a finished step written back (`summary`, `runName`, `done` or `error`), for PyPSA runs too;
3. results by name, such as `accounts.<actor>.<year>.debt`, `credit.<actor>.<year>.rate`,
   `finance.<project>.<actor>.<year>.wacc_after_tax`, `fleet.<carrier>.<year>.mw`;
4. all boxes of year y before those of y+1 inside a loop;
5. an error for a name that is not there and for a target nobody reads, in place of the silent skip;
6. the tolerance of a convergence loop tested, or the choice taken away.

**What Feedback must read and write.** If a user drives years with PyPSA solves instead, it must read the names of point 3 and
write sheet cells (`sheet`, row key, column), not only `carbonPrice`.

**Is a formula needed in Feedback?** No. value × damping + offset cannot hold a table of points, a ratio of two results or a memory of the
last rate, but these belong to `actor_credit`, where they are tested and shown. A formula typed in a box would be a second place for
the same rule. Feedback keeps its linear rule and copies results of modules. If Flow is to use the rule by itself, it gets a box
that calls `actor_credit`.

### (e) When the loop runs away or swings

With income constant, the ratio debt over income moves by

Algorithm:

$$\rho_{y+1} = (\rho_y + x_{y+1})(1+r_{y+1}) + z_{y+1},\qquad g = \frac{\partial \rho_{y+1}}{\partial \rho_y} = 1 + r_{y+1} + \kappa\,(\rho_y + x_{y+1})\,f'(\rho_y)$$

ASCII: `ratio' = (ratio + x)*(1 + r') + z;  g = 1 + r' + kappa*(ratio + x)*f'(ratio)`

$x$: shortage of the days over income, $z$: payments at the end of the year other than interest over income, both without unit when income is
of one year; $f'$: slope of the user's points [1/yr per unit of ratio]; $g$: gain, how much of a difference in one year is left in the
next [-]. This holds with `gross` debt, no cash and no effect through what is built. At a positive rate $g > 1$: a debt that nothing repays grows
by itself, and a slope makes it faster. That is a result, not an error, so it is shown and not corrected.

| Setting in `RAGNAROK_SimCredit` | Meaning |
|---|---|
| `reaction` | $\kappa$. Needed with `steps` and `linear`. 1 = the full change at once |
| `warn_ratio`, `warn_rate_change` | a note in the run when passed: actor, year, value, limit |
| `warn_turns` | a note when the rate has changed direction this many times in a row, with the rates of those years |
| `end_ratio`, `end_rate` | the run ends after closing the year in which it is passed. The years so far stay as results, and the state of the run says why it ended |

Blank warnings are off; that they are off is shown on the card. A blank end means the run goes to `toYear`. The rate, chance and debt are
**never cut to a limit**. A chance above 1 or a loan that does not settle stops the run with the numbers, as `risk.py` does today.

`reaction` changes the results, not only how smooth they look (section 3.3), so every table that shows a rate also shows `rate_found`.

### (f) The linked multi-year mode

In a pathway, or with `ltPlan = whole` or `order = once`, all investments are decided together, before any account closes. A rate that
follows from year y cannot act on y+1 there. These modes report a check after the solve instead:

- the terms that were **used** for each year, and that they were fixed beforehand;
- for the market modes with ST: the accounts by year, the rate and chance that **would have followed**, and the difference to those used;
- the needed price of what was built, at the rate that would have followed: which plants would no longer have been worth building;
- the sentence: "The rates did not act on the decisions. Run year by year (`order = loop`, `ltPlan = yearly`) for that."

The PyPSA pathway has no ledger, so it reports the first point only. To take the check there, its capacities would have to be run as the
stated plan of a yearly market. Nothing is iterated until the used and the found rates agree: that would be one linked answer, which
the user ruled out.

---

## Part 3. Use, example, tests, steps

### 3.1 The least a user must enter

On top of a market run that already works (actors, demand, a project with finance, outlook and contract, days, years):

1. `RAGNAROK_Sim_state_accounts`: `cash` and `debt` of the buyer, with the opening `rate`.
2. `RAGNAROK_SimCredit`: one row for the buyer (rule, ratio, gross or net, reasons, reaction, beyond, opening chance).
3. `RAGNAROK_SimCreditPoints`: at least two points with rate and chance (`linear`), or one per year (`stated`).
4. `RAGNAROK_SimFinance`: `buyer_risk` and `buyer_loss`.
5. `RAGNAROK_SimContracts`: a ppa with the buyer named.
6. Run settings: `order = loop`, `ltPlan = yearly`, LT and ST on.

### 3.2 Worked example by hand

**All numbers are invented and round. They say nothing about any real actor.** M = million currency.

Two actors: **B** buys and supplies, **S** builds and sells. One project, **P**, in blocks of 10 MW; S may begin one block a year.

| Input | Value |
|---|---|
| Demand of B's customers; tariff | 100 000 MWh/yr; 100 /MWh, so income is 10 M/yr |
| Market price (old plant, sold by others) | 110 /MWh |
| P, one block | 10 MW, 1 M/MW, so 10 M; 20 000 MWh/yr; life 10 yr; decided in y, paid at the start of y+1 and online then |
| Contract | all energy of P to B at 72 /MWh, life long |
| Finance of S | debt 60 %, tenor 10 yr, base 4 %, spread 1 %, return of equity 10 %, no tax, no inflation, no running cost, DSCR not binding |
| Buyer's loss share $\Lambda$; `buyer_risk` | 50 %; `add` |
| B at the start | debt 20 M, cash 0, rate 5 %, chance 0 |
| Grid cost of B, end of each year | 2 M/yr |
| Rule of B | `linear`, debt over income, gross, reaction 1 |
| Points (ratio: rate, chance) | 2: 5 %, 0 %; 3: 7 %, 2 %; 4: 11 %, 6 % |

S builds a block when its needed price is at most the contract price. The debt service and the return are equal every year, so

$$p^* = \frac{K}{E}\Big(\frac{0.6}{a(r_d)} + \frac{0.4}{a(0.10)}\Big),\qquad a(r) = \frac{1-(1+r)^{-10}}{r}$$

ASCII: `p = K/E * (0.6/a(rd) + 0.4/a(0.10));  a(r) = (1 - (1+r)^-10)/r`

$K$ = 10 M, $E$ = 20 000 MWh/yr, $a$: annuity factor [yr], $r_d$: loan rate [1/yr]; $a(0.10)$ = 6.14457. All of P's income is from B, so $w$ = 1 and $r_d$ = 4 % + 1 % + $\pi$ × 50 %.
WACC is the rate at which 10 M equals $p^*E$ over 10 years.

| Step | Year 1 | Year 2 | Year 3 |
|---|---|---|---|
| **LT** chance of B, $\pi$ | 0 % | 0.810 % | 1.5402 % |
| Buyer term $\beta$ | 0 % | 0.405 % | 0.7701 % |
| Loan rate of a new block | 5.000 % | 5.405 % | 5.7701 % |
| $a(r_d)$ [yr] | 7.7217 | 7.5721 | 7.4409 |
| WACC | 7.064 % | 7.297 % | 7.507 % |
| Needed price [/MWh] | **71.400** | **72.168** | **72.867** |
| Contract price 72: build? | yes | **no** | **no** |
| Blocks online | 0 | 1 | 1 |
| **Mix**: energy from P | 0 % | 20 % | 20 % |
| **Days**: purchases from P | 0 | 1.44 M | 1.44 M |
| Purchases in the market | 11.00 M | 8.80 M | 8.80 M |
| Income − purchases | −1.00 M | −0.24 M | −0.24 M |
| Debt after the days | 21.00000 M | 24.29000 M | 27.94125 M |
| **END** rate of B in the year | 5.000 % | 5.810 % | 6.5402 % |
| Interest | 1.05000 M | 1.41125 M | 1.82743 M |
| Grid cost | 2.00 M | 2.00 M | 2.00 M |
| Closing debt | 24.05000 M | 27.70125 M | 31.76868 M |
| Debt over income | 2.40500 | 2.77012 | 3.17687 |
| **Rate for the next year** | 5.810 % | 6.5402 % | 7.7075 % |
| **Chance for the next year** | 0.810 % | 1.5402 % | 2.7075 % |

How to read year 1 → 2: the ratio 2.405 lies 0.405 of the way between 2 and 3, so the rate is 5 % + 0.405 × 2 % = 5.81 % and the chance is
0.405 × 2 % = 0.81 %. That adds 0.405 % to the loan of a new block, its needed price passes 72, and S does not build. The block of year 1
keeps its loan: 6 M at 5 %, 0.77703 M a year, in every year.

The switch point: 72 /MWh is reached at a loan rate of 5.3166 %, which is a chance of 0.6332 % and a ratio of 2.3166.

### 3.3 The same case with a policy, and with a slower reaction

**Policy: `buyer_guarantee` of 100 %** on P. The buyer term is 0, so the needed price stays 71.400 and S builds every year.

| | Year 1 | Year 2 | Year 3 |
|---|---|---|---|
| Build? | yes | yes | yes |
| Energy from P | 0 % | 20 % | 40 % |
| Income − purchases | −1.00 M | −0.24 M | +0.52 M |
| Interest | 1.05000 M | 1.41125 M | 1.81173 M |
| Closing debt | 24.05000 M | 27.70125 M | 30.99298 M |
| Ratio; rate for the next year | 2.40500; 5.810 % | 2.77012; 6.5402 % | 3.09930; 7.3972 % |

At the end of year 3 B owes 0.77570 M less than without the policy: 0.76 M of cheaper purchases and 0.01570 M of interest. The expected cost of
the guarantor for the block of year 2 is 0.810 % × 50 % × 6 M = 0.0243 M in its first year. The debt of B still grows in both cases: the
policy slows the loop and does not turn it round.

**Reaction 0.5, no policy.** For year 2 the rate is 5.405 % and the chance 0.405 %; the loan rate is 5.2025 %, the needed price is 71.783, and S
**builds** in year 2. For year 3 the chance is 0.9628 %, the needed price 72.314, and S does not. Closing debt: 24.05000, 27.60287 and
30.72877 M. So the reaction speed changes what is built. It is a statement of the user about lenders, not a numerical aid.

**Gain** (formula of (e)): year 1 → 2: 1 + 0.0581 + (2.405 + 0.024) × 0.02 = 1.10668.

The needed prices were compared with `needed_price` of `cashflow.py` and agree. The accounts follow the order of `yearly.close` (interest on
the debt after the last day, before the other payments of the year end); they were worked out by hand and not by running the ledger.

### 3.4 Tests

One bus, at most one representative day per year, three years. Each expected value is analytical.

| # | Proves | Expected |
|---|---|---|
| 1 | No credit row: nothing changes | results equal to those before, table by table |
| 2 | Accounts of a year | the example: income 10, purchases 11, interest 1.05, closing debt 24.05 M |
| 3 | Sums are kept without any tariff rule | same as 2, with no tariff rule in the project |
| 4 | `linear`, `steps`, `stated` | ratio 2.405 → 5.81 % and 0.81 %; at a point exactly its value; `steps`: the band's value |
| 5 | Outside the points | `stop` names actor, ratio and last point; `hold` gives the last value and a note |
| 6 | No ratio | income 0 stops with the amounts |
| 7 | Gross and net | cash 0, −5 then +5: gross 5, net 0 |
| 8 | Buyer term, `add` | 5.405 % and needed price 72.16825 /MWh; $w$ = 0.5 halves the term |
| 9 | `joint` | equals `add` less $PD\cdot\beta$; equal to `add` at $PD$ = 0; refused with typed terms |
| 10 | Guarantee | $\varphi_b$ = 1 gives 71.40045 /MWh; guarantor's cost 0.0243 M |
| 11 | Two buyers | term is the sum of $w_b\pi_b\Lambda_b$; order of contracts does not matter |
| 12 | Old loans stay | payments of the block of year 1 equal in every year: 0.77703 M |
| 13 | A plant that waits | gets the terms of its decision year (or as question 4 is answered) |
| 14 | The whole loop | the table of 3.2, build decisions yes, no, no; with the guarantee yes, yes, yes; reaction 0.5 yes, yes, no |
| 15 | Runaway | $g$ = 1.10668 from two runs with a small change of the opening debt; `end_ratio` = 3 ends the run after year 3 without a guarantee, results kept |
| 16 | Swing | a stated schedule up, down, up gives the note of `warn_turns` with its rates |
| 17 | Optimised LT | capital cost of the block in year 2 is the $A$ of 72.16825 × 2 000 MWh/MW |
| 18 | Refused modes | `order = once`, `ltPlan = whole` and no ST each stop with the name of the setting |
| 19 | Saved and shown | sheets and settings come back with the project; module map, hooks, MCP coverage and catalogue tests stay green |

Test 15 needs a small change that crosses no point of the rule, and `rtol` for the curvature of $\rho f(\rho)$.

### 3.5 Steps

Each step has its screen and MCP tools and is usable by itself. New functions are listed in `experimental.json` until the user confirms them.

| Step | Built | Usable after it |
|---|---|---|
| 1 | `state_actor_years`, sums kept when wanted, card and tool | accounts of every actor by year, also as a table a later step can read |
| 2 | `RAGNAROK_SimCredit` with `stated`, `steps`, `linear`, reaction, beyond, notes; the ledger uses the rate | the buyer's own interest follows its accounts; loop accounts → rate → accounts |
| 3 | buyer kept in `Sale`; `buyer_risk`, `buyer_loss`; formulas registered | what a buyer's risk does to one project, also with a typed chance and without a run |
| 4 | chance of (a) into (b) at LT; refused modes | **the whole loop, year by year** |
| 5 | `buyer_guarantee`; `rate_from` for grid loans; `state_decided_terms` | policies on the buyer; the terms of the decision year |
| 6 | warnings, end, chart of rate used and found | runs that run away end where the user said |
| 7 | `surplus = repay` | debt that can fall again |
| 8 | the check after the solve of (f) | the linked modes say what they left out |
| 9 | Flow: summary written back, order by year, errors, names, box "Market run" | policy branches side by side, each with its own loop |

Points 2, 4 and 5 of Flow in (d) are faults of what exists and can be repaired at any time, before or without this plan.

### 3.6 Open decisions (the user's)

| # | Question | Options | Pick |
|---|---|---|---|
| 1 | Which debt counts in the ratio? | a) account + loans; b) the account only; c) chosen per actor | **a**: loans for lines are most of what such an actor owes, and the debt limit counts the same way |
| 2 | May cash left over repay the debt account? | a) never, as today; b) at the end of a year; c) a setting per actor | **c**, both ways offered; without it the debt can only grow |
| 3 | What pays the new borrowing rate? | a) the whole debt account, loans keep theirs; b) only what is newly borrowed in the year, in layers | **a**: it is what the ledger does today with one balance; b needs an age for each layer |
| 4 | Terms of a plant that waits before it is built? | a) those of its decision; b) those of the year it begins, as today; c) a setting | **a**: it is the rule already given ("projects decided in that year") |
| 5 | How does the buyer's risk join the project's own? | a) `add`; b) `joint`; c) offer both | **c**, with no default; the difference is small when both chances are small |
| 6 | Does the buyer's risk also raise the required return of equity? | a) no; b) an amount the user states per unit of chance; c) through the volatility of the cash flow ($v_E$) | **a** first, then **c**, since `equity_return_rule = from_risk` is already there |
| 7 | Where does the chance of not paying come from? | a) the user's points beside the rate; b) worked out from the rate: (rate − risk-free rate) / loss share; c) both | **a**: b takes the whole spread as expected loss and makes the chance too high |
| 8 | Can a buyer really fail to pay in the ledger? | a) no, only the terms change; b) yes, drawn by chance; c) yes, when it reaches a debt limit | **a** in this plan; b and c need a rule for who gets paid first |
| 9 | One chance for the whole tenor, or a path? | a) that of the decision year; b) a path stated by the user | **a**; b can be added in the same column by year |
| 10 | Should Flow also drive the years itself? | a) no, only branches of whole market runs; b) yes, one box per year | **a**: the market already carries the states, and b would be a second clock |
