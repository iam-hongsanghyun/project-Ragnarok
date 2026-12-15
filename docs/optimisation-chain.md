# Optimisation chain: LT, PASA, MT, ST

Status: **design, for approval. Nothing here is built yet.** Written 2026-12-16 against commit `78f2bd2`, PyPSA 1.4.0.
Names marked *(new)* do not exist. Every other function, file and option named here exists today.

The goal is one structure that links four kinds of run, as PLEXOS chains its phases:

| Stage | Question it answers |
|---|---|
| **LT** (long term) | What to build? |
| **PASA** (adequacy) | Is that enough, and when do units go out for maintenance? |
| **MT** (medium term) | How to spread yearly fuel, CO2 and stored water over the year? |
| **ST** (short term) | How does the system run, hour by hour? |

PyPSA has no such chain. Ragnarok has most of the parts, but nothing passes results from one run to the next.

**The design in six lines**

1. Each stage is an ordinary Ragnarok run: one queue item, one stored run.
2. A stage hands over a small table of numbers (the *hand-off*). The next stage gets them as visible workbook rows.
3. Capacities and maintenance pass as fixed values.
4. Yearly limits and storage pass as a **path over the year plus a price**, not as separate monthly caps.
5. A later stage never silently breaks a limit. It reports a deviation, and only PASA can send LT back to work.
6. Every chain reports its cost gap against a lower bound that the chain has already computed.

---

## 1. Stages and the hand-off contract

### 1.1 What each stage solves

| | LT | PASA | MT | ST |
|---|---|---|---|---|
| Horizon | 1 year, later many | 1 year | 1 year | 1 year |
| Time step | 3 to 6 h block means | 1 h, no optimisation | 2 to 6 h block means, in time order | 1 h |
| Solved as | one LP | Monte Carlo + placement rule | one LP | windows (month or week + look-ahead), LP or MILP |
| Capacities | **decided** | fixed | fixed | fixed |
| Maintenance | none, then PASA's | **decided** | fixed | fixed |
| Yearly limits | exact | not used | **exact, priced** | follow MT's path |
| Long storage | cyclic year | simple dispatch | **cyclic year, priced** | follow MT's path |
| Unit commitment | off | off | off | on if the model has it |
| Built from | `temporal_cluster` + `run_pypsa` | `place_maintenance`, `sample_outage_masks`, `compute_adequacy` | `temporal_cluster` + `run_pypsa` | the window loop in `rolling.py` |

Order: LT, PASA, MT, ST. Any stage can be left out. With no extendable assets there is no LT. A chain of MT and ST
alone is the first useful product.

The coarse stages must use **block means in time order** (`temporal_cluster`, method `resample`). Sampled blocks
(`samplingConfig`) are refused for MT: they join distant weeks end to end, so a seasonal storage path has no meaning.

### 1.2 Symbols

| Symbol | Meaning | Unit |
|---|---|---|
| $t$, $w_t$ | snapshot, and the hours it stands for | -, h |
| $W$, $e_W$ | an ST window (with its look-ahead), and its last solved instant | -, time |
| $T$ | end of the year | time |
| $H(t)$ | hours from the start of the run to $t$ | h |
| $P_i$, $\hat P_i$ | capacity of asset $i$; the value LT chose | MW (stores: MWh) |
| $p_{g,t}$ | output of generator $g$ | MW |
| $\bar a_{g,t}$ | availability `p_max_pu` | per unit |
| $m_{g,t}$, $\mu_g$ | 1 during maintenance; share of capacity lost | 0/1, per unit |
| $f_g$ | forced outage rate | per unit |
| $b$, $B_b$ | a yearly limit, and its total | -, MWh or tCO2 |
| $a_{g,b}$ | what 1 MWh of $g$ uses of limit $b$ (1, or $e_{c(g)}/\eta_g$) | MWh/MWh or tCO2/MWh |
| $\hat A_b(t)$ | planned cumulative use of $b$ up to $t$ | MWh or tCO2 |
| $U_{b,W}$ | actual use of $b$ committed before window $W$ | MWh or tCO2 |
| $\lambda_b$ | MT's shadow price of $b$ | currency/MWh or currency/tCO2 |
| $E_{s,t}$, $\hat E_s(t)$ | energy in storage $s$; MT's path | MWh |
| $v_s(t)$ | MT's value of stored energy (water value) | currency/MWh |
| $o$, $r$ | amount above the path; amount below it | as the path |
| $\delta$ | price band around $\lambda$ and $v$ | - |
| $VOLL$ | value of lost load (`loadSheddingCost`) | currency/MWh |

### 1.3 The contract

| Quantity | Unit | From | To | Taken as | Carried by |
|---|---|---|---|---|---|
| Capacities $\hat P_i$ | MW, MWh | LT | PASA, MT, ST | **fixed value**, not extendable | cells `p_nom` / `s_nom` / `e_nom` and `*_extendable = false` |
| Maintenance $m_{g,t}$ | start, end, per unit | PASA | LT (repeat), MT, ST | **fixed derating** of `p_max_pu` | sheet `RAGNAROK_MaintenanceSchedule` *(new)* |
| Firm-capacity need $R$ | MW accredited | PASA | LT (repeat) | **lower bound** | a constraint from the chain module |
| Use of yearly limits $\hat A_b(t)$, $\lambda_b$ | MWh or tCO2, currency per unit | MT | ST | **target with two prices**; the yearly total stays a hard bound | sheet `RAGNAROK_ChainPaths` *(new)* |
| Storage level $\hat E_s(t)$, $v_s(t)$ | MWh, currency/MWh | MT | ST | **target with two prices** | same sheet |
| Level at the start of the year $\hat E_s(0)$ | MWh | MT | ST | **fixed value**, cyclic flags off | `state_of_charge_initial`, `e_initial` |

Everything is rows or cells in the workbook of the receiving run. So the run file shows what it was given, and the
stage can be solved again without its parents.

Not passed on: dispatch, commitment and prices. ST decides those itself.

### 1.4 Capacities: a fixed value

$$ P_i = \hat P_i \quad \forall i \in \text{extendable} $$

ASCII: `P[i] = P_hat[i]` for every extendable asset i.

- $\hat P_i$ is `p_nom_opt`, `s_nom_opt` or `e_nom_opt`, at full precision.
- The mechanism exists: `apply_model_overrides` (`backend/app/scenario_overrides/`). It skips an unknown row without
  a word, so the chain must first check that every name exists.
- Investment-only global constraints (`tech_capacity_expansion_limit`, `transmission_expansion_cost_limit`,
  `transmission_volume_expansion_limit`) have no variables left. The chain drops them from MT and ST and says so.
  Today rolling refuses a run that still has them (`_rolling_unsupported`).

### 1.5 Maintenance and outages: a fixed derating

$$ \bar a'_{g,t} = \bar a_{g,t}\,(1 - \mu_g\, m_{g,t})\,(1 - f_g) $$

ASCII: `a'[g,t] = p_max_pu[g,t] * (1 - mu[g]*m[g,t]) * (1 - f[g])`.

- The factor $(1-f_g)$ is optional (decision D5). It is the expected loss from random outages. PASA never uses it,
  because PASA samples the outages themselves.
- The receiving run sets `maintainable = false`, so PyPSA does not plan the same outage again.
- `p_min_pu` is capped at the new `p_max_pu`. Otherwise a must-run unit in maintenance makes the window infeasible.
- On block means, $m_{g,t}$ is the share of the block that is out, between 0 and 1.

### 1.6 Yearly limits: a path and two prices

MT solves the whole year at once, so each limit is exact there:

$$ \sum_{t \le T} w_t \sum_g a_{g,b}\, p_{g,t} \le B_b \qquad (\text{dual } \lambda_b \ge 0) $$

ASCII: `sum_t w[t] * sum_g a[g,b] * p[g,t] <= B[b]`, with dual `lambda[b] >= 0`.

MT's cumulative use gives the path. Any part of the limit that MT leaves unused is spread over the hours:

$$ \hat A_b(t) = \sum_{t' \le t} w_{t'} \sum_g a_{g,b}\, p^{MT}_{g,t'} + \big(B_b - A^{MT}_b\big)\,\frac{H(t)}{H(T)} $$

ASCII: `A_hat[b](t) = cumulative MT use up to t + (B[b] - total MT use) * H(t)/H(T)`.

Here $A^{MT}_b$ is MT's total use over the year. Each ST window then gets three rows:

$$ u_W = U_{b,W} + \sum_{t\in W} w_t \sum_g a_{g,b}\,p_{g,t}, \qquad u_W - o + r = \hat A_b(e_W), \qquad u_W \le B_b, \qquad o, r \ge 0 $$

$$ \min\ \ldots + \lambda_b (1+\delta)\, o - \lambda_b (1-\delta)\, r $$

ASCII: `u = U + use in window; u - o + r = A_hat(e_W); u <= B; objective += lambda*(1+d)*o - lambda*(1-d)*r`.

In words: using more than planned costs a bit more than MT's price, using less earns a bit less than it.

- A budget must never be worth shedding load, so $\lambda_b(1+\delta)\,a_{g,b}$ is capped below $VOLL$ minus the
  dearest real marginal cost.
- If $\lambda_b = 0$ the limit did not bind in MT. The price of $o$ is then a small floor, and $r$ earns nothing.
- In the last window of the year $r$ earns nothing: a leftover budget has no later use.
- For a floor (`>=`, for example take-or-pay gas) the roles of $o$ and $r$ swap, and $u \ge B_b$ is hard in the last
  window only. If it cannot be met there, that window fails and the chain says so.

**One rule covers the three classic choices.** $\delta = 0$ is a pure price. $\delta \to \infty$ is a hard bound. A
value in between is a target with a penalty. Default $\delta = 0.25$, to be checked in build step (a).

**Why a path and not monthly caps.** The path can be read at any instant, so weekly windows, monthly windows and
look-aheads all use one rule. Under-use carries over by itself. Monthly amounts are still shown to the user: they are
differences of $\hat A_b$. A user's own rows in `RAGNAROK_PeriodBudgets` stay hard limits, as today.

### 1.7 Storage and hydro: the same rule

$$ E_{s,e_W} - o + r = \hat E_s(e_W), \qquad \min\ \ldots + v_s(1+\delta)\, r - v_s(1-\delta)\, o $$

ASCII: `E[s,end of W] - o + r = E_hat[s](e_W); objective += v*(1+d)*r - v*(1-d)*o`.

Ending a window short costs a bit more than the water value. Ending it with extra earns a bit less.

- $v_s(t)$ is the dual of the storage energy balance in MT: what one more stored MWh saves over the rest of the year.
  PyPSA stores it as `mu_energy_balance`, because `run_pypsa` already passes `assign_all_duals=True`. Its sign is
  fixed by a test, not by assumption. In a multi-year run it is divided by the period's objective weight.
- $v_s(1+\delta)$ is capped below $VOLL$ times the discharge efficiency.
- The target sits at the end of the **look-ahead**, not at the end of the committed part. A target in the middle would
  let the look-ahead empty the storage after it.
- It replaces `terminal_soc_hook`, which acts in the last window only (§4.2).
- Only long storage gets a target: at least 48 h of energy at full power, or any natural inflow. Batteries follow the
  look-ahead. A coarse MT would give them a wrong path.

### 1.8 PASA

PASA runs on hourly data and solves no LP. It uses LT's capacities and does two things.

**Maintenance.** `place_maintenance` (`backend/app/adequacy/convergence.py:337`) takes units largest first. It puts
each into the window where the peak of net load, plus units already out, is lowest.

**Adequacy.** With $N$ outage samples and available power $G_{n,t}$ (MW, storage included), and load $L_t$ (MW):

$$ LOLE = \frac{8760}{H(T)}\sum_t w_t\,\frac{1}{N}\sum_{n=1}^{N} \mathbb 1[G_{n,t} < L_t] \quad [\text{h/yr}], \qquad
   \Delta R = \min\{x \ge 0 : LOLE(G + x) \le LOLE^{*}\} \quad [\text{MW}] $$

ASCII: `LOLE = 8760/H * sum_t w[t] * share of samples with G < L; dR = smallest firm MW x with LOLE(G + x) <= target`.

`compute_adequacy` gives LOLE. `_elcc_for_carrier` already searches for a firm MW amount by bisection, and the same
search gives $\Delta R$. Storage goes through `storage_dispatch`. PASA sees the system as **one bus**, as the adequacy
module does today, so it cannot see a shortfall behind a line. ST can.

---

## 2. Feedback and stopping

### 2.1 What happens when a later stage finds a problem

| Found by | Signal | Action | Automatic? |
|---|---|---|---|
| PASA | LOLE above target | Raise LT's firm-capacity need, solve LT again (§2.2) | yes, up to a limit |
| MT | infeasible | Stop. Report with `run_diagnose`. The limits contradict LT's capacities | no |
| MT | load shed | Go on, flag it. With LT in the chain, show "LT step too coarse" | no |
| ST | a window ends off its path | Normal. Report $o$, $r$ and their cost | not needed |
| ST | load shed | Go on, flag it with hours, place and MW | no |
| ST | a window has no solution | **Stop at that window.** Keep the windows before it and name the first failed one | no |
| ST | yearly limit used up early | Later windows shed or use dear units. Flag it and offer "solve MT again" | no, at first |

Only the PASA to LT loop is automatic in the first version. It has a clear measure and a clear end. ST to MT and ST to
LT stay a user's choice until we have seen real cases. An automatic loop there can swing back and forth.

### 2.2 The LT and PASA loop

LT gets one extra row. $\kappa_i$ is the capacity credit of asset $i$ (per unit, from `build_elcc`; thermal: $1-f_g$),
and $k$ counts the rounds:

$$ \sum_i \kappa_i P_i \ge R^{(k)}, \qquad R^{(0)} = 0, \qquad R^{(k+1)} = \sum_i \kappa_i \hat P_i^{(k)} + \Delta R^{(k)} $$

ASCII: `sum_i kappa[i]*P[i] >= R_k; R_0 = 0; R_(k+1) = sum_i kappa[i]*P_hat_k[i] + dR_k`.

The credits are set after round 0 and then **kept**. So $R$ can only rise, and the loop cannot swing. If a credit was
too high, the next round sees the rest and adds it. From round 1, LT also sees PASA's maintenance.

Stop at the first of these:

1. $LOLE \le LOLE^{*}$: done.
2. $\Delta R$ below 1 MW or 0.1 % of peak load: done, within tolerance.
3. Round limit reached (default 4): stop, go on with the best round, and flag it.
4. LT infeasible: no permitted build meets the need. Stop and report $\Delta R$.

The final LOLE is always the one PASA measured on the final capacities. It is never inferred from the credits.

### 2.3 The gap against one full solve

Block means give us a **lower bound at no cost**. Take any feasible hourly plan and average it over each block. The
averaged plan is feasible in LT and costs the same. So LT's optimum cannot be above the full hourly optimum:

$$ C_{LT}^{(0)} \le C^{*} \le C_{chain}, \qquad
   gap = \frac{C_{chain} - C_{LT}^{(0)}}{C_{LT}^{(0)}} $$

ASCII: `C_LT0 <= C_full <= C_chain; gap = (C_chain - C_LT0) / C_LT0`.

$C^{*}$ is the cost of one full hourly solve. $C_{chain}$ is LT's annualised investment plus ST's operating cost,
carbon cost and start-up cost, plus shed load at $VOLL$. A storage that ends the year below its start is charged at
$v_s$. The path prices of §1.6 and §1.7 are guides, not costs, and are left out. Without an LT stage, MT gives the
bound.

The bound holds only if all of this is true. The report checks each point and otherwise writes "estimate", not "bound":

- the coarse stage uses means, not samples or every n-th hour;
- it has no unit commitment and no maintenance (round 0, which is why $R^{(0)} = 0$);
- costs and efficiencies are constant inside each block, since a mean of products is not a product of means;
- standing losses are negligible inside a block;
- both stages were solved to optimality, up to the solver tolerance.

The gap is an **upper limit** on what the chain loses. Part of it is only coarse time steps, which no chain can avoid.
When a maintenance or adequacy rule is active, the gap also contains the cost of that rule, and the report says so.

---

## 3. Storage, settings, screen and MCP

### 3.1 One chain, linked runs

A chain is a set of normal runs with a shared tag. There is no new result store.

| Where | What is added |
|---|---|
| Run options | `options.chainStage` *(new)*: `{chainId, stage, round, period, history}`, set by the app, never by the user |
| Run file `_kv.meta` (`build_run_meta`) | `chain`: the same tag, so History can group runs |
| Run result | `chainHandoff`: the table this stage gives on. `chainReport`: gap, deviations, flags (last stage) |
| Queue item `meta.json` | the tag, and a new status `waiting`: its parent has not finished |

- Link by `chainId` + `stage` + `round`. **Not by run name**: `rename_run` changes the name, which is the run's only
  identity today.
- `history` carries a short summary of the earlier stages. So the last run can write the full report even if a parent
  was deleted.
- The hand-off is copied into the child's workbook. Deleting a parent never breaks a child.

**Flow.** Submitting stores the base model once and queues the first stage. `_queue_pump` skips `waiting` items. When
a stage finishes, a small coordinator *(new)* reads its hand-off and releases, repeats or stops the next stage. The
child's model is built in the solve worker, not in the server's event loop. The base model is frozen at submit, as
`_resolve_payload_model` does today, so later edits cannot change a running chain. Queue state is on disk already, so
a chain survives a restart like a single run does.

### 3.2 Settings live in the project

One block, `chainConfig` *(new)*, next to `rollingConfig`. It is saved with the project's run controls in `_app_state`
and in scenario presets, so it needs no new storage.

| Key | Unit | Default | Meaning |
|---|---|---|---|
| `enabled` | - | false | Solve as a chain |
| `stages` | - | `["mt","st"]` | Any of `lt`, `pasa`, `mt`, `st` |
| `lt.stepHours`, `mt.stepHours` | h | 4, 3 | Block length of the coarse stages |
| `st.window` | - | `month` | `month` or `hours`, as in `rollingConfig` |
| `st.windowHours`, `st.lookaheadHours` | h | 168, 72 | Window length (`hours` only) and look-ahead |
| `path.band` | - | 0.25 | $\delta$ in §1.6 and §1.7 |
| `path.minStorageHours` | h | 48 | Storage with more energy than this gets a target |
| `pasa.loleTarget` | h/yr | 3 | $LOLE^{*}$ |
| `pasa.maxRounds` | - | 4 | Limit of the LT and PASA loop |
| `outages` | - | `none` | `none` or `derate` in LT, MT and ST |
| `gapWarnPct` | % | 2 | Flag the chain above this gap |

PASA reads the rest (samples, seed, outage rates, maintenance weeks and carriers) from `outageMcConfig` and
`convergenceConfig`. Solver, carbon price and load shedding come from the project's run settings. A chain needs load
shedding on, or it cannot tell a shortfall from a failed solve. The submit check refuses it otherwise.

The block must be added in each place that lists run options: `CONFIG_BLOCKS` (`backend/app/scenario_presets.py`),
`_SCENARIO_OPTION_KEYS` and `SPECS` (`backend/app/run_settings.py`), `backend/app/run_options_reference.py`,
`lib/results/scenarios.ts`, `features/scenario/buildRunPayload.ts`, and `docs/project-file.md`. The parity tests fail
if one is missed.

### 3.3 Running one stage again

| Wish | How it works |
|---|---|
| Same stage, same inputs | The child's workbook holds its hand-off. Re-run the queue item as today |
| Same stage, other settings (for example a longer look-ahead) | New run from the stored child model, same `chainId`, `round` + 1 |
| This stage and all after it | The coordinator starts at that stage with the stored parent hand-off |
| My own numbers | Edit `RAGNAROK_ChainPaths` or `RAGNAROK_MaintenanceSchedule` in the workbook, then run ST alone |

A re-run stage marks the stages after it as **out of date** until they are solved again.

### 3.4 On screen

- **Run settings:** a *Chain* section next to *Rolling*, with the stages as a row of switches.
- **Queue:** one card per chain with its stages inside: waiting, running, done, flagged.
- **History:** runs of one chain folded under one line, with total cost, gap and LOLE.
- **Analytics:** one *Chain* card: planned against actual path per limit and per long storage, the gap, and the flags.

### 3.5 HTTP and MCP

| Endpoint *(new)* | MCP tool *(new)* | Kind |
|---|---|---|
| `POST /api/chains/preview` | `preview_chain` | read: stages, steps, rows per stage, what would be refused |
| `POST /api/chains` | `submit_chain` | write, `confirm=true` |
| `GET /api/chains`, `GET /api/chains/{id}` | `list_chains`, `get_chain` | read: state, hand-offs, gap, flags |
| `POST /api/chains/{id}/rerun` | `rerun_chain_stage` (`stage`, `andAfter`) | write, `confirm=true` |
| `POST /api/chains/{id}/cancel` | `cancel_chain` | write |

Existing tools carry the rest: `describe_run_options(key="options.chainConfig")`, `set_run_settings`,
`get_study_result(study="chain")`, `compare_runs`. Recipe for the tool catalogue: `preview_chain -> submit_chain ->
submit_chain(confirm=true) -> get_chain -> get_study_result`.

`backend/tests/test_mcp_coverage.py` already fails when an endpoint, run option or study has no tool. So MCP support
ships in the same step as each feature.

---

## 4. What exists, what is missing, what is wrong today

### 4.1 Parts

| Need | Exists | Missing |
|---|---|---|
| Windows with look-ahead | `optimize_month_windows`, `optimize_with_rolling_horizon` | one loop for both kinds that stops on a failed window |
| Limits tracked across windows | `period_budgets.window_rhs`, `carry_whole_run_limits` | following a path instead of hours |
| Storage target at a window's end | `terminal_soc_hook`, last window only | every window, from a path |
| Coarse time steps | `network_ops.temporal_cluster` | a call inside a run; today it rewrites the workbook |
| Fixed capacities | `run_two_stage`, `apply_model_overrides` | from one run to another, with different time steps |
| Maintenance | PyPSA `maintainable`; `place_maintenance` | a schedule that reaches the dispatch |
| Adequacy | outage sampling, ELCC, convergence | running without an LP, feedback to LT |
| Multi-year | `pathway.py` | one year taken out as a single-year model |
| Linked runs | queue, run store, scenarios | a chain tag, waiting items, coordinator |

`run_two_stage` is the nearest thing to a chain today. Both its stages use the same hourly snapshots in one process.
It removes the mix of binaries and investment, but not the size of the problem. It also cannot lead into rolling,
which refuses extendable assets.

### 4.2 What today's runs get wrong

All of these were read in the code, not measured in a run.

**1. A yearly limit under rolling is kept, but badly spread.** The limit itself is safe:
`carry_whole_run_limits` (`backend/app/constraints/period_budgets.py:268`) tracks CO2 caps and energy sums over the
windows. But each window's share is what is left, times its share of the remaining *hours*
(`period_budgets.py:390`). A winter-peaking system gets no more budget in January than in May.

*Example A.* Two windows of 100 h. Unit C costs 10/MWh with a yearly limit of 10,000 MWh. D costs 30, diesel 200.
Each has 100 MW, except diesel, which has enough. Load is 100 MW in window 1 and 200 MW in window 2.

| | C in window 1 | C in window 2 | Diesel | Cost |
|---|---|---|---|---|
| One full solve | 0 MWh | 10,000 MWh | 0 | **700,000** |
| Rolling today | 5,000 MWh | 5,000 MWh | 5,000 MWh | **1,550,000** |
| MT to ST (§1.6) | 0 MWh | 10,000 MWh | 0 | **700,000** |

MT gives $\lambda \ge 20$: one more MWh of C replaces D and saves 20, one less brings in diesel and costs 190. In
window 1, C saves 20, but leaving the path costs at least $20 \times 1.25 = 25$. So ST keeps C for window 2.

**2. Limits written as custom constraints follow a weaker rule.** `carrier_max_gen`, `carrier_min_gen`,
`max_load_shed` and DSL lines get a flat hour share with **no carry-over** (`custom_constraints.py:261` and `:275`,
`constraint_dsl.py:384`). The same limit gives different results depending on where it was typed.

**3. Seasonal storage is lost under rolling.**

- Cyclic storage is refused (`rolling_cyclic_problem`, `rolling.py:276`). The offered fix, `make_noncyclic`, clears
  the flags but does not set a starting level. A reservoir then starts at `state_of_charge_initial`, 0 by default.
- The end target is off by default, and acts only in the window that ends at the last snapshot (`rolling.py:236`).
  Every earlier window sees no value in stored water beyond its look-ahead.

*Example B.* Same loads and the same D and diesel, no unit C. A 100 MW reservoir starts with 10,000 MWh and has no
inflow. Rolling without look-ahead empties it in window 1, because water looks free. Window 2 then burns 10,000 MWh of
diesel: 2,300,000. The best plan holds the water for window 2: **600,000**. An end target in the last window cannot
help, because the water is already gone.

**4. The automatic end-of-run penalty can shed load.** `auto_terminal_penalty` (`rolling.py:178`) is twice the dearest
generator cost. With load shedding on, the shedding generators are in that table (`network/__init__.py:566`). The
penalty becomes $2 \times VOLL$, so the last window prefers to cut load over ending with low storage. The function's
own text promises the opposite. It also does not see the carbon price, which is an objective term, not a marginal
cost.

**5. Maintenance under rolling repeats in every window.** PyPSA sets "number of starts = `maintenance_events`" for each
solve, and rolling solves each window. A unit with one outage a year gets one per window. A window shorter than the
outage is infeasible. Neither `_rolling_unsupported` nor the model check refuses this.

**6. PASA-style maintenance goes nowhere.** `build_convergence` places the outages and uses them in its own sampling.
The result holds only unit, start and weeks, for display (`convergence.py:578`). No dispatch run ever sees it.

**7. Outage rates per unit are dropped.** The adequacy studies read `forced_outage_rate` and `mean_time_to_repair`
from `network.generators` (`outage_mc.py:393`, `elcc.py:315`, `convergence.py:500`). The network build keeps PyPSA's
own columns only (`network/__init__.py:193`), so these never arrive and every unit gets the global rate. The reserves
module met the same problem and reads the sheet itself (`reserves.py:258`).

**8. A failed window does not stop a rolling run.** Both loops log a warning and go on (`rolling.py:169`, and PyPSA's
own). The next window starts from a storage level that was never solved. The run ends as "warning" only if load is
visibly unserved.

**9. Nothing links runs.** Sizing with one run and dispatching with another means copying capacities by hand.

---

## 5. Build order

I confirm the proposed order: bottom-up, single year first. Two changes:

- **A step 0 first.** Points 4, 5, 7 and 8 above are wrong today and would also spoil the chain's results.
- **Step (a) is split.** First the path rule in a single run, then the linked runs. The rule can be proven without any
  queue work.

| Step | What the user gets | Needs |
|---|---|---|
| **0** Repairs | Rolling and adequacy results that can be trusted | - |
| **a1** Path rule | A rolling run that follows a plan for limits and storage | 0 |
| **a2** MT to ST | One click: yearly plan, then hourly run, with the gap | a1 |
| **b** LT first | Investment on coarse steps, checked hour by hour | a2 |
| **c1** PASA maintenance | Maintenance that the dispatch obeys | a2 |
| **c2** LT and PASA loop | A build that meets a reliability target | b, c1 |
| **d** Multi-year | A pathway with each year run hourly | b |
| **e** Faster ST | Same answers, less time (§6) | a2 |

c1 does not need b, so the two can be swapped or run side by side.

### 5.1 Shared test models

| Model | Use |
|---|---|
| **A** and **B** of §4.2 | Analytical: costs 700,000 and 600,000, `rtol=1e-6` |
| **S** *(new)*: 3 buses, 60 days hourly, thermal units, wind, solar, a reservoir with inflow, a battery, a CO2 cap | One full solve is quick. It gives the reference $C^{*}$ |

Every step reports on S both the **true gap** $(C_{chain}-C^{*})/C^{*}$ and the **reported gap** of §2.3. Two things
must always hold: the true gap is not above the reported gap, and every yearly limit is met. The measured gap becomes
the captured baseline. A later change that makes it worse fails the test.

### 5.2 Steps in detail

**Step 0: repairs**

| | |
|---|---|
| Files | `backend/pypsa/rolling.py`, `backend/pypsa/results/__init__.py`, `backend/app/adequacy/{outage_mc,elcc,convergence}.py` |
| Work | Leave shedding out of the automatic penalty and cap it below VOLL. Refuse `maintainable` under rolling. Read outage columns from the sheet. One window loop for months and hours, which stops at a failed window |
| Tests | Last window keeps load before storage. `maintainable` + rolling gives a 400. Two units with different outage rates give different results. A window made infeasible on purpose is named, and no later window is solved |
| Check | Existing rolling results unchanged, except in the four cases above |

**Step a1: path rule**

| | |
|---|---|
| Files | `backend/app/chain/` *(new)*: `contract.py`, `paths.py`, `hooks.py`. `constraints/period_budgets.py`: a path on `Budget`, used in `window_rhs`. `custom_constraints.py`: plain energy caps become budgets |
| Work | Sheet `RAGNAROK_ChainPaths`: `kind`, `name`, `time`, `value`, `unit`, `price`. A row per day, linear in between. The rules of §1.6 and §1.7 as a `constraints` hook, which already runs once per window |
| Tests | Models A and B, exact. $\delta = 0$ and a very large $\delta$ behave as price and bound. A straight path gives today's result when no window departs from it |
| MCP | The sheet through `edit_sheet`; its columns in `describe_project_file` |
| Check | S in windows, with the path taken from its own full solve. The gap should be close to the solver tolerance |

**Step a2: MT to ST**

| | |
|---|---|
| Files | `chain/handoff.py`, `chain/coordinator.py`, `chain/report.py`, `routers/chains.py`, `backend/mcp/tools_chain.py` *(all new)*. `main.py` (status `waiting`, release on finish), `run_store.py` (tag), the settings places of §3.2, the four views of §3.4 |
| Work | Read paths and prices from the solved MT network in a `study` hook. Build the ST model in the worker. Report the gap |
| Tests | Dual signs against a hand-made case. Model A through the whole chain. Restart of the server between MT and ST. Renaming and deleting the MT run. ST re-run alone gives the same cost. A project keeps `chainConfig` after save and open |
| Check | S: true gap and reported gap, at MT steps of 1, 3 and 6 h |

**Step b: LT to MT and ST**

| | |
|---|---|
| Files | `chain/handoff.py` (capacities), `chain/coordinator.py`, `network_ops.py` (block means on a copy of the model) |
| Work | Fix capacities, drop investment-only constraints, stop on an unknown name. Keep rules with ramps and unit times right on the new step (`time_units.apply_to_network` does this already) |
| Tests | One-bus screening-curve model with a known optimal mix of base and peak units. LT at 1 h gives the same capacities as `run_two_stage` without unit commitment. Lower bound: $C_{LT} \le C^{*}$ at 2, 3, 4 and 6 h |
| Check | S with extendable wind, gas and battery: capacities and cost against the full solve |

**Step c1 and c2: PASA**

| | |
|---|---|
| Files | `adequacy/convergence.py` (return the schedule with its end and share), `chain/pasa.py` *(new)*, `chain/hooks.py` (a `replace_solve` hook, as the market simulation uses; the derating as a `build_step`), later the firm-capacity row for LT |
| Work | c1: sheet `RAGNAROK_MaintenanceSchedule` and its use in MT and ST. c2: the loop of §2.2. Today the studies require `network.is_solved`; PASA must accept given capacities |
| Tests | Two equal units and two low-load weeks: one outage in each. LOLE of a two-unit system against the hand formula. $\Delta R = 0$ for an adequate system. The loop ends, and $R$ never falls |
| Check | On S: PASA's schedule against PyPSA's own `maintainable` MILP in one solve, and both costs |

**Step d: multi-year**

| | |
|---|---|
| Files | `chain/periods.py` *(new)*, using `active_assets` from `results/pathway_periods.py` |
| Work | LT is one pathway run on coarse steps. Each period then becomes a single-year model with the assets active in it, and goes through PASA, MT and ST. Periods do not depend on each other after LT, so the queue may run them side by side |
| Tests | A pathway with one period equals step b. A two-period cap: the parts add up to the total |
| Check | Two-period version of S against one full pathway solve |

In step d, a cap with an `investment_period` covers all the years of that period, because PyPSA multiplies by `years`.
The single-year model gets the cap divided by `years`. A cap over all periods is split by LT's use per period. Total
cost is the sum of yearly costs times the period's objective weight. The PASA loop stays off in the first version of
step d, because one LT then serves several PASA runs.

---

## 6. How a later heuristic step plugs into ST

Step 0 leaves one window loop, with one call that solves one window. That call becomes a replaceable function:

```
solve_window(network, snapshots, kwargs) -> status      # default: network.optimize
```

Hand-offs, paths and reports do not change. Heuristics only replace this function. PyPSA already separates
`create_model` from `solve_model`, which both ideas need.

**Fix obvious unit commitment.**

1. Solve the window with `linearized_unit_commitment`. Cost $z_{LP}$.
2. Fix units with status above $1-\varepsilon$ to on and below $\varepsilon$ to off, if the hours around agree.
3. Solve the MILP for the rest. Cost $z_{fix}$.
4. If it is infeasible or the gap is too large, free the units near the trouble and repeat. The last resort is the
   full MILP.

$$ z_{LP} \le z^{*} \le z_{fix}, \qquad gap_W = \frac{z_{fix} - z_{LP}}{z_{fix}} $$

ASCII: `z_LP <= z_full <= z_fix; gap_W = (z_fix - z_LP)/z_fix`.

This is **not exact**, but the loss is bounded in every window, and the chain report shows the largest $gap_W$. A MILP
gives no useful prices, so prices come from a last LP with the commitment fixed, as is common.

**Add line limits only when violated.**

1. Leave out the limit rows of lines that were far from full in MT or in the previous window. Keep the physics.
2. Solve. Add the rows of lines whose flow is above the limit. Repeat until there are none.

For an LP this is **exact**: the final answer is optimal for a looser problem and meets every limit. Left-out rows have
a zero price, so nodal prices stay right. The list of active lines carries to the next window.

The chain helps both ideas. MT shows which units and lines matter, and small windows keep each repeat cheap. Both need
a switch in `chainConfig.st`, off by default, and a test against the full window problem.

---

## 7. Decisions for the user

| | Question | Recommendation | Why |
|---|---|---|---|
| **D1** | Build order: step 0 first, then a, b, c, d? | **Yes** | Step 0 is small and repairs results that are wrong now |
| **D2** | How does ST take MT's plan: hard, target, or price? | **Target with two prices**, $\delta = 0.25$ | Hard caps turn MT's coarse errors into shed load. A pure price can drift far from the plan |
| **D3** | Default ST window | **One month + 3 days look-ahead** | Fits monthly limits. A week is faster with unit commitment, and is one setting away |
| **D4** | Which loops run by themselves? | **Only PASA to LT**, at most 4 rounds | The others have no clear end yet. They are flagged and offered |
| **D5** | Random outages in MT and ST | **None until step c, then derate by default in a chain** | Ragnarok runs ignore them today. A silent change would break comparison with older runs |
| **D6** | Reliability target | **3 h/yr, editable** | A common value, but the right one is a policy choice for the system studied. Please confirm for yours |
| **D7** | Maintenance: placement rule or PyPSA's MILP? | **Rule first** | Fast and already there. The MILP sees costs but is slow on a full year. Step c1 measures the difference |
| **D8** | One queue item per stage, or one for the chain? | **One per stage**, shown as one card | Each stage can be opened, re-run and compared. The cost is more disk space |
| **D9** | Should a chain replace plain runs as the default? | **No** | Small models are better solved at once. Suggest the chain when a model is large |
| **D10** | Keep `run_two_stage`? | **Yes, for now** | It is exact in time. Review after step b |

D1, D2, D4 and D6 are needed before the work starts. The others can follow the recommendation and be changed later.

---

## 8. Risks

| Risk | What it does | Answer |
|---|---|---|
| Chain is worse than one full solve | Higher cost, hidden | Gap in every report, warning above 2 %, true gap tested on S |
| Coarse steps hide peaks | LT builds too little, ST sheds load | PASA is hourly and catches it. Until step c2: flag, and advise a shorter step |
| MT runs too cleanly: no starts, no minimum load | ST uses more fuel and CO2 than planned | The band allows it at a price, the yearly limit stays hard. The report shows by how much |
| Budget used up before December | Shed load at the end of the year | Flag the first window off the path, offer to solve MT again |
| MT prices jump or are not unique | ST follows a poor price | The path still holds it. This is why D2 is not a pure price |
| PASA sees one bus | Local shortages missed | ST shows them. A zonal PASA is a later topic |
| One weather year | LT and PASA trust one year | Not solved by the chain. Said in the report |
| Wrong sign or weight on a dual | Storage behaves backwards | A hand-made test before anything uses the value (step a2) |
| More files per study | Disk use | Base model stored once per chain. MT and LT files are small |
| Two rules for one limit | Same limit, different result | Step a1 moves plain energy caps to one rule. Complex DSL lines keep the hour share, and the run says so |

Not supported in the first version, and refused with a clear message: stochastic scenarios, security-constrained runs,
power-flow mode and sampled blocks inside a chain.

---

## 9. Notes on the existing documents

- `CLAUDE.md` points to `docs/ALGORITHM.md` and `docs/HANDBOOK.md`. Neither exists in the repository. The equations here
  stay in this file until there is a place for them.
- `docs/backend.md` §7.2 says rolling has no end-of-run storage option and does not mention monthly windows. Both
  exist. It should be corrected in step 0.
