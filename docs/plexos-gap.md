# Feature gap to PLEXOS

Written: 2026-12-17. Kept by: the Ragnarok Central session. This is only a list; it is not scheduled work.

It compares PyPSA 1.4.0, Ragnarok (our code on top of PyPSA) and PLEXOS.

How to read it:
- The PyPSA and Ragnarok columns were confirmed from the code and documents of this repository.
- In the PLEXOS column, **[confirmed]** was confirmed in public Energy Exemplar documents (section 9), and **[general]** is generally known and was not confirmed in documents. PLEXOS itself was not run for this comparison.
- Status: **yes** / **partly** / **no**.

## 1. Linking the stages (LT-PASA-MT-ST)

| Feature | PLEXOS | PyPSA | Ragnarok | Status | Remaining gap |
|---|---|---|---|---|---|
| Running the four stages one after another | Stages are integrated [confirmed] | No | Chain | yes | Order only within LT-PASA-MT-ST |
| MT splits yearly limits and storage levels and passes them to ST | Yes [general] | No | `target` / `hard` / `price` | yes | Updating the MT plan during a run is switched on with `mtUpdate` (off by default). With forced outages a loss remains (6.8 % with `hard` on model S, 5.9 % when updated every window) |
| Solving MT and LT with a load duration curve (LDC) | LT chooses between chronological and LDC [confirmed] | No | Chronological only, with a longer time step | no | Makes a difference when a long horizon must be solved fast |
| Multi-year investment | LT Plan [confirmed] | Pathway | LT solves the whole horizon, then PASA-MT-ST for each period | yes | Ratio-type custom constraints (CO2 intensity, share, utilisation) are refused with two or more periods |
| Alternating the day-ahead market and real time | Interleaved run [confirmed] | No | Day-ahead (forecast) and real time (actual values) for each rolling window. Settlement included | yes | The day-ahead stage minimises cost and has no offers (G10). There is one forecast per hour, not updated during the day |

## 2. Reliability and maintenance (PASA)

| Feature | PLEXOS | PyPSA | Ragnarok | Status | Remaining gap |
|---|---|---|---|---|---|
| Automatic placing of the maintenance schedule | PASA [confirmed] | Only date variables | Rule / optimal placing | yes | |
| Reliability and maintenance that consider transmission capacity | PASA reflects transmission capacity [confirmed] | No | Reliability counts the capacity between regions (optional), maintenance placing uses one bus | partly | G7. Voltage angles and sending-end losses are left out |
| Forced outage samples | Monte Carlo in MT, capacity reduction in LT [confirmed] | No | Samples or the average in ST, the average in LT and MT | yes | MT does not use samples |
| A state where only part fails (partial outage) | Yes [general] | No | Three states: normal / partial / out | yes | G1. There is one partial state, reached only from and to normal |
| LOLE, EENS, ELCC | LOLE and others [general] | No | Yes | yes | |
| Investment to meet a reliability target | Reserve margin and reliability conditions [general] | No | LT-PASA loop | yes | Works for multi-year too. No different target by period |
| Capacity market | Yes [general] | No | A capacity requirement and its price (dual value), or a set capacity payment. Existing and new generators compete in the same solve. The requirement is chosen from peak demand + reserve margin, MW, or the chain's reliability target. Equations in [ALGORITHM.md](ALGORITHM.md#economic-retirement-and-the-capacity-market) | yes | One zone, one period. No capacity bids, prices by zone or penalties for non-delivery |

## 3. Reserve and ancillary services

| Feature | PLEXOS | PyPSA | Ragnarok | Status | Remaining gap |
|---|---|---|---|---|---|
| Co-optimisation of energy and reserve | The same model in LT and MT [confirmed] | No | Reserve module | partly | Solved together in LT, MT and ST. A penalty price when short |
| Several products (up/down, frequency regulation, replacement reserve) | Yes, by product [confirmed] | No | Direction, requirement, response time, duration and price for each product | yes | G4. Storage has no ramp limit from the response time |
| Reserve by region and sharing between regions | Yes [general] | No | Regions by a bus column for each product. Requirement, shortfall price and reserve price by region, sharing limit (MW) by pair of regions or by receiving region | yes | Sharing does not check the room on the lines (it is stated as a limit in MW). Refused with the auction and with `pasaNetwork` |
| Reserve from storage | Yes [general] | No | Pumped hydro and batteries (`storage_units`), also those sized by LT | partly | Not for batteries built from a store and links |
| Inertia and frequency constraints | Yes [general] | No | No (can be imitated with custom constraints) | no | |

## 4. Generators and fuel

| Feature | PLEXOS | PyPSA | Ragnarok | Status | Remaining gap |
|---|---|---|---|---|---|
| Unit commitment, minimum up and down time, ramps | Yes [confirmed] | Yes | Yes | yes | |
| Heat rate curve | Level of detail chosen by stage [confirmed] | Piecewise linear curve | Two-point part-load efficiency | partly | The level of detail of the curve cannot be chosen separately by stage (LT, MT, ST) |
| Variable cost from fuel price, efficiency and emission factor | Fuel and emissions kept separately and calculated [general] | A person calculates `marginal_cost` and enters it. The emission factor is used only for the CO2 limit. Possible by assembling fuel buses and links | The fuel cost module (fuel price series / efficiency + variable operating cost) and the carbon price (emission factor / efficiency × price) go into the objective function. Fuel cost and carbon cost are separate in the results | yes | The fuel cost module switches on when there is a fuel price (the `fuel_cost_thermal` column of `carriers`, or the `RAGNAROK_FuelPrices` sheet) or a `RAGNAROK_VariableOM` sheet, and refuses to run if an efficiency is empty. The emission factor is per carrier, so coal of different grades needs separate carriers |
| One generator picks the cheapest of several fuels | Yes [general] | Assembled from fuel buses and links | A dedicated module only for gas-hydrogen co-firing, the rest is assembled | partly | No dedicated input for blending coal grades or for substitute oil |
| Fuel transport cost, prices that depend on quantity | Transport cost [confirmed], price by quantity [general] | Assembled | Transport cost is part of the fuel contract. Contract and spot quantities have separate prices | partly | No dedicated input for prices with several quantity bands |
| Hot, warm and cold start cost | Yes [general] | One start-up cost | Yes | yes | Holds within one solve window. Window boundaries were not checked |
| Switching operating configurations of a combined cycle plant (1GT, 2GT+ST) | Yes [general] | No | Any number of configurations and transitions. Transition cost, fuel and time, minimum time and ramp by configuration | yes | Not for plants sized by LT. Does not tell which turbine has failed |
| Fuel contracts and take-or-pay | Yes [confirmed] | No | Contract quantity, unit price, transport cost, take-or-pay quantity and payment for the unused quantity, whether spot purchase is allowed | yes | G3 |
| Emission limits and prices | Several substances, abatement included [confirmed] | CO2 limit | Emission factors, prices, yearly limits and abatement equipment for CO2 and for SOx, NOx and dust | yes | G2 |
| Economic retirement | In LT [general] | No (imitated by entering fixed cost) | A single investment run and LT choose how much existing plant to keep. Counts only avoidable fixed cost. By part of the MW or by unit | partly | The answer for one model period; the time of retirement is not chosen (multi-year runs are refused) |

## 5. Hydro

| Feature | PLEXOS | PyPSA | Ragnarok | Status | Remaining gap |
|---|---|---|---|---|---|
| Water flow through several dams (cascade) | Storage and Waterway [confirmed] | Must be assembled by hand | Cascade module, flow delay included | yes | The reliability calculation does not see releases passing downstream |
| Efficiency that changes with water level (head) | Yes [general] | No | Fixed head | no | |
| Water value with uncertain inflow (SDDP) | Yes [confirmed] | No | The average of the MT dual values solved for each inflow scenario, or SDDP (optional) | yes | G8 steps 1 and 2. SDDP draws the inflow at each stage and attaches the future cost of the remaining water to the end of the ST window. Only inflow is uncertain |

## 6. Uncertainty, markets, other energy

| Feature | PLEXOS | PyPSA | Ragnarok | Status | Remaining gap |
|---|---|---|---|---|---|
| Two-stage stochastic optimisation | Yes [confirmed] | Yes | Yes, CVaR included | yes | Cannot be used with the chain |
| Multi-stage stochastic optimisation (scenario tree) | Yes [confirmed] | No | No | no | |
| Clearing of an auction market | Bid-based dispatch and prices [general] | The dual value of the optimisation is the price. There is no notion of a bid | One of two is chosen in the market simulation. Stack: a one-zone auction that stacks from the cheapest, hour by hour. Auction: clearing that maximises welfare, hourly offers with several steps, block offers (partial, linked, exclusive), zones or nodes, start-up cost, minimum output and ramps, make-whole payments. Reserve products (up and down) are cleared together with energy. Both have stepped demand bids, uniform-price and pay-as-bid settlement, and profit and loss by generating company | partly | No reserve requirement by zone, demand block bids or flow-based zone capacity |
| Oligopoly competition | Has Cournot result items [confirmed] | No | Best-response search over raising prices and withholding quantity, one zone | partly | Not in a market with a transmission network |
| Contracts, finance (PPA and others) | Yes [general] | No | PPA, merchant, procurement, profit and loss by company | yes | |
| Gas network and storage in pipelines (linepack) | Gas model and power-gas co-optimisation [confirmed], linepack [general] | Assembled from links and stores | Same | partly | No dedicated model of pipeline pressure and linepack |
| Heat, hydrogen | Heat storage [confirmed], hydrogen [general] | Can be assembled | P2X module (hydrogen, ammonia, methanol, e-fuel) | yes | |

## 7. Transmission network

| Feature | PLEXOS | PyPSA | Ragnarok | Status | Remaining gap |
|---|---|---|---|---|---|
| DC power flow, losses, nodal prices | Yes [general] | Yes | Yes, price breakdown included | yes | |
| Optimisation that keeps to N-1 | Yes [general] | Yes | Yes | yes | Use with rolling solves was not checked |
| Adding only the violated line constraints afterwards | Yes [general] | No | No | no | A speed feature. Belongs to the heuristics taken out of the plan |
| Non-linear AC power flow | No (comparison in the PyPSA paper of 2018) | Yes | Yes | yes | Ragnarok is ahead |

## 8. Upgrade plan (G1–G10)

The methods were decided on 2026-12-17; the table says which items are done. One item is one or more sub-sessions, and the screens and MCP are built together. All the numbers that appear below (response time, number of blocks, number of scenarios and so on) are module settings.
Progress is written in section 2 of [STATUS.md](STATUS.md).

| # | Item | Method | Already there | How to check | Size | Needed first |
|---|---|---|---|---|---|---|
| G1 | Partial generator outages (done) | Add a "partial output" state to the outage samples (normal / partial / out). For each state a probability, the share of output left and the repair time. PASA and ST use the same samples | Forced outage samples, adequacy calculation | The share of time a generator spends in each state equals the input. With the partial state off, same result as now | Small | None |
| G2 | SOx, NOx, dust (done) | Emission factor, price and limit for each substance. The CO2 code is generalised to a list of substances. Abatement equipment is described by emission reduction rate, variable cost and efficiency loss. Equations in [ALGORITHM.md](ALGORITHM.md#pollutants-sox-nox-dust) | Emission totals, carbon price, period budgets, the chain's splitting of limits | A 2-generator problem solved by hand. With CO2 only, same result as now | Small to medium | None |
| G3 | Fuel contracts and take-or-pay (done) | Contract quantity and take-or-pay quantity for each fuel. If yearly use is below the take-or-pay quantity, the difference is paid for (the shortfall is a variable). Above the contract quantity another price applies (spot). Transport cost and price by quantity are also here. MT splits the yearly quantity and ST follows. Equations in [ALGORITHM.md](ALGORITHM.md#fuel-contracts-and-take-or-pay) | Fuel cost module, period budgets, `target` / `price` of the MT plan | Compared with hand solutions where the take-or-pay quantity binds and where it does not. In the chain, the parts add up to the whole | Medium | None |
| G4 | Several reserve products (done) | Direction (up, down), requirement, response time and duration for each product. Up is the remaining capacity, down is the room to minimum output, both within the ramp in the response time. Two products cannot use the same room of one generator twice. The requirement can have a term for wind and solar forecast errors | Reserve module (up only, pumped hydro and batteries included) | Reserve prices of a 3-generator problem solved by hand. With one product, same result as now. Whether it is solved together in MT and ST | Medium | First check that the reserve module runs in the chain stages |
| G5 | Updating the MT plan during a run (done) | Every few windows of ST, or when an outage takes it off the plan, the MT of the remaining horizon is solved again from the current state (remaining limits, storage levels, outages) and the plan is replaced | MT, rolling solve, forced outage samples | Whether the forced outage loss of model S (`hard` 6.8 %) shrinks: updated every window it is 5.9 %, and `target` goes 29.4 → 8.0 % | Medium | None |
| G6 | Day-ahead / real time (done, day-ahead clearing minimises cost) | 8.1 below | ST rolling solve, MT plan | With an exact forecast, same result as today's ST. With errors, the cost is greater or equal (exact conditions in [ALGORITHM.md](ALGORITHM.md#day-ahead-and-real-time)) | Large | G4. Shares with G5 the solving again from a state passed on |
| G7 | Transmission limits in PASA (done) | Buses are grouped into about 5–10 regions. For each set of regions, "demand − supply − what can come in" is calculated, and the largest value is the shortfall of that hour (max-flow min-cut). With n regions there are 2^n sets, so samples are processed fast without optimisation. The voltage angle condition of DC power flow is ignored, so it is an approximation from below of the shortfall | PASA samples, clustering | With unlimited capacity between regions, same as now. Small cases are compared with the shortfall solved by optimisation | Medium to large | Better after G1 (same sample code) |
| G8 | Water values (steps 1 and 2 done) | Step 1: solve MT with several inflow scenarios and give ST the average water value. Step 2: build the future value of the remaining water week by week as a piecewise linear function (SDDP) and attach it to the end of the ST window. Multi-stage stochastic optimisation has the same frame as step 2, so it is not built separately | MT dual values, the `price` way, two-stage stochastic optimisation | With one scenario, same as today's MT (confirmed); two equal scenarios equal one (confirmed); drought, normal and flood equal the values solved by hand (confirmed). On a small problem, the SDDP lower bound and first decision equal the answer of the whole scenario tree within 0.1 % (confirmed) | Step 1 medium, step 2 large | - |
| G9 | Switching operating configurations of a combined cycle plant (done) | One link has a 0/1 variable for each configuration and each transition. It is not split into several virtual generators, so capacity, emissions and reserve are not counted twice. Equations in [ALGORITHM.md](ALGORITHM.md#operating-configurations-of-a-combined-cycle-plant) | Plant module, unit commitment | With one configuration, same as now (confirmed). Problems where switching pays and where it does not, minimum times, ramps and window boundaries compared by counting every path (confirmed) | Medium | Data by configuration for the generators to be used |
| G10 | Auction clearing engine (done) | 8.2 below. Equations in [ALGORITHM.md](ALGORITHM.md#auction-clearing) | Market simulation, strategic bidding, nodal price breakdown | Without blocks and zones, same price as today's stack. Small block offer problems compared by counting every combination | Medium to large | G4 (reserve bid together, done) |

### 8.1 G6: structure of day-ahead / real time

The outside, which moves time forward, is a simulation, and the inside of each step is an optimisation.

1. **Day-ahead**: optimise the day (and a look-ahead) with the forecast demand, wind and solar, and set the unit commitment and reserve.
2. **Real time**: put in the actual values and optimise again at short intervals. The starts of slow generators are bound by the day-ahead decision; only output, storage and fast generators change. The reserve that was held is used here.
3. At the end of the day, the actual storage levels and generator states are passed to the day-ahead of the next day.

- Optimisation of the whole year is not used in here, because not knowing the future is the purpose of this run. The yearly limits and storage plans from MT are used as they are, and the whole solve that knows the full future is used only as a standard to compare with.
- Forecast: a forecast series is written in the model, or samples are drawn from an error model (fixed seed).
- Settlement: day-ahead quantities at the day-ahead price, real-time differences at the real-time price.
- Clearing in the day-ahead stage uses the engine of G10. If offers equal costs, the result is the same as cost minimisation.

### 8.2 G10: structure of the auction clearing engine

Today's method stacks from the cheapest, hour by hour, so it cannot handle offers that link hours or zones. Clearing is changed to an optimisation that maximises the sum of "demand bids − supply offers" (social welfare).

1. **Offers**: several steps of price and quantity for each generator and hour. Block offers (several hours accepted or rejected as a whole), linked and exclusive blocks. If no offer is written, it is made from cost (fuel cost module included).
2. **Network**: choose from one zone, capacity between zones, or nodes.
3. **Operating constraints**: choose whether to put start-up cost, minimum output and ramps inside the clearing.
4. **Prices**: blocks and starts are on/off decisions, so dual values do not come out directly. The decisions are fixed and it is solved again to get prices by hour and zone.
5. **Reserve**: the products of the reserve module are accepted in the same problem. If no offer is written, the holding cost is used (0 if empty). The price includes the energy profit given up for reserve.
6. **Settlement**: uniform price, pay-as-bid, and a make-whole payment for generators that could not recover their cost from prices alone. Reserve income is included. If a block makes a loss, it is marked or solved again.

Today's stack stays as the fast option. The rules of a particular market are not fixed in the engine; they are made by combining the options above. The rules of each market must be confirmed in official documents when they are built.

### 8.3 Order

G1, G2 → G3 → G4 → G5 → G10 → G6 → G7 → G8 step 1 → G8 step 2, G9. All done.

- G1 and G2 first, as they are small and do not rely on anything else.
- G4 before G6: using in real time the reserve held day-ahead is the core of G6.
- G10 before G6: the day-ahead and real-time markets use this engine.
- G5 before G6: both need solving again from the current state, and G5 is smaller.
- For a system with large long-term fuel contracts or demand concentrated in one place, there is a reason to bring G3 and G7 forward.

### 8.4 Not in the plan

Head effect, LT with a load duration curve, inertia constraints, choosing the time of retirement in LT, pipeline linepack, oligopoly competition with a transmission network. Looked at again if needed.

## 9. Sources (PLEXOS [confirmed] items)

- [LT Plan Class](https://portal.energyexemplar.com/help/plexos/Main.LTPLan.html), [LT Plan - Ancillary Services](https://portal.energyexemplar.com/help/plexos/Main.LTPlan11.html)
- [PASA Class](https://portal.energyexemplar.com/help/plexos/Main.PASA.html), [MT Schedule Class](https://portal.energyexemplar.com/help/plexos/Main.MTSchedule.html), [ST Schedule Class](https://portal.energyexemplar.com/help/plexos/Main.STSchedule.html)
- [Model Class](https://portal.energyexemplar.com/help/plexos/Main.Model.html), [6.206 Release Notes](https://portal.energyexemplar.com/help/robotest/Main.6206.html) (Interleaved)
- [Unit Commitment](https://portal.energyexemplar.com/help/plexos/Article.UnitCommitment.html), [6.202 Release Notes](https://portal.energyexemplar.com/help/robotest/Main.6202.html) (heat rate detail by stage)
- [6.300 Release Notes](https://portal.energyexemplar.com/help/robotest/Main.6300.html) (gas, multi-stage stochastic optimisation, heat storage), [8.300 Release Notes](https://portal.energyexemplar.com/help/robotest/Main.8300.html) (scenario tree)
- [Output List](https://portal.energyexemplar.com/unified-help/plexos-cloud/assets/docs/PLEXOS%20Output%20List%20for%20In%20AppReporting.pdf) (reserve products, take-or-pay, emissions, Cournot)
- [Power Core Certification Course Catalog](http://portal.energyexemplar.com/help/walkme//xPert/xPert/PLEXOS%20Power%20Core%20Certification%20Course%20Catalog%20(2).pdf) (fuel price and transport cost)
- [Stochastic Hydro Optimization](https://portal.energyexemplar.com/unified-help/plexos-desktop/assets/docs/PLEXOS_Stochastic_Hydro_Optimization_V01.pdf) (SDDP, Storage and Waterway)
- [PyPSA paper, arXiv 1707.09913](https://arxiv.org/pdf/1707.09913) (comparison of non-linear power flow)

The documents were read as summaries in search results, and some are release notes of old versions. Before using this for a contract or purchase decision, confirm it again in the documents of the current version.
