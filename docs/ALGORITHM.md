# Algorithms

The equations Ragnarok adds to or writes into the PyPSA problem, with their assumptions. So far this file covers the hydro cascade and the
operating reserve; the other modules are described in [backend.md](./backend.md) and in the docstrings of their code.

## Hydro cascade (dams on one river)

Code: `backend/app/model/plants/hydro.py` (rows), `hydro_solve.py` (solve time), `results.py` (`_cascade`). Tests: `backend/tests/test_plants_hydro.py`.

Sets: dams $d$; $U(d)$ the dams that flow directly into $d$; snapshots $t$ with length $w_t$ (h).

| Symbol | Meaning | Unit |
|---|---|---|
| $i_{d,t}$ | natural inflow | thousand m3/h |
| $u_{d,t},\ s_{d,t}$ | water turbined, spilled | thousand m3/h |
| $q_{d,t}$ | water released into the river, $u+s$ | thousand m3/h |
| $a_{d,t}$ | water arriving from upstream | thousand m3/h |
| $e_{d,t}$ | reservoir content at the end of $t$ | thousand m3 |
| $\tau_d$ | travel time to the downstream dam | h |
| $k_d$ | energy per unit of water | kWh/m3 = MWh per thousand m3 |
| $P_d$ | turbine capacity | MW |

You enter flows in m3/s (1 m3/s = 3.6 thousand m3/h) and volumes in m3.

**Water balance of a dam**

$$ e_{d,t} = e_{d,t-1} + w_t\,(i_{d,t} + a_{d,t} - u_{d,t} - s_{d,t}), \qquad 0 \le e_{d,t} \le V_d $$

ASCII: `e[d,t] = e[d,t-1] + w[t]*(i[d,t] + a[d,t] - u[d,t] - s[d,t]); 0 <= e[d,t] <= V[d]`

A run-of-river dam has $V_d = 0$: there is no store, and what arrives leaves in the same snapshot. All inflow enters; what neither the turbine nor
the reservoir can take is spilled.

**Electricity**

$$ p_{d,t} = k_d\,u_{d,t}, \qquad 0 \le u_{d,t} \le P_d / k_d, \qquad k_d = \rho\, g\, H_d\, \eta_d $$

ASCII: `p[d,t] = k[d]*u[d,t]; 0 <= u[d,t] <= P[d]/k[d]; k = rho*g*H*eta`

$\rho$ is the density of water (1000 kg/m3) and $g$ standard gravity (9.80665 m/s2), both from pint; $H_d$ the net head (m); $\eta_d$ the efficiency of
turbine and generator (per unit). $k_d$ can be entered directly instead.

**Release**

$$ q_{d,t} = u_{d,t} + s_{d,t}, \qquad \underline r_d \le q_{d,t} \le \overline r_d, \qquad 0 \le s_{d,t} \le \overline s_d $$

ASCII: `q[d,t] = u[d,t] + s[d,t]; rmin[d] <= q[d,t] <= rmax[d]; 0 <= s[d,t] <= smax[d]`

**Travel time**

$$ a_{d,t} = \sum_{v \in U(d)} q_{v,\,t-\tau_v} $$

ASCII: `a[d,t] = sum over v in U(d) of q[v, t - tau[v]]`

This is PyPSA's own Link `delay`. A travel time of 0 adds no constraint. PyPSA counts a delay in whole snapshots and rounds it up (3 h on a 2 h step is
4 h); the run notes say so.

**Water already on its way.** PyPSA lets nothing arrive whose source lies before the snapshots being solved. Ragnarok adds it as a known amount:

- before the run starts, dam $v$ releases the constant "release before the start" you enter; blank means the river below it is **empty**, so nothing
  arrives in the first $\tau_v$ hours (the preview warns);
- in a rolling run, a later window receives what the earlier windows released;
- water released in the last $\tau_v$ hours is still in the river when the run ends. It is not counted as stored and has no value to the solver
  (reported as `underWayAtEndM3`).

**End level**

$$ e_{d,T} \ge E^{end}_d $$

ASCII: `e[d, last snapshot] >= E_end[d]`. With a rolling horizon it applies only in the window that contains the last snapshot of the run.

**Not modelled**

- The head is constant: the effect of the water level (and of the tailwater) on the energy per m3 is **not** modelled, so the problem stays linear.
- Evaporation, seepage, pumping, and a travel time that changes with the flow.

**Refused.** A travel time needs snapshots of equal length in sequence, so uneven snapshot weightings and sampled blocks are refused with a travel time.
Stochastic runs are refused with an end volume or a release before the start.

## Operating reserve

Code: `backend/app/modules/reserves/reserves.py`. Settings: `reserveConfig`. Tests: `backend/tests/test_reserves.py`, `backend/tests/test_chain_reserves.py`.
The reserve is held inside the solve, on one bus for the whole system, in every mode that solves with PyPSA except stochastic scenarios.

Sets: generators $g$ and storage units $s$ that may hold reserve; snapshots $t$; $y(t)$ the investment period of $t$.

| Symbol | Meaning | Unit |
|---|---|---|
| $p_{g,t}$, $p^{dis}_{s,t}$ | output, discharge | MW |
| $r_{g,t}$, $r_{s,t}$ | reserve held | MW |
| $R_t$ | reserve asked for | MW |
| $z_t$ | reserve that is missing | MW |
| $D_t$ | load of the system | MW |
| $\alpha$ | `fraction`, share of load | per unit |
| $R^{fix}$ | `requirementMw` | MW |
| $L$, $L_k$ | largest unit that may hold reserve; in group $k$ of snapshots | MW |
| $P_g$, $P_s$ | capacity | MW |
| $\overline p_{g,t}$ | `p_max_pu`, 0 while the unit is switched off or does not exist | per unit |
| $w_t$ | length of the snapshot in the objective | h |
| $\omega_y$ | objective weight of the investment period, 1 without periods | - |
| $\pi^{z}$ | `shortfallPrice` | currency per MW and hour |
| $\pi^{r}$ | `reserveCost` | currency per MW and hour |

**Requirement**

$$ \sum_g r_{g,t} + \sum_s r_{s,t} + z_t \ge R_t, \qquad R_t = \alpha D_t + L + R^{fix}, \qquad r, z \ge 0 $$

ASCII: `sum_g r[g,t] + sum_s r[s,t] + z[t] >= R[t];  R[t] = alpha*D[t] + L + Rfix`

`requirementType` chooses the terms: `fraction`, `largestUnit`, `both`, or `fixed` ($R^{fix}$ alone). $R^{fix}$ is added in every type.

**Largest unit while capacities are chosen (LT).** The largest unit is then a result of the solve, $L = \max_g P_g$ with $P_g$ a variable. A maximum that only
raises a requirement can be written with linear rows. $k$ is a group of snapshots in which the same units exist (an investment period), $P^{fix}_k$ the
largest unit there whose size is given, $G_k$ the units there that the run sizes:

$$ L_k \ge P^{fix}_k, \qquad L_k \ge P_g \;\; \forall g \in G_k, \qquad \sum_g r_{g,t} + \sum_s r_{s,t} + z_t - L_{k(t)} \ge \alpha D_t + R^{fix} $$

ASCII: `L[k] >= Pfix[k];  L[k] >= P[g] for g in G[k];  sum_g r[g,t] + sum_s r[s,t] + z[t] - L[k(t)] >= alpha*D[t] + Rfix`

A larger $L_k$ only asks for more, so it lies at the maximum wherever reserve costs something. Where reserve is free it may lie above; the result therefore
reports $\max(P^{fix}_k, \max_g P_g)$, and the reserve held is never below that. LT hands its capacities to MT and ST, where the term is the constant
$L = \max_g P_g$: the same number. This adds one variable and at most $|G_k|$ rows per group, not per hour. With $G_k$ empty the term is a constant and the
problem is the one of before. A row counts as one unit: a row that stands for several (`outage_unit_mw`) is still taken whole.

Checked by hand from an empty system: energy needs 200 MW of base. The reserve needs $P_b + P_p - 200 \ge \max(P_b, P_p)$, so the peak plant is as large as base,
200 MW, and LT, MT and ST all ask for 200 MW.

**Who can hold it**

$$ p_{g,t} + r_{g,t} \le P_g\, \overline p_{g,t} $$

ASCII: `p[g,t] + r[g,t] <= P[g]*pmax[g,t]`

$P_g$ is a variable for a unit that the run sizes. A committable unit under the spinning rule holds reserve on its status $u_{g,t}$:
$p + r \le P_g\, \overline p\, u$ for a given size, $p + r \le P^{mod}_g\, \overline p\, u$ for a modular unit ($u$ counts modules), and for a size chosen here
$p + r \le M_g u$ next to the row above, with PyPSA's own $M_g$.
ASCII: `p + r <= P*pmax*u;  p + r <= Pmod*pmax*u;  p + r <= M*u`

Storage units (`includeStorageUnits`), $h$ = `reserveDurationHours` (h), $\eta_s$ discharge efficiency (per unit), $e_{s,t}$ stored energy (MWh):

$$ p^{dis}_{s,t} + r_{s,t} \le P_s\, \overline p_{s,t}, \qquad r_{s,t}\, h / \eta_s \le e_{s,t} $$

ASCII: `pdis[s,t] + r[s,t] <= P[s]*pmax[s,t];  r[s,t]*h/eta[s] <= e[s,t]`

$P_s$ is a variable for a unit that LT sizes. Batteries modelled as a store with two links hold none. The spinning rule for other units and the ceiling per
unit are in the docstring of the module.

$r_{g,t}$ and $r_{s,t}$ are stored with the run by the hour: output series `generators-r` and `storage_units-r` (MW), for the assets that held any.

**Missing reserve.** With `shortfallPrice`, the objective gets the penalty

$$ C^{z} = \pi^{z} \sum_t w_t\, \omega_{y(t)}\, z_t $$

ASCII: `Cz = price * sum_t w[t]*omega[y(t)]*z[t]`

With the setting blank, $z$ does not exist and the requirement must hold: the problem is the same as before the setting was added. A run that cannot hold it
then has no solution. Load shedding holds no reserve itself: it helps only as far as it lets units run lower, so it does not help when $R_t$ is above the
capacity of all units that may hold reserve. The error names the reserve as a possible cause.

**Reserve price.** $\lambda_t$ is the dual of the requirement (currency per MW):

$$ \pi_t = \frac{\lambda_t}{w_t\, \omega_{y(t)}} $$

ASCII: `price[t] = dual[t] / (w[t]*omega[y(t)])`

$z_t$ has the cost $\pi^{z} w_t \omega_{y(t)}$, so $\pi_t \le \pi^{z}$, and $\pi_t = \pi^{z}$ where $z_t > 0$. A run with unit commitment has no duals and so no price; $z_t$ is
still known. If $\pi^{z}$ is below the cost of load shedding less the running cost of a unit, reserve is given up before load is shed.

**Holding cost.** `reserveCost` adds $\pi^{r} \sum_t w_t\, \omega_{y(t)} \left(\sum_g r_{g,t} + \sum_s r_{s,t}\right)$. ASCII: `pi_r * sum_t w[t]*omega[y(t)]*(sum_g r[g,t] + sum_s r[s,t])`.

Both terms are in the cost breakdown (*Reserve shortfall*, *Reserve holding cost*), so they are part of the cost that LT, MT and ST are compared by. The
result states the missing reserve by snapshot (MW), and its energy (MWh), hours and cost.

Checked by hand: 200 MW of units, load 90 MW, 130 MW asked: 20 MW are missing and the price is $\pi^{z}$. In a chain, a MW of peak plant for the reserve costs 500
and serves 100 h: below 5 per MW and hour LT builds none and 2,000 MWh are missing in LT, MT and ST; above it LT builds, and none is missing.

## Pollutants (SOx, NOx, dust)

Code: `backend/app/modules/emissions/` (`pollutants.py`, `limits.py`, `report.py`) and the charge in `backend/app/modules/carbon_pricing/term.py`. Input: the
sheets `RAGNAROK_Pollutants`, `RAGNAROK_EmissionFactors`, `RAGNAROK_Abatement` ([project-file.md](project-file.md)). Tests: `backend/tests/test_pollutants.py`,
`backend/tests/test_pollutants_chain.py`, `backend/tests/test_co2_only_baseline.py`. CO2 uses the same rules and keeps its own inputs.

| Symbol | Meaning | Unit |
|---|---|---|
| $p_{g,t}$ | electric output of generator $g$, abatement equipment taken off | MW |
| $f_{g,j}$ | factor of pollutant $j$ before abatement, unit `.../MWh_fuel` (converted: 1 kg = 0.001 t) | t per MWh of fuel |
| $e_{g,j}$ | the same, unit `.../MWh_electric`, stated without the equipment | t per MWh of electricity |
| $\eta_{g,t}$, $\eta'_{g,t}$ | efficiency of the workbook, and with equipment | per unit |
| $r_{g,k,j}$ | `removal`: part of $j$ that equipment $k$ removes | per unit |
| $\ell_{g,k}$ | `efficiency_loss`: part of the electric output equipment $k$ uses | per unit |
| $v_{g,k}$ | `variable_cost` of equipment $k$ | currency per MWh of electricity |
| $\pi_{j,t}$ | price in force in the year of $t$; $\pi_t$, $c_g$: carbon price, `co2_emissions` | currency per t; t per MWh of fuel |
| $L_{j,Y}$ | limit in force in year $Y$ | t per year |
| $w_t$, $w^{obj}_t$, $\omega_y$ | hours of the snapshot in energy sums and in the objective; objective weight of the investment period | h, h, - |

**Emission per MWh of electricity.** $L_g$ is the output left after the equipment, $K_{g,j}$ the part that leaves the stack:

$$ L_g = \prod_k (1-\ell_{g,k}), \quad \eta'_{g,t} = \eta_{g,t} L_g, \quad K_{g,j} = \prod_k (1-r_{g,k,j}), \quad a_{g,j,t} = K_{g,j}\,\frac{f_{g,j}}{\eta'_{g,t}} \;\text{ or }\; K_{g,j}\,\frac{e_{g,j}}{L_g} $$

ASCII: `L = prod(1 - loss);  eta' = eta * L;  K = prod(1 - removal);  a = K * f / eta'  or  a = K * e / L`

$\eta'$ replaces the efficiency in the built network, so the CO2 of the generator and the fuel cost of the Fuel costs module rise with it. A `marginal_cost`
typed in the workbook does not follow, and the run notes say so. The equipment always runs, and `p_nom` stays as stated.

**Price and equipment cost.** Before, the objective had the carbon term only; now each priced pollutant and the equipment add to the same coefficient:

$$ \text{before: } \kappa_{g,t} = \pi_t \frac{c_g}{\eta_{g,t}} \qquad \text{after: } \kappa_{g,t} = \pi_t \frac{c_g}{\eta'_{g,t}} + \sum_j \pi_{j,t}\, a_{g,j,t} + \sum_k v_{g,k}, \qquad \min \; \dots + \sum_{g,t} \omega_{y(t)} w^{obj}_t \kappa_{g,t}\, p_{g,t} $$

ASCII: `before kappa = pi*c/eta;  after kappa = pi*c/eta' + sum_j pi[j]*a[g,j] + sum_k v[g,k];  objective += sum omega*w*kappa*p`

Without pollutant rows the two are the same.

**Yearly limit and shadow price.** One row for each limited pollutant and year $Y$ (a calendar year, or an investment period counted as one year):

$$ \sum_{t \in Y} w_t \sum_g a_{g,j}\, p_{g,t} \le L_{j,Y}\, \frac{\sum_{t \in Y} w_t}{8760} \quad (\mu_{j,Y}), \qquad \lambda_{j,Y} = -\mu_{j,Y} / \omega_Y $$

ASCII: `sum w[t]*a[g,j]*p[g,t] <= L * sum(w)/8760;  lambda = -mu/omega`

$\lambda$ (currency per t) is what one more tonne would save. The limit is a period budget (`modules/constraints/period_budgets.py`), the form a CO2 limit has in a
rolling run. So rolling windows get what is left of it, the MT plan splits it over the year, ST follows that plan, LT holds it in every period, and
each single year of a pathway gets its own. A rolling run has one price per window. A run with unit commitment has none. With $a$ changing over time (a factor per
MWh of fuel and an efficiency series) a limit is refused, because the row uses one $a_{g,j}$.

**Not known is not zero.** A generator without a factor is in no sum and is listed as not counted. A limit then holds for the counted generators only.
Links, storage units and stores are never counted.

Checked by hand: load 100 MW in one hour that stands for 8760 h, `coal` 20 per MWh with $a$ = 2 kg/MWh of fuel / 0.4 = 0.005 t/MWh, `gas` 50 per MWh with
$a$ = 0.5 / 0.5 kg = 0.001 t/MWh.

- Price: the order turns at $20 + 0.005\pi = 50 + 0.001\pi$, $\pi$ = 7,500 per t. At 7,000 coal runs, at 8,000 gas.
- Limit of 0.3 t per hour: 50 MW each, and $\lambda = (50-20)/(0.005-0.001)$ = 7,500 per t.
- Equipment on coal with $r$ = 0.9, $v$ = 3, $\ell$ = 0.04: $\eta'$ = 0.384, $a$ = 0.1 × 0.002 / 0.384 = 0.00052 t/MWh, CO2 0.34 / 0.384 t/MWh. At 8,000 per t coal runs again.

## Fuel contracts and take-or-pay

Code: `backend/app/modules/fuel_costs/` (`contracts.py`, `contract_solve.py`). Input: the sheet `RAGNAROK_FuelContracts` ([project-file.md](project-file.md)).
Tests: `backend/tests/test_fuel_contracts.py`, `backend/tests/test_no_contract_baseline.py`. All prices and quantities come from the user.

| Symbol | Meaning | Unit |
|---|---|---|
| $p_{g,t}$, $\eta_{g,t}$ | electric output and efficiency of unit $g$; a Link counts its input, which is the fuel | MW, per unit |
| $q_{k,t}$ | fuel taken from contract $k$ (variable) | MW of fuel |
| $u_{k,Y}$ | take-or-pay quantity not used in year $Y$ (variable) | MWh of fuel |
| $\pi_t$ | market price of the fuel | currency per MWh of fuel |
| $c_k$, $r_k$, $c^u_k$ | `price`, `transport`, `unused_price` (blank: $c_k$) | currency per MWh of fuel |
| $Q_k$, $T_k$ | `quantity`, `take_or_pay` | MWh of fuel per year |
| $w_t$, $H_Y$ | hours of the snapshot; hours of the run in year $Y$, $H_Y = \sum_{t \in Y} w_t$ | h |
| $\omega_Y$ | objective weight of the investment period, 1 outside pathways | - |

**Objective.** Before, all fuel $f$ costs its market price: $\pi_t / \eta_{g,t}$ is part of `marginal_cost`. That stays, and the contracts add the difference
for the fuel they deliver and the payment for what is not used:

$$ \text{before: } \min \sum_{g,t} w_t \omega_Y \frac{\pi_t}{\eta_{g,t}} p_{g,t} + \dots \qquad \text{after: } \min \sum_{g,t} w_t \omega_Y \frac{\pi_t}{\eta_{g,t}} p_{g,t} + \sum_{k,t} w_t \omega_Y (c_k + r_k - \pi_t)\, q_{k,t} + \sum_{k,Y} \omega_Y c^u_k u_{k,Y} + \dots $$

ASCII: `before sum w*omega*pi/eta*p;  after ... + sum w*omega*(c + r - pi)*q + sum omega*cu*u`

**Rules.** Contract fuel is fuel that is burnt; with `beyond` = `none` it is all of it:

$$ \sum_{k \in f} q_{k,t} \le \sum_{g \in f} \frac{p_{g,t}}{\eta_{g,t}}, \qquad \sum_{t \in Y} w_t q_{k,t} \le Q_k \frac{H_Y}{8760} \;(\mu), \qquad u_{k,Y} \ge T_k \frac{H_Y}{8760} - \sum_{t \in Y} w_t q_{k,t} \;(\nu), \qquad q, u \ge 0 $$

ASCII: `sum_k q <= sum p/eta;  sum_Y w*q <= Q*H/8760;  u >= T*H/8760 - sum_Y w*q`

$-\mu/\omega_Y$ is what one more MWh of contract fuel would save, $\nu/\omega_Y$ what one MWh of take-or-pay less would save. A run with unit commitment has neither.
Without contracts nothing is added to the problem.

**Several contracts of one fuel** are a price by quantity: the cheapest is used first. A price that falls once a quantity is passed has no linear form and cannot be
stated. Unused fuel is not carried into the next year.

**Rolling windows.** A window with $h$ hours of year $Y$, of which $h_{left}$ are still open, and $U$ taken before it, gets

$$ \sum_{t \in window} w_t q_{k,t} \le \left(Q_k \tfrac{H_Y}{8760} - U\right) \frac{h}{h_{left}}, \qquad u \ge \left(T_k \tfrac{H_Y}{8760} - U\right) \frac{h}{h_{left}} - \sum_{t \in window} w_t q_{k,t} $$

ASCII: `use <= (Q' - U)*h/h_left;  u >= (T' - U)*h/h_left - use`

The windows together never pass the maximum, and the payment is computed once, from what the whole year used. Shares by hours are not optimal when fuel is burnt
unevenly: contract fuel can stay unused that one solve would use, and the run notes say so.

**Chain.** The MT run gives a plan for each quantity, named `<contract> maximum <year>` and `<contract> take <year>`. The windows of ST follow it as they follow any
yearly limit (`backend/pypsa/chain/paths.py`), and may never pass the maximum. A duty that MT leaves partly unused is planned as MT uses it. Each single year of a
pathway gets the rows that hold in it.

**Refused, with the reason:** a fuel without a market price, a unit whose fuel cost is not known apart (piecewise costs, `stand_by_cost`), and near-optimal
alternatives, bid strategy, asset swap, merchant, market simulation, stochastic scenarios, power flow and contingency analysis.

**Reported.** Costs of single units and companies stay at the market price of the fuel. The cost breakdown has the lines "Fuel contracts, difference from the market
price" and "Take-or-pay payments", so its sum is the cost of the run.

Checked by hand: load 100 MW in one hour that stands for 8760 h, `coal` 40 per MWh, `gas` $\eta$ = 0.5 with market price 30, so 60 per MWh.

- $c$ = 15, $Q$ = 100 MW × 8760 h: contract gas costs 30 per MWh and gives 50 MW, coal the other 50. $-\mu$ = 0.5 × 40 − 15 = 5.
- $c$ = 25, $T$ = 100 MW × 8760 h, gas unit of 30 MW: 60 MW of fuel used, 40 not. The payment is 25 × 40 × 8760, and $\nu$ = 25.
- The same with a gas unit of 150 MW and $c^u$ = 10: the duty is used exactly, 50 MW of gas, and $\nu$ = 25 − 0.5 × 40 = 5. With $c^u$ = 3 no gas runs and all of $T$ is paid for.

## Auction clearing

Code: `backend/app/studies/market_studies/` (`auction_engine.py`, `auction.py`, `auction_inputs.py`). Tests: `backend/tests/test_auction.py`.
Switched on with `marketSimConfig.engine` = `auction`; settings in `marketSimConfig.auction`; rows in `RAGNAROK_AuctionOffers`, `RAGNAROK_AuctionBlocks` and
`RAGNAROK_AuctionLimits` ([project-file.md](project-file.md)). The merit-order stack stays the default.

| Symbol | Meaning | Unit |
|---|---|---|
| $w_t$, $h_t$ | hours a snapshot stands for; hours between two storage levels | h |
| $L_{z,t}$, $s_{z,t}$ | firm demand of zone $z$; the part not served (variable) | MW |
| $V$, $v_d$ | value of lost load; willingness to pay of demand step $d$ | currency/MWh |
| $d_{d,t}$ | elastic demand served (variable, up to its step) | MW |
| $b_{k,t}$, $q_{k,t}$ | price and accepted quantity of offer step $k$ (variable, up to its step) | currency/MWh, MW |
| $p_b$, $Q_b$, $T_b$ | price, quantity and snapshots of block $b$ | currency/MWh, MW, - |
| $r_b$, $a_b$, $m_b$ | accepted share (variable); accepted or not (yes/no); smallest share `min_accept` | - |
| $P_{g,t}$, $u_{g,t}$, $y_{g,t}$, $x_{g,t}$ | output of unit $g$; running (yes/no); start; stop | MW, -, -, - |
| $\bar P_{g,t}$, $\underline P_{g,t}$ | available output; minimum output while running | MW |
| $S_g$, $D_g$, $N_g$ | start-up, shut-down and stand-by cost | currency, currency, currency/h |
| $f_{e,t}$, $\eta_{e,z}$ | power entering connection $e$; share arriving in zone $z$ | MW, - |
| $\lambda_{z,t}$ | price | currency/MWh |

**Clearing.** The hours of one auction (`hours`, 24 by default) are cleared together for the largest welfare:

$$ \max \sum_t w_t \Big( \sum_d v_d d_{d,t} + V \sum_z (L_{z,t} - s_{z,t}) - \sum_k b_{k,t} q_{k,t} \Big) - \sum_b p_b Q_b r_b \sum_{t \in T_b} w_t - \sum_{g,t} (S_g y_{g,t} + D_g x_{g,t} + w_t N_g u_{g,t}) $$

$$ \sum_{k \in z} q_{k,t} + \sum_{b \in z,\, t \in T_b} Q_b r_b + \sum_{e \to z} \eta_{e,z} f_{e,t} + s_{z,t} = L_{z,t} + \sum_{d \in z} d_{d,t} + \sum_{e \leftarrow z} f_{e,t} \quad (\lambda_{z,t}) $$

ASCII: `max sum w*(wtp*d + V*(L - s) - b*q) - sum p*Q*r*hours - start - stop - stand-by;  supply + blocks + imports + shed = load + elastic + exports`

**Offers.** A unit without a row for an hour offers its free output at its cost of the hour (fuel, variable O&M and carbon price included) or at its `bids` entry. What its
blocks offer is taken out of that first; of an exclusive group the largest block counts. All steps and blocks of a unit together stay within $\bar P_{g,t}$.

**Blocks.** $m_b a_b \le r_b \le a_b$, with $m_b = 1$ for all or nothing. A block that depends on another has $r_b \le r_{parent}$. In a group $\sum_b a_b \le 1$.

**Network.** `single`: one zone. `zones`: a transport model, $-F^{back}_e \le f_{e,t} \le F_e$; the capacity is the sum of the lines, transformers and links between two zones, or
the sheet. `nodes`: every bus is a zone and lines follow the linear power flow, $X_e f_{e,t} = \theta_{start,t} - \theta_{end,t}$ ($X_e$ scaled, which changes no flow or price).

**Unit limits (optional).** $\underline P_{g,t} u_{g,t} \le P_{g,t} \le \bar P_{g,t} u_{g,t}$, $u_{g,t} - u_{g,t-1} = y_{g,t} - x_{g,t}$, minimum times
$\sum_{\tau = t - T^{up} + 1}^{t} y_{g,\tau} \le u_{g,t}$ and $\sum_{\tau = t - T^{down} + 1}^{t} x_{g,\tau} \le 1 - u_{g,t}$, and ramps
$P_{g,t} - P_{g,t-1} \le R^{up}_g u_{g,t-1} + R^{start}_g (u_{g,t} - u_{g,t-1})$, the same downwards. All ramp limits are in MW per snapshot. Unit and storage state goes from one auction to the next.

**Storage.** `rule`: a first clearing without storage gives the prices, the price quantiles of the market simulation set the schedule in the zone of the storage, and the market is cleared again with it. `cleared`: charge $c_t$ and discharge $g_t$ (MW), level $e_t$ (MWh), inflow $i_t$ (MW):
$e_t = (1 - \ell)^{h_t} e_{t-1} + h_t (\eta^{in} c_t - g_t / \eta^{out} + i_t - \text{spill}_t)$. An auction gives no value to energy left at its end.

**Prices.** $a_b$ and $u_{g,t}$ are yes/no, so the problem above has no prices. They are fixed at their result and the problem is a linear one. Its dual solutions are often
not unique, so the price is chosen among all of them: all $\lambda$ for which every accepted offer earns at least its price, every rejected offer at most its price, and every connection
that is not full joins equal prices (corrected for losses). Two linear problems in a row:

$$ \text{1. } \min_\lambda \sum_b \Big[ \sum_{b' \in F(b)} \sum_{t \in T_{b'}} w_t Q_{b'} r_{b'} (p_{b'} - \lambda_{z,t}) \Big]^+ \qquad \text{2. } \min_\lambda \sum_{z,t} w_t \left| \lambda_{z,t} - \lambda^{ref}_{z,t} \right| $$

ASCII: `1. least loss of accepted blocks;  2. closest to the dearest accepted offer of the zone and hour, with 1. kept`

$F(b)$ is $b$ and the accepted blocks that depend on it. $\lambda^{ref}$ is the dearest accepted hourly offer of the zone, $V$ when demand is not served. On a tie the lower price is
taken. Without blocks, zones and unit limits this is the price of the stack. Start-up costs are not in the price.

**Blocks at a loss** (`blockLoss`). All-or-nothing blocks can be accepted although no price covers all of them. `mark` keeps them. `drop` rejects the one with the largest
loss and clears again; this need not be the best result. `exact` excludes the combination of accepted blocks and takes the next best one, until none loses; with
$n$ blocks up to $2^n$ solves, and not together with unit commitment.

**Settlement.** Load pays $\sum w_t \lambda_{z,t} (L_{z,t} - s_{z,t} + d_{z,t})$. Units receive $\sum w_t \lambda_{z,t} P_{g,t}$ (`uniform`) or their own offer price (`payAsBid`). With uniform prices the
difference between the zones is the congestion rent: $\text{load payment} = \text{units} + \text{storage} + \text{rent}$. With `makeWhole` a unit gets, per auction, what its revenue $R_g$ misses of its
accepted offers and start-up, shut-down and stand-by costs, and the load pays it:

$$ M_g = \max\Big(0,\; \sum_t w_t \sum_{k \in g} b_{k,t} q_{k,t} + \sum_{b \in g} p_b Q_b r_b \sum_{t \in T_b} w_t + \sum_t (S_g y_{g,t} + D_g x_{g,t} + w_t N_g u_{g,t}) - R_g \Big) $$

ASCII: `M = max(0, accepted offers + start, stop and stand-by cost - revenue)`

**Different from the stack on purpose.** When only a part of an elastic demand step is served, the auction price is the willingness to pay of that step; the stack takes
the last accepted supply offer. When $V$ is below an offer, the auction leaves demand unserved; the stack still uses the offer.

**Not in the auction:** reserves offered together with energy (several reserve products come first), demand blocks, flow-based zone limits, Stores and piecewise cost curves,
the optimised size of extendable units (`p_nom` is used), strategic bidding, investment periods, rolling and stochastic runs.

Checked by hand: `coal` 300 MW at 20 in North, `gas` 300 MW at 50 in South, load 50 and 200 MW, 100 MW between them. Coal gives 150, gas 100; prices 20 and 50; load
pays 50 × 20 + 200 × 50 = 11,000, units receive 3,000 + 5,000, the rent is 100 × 30 = 3,000 per hour. Checked by counting: small random block problems (partial,
dependent and exclusive blocks) have the welfare of the best of all combinations. Checked against PyPSA: nodal prices, unit commitment, ramps and storage without blocks.
