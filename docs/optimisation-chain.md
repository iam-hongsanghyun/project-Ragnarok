# Optimisation chain: LT, PASA, MT, ST

Status: **approved. Steps 0 (repairs) and a1 (path rule, its *Chain* tab, settings and MCP tools) are built; the rest is not.** First written 2026-12-16 against PyPSA 1.4.0.
Three files of this design were built under another name: `backend/pypsa/chain/stages.py` is `backend/market/structure/stages/chain/stages.py`, `backend/app/run/chain/coordinator.py` is
`runner.py` beside it, and the code meant for `backend/pypsa/reliability.py` is in `backend/results/analysis/reliability/` and `backend/app/outages/`.
Names marked *(new)* do not exist. Every other function, file and option named here exists today.

The user confirmed the recommendations in §7, with one change of direction: **the chain is not one fixed pipeline. It is
a structure that the user composes** in its own tab: which stages, in what order, what each one does, and for every
link what passes and how. LT, PASA, MT and ST are the stages of the standard templates. Every rule in §1 and §2 is
therefore a *default*, and §3.3 says what can be chosen instead. The numbers are settings too: §3.3, *Every number is a setting*.

The goal is one structure that links four kinds of run, as PLEXOS chains its phases:

| Stage | Question it answers |
|---|---|
| **LT** (long term) | What to build? |
| **PASA** (adequacy) | Is that enough, when do units go out for maintenance, and which random outages may hit? |
| **MT** (medium term) | How to spread yearly fuel, CO2 and stored water over the year? |
| **ST** (short term) | How does the system run, hour by hour? |

PyPSA has no such chain. Ragnarok has most of the parts, but nothing passes results from one run to the next.

**The design in seven lines**

1. A chain is data: a list of stages, links and loops. Templates give a start, the *Chain* tab edits them.
2. Each stage is a solve of a PyPSA network, stored as an ordinary Ragnarok run. The Queue shows one item per chain.
3. A stage hands over a small table of numbers (the *hand-off*). The next stage gets them as visible workbook rows.
4. Capacities, maintenance and sampled forced outages pass as fixed values.
5. Yearly limits and storage pass as a **path over the year plus a price**. How strictly it is followed is a choice.
6. A later stage never silently breaks a limit. By default only PASA can send LT back to work.
7. Every chain reports its cost gap against a lower bound that the chain has already computed.

---

## 1. Stages and the hand-off contract

### 1.1 What each stage solves

| | LT | PASA | MT | ST |
|---|---|---|---|---|
| Horizon | 1 year, later many | 1 year | 1 year | 1 year |
| Time step | 3 to 6 h block means | 1 h; days for maintenance | 2 to 6 h block means, in time order | 1 h |
| Solved as | one LP | Monte Carlo + placement rule | one LP | windows (month or week + look-ahead), LP or MILP |
| Capacities | **decided** | fixed | fixed | fixed |
| Maintenance | none, then PASA's | **decided** | fixed | fixed |
| Forced outages | average loss | **sampled** (200 years) | average loss | sampled: 1 or more of PASA's years |
| Yearly limits | exact | not used | **exact, priced** | follow MT's path |
| Long storage | cyclic year | simple dispatch | **cyclic year, priced** | follow MT's path |
| Unit commitment | off | off | off | on if the model has it |
| Built from | `temporal_cluster` + `run_pypsa` | `place_maintenance`, `sample_outage_masks`, `compute_adequacy` | `temporal_cluster` + `run_pypsa` | the window loop in `rolling.py` |

Order in the templates: LT, PASA, MT, ST. Any stage can be left out, repeated or moved (§3.3).
With no extendable assets there is no LT. A chain of MT and ST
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
| $f_g$, $\tau_g$ | forced outage rate; mean time to repair | per unit, h |
| $n$, $N$; $k$, $K$ | an outage sample of PASA, and their number; the same for samples dispatched in ST | - |
| $x^{n}_{g,t}$ | share of unit $g$ that is up in sample $n$ | 0 to 1 |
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
| Forced outages $x^k_{g,t}$, $K$ samples | start, end, share out | PASA | ST | **fixed derating** of `p_max_pu`, one ST run per sample | sheet `RAGNAROK_OutageSamples` *(new)* |
| Average outage loss $f_g$ | per unit | outage columns | LT, MT | **fixed derating** by $1-f_g$ | same columns |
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
- The mechanism exists: `apply_model_overrides` (`backend/run/scenarios/overrides.py`). It skips an unknown row without
  a word, so the chain must first check that every name exists.
- Investment-only global constraints (`tech_capacity_expansion_limit`, `transmission_expansion_cost_limit`,
  `transmission_volume_expansion_limit`) have no variables left. The chain drops them from MT and ST and says so.
  Today rolling refuses a run that still has them (`_rolling_unsupported`).
- Existing units that may retire (`retirementConfig`) and the capacity market (`capacityMarketConfig`) are decided by LT with the rest. MT and ST take the reduced sizes, and the ST run
  carries what LT decided and the capacity price. With `adequacyLoop` on, the price is the dual of the row of the reliability target
  ([ALGORITHM.md](./ALGORITHM.md#economic-retirement-and-the-capacity-market)).

### 1.5 Maintenance and outages: a fixed derating

$$ \bar a'_{g,t} = \bar a_{g,t}\,(1 - \mu_g\, m_{g,t})\; y_{g,t}, \qquad
   y_{g,t} = \begin{cases} 1 - f_g & \text{LT, MT (average loss)} \\ x^{k}_{g,t} & \text{ST, sample } k \end{cases} $$

ASCII: `a'[g,t] = p_max_pu[g,t] * (1 - mu[g]*m[g,t]) * y[g,t]; y = 1 - f[g] in LT and MT; y = x_k[g,t] in ST`.

- The two are never applied together. A sample already contains the outages that $f_g$ stands for.
- $m_{g,t}$ holds only what is not in $\bar a_{g,t}$ yet: placed outages and typed dates. An outage that the user wrote into
  `p_max_pu` is already in $\bar a_{g,t}$ and is not applied a second time (§1.8).
- The receiving run sets `maintainable = false`, so PyPSA does not plan the same outage again.
- `p_min_pu` is multiplied by the same factor. Otherwise a must-run unit in maintenance makes the window infeasible.
- **Ramp limits need care.** If a unit trips at $t$, a ramp-down limit forces PyPSA to lower the unit *before* $t$, as
  if the trip were known. In a small test (100 MW unit, 20 %/h) this raised the cost from 72,600 to 110,600. So the
  chain leaves `ramp_limit_down` blank in the first hour of each outage. PyPSA accepts that attribute as a series, and
  ignores blanks. The ramp-up limit stays: after a repair the unit climbs at its normal rate.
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
- If $\lambda_b = 0$ the limit did not bind in MT. The price of $o$ is then a small floor (`priceFloor`), and $r$ earns nothing.
- In the last window of the year $r$ earns nothing: a leftover budget has no later use.
- For a floor (`>=`, for example take-or-pay gas) the roles of $o$ and $r$ swap, and $u \ge B_b$ is hard in the last
  window only. If it cannot be met there, that window fails and the chain says so.

**One rule covers the three methods**, and the user picks one per link (§3.3):

| Method | In the rule above | Effect |
|---|---|---|
| `hard` | $o = 0$, $r$ earns nothing | ST never goes above the plan. MT's coarse errors can become shed load |
| `target` (starting value, band $\delta$ from the setting) | as written | ST follows the plan and leaves it when that is worth more |
| `price` | $\delta = 0$ | Only MT's price guides ST. It can drift far from the plan |

The yearly total $u_W \le B_b$ stays hard with every method.

**What step a1 measured** on model S (§5.1), with the plan taken from a full solve on 6 h means and with ST windows of
6 days + 1 day and 7 days + 3 days of look-ahead. Six cases: three CO2 caps, two weather series. Gap against the full hourly solve:

| Method | Five cases | Tightest cap, one weather series |
|---|---|---|
| `hard` | at most 0.05 % | 0.02 to 0.07 % |
| `target`, $\delta = 0.5$ | at most 0.02 % | 0.02 % |
| `target`, $\delta = 0.25$ | at most 0.01 % | **5.0 to 9.1 %**, 720 to 1,320 MWh shed |
| `price` | 0 % with the loosest cap (up to 0.8 %), else 160 to 820 % | 730 to 810 % |

Two lessons. A bare price is not a safe guide for a tight limit: many plants sit exactly at the shadow price, so nothing
holds the path. And with a very tight cap a band of 0.25 can let early windows use too much, and then the hard yearly
total leaves load unserved at the end. The band is the user's setting. It starts at 0.25,
and the tab shows this result beside it: for a tight cap, `hard` or $\delta = 0.5$ is safer. Step a2 should warn when a chain ends with shed load that its plan did not have.

**Why a path and not monthly caps.** The path can be read at any instant, so weekly windows, monthly windows and
look-aheads all use one rule. Under-use carries over by itself. Monthly amounts are still shown to the user: they are
differences of $\hat A_b$. A user's own rows in `RAGNAROK_PeriodBudgets` stay hard limits, as today.

### 1.7 Storage and hydro: the same rule

The three methods of §1.6 apply here too. `hard` means $r = 0$: no window may end below the path.

$$ E_{s,e_W} - o + r = \hat E_s(e_W), \qquad \min\ \ldots + v_s(1+\delta)\, r - v_s(1-\delta)\, o $$

ASCII: `E[s,end of W] - o + r = E_hat[s](e_W); objective += v*(1+d)*r - v*(1-d)*o`.

Ending a window short costs a bit more than the water value. Ending it with extra earns a bit less.

- $v_s(t)$ is the dual of the storage energy balance in MT: what one more stored MWh saves over the rest of the year.
  PyPSA stores it as `mu_energy_balance`, because `run_pypsa` already passes `assign_all_duals=True`. Its sign is
  fixed by a test, not by assumption. In a pathway MT solves each period as one year, so the price needs no period weight (step d).
- $v_s(1+\delta)$ is capped below $VOLL$ times the discharge efficiency.
- The target sits at the end of the **look-ahead**, not at the end of the committed part. A target in the middle would
  let the look-ahead empty the storage after it.
- It replaces `terminal_soc_hook`, which acts in the last window only (§4.2).
- Only long storage gets a target: at least `minStorageHours` of energy at full power (48 to start), or any natural inflow. Batteries follow the
  look-ahead. A coarse MT would give them a wrong path.
- With `inflowScenarios`, MT is solved for several inflows and $v_s(t)$ is the mean of their values by probability. The planned level is the mean too, so `target` and `hard`
  also hold ST near a mean level; the method `price` lets the mean value alone guide it. Equations, and what the mean leaves out:
  [ALGORITHM.md](./ALGORITHM.md#water-values-from-inflow-scenarios).
- With `inflowScenarios` = `sddp`, the scenarios are what can happen in each stage of the run, and nobody knows the next stage. MT then gives ST the cost of what comes later as a function of all
  levels (sheet `RAGNAROK_WaterCuts`), and the storage plans the method `cuts`: the window adds that cost and has no target. A link or plan with a method of its own keeps it. Equations:
  [ALGORITHM.md](./ALGORITHM.md#water-values-when-the-next-inflow-is-not-known-sddp).
- A reservoir of a hydro cascade counts water. With `cascadePlans` it gets the same rule in 1000 m3, with a price per 1000 m3.

### 1.8 PASA: maintenance first, then outages

PASA does three things, in this order: place maintenance, sample forced outages, measure adequacy. It uses LT's
capacities. With the default rule it solves no LP.

**Which units get an outage placed.** Maintenance that the model already states is used as it is. PASA never adds to it.
The **default for a model without any maintenance input is to place nothing.** Each unit falls in one class, and the first
line that fits decides:

| The model states for the unit | Class | What PASA does |
|---|---|---|
| Rows in `RAGNAROK_MaintenanceSchedule` | `schedule` | uses these dates |
| An outage in its `p_max_pu` series | `series` | places nothing and hands the series down unchanged |
| A need: `maintainable` with a duration, and no dates | `place` | places the outages |
| Nothing | `none` | places nothing. The series goes down unchanged |

**Maintenance or just a zero hour?** A thermal unit in maintenance and a solar plant at night are both 0 in `p_max_pu`,
and the number alone cannot tell them apart. This matters less than it seems: without a stated need nothing is placed, so
both series pass unchanged and the result is right either way. The question counts in two cases only: a unit that has a
need **and** zeros, and the crew limits below, which must also count units that are already out. The rule:

- Weather-driven carriers (the adequacy module's list of variable renewables) are never read as maintenance.
- For any other unit, a run of zeros of at least `zeroRunHours` without a break (**24 h to start**) is an outage. Shorter runs are not.
- Partial maintenance (0.5 for three weeks) cannot be told from a normal limit, so it is never guessed.

The user settles every other case in one optional column on `generators` and `links`, `maintenance_source` *(new)*:
`series`, `place` or `none`. Blank means the rule above. It is needed for hydro that stands still in the dry season
(`none`), partial maintenance in the series (`series`), or a unit that has zeros for another reason and still needs an
outage (`place`, the only case where both apply). Preview lists every unit with its class, its zero hours and the reason,
so a wrong guess is seen before the run. If a unit has a need and an outage in its series, the series wins, and a note
says that the need was not used.

**Step 1: place maintenance on a coarse problem.** This is for the units of class `place`. The aim is to level the reserve: put outages where the system has
most room. Days are enough for this. $D$ is the number of days, $NL_d$ the highest net load of day $d$ (MW: load minus
wind and solar), and $\sigma_{g,d}$ is 1 when an outage of unit $g$ starts on day $d$. $L_g$ is its length (days) and
$n_g$ the number of outages in the year:

$$ \min Z \quad \text{s.t.} \quad NL_d + \sum_g \mu_g P_g\, m_{g,d} \le Z, \qquad
   m_{g,d} = \sum_{d'=d-L_g+1}^{d} \sigma_{g,d'}, \qquad \sum_d \sigma_{g,d} = n_g, \qquad m_{g,d} \le 1 $$

ASCII: `min Z; NL[d] + sum_g mu[g]*P[g]*m[g,d] <= Z; m[g,d] = starts in the last L[g] days; sum_d start[g,d] = n[g]`.

$Z$ (MW) is the highest stress of the year. A start is allowed only if the whole outage fits in the year.
`place_maintenance` (`backend/app/outages/placement_study.py`) already solves this by a rule: largest unit first, each
into the window with the lowest peak.

*Can today's maintenance feature do it?* Only in part. There are two features, and neither is enough:

| | PyPSA's `maintainable` in a solve | `place_maintenance` in the convergence study |
|---|---|---|
| Decides by | total cost | lowest peak of net load |
| Unit data | length, number and share, per unit | **one length for all units**, one outage each, always the full unit |
| Which units | the ones marked `maintainable` | all thermal units, or chosen carriers |
| Links and processes | yes | no |
| Problem | a binary per unit and snapshot: a MILP, refused with Force-LP | a loop, about 2 s for 100 units at hourly steps |
| Schedule is kept | yes: `generators_t.maintenance`, and `segments` from `build_maintenance` | start and weeks, for display only |
| Reaches another run | **no** | **no** |

So the chain needs: per-unit length, number and share in the rule, read from the columns that `set_maintenance` already
writes; daily steps; the limits below; links; a second pass that moves one unit at a time until
$Z$ stops falling; and the hand-off sheet. Rows that the user typed into the sheet are kept, and PASA plans around them.

The same small problem can be solved exactly as a one-bus PyPSA network with daily steps, `maintainable` units and $Z$
as an extra variable. That is the check for the rule, and an Advanced choice. The fixed schedule keeps MT an LP. ST is
an LP too, unless the model has `committable` units.

**Limits on the placement.** An outage runs its whole length without a break and must fit inside the horizon. On top of
that the user can set four kinds of limit, in one sheet, `RAGNAROK_MaintenanceRules` *(new)*, one row per limit:

| Column | Meaning |
|---|---|
| `rule` | `gap`, `group`, `crew`, `allowed` or `excluded` |
| `column`, `values` | Which units: a column of the sheet (`name`, `carrier`, `owner`, `bus`, `plant` ...) and its values, comma separated. Blank = all units. As in the Control Panel |
| `per` | For `group` and `crew`: one limit for each value of this column (`plant`, `owner`). Blank = one limit for all selected units together |
| `max_units`, `max_mw` | For `group` and `crew`: most units, or most MW, out at the same time |
| `min_days` | For `gap`: least days between two outages of one unit |
| `start`, `end` | For `allowed` and `excluded`: first and last day. `MM-DD` repeats every year and may cross New Year (`12-01` to `02-28`) |

It is ordinary model data: entered once, kept in the project, read and written through MCP with `get_sheet_page` and
`edit_sheet`, and described in `describe_project_file`. The crew and group limits count **all** units that are out,
also those of class `schedule` and `series`.

New symbols: $d$ a day, $G_j$ the units of limit $j$, $k_j$ its most units, $Q_j$ its most MW, $\Gamma_g$ the least gap
(days), $A_g$ the days on which unit $g$ may be out, $m^{fix}_{g,d}$ 1 when a unit of class `schedule` or `series` is
out on day $d$.

| Limit | Equation in the daily MILP | ASCII |
|---|---|---|
| Gap | $\sum_{d'=d-L_g-\Gamma_g+1}^{d} \sigma_{g,d'} \le 1$ | `starts of g in any L+gap days <= 1` |
| Same plant, or any group | $\sum_{g\in G_j} m_{g,d} \le \max(0,\ k_j - \sum_{g\in G_j} m^{fix}_{g,d})$ | `units of group out on day d <= k - already out` |
| Crew, units | the same equation, with $G_j$ the whole system, an owner or a region | as above |
| Crew, MW | $\sum_{g\in G_j} \mu_g P_g m_{g,d} \le \max(0,\ Q_j - \sum_{g\in G_j} \mu_g P_g m^{fix}_{g,d})$ | `MW of group out on day d <= Q - MW already out` |
| Periods | $\sigma_{g,d} = 0$ unless $\{d,\dots,d+L_g-1\} \subseteq A_g$ | `no start unless every day of the outage is allowed` |
| Inside the horizon | $\sigma_{g,d} = 0$ for $d > D - L_g + 1$ | `no start that would end after the last day` |

$A_g$ is all days, cut down to the `allowed` rows of the unit if it has any, minus its `excluded` rows. A unit counts as
one in $k_j$ also when only a share $\mu_g$ is out. If the user's own dates already break a limit, they are kept, a
warning names the days, and PASA adds nothing on those days.

**Units of one plant.** A `plant` column *(new, optional)* on the component sheet says which units belong together. When
it is filled, the setting `unitsOutPerPlant` (**1 to start**) holds per plant, without a row in the rules sheet. A `group` row with `per = plant`
changes it. The plant registry `RAGNAROK_PLANTS` is not used for this. Its parts are a gas and a steam turbine of one
block, and those normally go out together, which is the opposite of the rule.

**How the placement rule honours the limits.** For each unit it looks only at starts that break none of them, and among
those takes the one with the lowest peak, as before. Units with the fewest possible starts go first, then the largest.
The second pass moves a unit only to another permitted start. A rule of this kind can paint itself into a corner, so
when a unit has no start left, **the MILP is solved before anything is called impossible.**

**When not everything can be met.** Nothing is placed silently, and no limit is bent. Two steps:

1. The MILP is solved again with missing outages allowed: $\sum_d \sigma_{g,d} = n_g - q_g$ with $q_g \ge 0$ whole, and
   $\min \sum_g L_g q_g$. ASCII: `starts = n - q; minimise total days of outages not placed`. The units with $q_g > 0$
   are the ones that do not fit.
2. For each of them, one limit at a time is lifted. A limit that makes room for the unit is named.

The PASA stage then stops, and with it the chain: *"Maintenance cannot be placed for U3 (21 days) and U4 (21 days). It
would fit without: crew limit 'South' (1 unit); excluded period 06-01 to 08-31."* If no single limit is enough, the
message says so and lists all that bind. Preview already finds the simple cases without a solve: an outage longer than
the longest allowed period, or more outage days than the crew limit has in the year.

**Step 2: sample forced outages.** See §1.9.

**Step 3: measure adequacy.** With $N$ outage samples and available power $G_{n,t}$ (MW, storage included), and load
$L_t$ (MW):

$$ LOLE = \frac{8760}{H(T)}\sum_t w_t\,\frac{1}{N}\sum_{n=1}^{N} \mathbb 1[G_{n,t} < L_t] \quad [\text{h/yr}], \qquad
   \Delta R = \min\{x \ge 0 : LOLE(G + x) \le LOLE^{*}\} \quad [\text{MW}] $$

ASCII: `LOLE = 8760/H * sum_t w[t] * share of samples with G < L; dR = smallest firm MW x with LOLE(G + x) <= target`.

`compute_adequacy` gives LOLE. `_elcc_for_carrier` already searches for a firm MW amount by bisection, and the same
search gives $\Delta R$. Storage goes through `storage_dispatch`, reservoir inflow and spill included. PASA sees the system as **one bus**, as the adequacy
module does today, so it cannot see a shortfall behind a line. ST can. The setting `pasaNetwork` puts the buses into regions and counts what can pass between them
([ALGORITHM.md](./ALGORITHM.md#transmission-limits-in-pasa)). With `pasaReserve` on, $G_{n,t}$ is what is left after the operating reserve (1.10).

### 1.9 Forced outages in the dispatch

Today forced outages only feed LOLE and EUE after a solve. Dispatch and prices never see a unit fail. In the chain,
PASA hands whole outage years to ST.

**Drawing.** The two-state model of `sample_outage_masks` stays. With step $w_t$:

$$ p^{rep}_g = \min(1, w_t/\tau_g), \qquad p^{fail}_g = p^{rep}_g\,\frac{f_g}{1-f_g} $$

ASCII: `p_rep = min(1, dt/MTTR); p_fail = p_rep * f/(1-f)` (chance per step of being repaired, and of failing).
If `p_fail` goes above 1, the code scales both down, which keeps the long-run rate at $f_g$.

It always runs on hours, also when LT and MT use blocks. Three things are added:

- **Own random stream per unit and sample**, from the seed, the sample number and the unit's name. Then one sample can
  be drawn again alone, and adding a unit does not change the outages of the others. LT rounds can be compared fairly.
  The LOLE of PASA and the outage studies after a solve draw in the same way (since 2026-12-24).
- **Unit size.** A row of 5,000 MW that stands for ten units must not fail as one. A new optional column
  `outage_unit_mw` gives the size. The row then has $\max(1, \text{round}(P_g/\text{size}))$ units that fail
  independently, and $x_{g,t}$ is the share that is up. Blank means one unit. PASA warns if one unit is above
  `largeUnitWarnPct` of peak load (10 % to start).
- **Partial outages** (built, G1). A unit with `partial_outage_rate` has a third state in which `partial_outage_capacity_pu` of its capacity is left. The events of
  that state are rows of `RAGNAROK_OutageSamples` with `share_out` below 1. Equations: [ALGORITHM.md](./ALGORITHM.md#forced-outages-with-a-partial-state).
- **Links**, when their outage rate is filled in. The app's general rate still applies only to dispatchable generators.

**How many samples are dispatched.** PASA draws $N$ (`samples`, 200 to start), because that costs seconds. ST dispatches only $K$ of them,
because each one is a full ST run.

| $K$ | Choice of samples | What it is good for |
|---|---|---|
| 0 | none: ST uses $1-f_g$ as well | Fast runs. No outage ever happens, so no price spikes |
| **1** (standard) | the sample in the middle of the ranking | One realistic year for dispatch and prices. **An example, not an average** |
| **10** (detailed) | the ranking cut into 10 equal groups, one drawn at random from each | Averages and a range |

Samples are ranked by unserved energy in PASA's one-bus test (with `pasaNetwork`, the test on regions), and then by the smallest reserve margin. Because the
groups are equal, the plain mean over the $K$ runs is a fair estimate of the mean over all years:

$$ \bar X = \frac1K \sum_{k=1}^{K} X_k, \qquad SE \approx \frac{s_X}{\sqrt K} $$

ASCII: `mean = sum(X_k)/K; SE ~ s/sqrt(K)`. $X$ is any result (cost, CO2, price), $s_X$ its standard deviation over the
runs. The grouping makes the true error smaller than this, as a rule.

The setting `outagePick` says which samples ST gets. With $N$ samples ranked, the hardest first (rank 1), and $g = \lfloor N/K \rfloor$:

$$ U_n = \frac{8760}{\sum_t w_t}\sum_t w_t \max(L_t - G_{n,t} - S_{n,t}, 0), \qquad m_n = \min_t (G_{n,t} - L_t) $$

$$ r_k = k\,g + \lceil g/2 \rceil \ (\text{middle}), \qquad r_k = k\,g + 1 + u_k,\ u_k \sim \mathcal U\{0,\dots,g-1\}\ (\text{groups}), \qquad k = 0 \dots K-1 $$

ASCII: `U[n] = 8760/sum(w) * sum_t w[t]*max(L[t]-G[n,t]-S[n,t], 0); m[n] = min_t(G[n,t]-L[t]); middle: r = k*g + ceil(g/2); groups: r = k*g + 1 + random 0..g-1`.
$U_n$: unserved energy (MWh per year), $m_n$: smallest reserve margin (MW), $S_{n,t}$: what storage adds (MW).

| `outagePick` | Samples ST solves |
|---|---|
| `first` (start) | The first $K$ drawn. Nothing is ranked |
| `middle` | The middle of each of the $K$ groups. With $K = 1$: the middle of the ranking |
| `groups` | One at random from each group: the fair mean above |

**How results are shown.**

- **Yearly figures** (cost, CO2, generation, shed load, average price): mean, SE, lowest and highest. With 10 runs we
  do not show P5 or P95: there is too little data for them.
- **Prices:** mean per hour, and the band of the price duration curve over the runs.
- **Hourly views** (dispatch, flows, storage) always show **one** run: the one with cost nearest the mean. An average of
  ten dispatches is not a dispatch that can happen.
- **LOLE and EUE** always come from PASA's $N$ samples, never from the 1 or 10 in ST.

**By default MT gets the average, not a sample.** The link from PASA to MT can be set to `samples` instead.

- MT solves the whole year at once. Given a sample, it would know in January which unit fails in August, and would save
  water and gas for it. That is knowledge no operator has.
- With the average, one MT serves all samples. With `samples`, each sample has its own MT and ST, $K$ of each.

ST still knows the outages inside its own window, so a month window sees a trip up to a month ahead. Weekly or daily
windows reduce this. It is stated in the report.

**Run time.** $T$ is a stage's solve time and $c$ how many solves the Queue runs side by side:

$$ T_{chain} = T_{LT} + T_{PASA} + T_{MT} + \lceil K/c \rceil\; T_{ST}(c) $$

ASCII: `T_chain = T_LT + T_PASA + T_MT + ceil(K/c) * T_ST(c)`.

- Drawing is cheap. Measured here with today's sampler: 200 years, hourly, take 1.7 s for 100 units and 5.5 s for 300.
  Memory is the limit (526 MB for 300 units), so PASA draws in batches and keeps only the ranking.
- $K = 10$ costs ten ST runs. $T_{ST}(c)$ grows with $c$, as the solves share the cores. So the gain from running side
  by side must be measured (step c2).
- LT and MT stay single runs, whatever $K$ is.
- Disk: only the run shown in the hourly views is kept in full. The others leave their yearly figures and hourly prices.
  They can be made again exactly, because the sheet and the seed are stored.

### 1.10 Operating reserves

With the reserve option on (`reserveConfig`, `backend/market/market/reserves/`), LT, MT and every window of ST hold the reserve inside the solve, also in each
year of a pathway. A share of load is taken from the mean load of the time step, so LT and MT do not see the requirement of a short peak. A unit in
maintenance, on outage, switched off or outside its lifetime holds nothing; on average loss (LT, MT) it holds what is left of it. Each result has the
requirement, the reserve held and its price per MW and hour. A reserve that cannot be added stops the stage with the reason; a stage is never solved
without the reserve it was asked to hold.

PASA counts the reserve when the setting `pasaReserve` is `on` (off to start). The capacity kept as reserve then serves no load in LOLE and unserved energy, in the
missing firm capacity and the credits, and in the ranking of outage samples, and maintenance goes where room is left after the reserve. The requirement comes from
the same function as in a run. The largest unit counts with its rating also while it is out. The plan of maintenance and the chain results say whether the reserve
was counted, up to how many MW, or why not. Equations and what PASA does not check: [ALGORITHM.md](./ALGORITHM.md#operating-reserve-in-pasa).

LT takes the largest unit from the capacities it chooses (a linear form, one variable per period), and counts the reserve of the storage units it sizes.
So `largestUnit` asks for the same MW in LT, MT and ST. With a shortfall price (`shortfallPrice`, currency per MW and
hour) reserve may be missing at that penalty: every stage states how much, the chain results compare LT, MT and ST, and the penalty is part of the cost.
Without one the requirement must hold: when the providers that are left cannot hold it, the stage has no solution, also with load shedding on, and the
message says that the reserve may be the cause. Equations: [ALGORITHM.md](./ALGORITHM.md#operating-reserve). The reserve of every unit is stored by the hour
(`generators-r`, `storage_units-r`).

With several products (`reserveConfig.products`, up or down), LT, MT and ST hold all of them, and a unit does not use the same headroom, ramp or stored energy twice.
The chain results add the missing reserve over the products. PASA adds the requirements of the upward ones. Equations:
[ALGORITHM.md](./ALGORITHM.md#several-reserve-products).

Flexible demand holds reserve in LT, MT and ST when a product has `includeFlexDemand`
([ALGORITHM.md](./ALGORITHM.md#reserve-from-flexible-demand)). In LT and MT its calls keep only their total time and energy. PASA does not count it.

A product by region (`regionColumn`) has its requirement, prices and sharing in every region of LT, MT and ST ([ALGORITHM.md](./ALGORITHM.md#reserve-by-region)). PASA on one bus adds the
requirements of the regions and says so; with `pasaNetwork` on it refuses to count them (set `pasaReserve` or `pasaNetwork` to `off`).

### 1.11 Making the plan again during ST

MT makes its plan once, on the average outage loss. When many units fail, that plan is wrong, and `hard` then sheds load although something is left of the
limit. With `mtUpdate` on, ST stops before a window, MT is solved again from there to the end of the run, and the windows after it follow the new plan. The new MT
starts with the storage levels ST has, with what is left of every limit, and with the units that are out. Flexible demand and fuel contracts count what they have done so far.

| `mtUpdate` | When |
|---|---|
| `off` (start) | Never: the plan of the first MT holds to the end |
| `every` | After every `mtUpdateWindows` windows |
| `deviation` | When ST is more than `mtUpdatePct` away from a plan, or the capacity out in the coming window differs from what the plan assumed by more than `mtUpdateOutPct` |
| `both` | Either |

- **No foresight.** The new MT sees the outages of the coming window and its look-ahead, as ST does. After that it has their mean, given which units are out then.
- With `hard`, ST never leaves its plan and sheds load instead, so the distance to the plan says nothing. That is what `mtUpdateOutPct` is for.
- Each update is one MT solve over the rest of the run, with the settings of the MT stage. It is not kept in History.
- It is a setting of how a rolling run follows its plans, so it works in a rolling run without Run chain too, and *Run ST again* may change it.
- A limit whose rest fits into one window needs no plan and keeps its old one. When the new MT has no solution, the old plan stays and the run says so.
- `result.chainUpdates` has the window, time, reason, plans and seconds of every update. The chain results and `get_chain_run` show them, and how many there were in each
  outage sample. `chainFollow` compares every window with the plan it followed.

Equations: [ALGORITHM.md](./ALGORITHM.md#plans-made-again-during-a-rolling-run). Measured effect: step G5 in [STATUS.md](./STATUS.md).

### 1.12 Day-ahead and real time in ST

With `dayAheadConfig` on, every ST window is solved with the forecast first and then operated with the actual values
([ALGORITHM.md](./ALGORITHM.md#day-ahead-and-real-time)). Both stages follow the plans of MT. LT, PASA and MT, also an MT made again during ST, are solved without it. With
outage samples, `outages` = `surprise` hides an outage from the day-ahead stage until it has begun, and from an MT made again too: that MT knows the outages that began before it, with their end, and
takes the mean for the rest. It starts from what real time left: levels, limits, fuel contracts and flexible demand.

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

In the templates only the PASA to LT loop runs by itself. It has a clear measure and a clear end. A loop is part of the
structure (§3.3), so the user can switch it off or change its rounds. ST to MT and ST to LT are not offered as loops until
we have seen real cases: they can swing back and forth.

### 2.2 The LT and PASA loop

LT gets one extra row. $\kappa_i$ is the capacity credit of asset $i$ (per unit, from `build_elcc`; thermal: $1-f_g$),
and $k$ counts the rounds:

$$ \sum_i \kappa_i P_i \ge R^{(k)}, \qquad R^{(0)} = 0, \qquad R^{(k+1)} = \sum_i \kappa_i \hat P_i^{(k)} + \Delta R^{(k)} $$

ASCII: `sum_i kappa[i]*P[i] >= R_k; R_0 = 0; R_(k+1) = sum_i kappa[i]*P_hat_k[i] + dR_k`.

The credits are set after round 0 and then **kept**. So $R$ can only rise, and the loop cannot swing. If a credit was
too high, the next round sees the rest and adds it. From round 1, LT also sees PASA's maintenance.

Stop at the first of these:

1. $LOLE \le LOLE^{*}$: done.
2. $\Delta R$ below `toleranceMw` or `tolerancePct` of peak load: done, within tolerance.
3. Round limit `maxRounds` reached: stop, go on with the best round, and flag it.
4. LT infeasible: no permitted build meets the need. Stop and report $\Delta R$.

The final LOLE is always the one PASA measured on the final capacities. It is never inferred from the credits.

Over investment periods (step d, U4) the target holds in every period $p$, each with its own credits and need, over the assets $A_p$ that exist in it:

$$ \sum_{i \in A_p} \kappa_{i,p} P_i \ge R_p^{(k)} \quad \text{for every } p \text{ that has missed the target} $$

ASCII: `sum_(i in A_p) kappa[i,p]*P[i] >= R_k[p] for every period p that has missed the target`.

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
- no unit has a must-run level. An outage also lifts that level, which can make a year cheaper;
- costs and efficiencies are constant inside each block, since a mean of products is not a product of means;
- standing losses are negligible inside a block;
- both stages were solved to optimality, up to the solver tolerance.

**With outages** the bound still holds. The average of $N$ feasible outage years is feasible for the average
availability, so the derated LT cost is not above the *expected* full-solve cost. $C_{chain}$ is then the mean over the
$K$ ST runs and carries its SE. With $K = 1$ the gap is only an example, and the report says so.

The gap is an **upper limit** on what the chain loses. Part of it is only coarse time steps, which no chain can avoid.
When a maintenance or adequacy rule is active, the gap also contains the cost of that rule, and the report says so.

---

## 3. Storage, settings, screen and MCP

### 3.1 Where it lives: an extension of the PyPSA layer

The chain is built in `backend/run/engine/`, on PyPSA's own objects. It is not a second engine beside it.

| Layer | What is there | Knows about |
|---|---|---|
| `backend/market/structure/stages/chain/` *(new)* | one function per stage, the hand-offs, the path rule, and `optimize_chain(n, definition)` | `pypsa.Network` only |
| `backend/pypsa/reliability.py` *(new)* | the number work that PASA needs, moved from `backend/results/analysis/reliability/`: `sample_outage_masks`, `place_maintenance`, `storage_dispatch`, `compute_adequacy`. The study modules import it from there | arrays and `pypsa.Network` |
| `backend/market/structure/stages/chain/` *(new)* | the definition and its check, templates, queue, stored runs, report, HTTP | the app |

- Every solve is PyPSA's own call: `n.optimize(...)`, with the path rule in `extra_functionality`, `n.cluster.temporal`
  for blocks, `p_max_pu` for outages. There is no new solver interface and no changed PyPSA source.
- A hand-off is written back as normal PyPSA attributes where one exists (`p_nom`, `p_max_pu`, `ramp_limit_down`,
  `state_of_charge_initial`). Only the paths need their own table.
- `optimize_chain` runs all stages in one process, the way PyPSA's `optimize_with_rolling_horizon` does. Tests and
  notebooks use it. The app calls the same stage functions, one run at a time, so a stage can be stopped, stored and
  repeated. A test checks that both ways give the same cost.
- The core run code must not import feature modules (`test_module_hooks.py` guards this). That is why the sampling code
  moves down and not the other way.

### 3.2 One chain, linked runs

A chain is a set of normal runs with a shared tag. There is no new result store.

| Where | What is added |
|---|---|
| Run options | `options.chainStage` *(new)*: `{chainId, stage, round, sample, period, history}`, set by the app, never by the user |
| Run file `_kv.meta` (`build_run_meta`) | `chain`: the same tag, so History can group runs |
| Run result | `chainHandoff`: the table this stage gives on. `chainReport`: gap, deviations, flags, sample results (last stage) |
| Queue | **one item per chain**. Its stage runs are listed under it, with their own state, log and progress |

- Link by `chainId` + `stage` + `round`. **Not by run name**: `rename_run` changes the name, which is the run's only
  identity today.
- `history` carries a short summary of the earlier stages. So the last run can write the full report even if a parent
  was deleted.
- **Built:** LT, MT and ST runs carry `chain` `{id, stage}`, in a pathway also `period` for MT and ST. History puts the runs of one chain
  together under one heading.
- The hand-off is copied into the child's workbook. Deleting a parent never breaks a child.

**Flow.** Submitting stores the base model once and makes one chain item. Its stages are child entries, and those whose
parent has not finished have the new status `waiting`. `_queue_pump` starts only entries that are ready. When a stage
finishes, a small coordinator *(new)* reads its hand-off and releases, repeats or stops the next stage. The
child's model is built in the solve worker, not in the server's event loop. The base model is frozen at submit, as
`_resolve_payload_model` does today, so later edits cannot change a running chain. Queue state is on disk already, so
a chain survives a restart like a single run does. Cancelling the item cancels the stages that have not finished.
The $K$ ST runs are ready at the same time, so they use the Queue's normal side-by-side limit.

### 3.3 The chain definition

**Start simple.** The user picks a template and presses Run. Opening the *Chain* tab shows the same template as a
structure that can be edited.

**Built (a3).** One chain per project: `{version, stages, links}`, without `chains`, `name`, `template` or `loops`.

| Part | Built | Not built |
|---|---|---|
| Stages | `invest`, `adequacy`, `dispatch`, `rolling`. LT and PASA can be left out. The order in `stages` is the running order | Another order than LT, PASA, MT, ST; two stages of one kind; a chain without MT or ST. The check refuses them at the card |
| Settings of a stage | Every chain setting it uses, by its key: LT `ltStepHours`, `ltCommitment`; PASA the settings of placement and of the reliability target; MT `stepHours`, `commitment`, `minStorageHours`, `inflowScenarios`, `cascadePlans` and the settings `sddp...`; ST its windows and the settings of forced outages. The stage's own value goes over the module's, and one left out is the module's | Unit commitment and time step of ST: they are those of the run |
| Links | `yearly_limits` and `storage_level` from MT to ST, with `target` (`band`), `hard`, `price`. `capacities` and `maintenance` are filled in and always `fixed` | `at_least`; `outages`, `firm_capacity` and `storage_start` as links. The first two are the settings `outages` (ST) and `adequacyLoop` (PASA) |
| Templates | `backend/market/structure/stages/chain/templates.py`: four choices of stages times four levels | Own templates under a name |

The rest of this section is the whole design; where it differs, the table above says what works today.

**Data is entered once, in the model sheets.** The structure never repeats a number that the model holds.

| Data | Where |
|---|---|
| Outage rate and repair time | generators columns `forced_outage_rate`, `mean_time_to_repair` |
| Partly out: share of time, capacity left, mean length | columns `partial_outage_rate`, `partial_outage_capacity_pu`, `partial_outage_repair_hours`, optional |
| Size of one unit inside a row | column `outage_unit_mw` *(new)*, optional |
| Planned maintenance, dates open | `maintainable`, `maintenance_duration`, `maintenance_events`, `maintenance_pu` |
| Planned maintenance, dates fixed | the `p_max_pu` series, or rows in `RAGNAROK_MaintenanceSchedule` |
| How a unit's zeros are read | column `maintenance_source` *(new)*, optional |
| Limits on placement | sheet `RAGNAROK_MaintenanceRules` *(new)*, and column `plant` *(new)*; both optional |
| Yearly and period limits | `global_constraints`, `e_sum_max`, `RAGNAROK_PeriodBudgets` |
| Solver, carbon price, load shedding | the project's run settings, used by every stage |

#### The schema

```json
{"version": 1, "enabled": true, "active": "c1",
 "chains": [{
   "id": "c1", "name": "Standard MT-ST with outages", "template": "standard",
   "stages": [
     {"id": "pasa", "kind": "adequacy", "label": "PASA", "settings": {"samples": 200, "seed": 42, "maintenance": "rule"}},
     {"id": "mt",   "kind": "dispatch", "label": "MT",   "settings": {"stepHours": 3}},
     {"id": "st",   "kind": "rolling",  "label": "ST",   "settings": {"window": "month", "lookaheadHours": 72}}],
   "links": [
     {"from": "pasa", "to": "mt", "quantity": "maintenance",   "method": "fixed"},
     {"from": "pasa", "to": "st", "quantity": "maintenance",   "method": "fixed"},
     {"from": "pasa", "to": "mt", "quantity": "outages",       "method": "average"},
     {"from": "pasa", "to": "st", "quantity": "outages",       "method": "samples", "settings": {"count": 1}},
     {"from": "mt",   "to": "st", "quantity": "yearly_limits", "method": "target",  "settings": {"band": 0.25}},
     {"from": "mt",   "to": "st", "quantity": "storage_level", "method": "target",  "settings": {"band": 0.25, "minStorageHours": 48}},
     {"from": "mt",   "to": "st", "quantity": "storage_start", "method": "fixed"}],
   "loops": []}]}
```

**The order comes from the links** (design; today it is the order of `stages`). A stage runs when all stages that feed it are done. The order in `stages` is only
the order on screen. So two stages without a link between them can run side by side. One optional field sits on the chain
itself: `gapWarnPct` (2), the gap above which the report warns.

#### Stage kinds

| `kind` | What it does | Settings (default) | Produces |
|---|---|---|---|
| `invest` (LT) | One LP, capacities free | `stepHours` (4), `multiYear` (false) | `capacities`, `yearly_limits`, `storage_level`, `storage_start`, all with prices |
| `adequacy` (PASA) | Maintenance, outage samples, LOLE (§1.8, §1.9) | `samples` (200), `seed` (42), `maintenance` (`rule`, `milp`, `none`), `loleTarget` (h/yr, stated by the user) | `maintenance`, `outages`, `firm_capacity` |
| `dispatch` (MT) | The whole year in one solve, capacities fixed | `stepHours` (3), `commitment` (`off`, `relaxed`, `full`) | `yearly_limits`, `storage_level`, `storage_start`; with prices unless `commitment` is `full` |
| `rolling` (ST) | The year in windows | `stepHours` (1), `window` (`month`, `hours`), `windowHours` and `overlapHours` (no default: needed for `hours`), `lookaheadHours` (72), `commitment` (`full`) | `yearly_limits`, `storage_level`, **without prices** |

A kind can be used more than once. Example: a weekly `rolling` stage with 3 h steps, then a daily one with 1 h steps.
PASA always works on hours.

#### What can pass, and how

The first method is the default.

| `quantity` | Methods | May go to |
|---|---|---|
| `capacities` | `fixed`; `at_least` (a lower bound on each asset) | `fixed`: every kind. `at_least`: `invest` only |
| `maintenance` | `fixed` | `invest`, `dispatch`, `rolling` |
| `outages` | `average`, `samples` (`count`) | `average`: `invest`, `dispatch`, `rolling`. `samples`: `dispatch`, `rolling`. In the standard templates ST gets `samples` |
| `yearly_limits` | `target` (`band`), `hard`, `price` | `dispatch`, `rolling` |
| `storage_level` | `target` (`band`, `minStorageHours`), `hard`, `price` | `dispatch`, `rolling` |
| `storage_start` | `fixed` | `dispatch`, `rolling` |
| `firm_capacity` | `at_least` | `invest`, inside a loop |

No link means nothing passes. A stage without a `yearly_limits` link treats limits as a plain run does today.

#### Loops

`{"link": {"from": "pasa", "to": "lt", "quantity": "firm_capacity"}, "maxRounds": 4, "toleranceMw": 1}`. A loop names
the one link that goes backwards. It stops by the rules of §2.2. In the first version that link must be
`firm_capacity`; a `maintenance` link from the same PASA to the same LT may go with it.

#### What is checked

The check runs on save, on preview and on submit, in one function (`definition.examine`). It returns every problem with its stage or link.
`POST /api/chain/definition` refuses a structure that cannot run. The tab keeps it in the project while the user is still putting it
together, shows each problem at its card, and does not run it:

| Problem | Message (example) |
|---|---|
| The source does not produce the quantity | "Link MT -> ST: a dispatch stage does not produce maintenance. It produces yearly_limits, storage_level, storage_start." |
| `target` or `price` from a source without prices | "Link Week -> Day: target needs a price, and a rolling stage gives none. Use hard." |
| Method or target kind not in the table above | "Link LT -> ST: at_least is only for invest stages." |
| A circle without a loop | "LT -> PASA -> LT is a circle with no stop rule. Add a loop to the firm_capacity link." |
| Two links bring the same quantity to one stage | "ST gets yearly_limits from LT and from MT. Keep one." |
| Unknown or repeated stage id, unknown setting, value outside its range | names the field and the allowed values |
| `invest` followed by a stage without its `capacities` | "ST runs after LT but has no capacities link, so it would use the old capacities." |
| No stage that solves | "Add a dispatch, rolling or invest stage." |

Built rows: unknown or repeated id, unknown setting, value outside its range, method not in the table, a quantity the source does not
produce, the same quantity twice, and no stage that solves. Built for now as a refusal: a stage that would run after a later kind, a second stage of a kind, `loops`,
and `adequacyLoop` without LT. A missing `capacities` link cannot happen, because it is filled in. `target` from a source without prices cannot
happen while only MT makes plans.

Checks that need the model run on preview and submit only: something to invest in, an outage rate when outages pass,
load shedding on, and no refused mode (§8).

#### Templates

A template is a chain definition shipped with the app. The user picks **which stages** and **a level**, and gets a copy.
After that it is an ordinary chain; one that still equals a template is recognised as it. Saving one's own chain under a name is the same as making a template for the project.

| | Fast | **Standard** | Detailed |
|---|---|---|---|
| LT step | 6 h | 4 h | 3 h |
| MT step | 6 h | 3 h | 2 h |
| Outages in ST | `average` | `samples`, 1 | `samples`, 10 |
| Maintenance | rule | rule | small MILP, daily steps |
| ST window | month + 3 days | month + 3 days | month + 7 days |
| Unit commitment in ST | relaxed (LP) | as in the model | as in the model |
| PASA to LT rounds | 1 | 4 | 4 |

A fourth level, *project settings*, states no number at all. With all four stages it is the chain of a project that never chose one. Unit commitment in ST is not
in the built templates, because it is a setting of the run. *PASA to LT rounds* is `maxRounds`, which acts when the reliability target is on; no template switches it on.

The numbers are first guesses, and only starting values. Steps a2 to c2 measure their effect, and the tab shows it beside each one. A template may change with an app
update. A chain in a project does not: it is a copy. Each run also stores the whole definition it used.

#### Every number is a setting

**No number of the chain is decided in code.** Each one below has a name, a place where the user sets it, and a starting
value. A template fills in its starting values, the tab shows them as such, and the user can change every one. All are
saved in the project and can be read and written through MCP. A run stores the values it used. A number found later that
is not in this table gets a row and a setting before it is used.

*Built* means it can be set today, on the *Chain* tab and with the MCP tool `set_chain_settings` (one plan: `set_chain_path`).
The others come with the step that uses them, with screen and MCP in the same step.

| Name | What it sets | Where | Unit | Starting value | State |
|---|---|---|---|---|---|
| `method` | How a run follows a plan (§1.6) | module; each plan; each link | - | `target` | built (module, plan) |
| `band` ($\delta$) | Width between the two prices of `target` | module; each plan; each link | share of the price, 0 or more | 0.25 | built (module, plan) |
| `price` | The plan's own price $\lambda_b$, $v_s$ | each point of a plan | currency per MWh or tCO2 | from the stage before | built |
| `priceFloor` | Price of leaving a plan whose price is 0 | module | currency per MWh or tCO2 | 0.01 | built |
| `priceCapShare` | Highest price, as a share of what avoided load shedding is worth | module | share, 0 or more | 0.9 | built |
| `priceCap` | Highest price itself; it goes before `priceCapShare` | module | currency per unit | not stated | built (module) |
| `unusedLimit` | How a plan spreads what MT leaves unused of a `<=` limit: `hours`, or `use` (in proportion to the use) | module | - | `hours` | built (module) |
| `splitLimits` | How a limit over several investment periods is divided: by `use` in LT, or by `years` | module | - | `use` | built (module) |
| `negativeWaterValues` | A stored unit worth less than 0: planned as 0 (`zero`) or with its value (`keep`) | module | - | `zero` | built (module) |
| `mtUpdate` | Make the plan again while ST runs (§1.11): `off`, `every`, `deviation` or `both` | module | - | `off` | built (module) |
| `mtUpdateWindows` | After how many windows (`every`, `both`) | module | number | 4 | built (module) |
| `mtUpdatePct` | Distance to a plan above which it is made again (`deviation`, `both`) | module | % of the plan's largest value | 5 | built (module) |
| `mtUpdateOutPct` | Capacity out, against what the plan assumed, above which it is made again (`deviation`, `both`) | module | % of peak load | 5 | built (module) |
| `minStorageHours` | Smallest storage that gets a level plan; natural inflow always does | module; `storage_level` link | h at full power | 48 | built (module) |
| `inflowScenarios` | `off`; `on`: solve MT for each inflow scenario and pass on the mean; `sddp`: pass on the future cost of water when the next inflow is not known. The scenarios are in the sheet `RAGNAROK_InflowScenarios` | module; `dispatch` stage | - | `off` | built (module) |
| `sddpStageHours`, `sddpWindowEnds` | Length of a stage; also a border where an ST window ends | module; `dispatch` stage | h, - | 168, `on` | built (module) |
| `sddpPersistence` | Chance that the scenario of a stage goes on in the next one; otherwise drawn anew | module; `dispatch` stage | 0 to below 1 | 0 | built (module) |
| `sddpSamples`, `sddpIterations` | Paths per iteration; most iterations | module; `dispatch` stage | number | 4, 100 | built (module) |
| `sddpTolerancePct`, `sddpStableIterations` | When it ends | module; `dispatch` stage | %, number | 1, 5 | built (module) |
| `sddpSimulations`, `sddpConfidencePct`, `sddpSeed` | Simulated paths, confidence of the interval, random seed | module; `dispatch` stage | number, %, - | 200, 95, 42 | built (module) |
| `sddpPenalty` | Price of a level that cannot be kept | module; `dispatch` stage | x the highest cost | 10 | built (module) |
| `cascadePlans` | Level plans for the reservoirs of a hydro cascade: `off` or `on` | module; `dispatch` stage | - | `off` | built (module) |
| `stepHours` | Time step of a stage | module for MT; each stage | h | 3 for MT, then by template | built for MT (module) |
| `commitment` | Unit commitment in MT: `off` or `relaxed` | module; each stage | - | `off` | built for MT (module) |
| `window`, `windowHours`, `lookaheadHours` | ST windows | `rolling` stage | -, h, h | month, none (needed for `hours`), 72 | a2 |
| `gapWarnPct` | Gap above which the report warns | chain | % | 2 | a2 |
| `outages` | Forced outages in the chain: `off`, `average`, `samples` | module | - | `off` | built (module) |
| `loleSamples` ($N$), `loleSeed` | Outage samples drawn by PASA for LOLE, and their random seed. $N$ is also how many are ranked for ST | module | number, - | 200, 42 | built (module) |
| `outageSamples` ($K$) | Samples dispatched in ST | module | number | 10 | built (module) |
| `outagePick` | Which samples ST solves: `first`, or from PASA's ranking `middle` or `groups` | module | - | `first` | built (module) |
| `outageSeed` | Random seed of the samples | module | - | 42 | built (module) |
| (removed) `defaultOutageRate`, `defaultRepairHours` | A unit that states no outage data has no outage; one that states only a rate or only a repair time stops the run | - | - | - | removed |
| `largeUnitWarnPct` | Single unit that triggers a warning | module | % of peak load | 10 | built (module) |
| `zeroRunHours` | Run of zeros in `p_max_pu` that is read as maintenance | `adequacy` stage; each unit with `maintenance_source` | h | 24 | c |
| `pasaReserve` | Keep the operating reserve free in LOLE, ranking and maintenance: `off` or `on` | module; `adequacy` stage | - | `off` | built (module) |
| `pasaNetwork` | Transmission limits in LOLE and ranking: `off`, `column` (regions from a column of `buses`) or `auto` | module; `adequacy` stage | - | `off` | built (module) |
| `pasaRegionColumn`, `pasaRegions` | The column; the number of regions for `auto`. $n$ regions have $2^n-1$ cuts | module; `adequacy` stage | -, number | blank, 5 | built (module) |
| `minGapDays` | Least time between two outages of one unit | `adequacy` stage; `gap` rows of `RAGNAROK_MaintenanceRules` | days | 0 (no limit) | c |
| `unitsOutPerPlant` | Units of one `plant` out together | `adequacy` stage; `group` rows | number | 1 | c |
| `crewMaxUnits`, `crewMaxMw` | Units or MW out at the same time | `crew` rows | number, MW | none | c |
| `adequacyLoop` | Build to the reliability target: `off` or `on` | module | - | `off` | built (module) |
| `loleTarget` ($LOLE^{*}$) | Adequacy that PASA asks for | module | h per year | not stated | built (module) |
| `reliabilityMeasure`, `eueTarget` | `lole`: the target is `loleTarget`. `eue`: it is `eueTarget`, unserved energy | module | -, MWh per year | `lole`, not stated | built (module) |
| `pasaPowerFactor` | MW that one MVA of a line or transformer carries in PASA | module | MW per MVA | 1 | built (module) |
| `outageRankBy` | What PASA ranks outage samples by first: `unserved`, `hours` or `margin` | module | - | `unserved` | built (module) |
| `outageShown` | The sample stored as the ST run, by cost: nearest the `mean`, `median`, `highest`, `lowest` | module | - | `mean` | built (module) |
| `maxRounds` | Most times LT is solved again; 0 = only measure | module | number | 4 | built (module) |
| `toleranceMw`, `tolerancePct` | $\Delta R$ below which the loop is done; the larger one counts | module | MW, % of peak load | 1, 0.1 | built (module) |
| `creditSteps` | Halvings of the search for one capacity credit (wind, solar, storage units); $n$ steps find it to $2^{-n}$ | module | number | 10 | built (module) |

What is known about the effect of a number is shown beside it, from measurements only. For the band: with the tightest
CO2 cap tested, 0.25 cost 5 to 9 % more and shed load; 0.5 stayed under 0.1 % (§1.6).

Not in the table: solver tolerances, and tolerances that only decide when two numbers count as equal. They do not change
how the chain behaves.

#### Where it is stored

| Place | Content |
|---|---|
| Project (`_app_state`) | key `ragnarok:chain:definition` *(new)*: the JSON above. Any `ragnarok:` key travels with the project, so this needs no new storage |
| One run only | `options.chainConfig` *(new)* replaces the project's chain for that submit, as `options.controlSwitches` does |
| `RAGNAROK_RunSettings` | two rows, `chain` (true/false) and `chainName`. The structure itself travels in `RAGNAROK_AppState` |

This is how the Control Panel module works today (`ragnarok:control-panel:rules`, `backend/market/policy/constraints/control_panel/`), and the
chain module copies that pattern.

### 3.4 Running one stage again

| Wish | How it works |
|---|---|
| Same stage, same inputs | The child's workbook holds its hand-off. Re-run the queue item as today |
| Same stage, other settings (for example a longer look-ahead) | New run from the stored child model, same `chainId`, `round` + 1 |
| One outage sample only | Draw it again from seed and number, run ST for it alone |
| This stage and all after it | The coordinator starts at that stage with the stored parent hand-off |
| My own numbers | Edit `RAGNAROK_ChainPaths` or `RAGNAROK_MaintenanceSchedule` in the workbook, then run ST alone |

A re-run stage marks the stages after it as **out of date** until they are solved again.

### 3.5 The *Chain* tab

**Built with a1:** the tab with the plans of `RAGNAROK_ChainPaths` (points, method, band) and the module settings.

**Built with a3** (`Compose.tsx`, `composition.ts`): under *Run the chain* a template menu, one card per stage in running order (kind, own settings,
*Earlier*, *Later*, *Remove*), *Add a stage*, and the table of what passes with method and band. Each problem stands at its card or
link, checked by the backend after every change, and *Run chain* waits until there is none. Kinds, settings, methods and
templates come from `GET /api/chain`. The switches for LT and PASA add and remove a card. Those for forced outages and the reliability target change the card that
states the setting, else the project's setting. Not built: a chain name, drag to move, drawn arrows, and *Solve as a chain* on/off.

**Built with d:** for a pathway the results have a table of the investment periods (investment, MT and ST cost, gap, load shed, weighted total), a
button per period that shows its runs, and one capacity column per period. *Check* names the periods.

The whole design:

A first-party module with the id `Chain` *(new)*, built like the Control Panel: `src/market/structure/stages/chain/ChainView.tsx`, an item in
`src/market/structure/stages/menu.tsx`, a line in `App.tsx`, and the id in `backend/plugins/tab_modules.py`.

| Area | What it shows |
|---|---|
| Top | Chain name, *New from template* (stages and level), *Solve as a chain* on/off, *Preview*, *Run* |
| Middle, left to right | One card per stage in running order, with kind, step and the two or three main settings. *Add stage*, drag to move. Arrows are drawn from the links |
| Below | The links as a table: from, to, quantity, method. The method is a menu that offers only what is valid for that pair |
| Side | Every setting of the selected stage, link or loop, with unit and default |
| Bottom | The check, live: errors by stage or link, and what Preview says (number of solves, rows per solve) |
| *Last run* | Planned against actual path, gap, LOLE, range over outage samples, flags |

The tab needs no graph library: the frontend has none, and cards in a row with drawn arrows are enough.

Elsewhere: the Queue shows **one item per chain** with its stage runs under it (waiting, running, done, flagged), ST
samples folded into one line ("ST 4 of 10"), and *Run again* per stage. History folds the runs of one chain under one
line. The Settings tab only says that a chain is on and links to it. Hiding the tab does not switch the chain off, and
the run notes say that a chain was used.

### 3.6 HTTP and MCP

**Built with a1:** `GET /api/chain/paths`, `POST /api/chain/paths/set`, `/paths/delete` and `/settings`, with the tools
`get_chain_paths`, `set_chain_path`, `delete_chain_path` and `set_chain_settings`. Still to come:

| Endpoint *(new)* | MCP tool *(new)* | Kind |
|---|---|---|
| `GET /api/chain` (built) | `get_chain_definition` | read: the project's chain, its problems and template, all templates, and the tables of §3.3 as data |
| `POST /api/chain/preview` | `preview_chain` | read: checks a definition; running order, number of solves, errors |
| `POST /api/chain/definition` (built) | `set_chain_definition` | write a definition or a template, `confirm=true`; same check; open browsers update. `apply: false` only checks |
| `POST /api/chain/submit` | `submit_chain` | write, `confirm=true` |
| `GET /api/chain/runs`, `GET /api/chain/runs/{id}` | `list_chain_runs`, `get_chain_run` | read: state, hand-offs, gap, flags |
| `POST /api/chain/runs/{id}/rerun` | `rerun_chain_stage` (`stage`, `sample`, `andAfter`) | write, `confirm=true` |
| `POST /api/chain/runs/{id}/cancel` | `cancel_chain` | write |
| `GET`, `POST /api/chain/inflow-scenarios` (built) | `get_inflow_scenarios`, `set_inflow_scenarios` | read and write the inflow scenarios of MT and their series |
| `GET /api/chain/water-values` (built) | `get_water_values` | read: value of water per scenario, mean and spread; with SDDP also bounds, simulated cost, range of levels and the future cost by level |

The definition is plain data, so an agent can build any structure the tab can. Browser and server use one check: the tab
calls `preview`, and holds no second copy of the rules.

Existing tools carry the rest: `describe_run_options(key="options.chainConfig")`, `set_run_settings`,
`get_study_result(study="chain")`, `compare_runs`. Recipe for the tool catalogue: `get_chain_definition ->
preview_chain -> set_chain_definition(confirm=true) -> submit_chain(confirm=true) -> get_chain_run`.

`backend/tests/mcp/test_mcp_coverage.py` already fails when an endpoint, run option or study has no tool. So MCP support
ships in the same step as each feature.

---

## 4. What exists, what is missing, what is wrong today

### 4.1 Parts

| Need | Exists | Missing |
|---|---|---|
| Windows with look-ahead | `optimize_windows` (both kinds, stops at a failed window; step 0) | a replaceable solve per window (§6) |
| Limits tracked across windows | `period_budgets.window_rhs`, `carry_whole_run_limits`; following a path: `market/structure/stages/chain/paths.py` (step a1) | - |
| Storage target at a window's end | `terminal_soc_hook`, last window only; every window from a path: `market/structure/stages/chain/paths.py` (step a1) | - |
| Coarse time steps | `temporal_cluster` (`backend/model/time/temporal_cluster.py`) | a call inside a run; today it rewrites the workbook |
| Fixed capacities | `run_two_stage`, `apply_model_overrides` | from one run to another, with different time steps |
| Maintenance | PyPSA `maintainable`; `place_maintenance` | per-unit data in the rule, and a schedule that reaches the dispatch (§1.8) |
| Forced outages | `sample_outage_masks`, for LOLE only | samples in the dispatch, unit sizes, links, ramp handling (§1.9) |
| Adequacy | outage sampling, ELCC, convergence | running without an LP, feedback to LT |
| Multi-year | `pathway.py`; one year as a single-year model: `market/structure/stages/chain/periods.py` (step d) | the PASA loop over several periods |
| Linked runs | queue, run store, scenarios | a chain tag, waiting items, coordinator |

`run_two_stage` is the nearest thing to a chain today. Both its stages use the same hourly snapshots in one process.
It removes the mix of binaries and investment, but not the size of the problem. It also cannot lead into rolling,
which refuses extendable assets.

### 4.2 What today's runs get wrong

Points 4, 5, 7 and 8 are **fixed in step 0**. They were reproduced first, and the numbers are from those runs. The others
were read in the code and stay open.

**1. A yearly limit under rolling is kept, but badly spread.** The limit itself is safe:
`carry_whole_run_limits` (`backend/market/policy/limits/period_budgets.py:268`) tracks CO2 caps and energy sums over the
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

**2. Limits written as custom constraints follow a weaker rule. Fixed in step a1, except DSL lines.** `carrier_max_gen`,
`carrier_min_gen` and `max_load_shed` are now budgets that carry over. DSL lines still get a flat hour share with **no carry-over** (`custom_constraints.py:261` and `:275`,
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

**4. The automatic end-of-run penalty could shed load. Fixed.** `auto_terminal_penalty` was twice the dearest generator
cost, and the load-shedding generators counted as generators. So the penalty was $2 \times VOLL$. In a 12 h example that
lacks 60 MWh, the run shed 260 MWh to refill the storage. Now it is
$\min(2 \times \text{dearest real cost},\ 0.9\,\eta\,VOLL)$, with the carbon price in the cost, and the run sheds 60 MWh.

**5. Maintenance under rolling repeated in every window. Refused now.** PyPSA sets "number of starts =
`maintenance_events`" for each solve. One 3 h outage became 9 h over three windows. The run now stops with a message that
points to *Relax maintenance*. Step c1 gives the real answer, a fixed schedule.

**6. PASA-style maintenance goes nowhere.** `build_convergence` places the outages and uses them in its own sampling.
The result holds only unit, start and weeks, for display (`convergence.py:578`). No dispatch run ever sees it.

**7. Outage rates per unit were dropped. Fixed.** The network build keeps PyPSA's own columns only, so
`forced_outage_rate` and `mean_time_to_repair` never reached the adequacy studies, and every unit got the global rate.
`unit_outage_rates` (`backend/app/outages/outage_rates.py`) now reads them from the sheet for all three studies. A stated
0 means "never fails". A value that cannot be a rate is named in the run notes.

**8. A failed window did not stop a rolling run. Fixed.** Both loops logged a warning and went on from a storage level
that was never solved. `optimize_windows` (`backend/run/engine/rolling.py`) now stops there, keeps the earlier windows, and
names the failed one. If the first window fails, the run is an error.

**9. Nothing links runs.** Sizing with one run and dispatching with another means copying capacities by hand.

---

## 5. Build order

Bottom-up, single year first, after a step 0 with repairs. The composable structure changes the order little: the
definition comes with the first linked run (a2), the tab right after it (a3), and each later step adds a stage kind or a
method to both.

| Step | What the user gets | Needs |
|---|---|---|
| **0** Repairs **(done)** | Rolling and adequacy results that can be trusted | - |
| **a1** Path rule **(done)** | A rolling run that follows a plan for limits and storage, by `target`, `hard` or `price` | 0 |
| **a2** Definition and MT to ST | A chain as data (kinds `dispatch`, `rolling`), checked, run and read through MCP, with the gap | a1 |
| **a3** The tab | Compose, check and run it on screen; templates | a2 |
| **b** LT first **(done)** | Kind `invest`: investment on coarse steps, checked hour by hour | a2 |
| **c1** PASA maintenance **(done)** | Kind `adequacy`: maintenance that the dispatch obeys | a2 |
| **c2** Outages in ST **(done)** | Dispatch and prices that see units fail, with a range | c1 |
| **c3** Loops **(done)** | `loops` with stop rules: a build that meets a reliability target | b, c1 |
| **d** Multi-year **(done)** | A pathway with each year run hourly | b |
| **e** Faster ST **(set aside by the user, 2026-12-16)** | Same answers, less time (§6) | a2 |

c1 and c2 do not need b. If outages in the dispatch matter more to you than investment, do them first.

### 5.1 Shared test models

| Model | Use |
|---|---|
| **A** and **B** of §4.2 | Analytical: costs 700,000 and 600,000, `rtol=1e-6` |
| **S** *(new)*: 3 buses, 60 days hourly, thermal units, wind, solar, a reservoir with inflow, a battery, a CO2 cap | One full solve is quick. It gives the reference $C^{*}$ |

Every step reports on S both the **true gap** $(C_{chain}-C^{*})/C^{*}$ and the **reported gap** of §2.3. Two things
must always hold: the true gap is not above the reported gap, and every yearly limit is met.

S is built by `backend/tests/_chain_model_s.py`; every number is a field of `SizeS`. The figures of §5.2 were measured
on it. The tests, `test_chain_model_s.py` (marker `model_s`; one step alone: `-k a2`, `b`, `c1`, `c2`, `c3` or `test_d`), check the same relations on a system of
24 snapshots with one bus, coal, gas, oil, wind and a CO2 cap, in windows of 12 h with 3 h of look-ahead, and capture no figure. What a check does not state is at its
starting value.

### 5.2 Steps in detail

**Step 0: repairs (done)**

| | |
|---|---|
| Files | `backend/run/engine/rolling.py`, `backend/run/engine/results/__init__.py`, `backend/results/analysis/reliability/{outage_rates,outage_mc,elcc,convergence,hooks}.py` |
| Work | Points 4, 5, 7 and 8 of §4.2 |
| Tests | `test_rolling_horizon.py`, `test_outage_rates.py`. The window loop gives the same result as PyPSA's own on a model with ramps and storage |

**Step a1: path rule (done)**

| | |
|---|---|
| Files | `backend/market/structure/stages/chain/paths.py` (the rule), `backend/market/structure/stages/chain/handoff.py` (a plan from a solved network), `backend/market/structure/stages/chain/hooks.py` (storage plans, run notes), `market/policy/limits/period_budgets.py` (a budget with a plan follows it), `market/policy/limits/hooks.py` (plain energy caps become budgets) |
| Work | Sheet `RAGNAROK_ChainPaths`: `kind`, `name`, `time`, `value`, `unit`, `price`, and optional `method` and `band`, which are one per name. Linear in between. `stages.py` moves to step a2, where the first stage is needed |
| Tests | `test_chain_paths.py`: models A and B exact for all three methods, a price where `price` drifts and `target` holds, a straight path gives today's result, model S on its own full-solve plan |
| MCP | The sheet through `edit_sheet`; its columns in `describe_project_file` (`docs/project-file.md` §8) |

**Step a2-1: plans from an MT run (done)**

Step a2 is done in three parts: a2-1 makes the plans, a2-2 adds the definition and runs MT and ST as one, a2-3 compares them.

| | |
|---|---|
| Files | `backend/market/structure/stages/chain/stages.py`, `backend/market/structure/stages/chain/handoff.py`, `market/policy/limits/hooks.py` (an MT run knows its limits by the names a rolling run uses), `market/structure/stages/chain/routes.py`, `backend/mcp/tools/structure/chain.py`, `src/market/structure/stages/chain/` |
| Work | An ordinary run with `options.chainStage`: coarse blocks (`stepHours`), commitment off or relaxed, capacities fixed. It stores its plans; *Apply* writes them to `RAGNAROK_ChainPaths` |
| Points | One per day. A plan that turns in the middle of a day is therefore rounded off |
| Ramps | $\rho' = \min(1, k\rho)$ for blocks $k$ times as long. ASCII: `ramp = min(1, k*ramp)`. Looser than the truth, so no possible plan is lost |
| Not planned | A limit whose period fits into one window, storage below `minStorageHours`, limits on load shedding, the water reservoirs of a hydro cascade (1000 m3, not MWh) unless `cascadePlans` is on. The result lists each with its reason |
| Tests | `test_chain_stages.py`: models A and B by hand (prices 20 and 30), floors and exact limits with their sign, then a rolling run on the plan |
| Not built | `full` commitment, and the plan of a run whose capacities are still free |

**Step a2-2: MT and ST in one run (done)**

| | |
|---|---|
| Files | `backend/market/structure/stages/chain/definition.py` (schema and check), `backend/market/structure/stages/chain/runner.py` (MT, then ST), `backend/run/queue/worker.py` (one branch in `_solve_worker`), `backend/run/queue/progress/solve_progress.py` (`part`), `market/structure/stages/chain/routes.py`, `backend/mcp/tools/structure/chain.py`, `src/market/structure/stages/chain/` |
| Work | One queue item with `options.chainRun`, and both solves in its one worker process. So cancel, restart and rerun work as for any run, and no status `waiting` is needed yet. Several ST runs side by side (step c2) will need separate items |
| Definition | `_app_state` key `ragnarok:chain:definition`: one `dispatch` and one `rolling` stage, links for `yearly_limits` and `storage_level`. ST settings are `window` (`hours`, `month`), `windowHours`, `overlapHours`, `lookaheadDays`, the fields of the run's own rolling settings; blank = those settings. MT settings stay in `ragnarok:chain:settings`. No number is stated twice |
| Plans | In the ST run's copy of the model. The project's sheet does not change |
| Failure | The message names the stage (`MT: ...`, `ST: ...`). When ST fails, the MT run stays in History |
| Tests | `test_chain_run.py`: models A and B cost the same in one run as with MT, *Apply* and a rolling run; one test per refused definition |

**Step a2-3: compare MT and ST, solve ST again (done)**

| | |
|---|---|
| Files | `backend/market/structure/stages/chain/report.py`, `runner.py` (`st_only`), `market/structure/stages/chain/hooks.py` (`chainFollow`), `backend/results/results/history/run_store.py` (`chain` in the History entry), `market/structure/stages/chain/routes.py`, `backend/mcp/tools/structure/chain.py`, `src/market/structure/stages/chain/` |
| Report | Made from the two stored runs when it is read, so a changed threshold acts at once: cost, shed load, emissions, price, the gap $100 (C_{ST} - C_{MT}) / \lvert C_{MT} \rvert$, and per plan the largest distance on each side. ASCII: `gap = 100*(C_ST - C_MT)/abs(C_MT)`. It is an estimate, never called a bound (§2.3) |
| Warnings | Shed load that MT did not have; gap above `gapWarnPct`; distance above `planWarnPct`, as a share of the plan's largest value. Both are in `ragnarok:chain:settings` and start at 2 % |
| ST again | Stored model and options of the ST run, plans of its MT run, new methods, bands and windows. The plans of the project's sheet that MT's replaced come back first, so a method set in one rerun does not stay for the next |
| Link | By the id that both runs carry. A renamed MT run is found; a deleted one is reported |
| Tests | `test_chain_report.py`: model A with `hard` by hand (756,667 against 700,000), each warning on and off, the same cost from an unchanged rerun |
| Not built | Out-of-date marks, History folded by chain, a rerun of MT alone (use *Make plans* or *Run chain*) |

The table below is the first plan of step a2. What it says about child entries, the status `waiting` and templates is not
built.

**Step a2: the definition, and MT to ST**

| | |
|---|---|
| Files | `backend/pypsa/chain/stages.py` (`optimize_chain`). `backend/market/structure/stages/chain/definition.py` (schema, tables of kinds and methods, the check), `backend/market/structure/stages/chain/templates.py`, `backend/app/run/chain/coordinator.py`, `backend/market/structure/stages/chain/report.py`, `market/structure/stages/chain/routes.py`, `backend/mcp/tools/structure/chain.py` *(all new)*. `run/queue/` (chain item with child entries, status `waiting`), `run_store.py` (tag), the two `RAGNAROK_RunSettings` rows, `run/queue/options/reference.py`, Queue and History (one item per chain) |
| Work | Read paths and prices from the solved MT network in a `study` hook. Build the ST model in the worker. Report the gap |
| Tests | One test per row of the check table in §3.3. Every template passes the check. A kind that is not built yet is refused as such. Dual signs against a hand-made case. Model A through the whole chain. Restart of the server between MT and ST. Renaming and deleting the MT run. ST re-run alone gives the same cost. `optimize_chain` and the queued chain give the same cost. A project keeps its chains after save and open |
| Check | S: true gap and reported gap, at MT steps of 1, 3 and 6 h. Measured below |

Measured on S ($C^{*}$ = 42,296,397). True and reported gap are equal, because MT costs the same as the full solve at every step: no limit on
power binds, so only total energy and the CO2 cap set the cost. The cap holds in every run.

| Method | 1 h | 3 h | 6 h |
|---|---|---|---|
| `target`, band 0.25 (starting values) | 0.00 % | 3.43 %, 498 MWh shed | 9.09 %, 1,320 MWh shed |
| `hard` | not run | 0.009 % | 0.024 % |

With `target` the run goes past the CO2 plan early, because the band makes that cheap, and has no CO2 left at the end. A band of 0.5 gives the
figures of `hard`.

**Step a3: the tab (done)**

Built as: §3.3 and §3.5, first tables. `definition.examine` collects the problems; `runner.prepare` lays the settings of the stages over the module's, so
`runner.solve` did not change and a definition without own settings gives the same run as before. *ST again* takes the outage settings of a changed ST card; the other
stages keep what they ran with. An agent's change of only `ragnarok:chain:` keys is taken in by an open tab without a reload (`appState.ts`).
Tests: `test_chain_templates.py`, `test_chain_run.py`, `ChainView.test.tsx`. The check in the browser is still to be done.

The plan of the step was:

| | |
|---|---|
| Files | `src/market/structure/stages/chain/` *(new)*, `app/shell/tabs/registry.ts`, `app/shell/tabs/types.ts`, `app/config/app_config.json`, `App.tsx`, `market/structure/stages/chain/api.ts` *(new)*, `docs/module.md` |
| Work | §3.5. The kinds and methods come from `GET /api/chain`, so later steps appear in the tab without new screens |
| Tests | Template to structure and back without change. Errors shown at the right card. A change through MCP shows up in an open tab |
| Check | In the browser: build MT to ST from a template, change `target` to `hard`, run, read the gap |

**Step b: LT to MT and ST (done)**

Built as: stage kind `invest` in `definition.py`; `stages.py` prepares LT as it does MT, with its own step and commitment (`ltStepHours`,
`ltCommitment`); `backend/market/structure/stages/chain/capacities.py` reads, fixes and applies the capacities and drops investment-only limits; `report.py` adds the
investment and the distance $100 (I_{LT} + C_{ST} - C_{LT}) / \lvert C_{LT} \rvert$; MCP `apply_chain_capacities`. Applied, they stand in the log of the part
that owns each asset (`on_log.py`), so the capacities of before can be brought back. Tests: `test_chain_invest.py`, `test_chain_capacities_log.py`. Notes:

- LT runs only when an asset is extendable, so the standard chain holds it.
- LT ignores maintenance that has no dates: PASA places it on LT's capacities. LT can then be short of capacity. The results say so.
- A rolling run that stops at an infeasible window is no longer compared with MT or LT: its figures cover only part of the period.
- `iterativeExpansion` is refused: it changes line impedances, which do not pass on.
- The average outage loss in LT came with c2. Left to c3: the firm-capacity row, the way back from PASA to LT. Left to d:
  several investment years.
- Not built: limits and storage levels from LT straight to ST (MT makes them), capacities as a lower bound (`at_least`).
- Measured on S with free gas, wind and battery ($C^{*}$ = 30,309,281). LT is never above $C^{*}$, nothing is shed, and the cap holds:

| LT step | True gap | Reported gap | Gas (MW) | Wind (MW) | Battery (MW) |
|---|---|---|---|---|---|
| full solve | | | 242.2 | 1,115.4 | 127.5 |
| 1 h | 0.015 % | 0.015 % | 242.2 | 1,115.4 | 127.5 |
| 4 h | 0.061 % | 0.378 % | 255.0 | 1,113.8 | 107.0 |
| 6 h | 0.539 % | 0.998 % | 250.6 | 1,113.9 | 35.1 |

| | |
|---|---|
| Files | `backend/market/structure/stages/chain/handoff.py` (capacities), `backend/pypsa/chain/stages.py`, `backend/model/time/temporal_cluster.py` (block means on a copy of the model) |
| Work | Fix capacities, drop investment-only constraints, stop on an unknown name. Keep rules with ramps and unit times right on the new step (`time_units.apply_to_network` does this already) |
| Tests | One-bus screening-curve model with a known optimal mix of base and peak units. LT at 1 h gives the same capacities as `run_two_stage` without unit commitment. Lower bound: $C_{LT} \le C^{*}$ at 2, 3, 4 and 6 h |
| Check | S with extendable wind, gas and battery: capacities and cost against the full solve |

**Step c1: PASA maintenance (done)**

Built as: `backend/app/outages/pasa.py` (rule, MILP, second pass), `backend/app/outages/maintenance.py` (classes, limits, messages),
`backend/app/outages/maintenance_schedule.py` (every run obeys the sheet), stage kind `adequacy` in the definition and `runner.py`, the *Maintenance*
block of the Chain tab, MCP `get_maintenance_plan`, `place_maintenance`, `set_maintenance_schedule`. What differs from the table below:

- No automatic limit per `plant`. That tag also joins the parts of one block, which go out together. Use a `group` row with `per`.
- MILP through scipy's HiGHS, not linopy. The same second pass follows it; it never raises $Z$.
- No adequacy code was moved and there is no `replace_solve` hook: placing needs no solved network. Step c2 needed neither.
- An outage is whole days, at the daily highest net load of one electric bus. A link counts with what it adds to the electric buses (0 for
  an interconnector or an electrolyser).
- Measured on S with one outage each of coal (10 days), gas (7) and oil (5), against PyPSA's own placement (30,285,158, solved to 0.1 %). The CO2
  cap is 600,000 t here: at 350,000 t PyPSA is still 30 % from its bound after ten minutes.

| Method | $Z$ (MW) | True gap | ST against MT |
|---|---|---|---|
| `rule` | 1,296.4 | 0.04 % | 0.07 % |
| `exact` | 1,210.0 | 0.29 % | 0.04 % |

- `exact` has the lower $Z$ and the higher cost: $Z$ stands for reliability, not money.
- ST against MT is no bound here, because both keep PASA's dates. The bound of §2.3 is MT without maintenance, and both methods stay below it.

| | |
|---|---|
| Files | `backend/pypsa/reliability.py` *(new, moved code)*, `backend/app/outages/pasa.py` *(new)*, `backend/results/analysis/reliability/*` (import from there), `backend/market/structure/stages/chain/hooks.py` (a `replace_solve` hook for the PASA run, as the market simulation uses) |
| Work | The rule with per-unit length, number and share on daily steps, and a second pass. The one-bus MILP as a choice. Sheet `RAGNAROK_MaintenanceSchedule` and its use in LT, MT and ST. Today the studies require `network.is_solved`; PASA must accept given capacities |
| Classes and limits | The classes of §1.8 with the column `maintenance_source`, the sheet `RAGNAROK_MaintenanceRules`, the column `plant`, the MILP as a fallback, and the message that names units and limits |
| Tests | A model without maintenance input: nothing placed, every series unchanged. A thermal unit with a stated need and two zero weeks: nothing added. Solar nights and a 23 h zero run: not maintenance. Each limit alone, against a case worked by hand. Two units of one plant never out together. A typed outage uses up the crew limit. A case the rule cannot solve and the MILP can. A case that cannot be met names the unit and the limit. Moved code gives the same numbers as before. Two equal units and two low-load weeks: one outage in each. Units with different lengths and shares. Rows typed by the user stay. ST without `committable` units has no integer variable |
| Check | On S: rule against MILP ($Z$ and cost), and against PyPSA's `maintainable` in one full solve |

**Step c2: forced outages in ST (done)**

Built as: `backend/app/outages/samples.py` (draw, sheet, derating), `backend/app/outages/units.py` (which units fail), `figures.py` (mean, standard
error, range), `runner.py` (one ST solve per sample), the *Forced outages* switch of the Chain tab, and the settings `outages`, `outageSamples`,
`outageSeed`, `largeUnitWarnPct`. What differs from the method in §1.9 and the table below:

- **One queue item, samples one after the other.** Separate items are only needed to solve side by side. They would need the status `waiting`, a
  shared parent and a step that gathers the results. Run time is therefore $K\,T_{ST}$.
- **The ranking came after c3** (`backend/market/structure/stages/chain/ranking.py`, setting `outagePick`, tests `test_chain_ranking.py`). It starts at `first`, so ST
  gets the first $K$ samples as they are drawn: a fair mean with an exact standard error, but wider than with `groups`.
  - The ranked samples are numbers 1 to $N$ (`loleSamples`) of ST's own draw (`outageSeed`). ST therefore solves the very outages that were ranked.
    The loop of c3 measures LOLE on the samples of `loleSeed`: the same ones when both seeds are equal.
  - The ranking uses the capacities and maintenance dates that ST gets. The reserve margin leaves storage out: storage only fills a shortfall, so
    with it the margin is 0 in every sample that storage saves.
  - When $N$ is not a multiple of $K$, the last samples drawn are left out, so that the groups stay equal. $N < K$ is refused.
  - With `middle` and $K > 1$ the mean can be a little off, because the place in each group is always the same.
  - `chainRun.outages` has the rule (`pick`), how many were ranked (`ranked`), and per sample `rank`, `unservedMwh` and `marginMw`.
- The switch is a chain setting, not a link of the definition: it works without a PASA stage. Starting value `off`; $K$ starts at 10.
- The stored ST run is the sample with cost nearest the mean. `chainRun.outages` has the figures of all samples. Hourly prices of the other samples
  and the band of the price duration curve are not kept.
- If a sample has no solution, the rest are still solved, but there is no mean: it would leave out the worst years.
- *Run ST again* takes another number of samples or seed. It refuses another outage rate, or outages on or off, because MT was made with the average loss.
- A committable unit without `ramp_limit_start_up` may shut down and start again at full load after a repair, as PyPSA allows.
- Measured on S with outages at 350,000 t of CO2. The true gap compares with the mean of one full solve per sample (43,181,668, nothing shed), which
  knows its outages in advance. The run with $K$ = 50 was made once and is not a test.

| Method | $K$ | Mean cost | SE | True gap | Reported gap |
|---|---|---|---|---|---|
| `target` | 1 | 51,985,708 | - | - | - |
| `target` | 10 | 55,872,764 | 4,433,021 | 29.4 % | 32.1 % |
| `target` | 50 | 57,480,448 | 2,043,074 | - | 35.9 % |
| `hard` | 10 | 46,115,277 | 1,319,637 | 6.8 % | 9.0 % |

- The full solves shed nothing; ST sheds 4,583 MWh on average with `target` and 191 MWh with `hard`. The plan is made once, from the average loss,
  and not again during the run. In the samples looked at, `target` has used up the CO2 by day 56 of 60 and sheds from there on, while `hard` sheds
  early, when outages meet a plan it must not pass.
- The starting $K$ of 10 gives an SE of 8 % of the mean with `target` and 3 % with `hard`.
- Not done: run time side by side, MT with samples.

| | |
|---|---|
| Files | `backend/pypsa/reliability.py` (own random stream, unit size), `backend/app/outages/samples.py` *(new)*: ranking, choice, event rows, derating. `backend/market/structure/stages/chain/report.py` (mean, SE, range). Schema for `outage_unit_mw` |
| Work | Sheet `RAGNAROK_OutageSamples`: `sample`, `component`, `name`, `start`, `end`, `share_out`. One row per event, so a unit with 5 % and 48 h has about nine rows a year. ST runs per sample in the Queue |
| Tests | Same seed, same events. Adding a unit leaves the others' events alone. Share of hours out tends to $f_g$. A trip under a ramp limit does not change output before the trip (the 72,600 case of §1.5), also at a window's first hour. $f_g = 0$ gives the run without outages. On a small case, the mean over all samples equals the mean the grouping estimates, within its error |
| Check | On S with $K$ = 1, 10 and 50: mean, SE and run time, side by side and in a row. This sets the default $K$ |

**Step c3: LT and PASA loop (done)**

Built as: `backend/market/structure/stages/chain/adequacy_loop.py` (measure, credits, loop, the firm-capacity row of LT as a `constraints` hook), `runner.py` (one
`build` per pass: LT, then PASA's dates on its capacities, then the samples), the *Build to a reliability target* switch of the Chain tab, and the
settings `adequacyLoop`, `loleTarget`, `loleSamples`, `loleSeed`, `maxRounds`, `toleranceMw`, `tolerancePct`,
`creditSteps`. Tests: `test_chain_adequacy.py`.
What differs from §2.2 and the table below, or was left open there:

- The loop is a chain setting, starting value `off`, not a `loops` entry of the definition, as `outages` is. It needs the LT and PASA stages.
- **The row holds only the assets LT can size.** A fixed asset adds the same number to both sides.
- **Credits are per asset, not per carrier.** `build_elcc` gives none for an asset that LT did not build in the first pass. So a block of
  $\Delta R$ MW of each asset is tried with the same search (`_elcc_for_carrier`). Units that can be switched on get $(1-f)$ times their mean
  `p_max_pu` in the hours at risk.
- A store with links gets no credit, because its power and energy are separate choices. It counts in the measured LOLE. Reservoir inflow
  counts there too: the `inflow` of a storage unit, and a generator with a given `p_set` on the bus of a store (a dam of the hydro cascade). So the
  turbine of such a dam runs only on the water there is. Water released by one dam is not passed on to the next, which makes a cascade look somewhat
  less reliable than it is.
- Each unit has its own random stream, so every pass is measured on the same outages. Maintenance is placed anew in every pass.
- **A row without `outage_unit_mw` fails as one block**, so more MW of it cannot bring LOLE below its own outages. The results name such rows
  (`largeUnitWarnPct`).
- If LT has no solution with the requirement, the chain stops and reports LOLE and $\Delta R$ of the pass before. At the round limit it goes on with
  the pass that has the lowest LOLE. Only the LT run it goes on with is stored.
- With the loop, LT's cost is a lower bound for the system with the same firm capacity and maintenance dates, not for the one without a target.
- The ranking of ST's outage samples (§1.9) was built after this step; see the notes of c2.
- Measured on S with free gas, wind and battery and 100 MW of oil (with 600 MW LOLE is 0 and the loop has nothing to do). Target 3 h/yr, 1,000
  samples: LOLE 100.8 h/yr in the first pass, 3.30 in the second, 2.71 in the third, and the loop ends. From a new seed the final build has 2.59 h/yr
  with a standard error of 0.27, so the two draws agree. (Until 2026-12-24 another outage sampler gave 97.9 and 2.85 in two passes.)
- The loop with several investment years came with U4; see the notes of step d. Not done: run time with many extendable wind, solar or storage
  assets (one search each, after the first pass).

| | |
|---|---|
| Files | `backend/pypsa/chain/stages.py` (the firm-capacity row for LT), `backend/app/run/chain/coordinator.py` |
| Work | The loop of §2.2 |
| Tests | LOLE of a two-unit system against the hand formula. $\Delta R = 0$ for an adequate system. The loop ends, and $R$ never falls |
| Check | On S: LOLE after the loop, from a new seed, is at the target within its error |

**Step d: multi-year (done)**

Built as: `backend/market/structure/stages/chain/periods.py` (the rules below), `backend/market/structure/stages/chain/pathway.py` (checks, what LT hands to each period), `runner.py` (PASA,
MT and ST once per period), `report.py` (the periods and their total). A run with
`pathwayConfig` on takes this route, also with one period; any other run is as before. Weights and years are those of
the pathway; the only settings of its own are `carryLimits` and `carryStorage` (U6 below). Tests: `test_chain_periods.py`.

$$ C = \sum_p \omega_p (I_p + C_{ST,p}), \qquad L_p = B_p / y_p, \qquad \sum_p B_p = B $$

ASCII: `C = sum(w[p] * (I[p] + C_ST[p]))`; `L[p] = B[p] / y[p]`; `sum(B[p]) = B`

$\omega_p$ objective weight (-), $I_p$ investment and fixed cost of the sized assets active in $p$ and $C_{ST,p}$ ST cost (both currency per
year), $y_p$ years of the period (a), $B$ a limit over all periods, $B_p$ its part for all years of $p$, $L_p$ the limit of the single year.

What the text below left open:

- **A `<=` limit that LT does not use up**: each period gets what LT used, and the rest goes to the periods by their years. A split by use alone
  gives a limit of 0 to a period in which LT used nothing. `>=` and `==` are split by use alone.
- `e_sum_max` and `e_sum_min` add up one year of every period in PyPSA, without `years`. They are split over the periods in which the generator exists.
- LT starts every storage at its stated level in each period, as the single years do. Else LT would carry energy from one period to the next, and
  its cost would be no lower bound.
- An asset that does not exist in a period keeps its row, with no capacity and not active, so that limits and plans that name it still work.
- **Without an LT stage** (U8): nothing is extendable (else refused), the capacities are those of the model, and a limit over all periods is divided
  by years alone, $B_p = B\,y_p / \sum_q y_q$ (ASCII: `B[p] = B * y[p] / sum(y)`), so $L_p$ is the same in every year. `e_sum_max` / `e_sum_min` are divided equally over the periods in
  which the generator exists. A `>=` limit also asks its part of a period in which nothing can meet it. The result says how limits were divided; there is no LT cost to compare with.
- **Other limits (U3)**, in `backend/market/policy/limits/investment_periods.py`. LT applies all of them, and each single year gets its own part. A run note names every
  part, and every limit that a year does not have.
  - `RAGNAROK_PeriodBudgets`: a row belongs to the periods whose snapshots lie in its dates; the optional column `investment_period` (one year, or several with
    commas) narrows them, for periods that share dates. One period: the value is for the modelled year and is passed on as it is. Several: one limit over all
    their years, divided as above ($L_p = B_p / y_p$). A period in which none of its units exists gets no part.
  - Carrier output cap and floor: MW in each snapshot, so nothing is divided. With a `period` column a row holds for that period, without one for every period.
    A period in which no unit of the group exists has no such limit.
  - Custom constraints that are totals (`carrier_max_gen`, `carrier_min_gen`, `max_load_shed`; DSL lines of `gen`, `emissions` and `load_shed` terms with factors of
    one sign): a pathway run counts one modelled year of every period, without `years`, so they are divided as `e_sum_max` is: $\sum_p L_p = B$ (ASCII:
    `sum(L[p]) = B`), without LT in equal parts. The parts are in the year's option `chainYearLimits`.
  - Custom limits on capacity: LT applies them, and the capacities of the years are fixed. Without LT they do nothing, and the note says so.
- Refused with a message: custom constraints that are no plain total (CO2 intensity, shares, capacity factors, DSL lines that subtract terms),
  by name. LT keeps them over all periods together, so a year has no limit of its own. With one period nothing is divided and they are allowed.
- The project's own plans (`RAGNAROK_ChainPaths`): the optional column `period` names the investment period of a plan, and that period's single year gets
  it, as in a chain of one year (MT's points go over a plan of the same name). `time` holds the dates of the period's own snapshots, `value` the use in
  one year. Plans without a period, or of a period not in the pathway, are left out; a run note names them. Applying the plans of one period's MT run
  writes its period.
- A pathway solves all its snapshots, so the run window does not apply.
- *Run ST again* solves one period. The total takes the chosen run for its own period and the newest ST run for each other one.
- **Reliability target (U4)**: after each LT pass PASA places maintenance and measures LOLE in every period, on the assets that exist in it. A period gets its
  row of firm capacity and its credits at its first miss and keeps them; a period that never misses has no row. LT then sees the maintenance dates of every
  period (the schedule's optional column `period` keeps them apart when periods share dates). The single years keep the dates LOLE was measured with.
  `loleTarget` is the same for every period. At the round limit the pass goes on whose worst period has the lowest LOLE (then the next worst), without
  weights or years. A period in which nothing extendable exists does not stop the others. Without an LT stage the target is refused. LT and these
  measurements run one after the other; only MT and ST run side by side.
  Measured on S over two periods with 100 MW of oil, target 3 h/yr, 1,000 samples, LT at 4 h (LOLE in h/yr, standard error of the last pass 0.44 / 0.40):

  | Pass | LOLE 2030 | LOLE 2040 | Firm capacity asked 2030 / 2040 (MW) |
  |---|---|---|---|
  | 1 | 162.8 | 81.0 | - |
  | 2 | 3.15 | 3.24 | 538.8 / 740.7 |
  | 3 | 2.71 | 2.83 | 545.8 / 743.0 |

  From a new seed: 2.41 (standard error 0.39) and 3.32 (0.44), so both are at the target within the error.
- **Periods side by side (U5)**: the run stays one item of the Queue. After LT its worker starts one process per period (`backend/run/queue/progress/parallel_parts.py`,
  `market/structure/stages/chain/one_period.py`). The Queue's parallel-runs setting is the limit for everything: the queue gives a running chain the slots that are free, before
  it starts waiting runs, and takes them back as periods finish. With the setting at 1 the periods run one after the other in the one process. Each period
  uses the cores a run of the Queue gets. The result is the sequential one, and the Queue and MCP `get_queue` (`progress.parts`) show every period.
- A period that fails does not stop the others, in either mode. The chain then ends as failed and names the period; the solved ones are in History.
- **Handing over from one period to the next (U6)**: two chain settings, both `off` at the start (group `periods`). With either on, the periods run one
  after the other whatever the Queue's setting says, and the chain stops at the first that fails (or whose ST stops in a window) and names it and the
  periods that were not solved. A run note says what each period got; the numbers are in `chainRun.received` and, at the giving period, in
  `result.chainHandOver`. With both off nothing changes.
  - `carryLimits`: for each `<=` limit over all periods, $R_p = (L_p - u_p)\,y_p$ and $L_q \leftarrow L_q + R_p / \sum_{r>p} y_r$ for every later $q$
    (ASCII: `R[p] = (L[p] - u[p]) * y[p]; L[q] += R[p] / sum(y[r] for r > p)`), $u_p$ being what ST used in the single year. This is the leftover rule
    of the division, so the parts still add up to $B$. Overuse gives $R_p < 0$. `e_sum_max` goes the same way with 1 for every $y$, over the periods
    in which the generator exists. A limit with an `investment_period`, `>=` and `==` are never passed on. A rest below a millionth of the limit is solver noise.
  - `carryStorage`: the level after the last snapshot of ST becomes `state_of_charge_initial` / `e_initial` of the next period, for assets that exist in
    both. Only for periods that are consecutive years. LT then carries the levels too, so its cost stays a lower bound. MT and ST of one year do not know
    the next, so a storage may end its year empty; the end-of-run level target of the rolling settings acts on storages without a plan only.
  - With outage samples, what is handed over is that of the sample the stored ST run shows. *Run ST again* solves its period with what it got then; the
    later periods do not change.
- Measured on S over two periods (`pathway_s`): 30 days each, 2030 (weight 1, 10 years) and 2040 (weight 0.6, 5 years, load 1.3 times), gas, wind and
  battery free in each period, 1.8 Mt CO2 over both, coal 120,000 MWh a year in 2030 and 80,000 in 2040. Every limit binds. Against one hourly solve of
  both periods, $C^{*}$ = 33,335,961, with MT at 3 h and `target`:

  | LT step | True gap | Reported gap | Year 2030 / 2040 against the same year of the full solve | CO2 part of one year, 2030 / 2040 (t) |
  |---|---|---|---|---|
  | 1 h | 0.019 % | 0.019 % | 0.013 % / 0.027 % | 123,287 / 113,427 |
  | 4 h | 0.316 % | 0.967 % | 0.510 % / 0.074 % | 123,029 / 113,942 |
  | 6 h | 0.501 % | 1.397 % | 0.817 % / 0.104 % | 123,528 / 112,944 |

  The full solve uses 123,287 t and 113,427 t a year, so the division by LT's use is right to 0.5 %. Capacities (MW):

  | | gas | wind | battery | gas 2040 | wind 2040 | battery 2040 |
  |---|---|---|---|---|---|---|
  | Full solve, and LT at 1 h | 341.7 | 1,599.0 | 128.0 | 25.6 | 563.5 | 0.0 |
  | LT at 4 h | 330.8 | 1,608.5 | 87.7 | 41.7 | 515.9 | 0.0 |
  | LT at 6 h | 357.1 | 1,590.9 | 55.2 | 7.5 | 569.3 | 9.2 |

  As with one year (step b), coarse LT steps build too little battery. The parts add up to the CO2 limit, every year stays inside its parts, and no
  load is shed. The cost is close although the capacities differ. Not measured: a limit over all periods that LT does not use up.

| | |
|---|---|
| Files | `backend/market/structure/stages/chain/periods.py` *(new)*, using `active_assets` from `run/engine/results/pathway_periods.py` |
| Work | LT is one pathway run on coarse steps. Each period then becomes a single-year model with the assets active in it, and goes through PASA, MT and ST. Periods do not depend on each other after LT, so the queue may run them side by side |
| Tests | A pathway with one period equals step b. A two-period cap: the parts add up to the total |
| Check | Two-period version of S against one full pathway solve |

In step d, a cap with an `investment_period` covers all the years of that period, because PyPSA multiplies by `years`.
The single-year model gets the cap divided by `years`. A cap over all periods is split by LT's use per period. Total
cost is the sum of yearly costs times the period's objective weight. The PASA loop was off in the first version of
step d; since U4 one LT serves the PASA runs of all periods.

---

## 6. How a later heuristic step plugs into ST

Step 0 left one window loop (`optimize_windows`), with one call that solves one window. That call becomes a replaceable function:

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
a setting on the `rolling` stage, off by default, and a test against the full window problem.

---

## 7. Decisions

All recommendations were confirmed by the user on 2026-12-16. Most of them are now **defaults that the structure can
change**, not rules.

| | Decided | Can be changed at |
|---|---|---|
| **D1** | Step 0 first, then a, b, c, d | - |
| **D2** | ST takes MT's plan as a target with two prices. The band is the user's setting, 0.25 to start | module setting, each plan, each link |
| **D3** | ST window: one month + 3 days look-ahead | `rolling` stage |
| **D4** | Only PASA to LT repeats by itself, at most 4 rounds | `loops` |
| **D5** | Outages: 1 sample in standard, 10 in detailed; MT gets the average | `outages` links |
| **D6** | LOLE target 3 h/yr. A policy value: check it for the system studied | `adequacy` stage |
| **D7** | Maintenance by rule; small MILP in detailed. Only for units that state a need and no dates; nothing by default (§1.8) | `adequacy` stage, `maintenance_source` |
| **D7a** | Limits on maintenance: one plant's units not together, crew limit, allowed and excluded periods, least gap (§1.8) | `RAGNAROK_MaintenanceRules` |
| **D8** | One Queue item per chain, stage runs under it | - |
| **D9** | Plain runs stay the default. A chain is switched on | *Solve as a chain* |
| **D10** | `run_two_stage` stays. Review after step b | - |
| **D11** | Extend `backend/run/engine/`, leave the PyPSA package as it is | - |
| **D12** | Two choices to start (stages, level), the rest in the tab | - |

---

## 8. Risks

| Risk | What it does | Answer |
|---|---|---|
| Chain is worse than one full solve | Higher cost, hidden | Gap in every report, warning above 2 %, true gap tested on S |
| Coarse steps hide peaks | LT builds too little, ST sheds load | PASA is hourly and catches it. Until step c3: flag, and advise a shorter step |
| MT runs too cleanly: no starts, no minimum load | ST uses more fuel and CO2 than planned | The band allows it at a price, the yearly limit stays hard. The report shows by how much |
| Budget used up before December | Shed load at the end of the year | Flag the first window off the path, offer to solve MT again |
| MT prices jump or are not unique | ST follows a poor price | The path still holds it. This is why D2 is not a pure price |
| PASA sees one bus | Local shortages missed | `pasaNetwork` counts the limits between regions. Limits inside a region show only in ST |
| One outage sample taken for the truth | One lucky or bad year drives a decision | The report calls it an example. Averages only with more samples |
| Ten samples miss the rare bad year | Cost of extreme events too low | LOLE and EUE come from 200 samples. Highest value shown, no P95 claimed |
| ST knows the outages in its window | Costs slightly too low | Said in the report. Shorter windows reduce it |
| Large rows fail as one unit | Far too much shed load | `outage_unit_mw`, and a warning above 10 % of peak |
| One weather year | LT and PASA trust one year | Not solved by the chain. Said in the report. For natural inflow, `inflowScenarios` gives MT several |
| Each inflow scenario knows its future | Value of water usually too low | `inflowScenarios` = `sddp` counts what is not known. With `on`: said on the screen and in ALGORITHM.md |
| Wrong sign or weight on a dual | Storage behaves backwards | A hand-made test before anything uses the value (step a2) |
| More files per study | Disk use | Base model stored once per chain. MT and LT files are small |
| A free structure allows bad ideas (a hard path from a coarse stage, a chain without PASA) | Valid, but a poor answer | Errors only for what cannot run. Poor choices get a warning in Preview, and the gap shows the price |
| Zeros in `p_max_pu` read wrongly | An outage placed twice, or a crew limit that counts too few units | Nothing is placed without a stated need; Preview lists every unit's class; `maintenance_source` decides |
| Two rules for one limit | Same limit, different result | Step a1 moves plain energy caps to one rule. Complex DSL lines keep the hour share, and the run says so |

Not supported in the first version, and refused with a clear message: stochastic scenarios, security-constrained runs,
power-flow mode and sampled blocks inside a chain.

---

## 9. Notes on the existing documents

- `CLAUDE.md` points to `docs/ALGORITHM.md` and `docs/HANDBOOK.md`. Neither exists in the repository. The equations here
  stay in this file until there is a place for them.
- `docs/backend.md` §7.2 says rolling has no end-of-run storage option and does not mention monthly windows. Both
  exist. Corrected in step 0.
