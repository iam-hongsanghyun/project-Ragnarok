# Plan: procurement, one module for the buyer of energy

Status: **steps 0 to 6 done** (2027-01-02). Step 7 is designed, not started. What the steps have, and where they differ from the design: [6.1](#61-step-1-as-built), [6.2](#62-step-2-as-built), [6.3](#63-step-3-as-built), [6.4](#64-step-4-as-built), [6.5](#65-step-5-as-built), [6.6](#66-step-6-as-built). Part 1 describes the code before the module.

The module answers one question for a company, a plant, a campus or a public body that buys energy:

> Which offers do I sign, how much, from when and on which terms, under which tariff, with which equipment of my own, and what do I
> electrify, so that the total cost is least and my renewable target is met?

Statements about today's code are marked **[read]** (the code was read), **[run]** (tried on a small example) or **[to check]**.

Contents:
[Short answer](#short-answer) ·
[1 What there is today](#1-what-there-is-today) ·
[2 What goes where](#2-what-goes-where) ·
[3 Design](#3-design) ·
[4 Equations](#4-equations) ·
[5 Screen, MCP, results](#5-screen-mcp-results) ·
[6 Steps](#6-steps) ·
[7 Limits](#7-limits) ·
[8 To decide](#8-to-decide)

## Short answer

- The site of the buyer is a small PyPSA network. Offers, own equipment, electrification and the multi-year choice are mostly things PyPSA can already
  express. New are the **offer table, the tariff table, the demand charge, the renewable target and the choice between offers**.
- It works **without a grid model**: load, prices, offers and a tariff are enough. With a grid model, prices come from one of its stored runs.
- The cost of the buyer is not the cost of the system. So the site is solved as a network of its own, never inside the objective of the grid model.
- Today's three buyer functions (procurement mix, PPA value, bill of flexible demand) each work out a bill of their own. After this there is one.
- No tariff, price, target or country rule is in the code. All of it is input.
- It is **PyPSA for procurement**: a set of parts, and the user takes the ones the question needs. No part asks for another (see 3.0).

## 1. What there is today

| Function | Code | Does | Does not |
|---|---|---|---|
| Procurement strategy | `backend/results/analysis/contracts/procurement/` (474 lines), `Procurement.tsx` (609) | MW of a PPA, a forward, a retail price, swaps, caps and floors, by expected cost under a CVaR limit **[read]** | years, terms, lots, choice between offers, demand charge, target, own equipment |
| PPA value | `ppa.py` (216), `Ppa.tsx`, `PpaCard.tsx` | settlement of one contract with a stated strike, for both sides **[read]** | choose anything |
| PPA explorer | `ppa_explorer.py` (136), `PpaExplorerCard.tsx` | ranks contract shapes by the price they capture **[read]** | use offers that exist |
| Value of flexible demand | `component/demand/flexible/flexibility.py` (269) | bill with and without flexibility: spot, one PPA, hourly matching **[read]** | choose the size of the contract |
| PPA signing in the actor market | `market/market/contracts/market_contracts/` | who signs with whom in a simulated market **[read]** | the best choice of one buyer |
| Tariffs in the actor market | `market_tariffs/`, `tariff_rules.py`, `supply_tariff.py` | price by hour and a capacity price on the yearly peak, which follow the cost of the seller **[read]** | months, tiers, ratchets, a choice of tariff |

**A fault found on the way [run].** `generate_scenarios` cuts the price into blocks that start at any hour and joins them, while load and PPA output stay
where they are. Output of the day then meets prices of the night. Example: price 20 by day and 100 by night, output by day only. The captured price is 20; the
mean over 200 scenarios is 67.9 (50.4 to 84.8). The value and the risk of a solar PPA were wrong by that.
**Corrected by step 0 (2027-01-01):** price, load and output are resampled together and each hour of the day stays where it is.

## 2. What goes where

### 2.1 Moves into the module

| From | To | Change |
|---|---|---|
| `procurement/__init__.py`: CVaR linear program, frontier | `procurement/risk.py` | takes any offer with its cash flow by scenario, not four fixed kinds |
| `procurement/scenarios.py` in the present folder | `procurement/scenarios.py` | moves as it is; step 0 made the change: price, load and output are cut in the same blocks, and blocks keep the hour of the day |
| `procurement/routes.py` | `procurement/routes.py` in the new folder | see 2.4 |
| `ppa.py`: `seller_payment` (cfd, floor, cap, collar), `block_shape` | stay in `ppa.py`, taken through the hook table | one formula for a settlement, used by both |
| `flexibility.py`: `Contract`, `_Buyer` (bill, excess output, matching by the hour) | `procurement/bill.py` | the one place that works out a bill |

### 2.2 Used as it is, never copied

| Need | Existing function |
|---|---|
| DER of the buyer: solar, wind, battery, sizes to choose | plants and storage builders, extendable capacity |
| places for a PPA, later | Siting: potential, availability, cost |
| gas boiler, heat pump, electric heater, CHP | conversions (`backend/model/build/conversions.py`) |
| demand that moves, EV fleets | flexible demand, EV |
| solar and wind profiles | weather profiles |
| several years, build year and lifetime | multi-year planning |
| other uncertainty inside the solve | stochastic runs and CVaR of PyPSA |
| carbon price on gas burnt at the site | policy, carbon |
| discount rate, currency | project Settings |
| variants and loops | scenarios, Flow |

### 2.3 New

| Part | Why it is new |
|---|---|
| offer table with terms, and the choice between offers | no buyer side offers exist |
| tariff table: energy, demand, fixed, tiers, seasons, types of day | the tariffs of the actor market are another thing (prices that follow the seller's cost) |
| demand charge with its billing rule | no constraint on a monthly peak exists |
| payments for DER that help the grid (programs) | no buyer side payment for being available exists |
| renewable target of the buyer and certificates | the only matching is that of electrolysers, with the rules of one Regulation |
| site network taken out of a model, or made from a few inputs | runs solve the whole model |
| bill, comparison with today's supply, report | |

### 2.4 Gone, each after its replacement had passed the same case

| Removed | Replaced by | Step |
|---|---|---|
| folder `results/analysis/contracts/procurement/`, its screen, `api.ts`, `hourly.ts` | the module | 5 |
| the fields `ppa`, `forward`, `retail`, `others` of `POST /api/procurement/optimize` | rows of the offer table | 5 |
| `ppa_explorer.py`, its card, its part of the report and the result key `ppaExplorer` | ranking of the real offers | 5 |
| `peakShare` of `ppaConfig`, which only the explorer uses | nothing | 5 |
| cases `ppa` and `matched` and the contract inputs of `flexibility.py` | the site solved with and without flexibility | 5 |
| browser keys `ui:procurement:*` of the old form; the run, run to compare and loads of *Value of flexible demand* stay | rows in the project | 5 |
| experimental entry `contracts-procurement` | entry of the module | 1 |

A saved project with the old fields opens without an error. The old procurement form is offered once as rows of the offer table; nothing is dropped without saying so.

### 2.5 Stays where it is

- **PPA value** (`analysis/contracts`): a seller needs it too, and it reads any run.
- **Value of flexible demand to the system**: it is about the system, not the bill.
- **Contracts and tariffs of the actor market**: rules of a simulated market. No code is shared except the settlement formulas.
- **RFNBO matching**: rules of a Regulation for hydrogen.
- **Fuel contracts**: fuel of power plants in a system run. A site buys gas through offers and tariffs like power.

### 2.6 Place

Decided (owner, 2027-01-01): a part of its own beside Market and Policy, menu **Market > Procurement**: `backend/market/procurement/`, screen `src/market/procurement/`, MCP `backend/mcp/tools/market/procurement.py`, tests `backend/tests/market/procurement/`.
Market > Market holds the rules of the whole market; this is the view of one buyer. The core runs without it. It is experimental until the user confirms it.

## 3. Design

### 3.0 Only what is needed

The only thing every case needs is a demand and some way to supply it. Everything else is a part that is there when it has rows and absent when it has none:
no row means no variable, no constraint, no cost, no message and no required input. There is no list of parts to switch on.

| Question | What is entered |
|---|---|
| Own solar only: how much pays off? | load, tariff or market price, solar |
| Purchase and a battery behind the meter | load, tariff with its demand charge, battery |
| Which PPA to sign? | load, market price, offers |
| Which tariff to take? | load, tariffs |
| Heat pump instead of the gas boiler | heat demand, power and gas price, heat pump |
| All of it | all tables |

A column is required only inside a row that exists, and only where the other columns of that row need it. So a battery without an offer asks nothing about offers.
Each row of this table is a test: it runs with the other tables absent, on one bus.

### 3.1 The site

```
 market price ─┐
 offers ───────┼─> [meter] ──> [site power] ──> load, heat pump, EV, flexible demand
 tariff ───────┘      │            ^
 export price <───────┘            └── own solar, battery, CHP
 gas tariff / gas offers ─> [site gas] ─> boiler ─> [site heat] ─> heat demand
```

Two ways in:

1. **From a few inputs**: hourly load (or a yearly total with a profile), market price, offers, tariff. The module writes the buses and the load as ordinary rows.
2. **From a model**: name the buses of the site. What stands on them comes along, and the market price is that of the grid bus in a stored run.

A run with `procurementConfig.enabled` solves only the site. It goes through the normal queue and is stored like any run, so History, comparison, Flow, export and MCP need nothing new.

### 3.2 Offers: `RAGNAROK_BuyOffers`

One row is one offer **with one set of terms**. The same seller can have several rows; rows with the same `choose_one` exclude each other. So "10 years at a fixed
price" and "15 years with indexation" are two rows, and the solve takes one of them, or none.

| Column | Meaning | Required |
|---|---|---|
| `offer` | name | yes |
| `energy` | power, or gas | blank = power |
| `kind` | `delivered` (energy arrives), `settled` (money only), `certificate` | yes |
| `seller` | text | no |
| `choose_one` | group of which at most one row is signed | no |
| `signed` | `yes` = in force today: a fact, not a choice | no |
| `structure` | `fixed`, `index` (market plus a margin), `floor`, `cap`, `collar` | yes, not for a certificate |
| `price`, `cap_price`, `margin`, `premium` | per MWh | what the structure needs |
| `indexation` | change of the price per year | blank = 0 |
| `price_year` | the year the prices are entered for; `indexation` counts from it | blank = the year in which it begins |
| `start_from`, `start_to` | years in which it can begin; `signed`: `start_from` is the year in which it began | blank = the first year of the run, and the same year |
| `term_years` | length | blank = no end |
| `min_mw`, `max_mw` | if signed, at least and at most | `max_mw` yes |
| `lot_mw` | whole lots only | no |
| `profile` | generator of the model, a series, or 24 factors; blank = the same in all hours | no |
| `in_grid` | delivered power, used by the price loop: `yes` = the grid model makes its energy, `no` = it comes from outside | no; the result names it where nothing says it |
| `take_share` | share of the quantity that is paid for even if not taken | blank = 0 |
| `excess_share` | share of the market price paid for output that the site cannot use | needed if a surplus is possible |
| `delivery_charge` | grid and other charges per MWh | blank = 0 |
| `fixed_cost` | per MW and year | blank = 0 |
| `renewable` | its MWh count for the target | blank = no |
| `place` | id of a place in Siting, for step 7 | no |

Buying at the market price is an `index` offer. Without any offer, tariff or market price there is no supply, and the run says so.

### 3.3 Tariffs: `RAGNAROK_BuyTariffs`

One row is one line of a price table. Rows with the same `tariff` belong together; tariffs with the same `choose_one` exclude each other.

| Column | Meaning |
|---|---|
| `tariff`, `energy`, `choose_one` | name, power or gas, group |
| `part` | `energy` (per MWh), `demand` (per MW), `fixed` (per month), `levy` (share of the bill) |
| `months`, `days`, `hours` | when the line holds; blank = always |
| `from_mwh`, `to_mwh` | tier of the monthly quantity |
| `price` | in the unit of the part |
| `demand_of` | for `demand`: power bought under the `tariff`, or all power through the `meter`; blank = `tariff` |
| `demand_basis` | for `demand`: `month`, `last_months`, `contracted` |
| `look_back_months`, `floor_share` | for `last_months`: how far back, and which share of that peak counts |
| `earlier_peaks` | for `last_months`: the peaks of these months before the run [MW], the oldest first, or one number for all |
| `levy_on` | for `levy`: the parts or lines it is taken on; blank = every line that is no levy |
| `from_year`, `to_year`, `change`, `price_year` | years it holds, change per year, and the year the price is entered for (blank = `from_year`) |

Two lines that hold in the same hour for the same part are added, and the screen shows the sum by hour, so a gap or an overlap is seen before a run.
Importing a published tariff means filling this table. No national tariff is shipped.

### 3.4 Targets: `RAGNAROK_BuyTargets`

`year`, `share`, `matching` (`year`, `month`, `hour`), `counts` (offers, own generation, certificates), `shortfall_price` (blank = the target must be met).

The share is that of **all** power the site uses, so a heat pump raises the amount to cover. Hours can be matched only by energy of that hour; certificates count for
`month` and `year` only.

### 3.5 Distributed energy resources (DER) and electrification

Everything that stands behind the meter, or belongs to the buyer near it. Each is an ordinary component on a site bus, so each can be used alone. One with
`p_nom_extendable` (a battery or EV: its own size column) is a choice; one without is a fact.

| DER | Made with |
|---|---|
| rooftop or ground solar, small wind | generator with a weather profile |
| battery | storage builder |
| CHP, fuel cell, backup generator | conversions; a generator with a fuel price |
| EV charging, and discharging to the site | EV fleets |
| load that moves or is cut | flexible demand |
| heat pump, electric boiler, heat store | conversions; a store on the heat bus |

What a DER earns or saves, each only if its input is there:

| Value | Input |
|---|---|
| energy not bought | tariff or offers |
| lower peak | demand part of the tariff |
| sale of a surplus | export price, or an `excess_share` |
| payment for cutting load on call, or for taking part in a pool of DER | new table `RAGNAROK_BuyPrograms`: name, payment per MW available, payment per MWh delivered, hours or months it can be called, most calls, penalty |
| counts for the renewable target | generator marked renewable |

A DER that a third party owns (roof lease, battery as a service) is an offer with a `profile` or an equipment row with a yearly fee in place of an investment.
The same MW is never sold twice in one hour: what is promised to a program is taken from what can lower the peak or move energy.

Gas demand for heat is entered as heat demand with its present boiler, or as gas with the boiler's efficiency. Heat pumps and heaters are candidates beside it. The gas bill
uses the same tariff and offer tables, so the saving on gas and the larger power bill meet in one objective.

### 3.6 Risk

1. The plan is solved for the expected prices.
2. `risk.py` then works out the cost of the signed offers in many scenarios, with the operation of the site held as planned, and finds the mix at each level of risk.
3. Who wants operation to react in each scenario uses a stochastic run of PyPSA. That is the exact way and the slow one.

The results state the limit of way 2: it does not move the battery or the heat pump.

### 3.7 PPA from a place: link with Siting (later)

Today an offer comes from a seller. With Siting the buyer can ask the other way round: **which places would make the best PPA for my load?**

1. Siting holds places with a carrier, a greatest MW, hourly availability and, if stated, a cost and a distance **[read]**. The user chooses places there and sends them to Procurement.
2. Each place becomes a row of `RAGNAROK_BuyOffers`: `max_mw` = its potential, `profile` = its availability, `place` = its id, all `structure = fixed`.
3. The price is what the user states, or the break-even price of the project, worked out from the stated cost, the term and the discount rate of the project:

$$ K_k = \frac{a(r, n)\, I_k + F_k}{\sum_t w_t\, g_{k,t}}, \qquad a(r,n) = \frac{r}{1 - (1+r)^{-n}} $$

   ASCII: `K = (a*I + F) / sum(w*g)`, with $I$ investment with connection [currency/MW], $F$ fixed cost [currency/MW/year], $r$ discount rate, $n$ term [years], the sum over one year [h]. At $r = 0$, $a = 1/n$.
   A margin of the seller is an input. The row says that the price is an estimate and no offer.
4. The solve picks places and MW by what they are worth **to this load**: two places that blow at different hours can beat the one with the most energy, above all with a target by the hour.

The result goes back to the Siting map: MW signed by place. A place is used once: what is signed here is taken from its potential before plants are added to the grid model.
Siting's own best mix stays. It serves the load of a system or region without prices or contracts.

## 4. Equations

Symbols: $t$ hour with weight $w_t$ [h]; $y$ year with objective weight $\omega_y$; $k$ offer with its start year; $x_k$ signed MW; $z_k \in \{0,1\}$ signed or not; $g_{k,t}$ profile [-];
$q_{k,t}$ energy taken [MW]; $i_t$ power through the meter under the tariff [MW]; $\pi_t$ market price; $K_k$ offer price, $c_k$ charges, $\tau_t$ tariff price [currency/MWh]; $P_m$ billed demand of month $m$ [MW];
$\kappa_m$ demand price [currency/MW]; $D_t$ power used by the site [MW]; $\sigma$ target [-].

**Objective**

$$ \min \sum_y \omega_y \Big[ \sum_{t \in y} w_t \Big( \tau_t i_t + \sum_k (K_k + c_k)\, q_{k,t} - \pi^{x}_t e_t \Big) + \sum_{m \in y} \kappa_m P_m + \sum_k f_k x_k + C^{own}_y \Big] $$

ASCII: `min sum_y omega*[ sum_t w*(tau*i + sum_k (K+c)*q - px*e) + sum_m kappa*P + sum_k f*x + own ]`, with $e$ export, $\pi^x$ its price, $f$ fixed cost, $C^{own}$ yearly cost of own equipment.

**Offer.** Signed between its least and its most, and one of each group:

$$ \underline{x}_k z_k \le x_k \le \overline{x}_k z_k, \qquad \sum_{k \in G} z_k \le 1, \qquad 0 \le q_{k,t} \le g_{k,t} x_k $$

ASCII: `xmin*z <= x <= xmax*z; sum over the group of z <= 1; 0 <= q <= g*x`

A group holds all start years of its rows, so an offer is signed once. The binary is used only where there is a minimum or a group; otherwise the problem stays linear.

**Take-or-pay.** $u_{k,y} \ge \theta_k \sum_t w_t g_{k,t} x_k - \sum_t w_t q_{k,t}$, $u \ge 0$, paid at $K_k$. ASCII: `u >= theta*sum(w*g*x) - sum(w*q)`.

**Settled offer.** No energy; the cost is $x_k \sum_t w_t g_{k,t}\, h(\pi_t)$ with $h$ of `ppa.py`. ASCII: `x * sum(w*g*h(p))`.

**Demand charge**

$$ M_m \ge i_t \;\; \forall t \in m, \qquad P_m \ge M_m, \qquad P_m \ge \rho\, M_{m'} \;\; \forall m' \in \{m-n, \dots, m-1\} $$

ASCII: `M[m] >= i[t] for t in m; P[m] >= M[m]; P[m] >= rho*M[m'] for the n months before`. $M$ is the power drawn, $P$ the power paid. The share counts what was drawn, so a peak falls out after $n$ months.
Peaks before the run are input. For `contracted`, $P$ is one value for the run.

**Tiers.** The monthly quantity is split into parts with their own price. Rising prices stay linear; falling prices need a binary per part, which the run notes say.

**Target**

$$ \text{year, month: } \sum_{t \in T} w_t R_t + N_T + s_T \ge \sigma \sum_{t \in T} w_t D_t; \qquad
   \text{hour: } m_t \le R_t,\; m_t \le D_t,\; \sum_t w_t m_t + s \ge \sigma \sum_t w_t D_t $$

ASCII: `sum(w*R) + N + s >= sigma*sum(w*D)`; by the hour `m <= R, m <= D, sum(w*m) + s >= sigma*sum(w*D)`

$R$: renewable energy taken from offers and own generation [MW], $N$: certificates [MWh], $s$: shortfall, 0 unless it has a price.

**Mapping.** An offer that is delivered is a generator with `p_nom_extendable`, `build_year` = start, `lifetime` = term, `p_max_pu` = profile, `marginal_cost` = price of each year. The rest is added
through the hooks that fuel contracts use today (`guard`, `build_step`, `constraints`, `study`). The engine is not changed, except for the step that takes the site out of a model.

## 5. Screen, MCP, results

Screen, in the order of use: **Site** · **DER** (opens the existing builders) · **Offers** · **Tariffs** · **Target** · **Run** · **Result**.

| Result | |
|---|---|
| purchase plan | offer, MW, start, end, MWh and cost by year; offers not taken, with the price at which each would be |
| tariff chosen | and the bill under each of the others |
| bill | by year and by line of the tariff: energy, demand, fixed, levies |
| equipment | size, year, investment |
| electrification | gas replaced, power added, change of both bills and of emissions |
| target | share reached by year, month and hour; certificates; shortfall |
| comparison | with today's supply (rows that are signed, equipment that exists), solved on the same data |
| risk | cost against CVaR |

"The price at which each would be taken" comes from the reduced cost where the problem is linear. With binaries there is none, and the field stays empty with the reason.

MCP with each step: read, set and delete rows of the three tables; make a site; check; result. `submit_solve` runs it. `optimize_procurement` and its screen *Hedging mix* are gone since step 5: risk is part of the run, with the tables `RAGNAROK_BuyRisk` and `RAGNAROK_BuyScenarios`, and `compare_procurement_cases` puts stored runs side by side.

## 6. Steps

Each step is usable on its own, with screen, MCP, manual and tests. Tests: one bus and one snapshot where enough, never above 24 snapshots and 3 buses; 24 snapshots are the year.

| Step | Content | Done when |
|---|---|---|
| 0 (done 2027-01-01) | correct the scenarios of today's function | the example in part 1 gives 20 in every scenario |
| 1 (done 2027-01-01) | site, DER (solar, battery, and what the existing builders make on a site bus), offers for one year, market price, energy and fixed part of a tariff, experimental entry | each of these parts runs alone, without the tables of the others; the cheaper of two offers is taken up to its most; the bill equals the sum by hand |
| 2 (done 2027-01-01) | demand charge, tiers, choice between tariffs and between terms | a battery lowers the peak only if the charge is above its cost; one row of a group is signed |
| 3 (done 2027-01-02) | renewable target, certificates, heat and gas, programs that pay DER | a target by the hour costs at least as much as by the year; a heat pump is chosen on the right side of the break-even price |
| 4 (done 2027-01-02) | several years: start, term, indexation, investment | a 10-year contract ends after 10 years; the present value equals the sum by hand |
| 5 (done 2027-01-02) | risk, comparison, report; the removals of 2.4 | the old examples give the same mix through the new tables |
| 6 (done 2027-01-02) | link with the grid model: a large buyer changes the price (Flow loop) | the loop stops, or says that it did not |
| 7 | PPA from a place: Siting sends places, the plan goes back to the map | of two places with the same energy the one that fits the load is signed; the break-even price equals the sum by hand |

Steps 0 to 2 are already useful for a tender. Step 3 depends on 1, step 4 on 2, step 5 on 4, step 7 on 1 (better after 4, for the terms).

### 6.1 Step 1 as built

Code: `backend/market/procurement/`, screen `src/market/procurement/` (Market → Procurement), MCP `backend/mcp/tools/market/procurement.py`, tests `backend/tests/market/procurement/`, experimental entry
`procurement`. Equations: [ALGORITHM.md](./ALGORITHM.md#procurement-of-a-site). Tables: `RAGNAROK_BuySites`, `RAGNAROK_BuyOffers`, `RAGNAROK_BuyTariffs`, `RAGNAROK_BuySeries` ([project-file.md](./project-file.md)).

- The site has a table of its own, `RAGNAROK_BuySites`: name, buses, market price (a number, a series, or a bus of a stored run) and the price of sold surplus.
- Offers have no `certificate`, no group, no start or term, no indexation and no `place`. Tariffs have the parts `energy` and `fixed`, and one tariff for each site. An entered value of a later step is
  refused by name in the dry run and in the run.
- `excess_share` blank = nothing is paid for output the site does not use. The design asked for it wherever a surplus is possible; that needs a solve to know.
- The market price is a price for index, floor, cap, collar and settled offers and for resale. Buying at it is an index offer, as in 3.2.
- "The price at which an offer would be taken" is worked out from the prices by hour of the run, not from the reduced cost: take-or-pay and resale are then part of it. With whole numbers it is empty, with the reason.
- A run of a site is refused together with investment periods, a rolling horizon, N-1, power flow, contingency analysis, operating reserve, the capacity market and the stages of a chain.
- The screen has no page Target or Run: there is nothing to enter there in step 1, and a run starts with the run button like any other.

### 6.2 Step 2 as built

Equations: [ALGORITHM.md](./ALGORITHM.md#procurement-of-a-site). Code: `tariff.py` (bill and problem of a tariff), `months.py` (months of a run), `choice.py` (one tariff of a group).

- **Part of a month.** A demand charge is taken for the hours of the run in a month over the hours of that month, the rule of the yearly amounts. Limits of tiers have the same part. So a run of one day pays 1/31 of
  the charge of a January, and the sum of 31 such days is the month.
- **What counts as demand** is a choice for each demand line, `demand_of` (added with step 3): the power bought under the tariff (blank), or all power through the meter, offers included. The result says which was applied.
- **Tiers** belong together when their months, days and hours are the same. They start at 0, without gap or overlap, and the last has no end.
- **Tariffs of a group are each solved again**, not only billed on the same use: a battery runs and is sized differently under each. This takes one solve more for each tariff, and keeps the prices by hour that a binary would
  take away. With several sites, the tariffs of one are compared while the others are on their first.
- **Offers of a group** take a binary each, so the prices by hour are gone and the field "taken at" gives the reason.
- **Hours that cannot show a peak are refused** with a demand charge: sampled blocks, hours left out, hours that were averaged (Model > Time marks the site with `resampled`), and one snapshot for a year.
- Tariffs to choose from are refused together with iterative line expansion and a stochastic run in two stages.

### 6.3 Step 3 as built

Equations: [ALGORITHM.md](./ALGORITHM.md#procurement-of-a-site). Code: `target.py`, `programs.py`, `flows.py` (what both read from the network), `site.add_heat`. Tables `RAGNAROK_BuyTargets` and `RAGNAROK_BuyPrograms`; pages Target
and Programs, *Site → Heat and gas*, *DER → Heat and CHP*.

**Target**
- What is used: the loads, the net charging of storage, and power that goes into another carrier (a heat pump, an electrolyser). So electrification raises the amount to cover.
- Own output counts when the column `renewable` of its row says so, or else that of its carrier. A generator for which neither says it is not counted, and the result names it. A name is never read.
- Energy that is sold, or delivered to a program, is taken off the renewable energy, unless `counts` has `sold`. Output that is not used is not energy and does not count.
- Certificates are offers of the kind `certificate`: a price and, if entered, a most for a year. They count by year and month.
- `year` in the table: the modelled year in which the target holds (since step 4); blank = every year.
- A target that cannot be met ends the run with its name and the share that can be reached. This takes one more solve, after the failed one.
- Without certificates, storage or sold output that counts, a target by year can only ask for as much as the hours hold: own output above the use is sold or lost, and neither counts.

**Heat and gas**
- `gas_bus` and `gas_market_price` in the table of the site; `energy` = `gas` in offers and tariffs. All lines of a tariff have the same energy, and a site is under one tariff for each energy. With several of both, each pair is solved.
- The form makes the heat bus, its demand, the gas bus and the boiler as ordinary rows. Heat pump, electric boiler and CHP come from the conversions; the builder can now leave out the fuel supply (`fuelSupply` false), for the gas is bought here.
- The result compares the plan with the equipment of today: the same site is solved once more with the sizes to choose held at what stands now, and without targets that must be met. CO2 is shown when `co2_emissions` is stated for each carrier that matters.
- A carbon price of the run is charged on bought gas and is a line of the bill.

**Programs**
- `call_hours` is an addition to the design: without it nobody can say how much energy a battery must hold.
- A call is an input: the series `calls`, the share of the promised power that is called in each hour. Blank = the power is only kept ready and nothing is delivered. No pattern is assumed.
- Power kept ready is not running and lowers no peak; power delivered leaves the site, so the tariff, the demand charge and the target see the site as if it had not run.
- `penalty` blank = every call must be met; with a penalty the run may miss and pay.
- Load that is cut is not a provider yet. Own generators, batteries and links that give power are.

### 6.4 Step 4 as built

Equations: [ALGORITHM.md](./ALGORITHM.md#procurement-of-a-site), *Several years*. Code: `years.py` (the years of a run), and each part by year. Several years are the investment periods of the project (*Multi-year planning*); nothing of the
module is a second set of years, weights or rates. A run of one year gives the same result as before.

**Years**
- A period of several years counts as its first year, repeated: prices, tariff lines and targets are those of this year. PyPSA treats equipment the same way.
- A contract that is in force at the start of a period counts for the whole period, also where its term ends inside; one that begins inside a period counts from the next. The result shows the year in which it ends, the year it counts to, and a note where they differ.
- The objective weight of a period is that of the run: typed, or from the social discount rate. Costs of contracts, tariffs, programs and equipment are weighted with it, so there is one present value. The result has each year undiscounted as well.
- **Months** are counted through. The months before January of a period are the last ones of the modelled year before it, also when years lie between them. `earlier_peaks` are those before the first.
- **Part of a year and of a month** is taken for each year on its own hours, as in a run of one year.

**Offers.** One generator for each year in which an offer can begin, with a binary each when there are several; at most one is signed. Fixed cost and settlement differ by year with indexation, so PyPSA gets one yearly cost with the same present value.
- `price_year` is an addition to the design: an indexed price without the year it is entered for can be read two ways. Blank = the year in which the contract begins. A contract in force with indexation and without `start_from` needs it.
- `indexation` changes price, cap, margin and premium, not `delivery_charge` and `fixed_cost`.
- A contract in force in a group keeps the group closed for the whole run, also after it has ended.
- Take-or-pay and `max_mwh` hold in each year.
- A certificate has `start_from` and `term_years`, and no `start_to`: it is bought by year, as much as is needed, so there is nothing to choose.

**Tariffs.** One choice between tariffs for the whole run; its lines change by year. A modelled year in which a tariff has no energy line is refused by its name. The contracted power is one for each year.

**Programs** promise power for each year on its own. **Equipment** is that of the model: `build_year`, `lifetime`, `capital_cost`, or `overnight_cost` with the discount rate of its row or of the project. To choose when to build, enter one row for each year.

**The least size** (added with this step). A size that costs nothing is not decided by the problem, for an offer without a fixed cost, equipment without an investment and a program without a payment for readiness. A second solve
holds the cost and takes the least of these sizes; the result says up to which size the cost is the same. An offer that could begin in several years at the same cost begins as late as it can.

### 6.5 Step 5 as built

Equations: [ALGORITHM.md](./ALGORITHM.md#procurement-of-a-site), *Risk*. Code: `risk.py`, `scenarios.py` (moved from the old function), `figures.py` (one table of figures for the page, the workbook, the comparison and the report),
`backend/results/results/reporting/purchase.py` (report). Tables `RAGNAROK_BuyRisk` and `RAGNAROK_BuyScenarios`; page Risk, *Result → Risk* and *Result → Comparison*.

**Risk** is way 2 of 3.6, inside the run.
- The linear program for the CVaR is not a second model: its rows are added to the problem of the run, which is solved again for each level of risk. So every rule of the plan holds in every mix.
- Scenarios are drawn (`scenarios`, `seed`, `block_hours`, spreads), stated by the user (`RAGNAROK_BuyScenarios`), or both. Nothing is assumed: without either the run is refused by name. `cvar_level` has no default.
- `draws` = `all` is an addition: drawn days bring their load, output and operation too, as the old function did. Blank = the price only.
- `side` = `sell` and `active` = `no` are additions to the offers: a contract that is sold, and a row that stays in the table without counting. `active` is in every table, so a case such as "without the PPA" is one cell or one override.
- Several years are supported, by present value. A stochastic run of a site (way 3) stays refused.

**Comparison.** A case is a stored run under the name its user gives it. No new store: overrides of a scenario (`offer=PPA`, column `active`) make the cases, and the comparison reads the figures of each run. Runs over different hours are compared, and the note says so.

**Report.** The perspective *Procurement* begins with the plan, the bill, the cases, the risk, the inputs of the run and the limits it stated. The exported workbook has the same figures in `RAGNAROK_ResultProcurement`.

**Old against new.** The cases of the old tests and the example of part 1, once through both (currency of the case; old = new in all 83 figures to the cent):

| Case | Figure | Both |
|---|---|---|
| flat price of 50, forward at 50 | expected cost and CVaR; forward | 12,000; 0 MW |
| PPA at 45, 80 samples | spot alone, expected / CVaR | 309,864.54 / 345,457.22 |
| | with 100 MW of PPA | 216,000 / 216,000 |
| PPA 5 above the mean, 100 samples, level 0.9 | spot alone | 313,233.40 / 345,652.48 |
| | least CVaR | 338,934.47 |
| | CVaR at most 340,278.07; 341,621.67; 342,965.27; 344,308.88 | 333,794.26 (80 MW); 328,654.04 (60); 323,513.83 (40); 318,373.61 (20) |
| PPA at 55 and forward at 57, 120 samples | spot alone | 320,633.69 / 378,208.21 |
| | least cost, 100 + 100 MW | 216,966.31 / 285,680.86 |
| | CVaR at most 271,226.95; 278,453.91 | 248,322.10 (133.33 MW); 232,644.21 (166.67) |
| 20 by day, 100 by night, output by day (part 1) | every scenario | 2,880 |
| price, load and output together, 2 MW of PPA | expected / CVaR; each scenario | 8,337.23 / 10,401.23; no difference |
| cap bought; cap, floor, swap sold, 50 MW each | expected / CVaR | 311,072.12 / 407,491.14; 318,679.92 / 473,286.79; 316,505.39 / 436,959.57; 322,314.03 / 508,003.37 |
| flexible work of 50 MWh: spot, PPA, hourly matching | bill with / without flexibility | 2,900 / 3,400; 2,000 / 2,200; 2,150 / 2,350 |
| shapes of a PPA: as produced, flat, peak | net of the buyer | −800; 100; 500 |

One difference of meaning, not of numbers: the old retail share was one share of the load in all hours. As a tariff the run takes it in the hours where it is cheapest. The old form is offered as a tariff and says this.

**Old projects.** They open and run. The former form and the contract of *Value of flexible demand* are offered once, on the pages Offers and Risk, as rows; what has no place in the tables is said there. `ppaConfig.peakShare` is read by nothing and the run
says so. A stored run keeps its key `ppaExplorer`, which no screen shows. A saved dashboard with that card says that the card is gone. A contract sent to `POST /api/procurement/flexibility` is refused with the place where it belongs.

### 6.6 Step 6 as built

Equations: [ALGORITHM.md](./ALGORITHM.md#procurement-of-a-site), *A buyer that changes the price*. Code: `grid.py` (the two runs), `loop.py` (the Flow and what its passes found). Page *Price loop*. MCP `set_procurement_loop`, `get_procurement_loop`, and the existing `run_flow`.

**No second loop engine.** The loop is a loop of Flow with its stop rule, queue and cache. Flow hands on the *name of a stored run*; each run reads from that run what it needs. So every pass is an ordinary stored run that can be opened, and solved again alone.

What Flow got for it, all of it general ([plan-flow.md](./plan-flow.md)): `run` as a source of an extract box and of a carry rule; a carry box that hands on to another solve box of its loop (`toNodeId`); run options as the target of a carry rule or an arrow
(`options.<name>`); a metric that is a path in the result; a stop rule on the value of the metric (`measure` = `value`) and on stated solve boxes (`nodeIds`).

**Grid run** (`procurementGridConfig`: `enabled`, `siteRun`, `beforeRun`, `damping`). The whole model with each site as one load at its meter.
- What stands on the buses of the site, and what leads only there, is left out; the line to the grid stays. Where the grid is joined to the site at another bus than the meter too, lines between its power buses stay, since power of the grid can pass them.
- A site made from a few inputs has no line to the model. It draws at `price_bus`, which can now be entered without `price_run`. Without it the run is refused by name.
- First pass: the loads on the power buses of the site, as entered. Later: what passed the meter in the run of the site (tariff, delivered offers, less export and programs).
- The change is made in the copy that is submitted. The sheets of the user stay.

**Site run** (`procurementConfig.gridRun`). The price of each site is the one at its bus in the grid run, in the place of the market price of the table. Hours, periods and currency have to be the same; what does not fit is refused with the first snapshots and the remedy.

**Offers.** The column `in_grid` says whether the grid model makes the energy of a delivered offer already. `no`: its energy is taken off the draw, so it meets a part of it at the bus of the site. Blank: `yes` where `profile` is a generator of the model; else it
counts as `yes` and the result names the offer. Settled offers and certificates move no energy, and the column is refused there.

**Stop rule.** The larger of two changes, over all sites: the price against the pass before, and the answer against the load *of the same pass*. The second is never made small by damping, so a slow loop is not taken for a settled one. The first pass has no change, so a loop
has at least two. Tolerance and the highest number of passes are required; damping is optional. The state is *settled* or *not settled*, never anything in between.

**Several years** run as investment periods: each period has its own price. **Refused by name**: rolling horizon and chains (site run), sampled blocks, stochastic runs, power flow and market simulation (grid run), whole numbers in the grid run.

**Checked by hand** (`test_procurement_loop.py`), low unit at 30, high unit at 60:

| Case | By hand |
|---|---|
| low 10 MW, site 12 MW with own 12 MW at 45, 3 passes | load 12, 0, 12; price 60, 30, 60; answer 0, 12, 0: not settled |
| 4 MW at 30, 5 at 45, then 60; site 12 MW with 6 MW at 40 and 6 at 50; damping 0.5 | load 12, 6, 6; price 60, 45, 45; answer 0, 6, 6: settled after pass 3, cost 510 against 540 an hour |
| 2 MW in a grid of 10 MW | settled after pass 2, the plan of a single run |
| 4 MW of sun in one of two hours, battery | the grid makes 8 MWh of 12; sun and battery are not in its run |
| 12 MW: 3 from a unit of the grid, 4 from outside, 1 not stated, the rest spot | the grid makes 8 |
| two sites, two periods | each draws in both periods, one of them at `price_bus` |

## 7. Limits

- **Years between the modelled ones** are not in the run: a tariff line or a target that holds only in such a year does nothing, and a term is rounded to whole periods.

- **The site takes prices as given** within one run, and the result says so. A large buyer changes them: the price loop (6.6) solves grid and site in turns. Its end point is a plan that is best at the price it leads to. It is no proof that the buyer
  uses its power over the price (the plan never counts on lowering it), nor that only one such point exists.
- **The price loop** changes the power price only. The price of sold surplus stays as entered, gas that the site buys is not put on a gas bus of the grid model, and the CO2 of own equipment is in no limit of the grid. A grid run with whole numbers (unit
  commitment) has no prices and is refused. Where two prices are right at once (the draw ends exactly where one unit is full, or nothing is drawn from an empty grid), the solver gives one of them.
- **Perfect foresight** within a run, so a battery saves more peak than in reality.
- **Metering.** Demand is often billed on 15 minutes. An hourly load understates the peak; the run states the step it used.
- **Averaged or sampled hours** lose the peak. With a demand charge they are refused. Hours that were averaged before the site was made, or in another program, cannot be recognised when they have no gap.
- **Calls of a program are known from the start.** They are a series the user enters. A call that is not entered is only held ready for, so wear and energy of real calls are not in the plan.
- **CO2** of bought power is one factor of its carrier, the same in every hour.
- **Peaks after the run.** A peak near the end also raises what is paid later; that is not in the run, and the result says so. Rolling windows cannot see a yearly quantity or a contract of several years and are refused too.
- **Size [to check].** 8,760 hours times several years with binaries can be slow. Representative days that keep the peak day are a later option.
- **Stochastic and several years together [to check].** PyPSA 1.4.0 shows no message that refuses it; it has not been tried. Ragnarok refuses custom constraints in stochastic runs today, so the demand charge and the target need the
  scenario dimension first.
- **Risk.** Own equipment does not react to the prices of a scenario, so a battery or a heat pump looks riskier than it is. Peaks, take-or-pay, certificates and programs are those of the plan. Many scenarios over 8,760 hours have not been tried for speed.
- **Not covered:** tax, accounting of derivatives, credit risk of the seller, legal terms.

## 8. To decide

| | Question | Recommended |
|---|---|---|
| 2 | Old procurement screen: gone in step 5, or at once? | step 5, when the new one gives the same answers |
| 3 | PPA value: stays a study of its own? | yes, sellers use it |
| 4 | Several sites with one contract (a group of plants): from the start? | yes as a `site` column in the tables from step 1; the screen shows a column for the site where there are several |
