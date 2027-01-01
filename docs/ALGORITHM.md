# Algorithms

The equations Ragnarok adds to or writes into the PyPSA problem, with their assumptions. So far this file covers the hydro cascade, the
operating reserve, outages with a partial state, discounting with annuity, rate of return and WACC, plans made again during a run, water values from inflow scenarios and by SDDP, economic retirement with the capacity market, and day-ahead with real time; the other modules are described in [backend.md](./backend.md) and in the docstrings of their code.

## Hydro cascade (dams on one river)

Code: `backend/component/generation/plants/hydro.py` (rows), `hydro_solve.py` (solve time), `results.py` (`_cascade`). Tests: `backend/tests/component/generation/test_plants_hydro.py`.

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

## Operating configurations of a combined-cycle plant

Code: `backend/component/generation/plants/configurations.py` (what may be stated), `configurations_solve.py` (the rows), `configurations_results.py`. Fields `configurations`, `transitions`,
`startConfiguration`, `availabilityBasis`, `configurationReserve` of the plant types `ccgt` and `cofiring_network`. Tests: `backend/tests/component/generation/test_plants_configurations*.py`.

A plant can run as one gas turbine alone, one with the steam turbine, two with it, and so on. Each way is a configuration $k$ with its own range, fuel line, variable O&M, minimum
times and ramp. The plant is in one of them, off, or on the way from one to another. There is no limit on their number, and no value is supplied: a blank that the plant needs
is an error that names it.

The plant stays **one** Link from the fuel bus to the electricity bus. So capacity, emissions, fuel contracts, outages, maintenance and reserve count it once, whatever the number of
configurations. PyPSA would deliver $\eta p$; here the output is a variable of its own, which takes the place of $\eta p$ in the balance of the electricity bus.

| Symbol | Meaning | Unit |
|---|---|---|
| $z_{k,t} \in \{0,1\}$ | the plant is in configuration $k$ | - |
| $y_{ab,t} \in \{0,1\}$ | the stated transition $a \to b$ begins; $o$ is off | - |
| $u_t \in \{0,1\}$ | the plant is on (PyPSA's `status`) | - |
| $W_{ab,t}$ | the transition is under way, $\sum_{s=t-T_{ab}+1}^{t} y_{ab,s}$ | - |
| $T_{ab}$, $M_k$, $D_k$ | time of the transition; minimum time in, and away from, $k$; rounded up to whole snapshots, $M, D \ge 1$ | snapshots |
| $P_{k,t}$, $G_t$ | output in $k$; output of the plant | MW |
| $p_t$ | fuel | MW_th |
| $\underline P_k$, $\overline P_k$ | `minMw`, `maxMw`; $\overline P = \max_k \overline P_k$ is the capacity | MW |
| $F^0_k$, $b_k$ | fuel at no load, fuel per MW, from the two stated efficiencies or heat rates | MW_th, MW_th/MW |
| $Q_{ab}$, $f_{ab}$ | output during the transition; 0 for a start or shutdown when blank; between two configurations it must be stated when the transition takes time. Fuel per MW of it: the mean heat rate at minimum output of $a$ ($b$ for a start) | MW, MW_th/MW |
| $E_{ab}$, $C_{ab}$ | `fuelMwhTh`, `cost` of one transition | MWh_th, currency |
| $R_k$ | ramp in $k$ over one snapshot | MW |
| $a_t$ | availability (`p_max_pu`: outage, rating) | per unit |
| $m_t$ | share of the minimum output that an outage leaves (`p_min_pu` series over the static value) | per unit |
| $h_t$, $w_t$ | hours of the snapshot; its weight in the objective | h |
| $v_k$, $c_t$ | variable O&M in $k$ per MWh of electricity; `marginal_cost` of the Link per MWh of fuel, without a fuel price in it | currency/MWh |

**One state, moved only by stated transitions**

$$ z_{k,t} = z_{k,t-1} - \sum_b y_{kb,t} + \sum_a y_{ak,t-T_{ak}}, \qquad \sum_k z_{k,t} + \sum_{ab} W_{ab,t} = u_t $$

$$ \sum_b y_{kb,t} \le z_{k,t-1}, \qquad \sum_b y_{ob,t} \le 1 - u_{t-1}, \qquad \sum_a y_{ao,t-T_{ao}} \le 1 - u_t $$

ASCII: `z[k,t] = z[k,t-1] - sum_b y[kb,t] + sum_a y[ak,t-T];  sum_k z[k,t] + sum W[ab,t] = u[t];  sum_b y[kb,t] <= z[k,t-1];  sum_b y[ob,t] <= 1 - u[t-1];  arrivals at off <= 1 - u[t]`

A transition without a time leaves $a$ and is in $b$ in the same snapshot. One that is not stated has no variable, so it cannot happen.

**Minimum times**

$$ \sum_{s=t-M_k+1}^{t} \sum_a y_{ak,s-T_{ak}} \le z_{k,t}, \qquad \sum_{s=t-D_k+1}^{t} \sum_b y_{kb,s} \le 1 - z_{k,t} $$

ASCII: `arrivals at k in the last M snapshots <= z[k,t];  departures from k in the last D snapshots <= 1 - z[k,t]`

The minimum up and down time of the plant as a whole stay PyPSA's own rows on $u_t$.

**Output**

$$ m_t \underline P_k z_{k,t} \le P_{k,t} \le \overline P_k z_{k,t}, \qquad G_t = \sum_k P_{k,t} + m_t \sum_{ab} Q_{ab} W_{ab,t}, \qquad G_t \le a_t \overline P u_t $$

ASCII: `m*Pmin[k]*z <= P[k] <= Pmax[k]*z;  G = sum_k P[k] + m*sum Q*W;  G <= a*Pcap*u`

With `availabilityBasis` = `plant` (starting value) a reduced availability limits the output of the plant: at 0.5 a plant of 200 MW gives at most 100 MW, and a configuration of 60 MW still gives 60.
With `configuration` it also scales each one, $P_{k,t} \le a_t \overline P_k z_{k,t}$. The run does not know which turbine is out, so this is a choice of the user.

**Fuel.** During a transition the plant burns fuel for its output, and $E_{ab}$ spread evenly over the transition ($T_{ab} = 0$: in the snapshot it happens)

$$ p_t = \sum_k \big(m_t F^0_k z_{k,t} + b_k P_{k,t}\big) + \sum_{ab} \Big(m_t f_{ab} Q_{ab} + \frac{E_{ab}}{\max(T_{ab},1)\, h_t}\Big) W_{ab,t} $$

ASCII: `p = sum_k (m*F0[k]*z[k] + b[k]*P[k]) + sum_ab (m*f*Q + E/(max(T,1)*h))*W`

A transition cut off by the end of the run has burned only the part of its fuel that lies in the run.

**Ramp.** It limits the output of the plant, so it holds over a switch. The rate is that of the configuration the plant is in at $t$, during a transition that of the one it left

$$ G_t - G_{t-1} \le \sum_k R_k z_{k,t} + \sum_{a \ne o,\,b} R_a W_{ab,t} + \overline P\,[\text{start at } t], \qquad G_{t-1} - G_t \le \text{the same with } [\text{shutdown at } t] $$

ASCII: `G[t] - G[t-1] <= sum R[k]*z[k,t] + sum R[a]*W[ab,t] + Pcap*(start at t);  G[t-1] - G[t] <= the same with (shutdown at t)`

A start and a shutdown are free of it, as in PyPSA. The rows are left out where the availability itself forces a change (upward when $m_t$ rises, downward when $a_t$ falls). A switch without
a time whose two ranges are further apart than the ramp can never happen; the run says so.

**Cost.** Beside PyPSA's $\sum_t w_t\,(c_t + \text{fuel price}) p_t$ and the cost of the fuel supply:

$$ \sum_t \sum_{ab} C_{ab}\, y_{ab,t} + \sum_t w_t \Big(\sum_k v_k P_{k,t} + \sum_{ab} v_{ab} m_t Q_{ab} W_{ab,t} - c_t p_t\Big) $$

ASCII: `sum C*y + sum w*(sum_k v[k]*P[k] + sum v*m*Q*W - c*p)`

$C_{ab}$ is per transition and not weighted, like PyPSA's start-up cost. A blank $v_k$ is the plant's own, $c_t/\eta$. The start-up cost of the plant is not used: the transitions from off state theirs.

**Before the run** the plant has been in `startConfiguration` for longer than any minimum time. Without one, a free first state $z_{k,-1} \in [0,1]$, $\sum = 1$, costs nothing. In a rolling window, and in
both stages of a day-ahead run, all sums reach back into the stored rows: a transition, a minimum time and the ramp go on over the edge of a window.

**Reserve** (`configurationReserve`, starting value off: other gas turbines modelled as Links hold none either). For the products $i$ upward and $j$ downward

$$ \sum_k P_{k,t} + \sum_i r_{i,t} \le \sum_k \overline P_k z_{k,t}, \quad G_t + \sum_i r_{i,t} \le a_t \overline P u_t, \quad \sum_k P_{k,t} - \sum_j r_{j,t} \ge m_t \sum_k \underline P_k z_{k,t}, \quad \sum_{i:\,\tau_i \le \tau} r_{i,t} \le \sum_k \rho_k \tau z_{k,t} $$

ASCII: `sum P + sum r_up <= sum Pmax*z;  G + sum r_up <= a*Pcap*u;  sum P - sum r_down >= m*sum Pmin*z;  sum over products with response time <= tau of r <= sum rho[k]*tau*z[k]`

$\tau$ is the response time (min), $\rho_k$ the ramp (MW/min). So a plant holds reserve within the configuration it is in, and none during a transition.

**One configuration.** With no transition fuel or time and no reserve option, the plant is written as the plain committable plant: the same rows, the same result. The general rows with one
configuration give that result too (checked).

**Where it works.** Single run, rolling horizon, day-ahead and real time, the chain with fixed capacities, outages, maintenance, emissions and fuel contracts. A slow plant keeps its day-ahead
configuration in real time; once it has left its plan, it is free. A chain that remakes its MT during a rolling run hands over the configuration, but not how long the plant has been in it.
With relaxed on/off decisions (`forceLp`, LT) $z$ and $y$ are shares, so the cost is a lower bound. Without on/off decisions at all, as in the MT stage of the
chain, the configurations are not used: the plant is a plain one at its rated efficiency, and the run says so.

Maintenance takes its share $\mu$ (`maintenance_pu`) from the output, $G_t + \mu a_t \overline P\,[\text{in maintenance at } t] \le a_t \overline P u_t$, beside PyPSA's own limit on the fuel $p_t$. Full maintenance switches the plant off.

**Refused before the run**, with the reason: a plant whose size the run chooses (outputs are MW); near-optimal alternatives, bid strategy, asset swap, merchant analysis, market simulation with
the auction, and stochastic scenarios (they solve the network again without these rows); multi-year pathways and sampled blocks (their snapshots are not adjacent); the security-constrained
solve; power flow and contingency analysis (they decide nothing); a Link whose size was changed outside the plant; a piecewise curve on that Link; `minLoadEfficiency`, `startUpMinutes`
and `shutDownMinutes` of the plant, which the configurations and transitions state.

**Solve time.** Binaries per snapshot: 3 for the plant, one per configuration, one per stated transition. Measured on 2026-12-23 with HiGHS, 2 threads, gap 0.1 %, neighbouring transitions stated.
One plant, 168 h: 0.2, 0.6, 0.8, 1.5 and 1.7 s of solver time with 1, 2, 3, 4 and 6 configurations. Three similar plants together are much harder: 96 h took 11 s with 2 configurations, and
with 3 and 4 a gap of about 6 and 7 % was left after 30 s. Where a transition takes time at a low output, the relaxed problem starts far from the whole one. Shorter windows or a wider gap help.

**Checked** against trying every path of a small plant (`_configurations_enumeration.py`, written without these equations): hand cases for a switch that pays and one that does not, a missing
transition, time, fuel and output of a transition, minimum times, ramps, plus random plants with three configurations. Also windows, day-ahead, outages, reserve, contracts and emissions.

## Operating reserve

Code: `backend/market/market/reserves/reserves.py`. Settings: `reserveConfig`. Tests: `backend/tests/market/market/test_reserves.py`, `backend/tests/structure/test_chain_reserves.py`.
The reserve is held inside the solve, for the whole system or for each region ([below](#reserve-by-region)), in every mode that solves with PyPSA except stochastic scenarios.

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

### Several reserve products

Code: `backend/market/market/reserves/products.py`. Settings: the fields of `reserveConfig` are product 1, upward; `reserveConfig.products` lists the others. Tests:
`backend/tests/market/market/test_reserve_products.py`. Without a list and without `responseMinutes`, no variable and no row is added: the problem is the one above.

Each product $k$ has its own reserve $r_k$, requirement $R_k$, missing reserve $z_k$, penalty and price, with the equations above. Only what a unit can give is shared.

| symbol | meaning | unit |
|---|---|---|
| $U$, $D$ | upward and downward products; the index *spin*: those with the spinning rule | |
| $T_k$, $h_k$ | `responseMinutes`, `reserveDurationHours` of product $k$ | min, h |
| $\rho^{up}_g$, $\rho^{down}_g$ | ramp rate, share of $P_g$: `RAGNAROK_TimeUnits`, else `ramp_limit_up` / `ramp_limit_down` divided by the length of a snapshot | 1/h |
| $\underline p_{g,t}$ | `p_min_pu`: lowest output while on; for storage 0 or below, the charging power | per unit |
| $m_g$ | minimum stable load | per unit |
| $\varepsilon^{w}_k$, $\varepsilon^{s}_k$ | `windError`, `solarError` | per unit |
| $W_t$, $S_t$ | available output of wind and of solar (capacity times `p_max_pu`, not what is dispatched) | MW |
| $E_s$, $e_{s,t}$ | energy capacity and stored energy | MWh |
| $\eta^{dis}_s$, $\eta^{sto}_s$ | efficiency of discharge and of charging | per unit |

**Requirement.** The forecast error is added to the terms of the requirement type. The size of a wind or solar unit that the run chooses is a variable there:

$$ R_{k,t} = \text{(fraction, largest unit, fixed MW)} + \varepsilon^{w}_k W_t + \varepsilon^{s}_k S_t $$

ASCII: `R[k,t] = (fraction, largest unit, fixed MW) + e_wind[k]*W[t] + e_solar[k]*S[t]`

**One headroom, one room down.** The same MW cannot serve two products of a direction:

$$ p_{g,t} + \sum_{k \in U} r_{k,g,t} \le P_g\,\overline p_{g,t}, \qquad p_{g,t} - \sum_{k \in D} r_{k,g,t} \ge P_g\,\underline p_{g,t} $$

ASCII: `p + sum_up r[k] <= P*pmax;  p - sum_down r[k] >= P*pmin`

A committable unit has its status $u_{g,t}$ on the right: $P\,\underline p\,u$ (for a size that the run chooses $P\,\underline p - M(1-u)$, and at least 0), and
$p + \sum_{U,spin} r \le P\,\overline p\,u$. A unit that is off may hold an upward product without the spinning rule, never a downward one. Capacity that PyPSA's own
maintenance takes out is deducted on both sides.

**Response time.** What is called within $T$ minutes comes out of one ramp, so for every stated time $T$

$$ \sum_{k \in U,\,T_k \le T} r_{k,g,t} \le \rho^{up}_g \frac{T}{60} P_g, \qquad \sum_{k \in D,\,T_k \le T} r_{k,g,t} \le \rho^{down}_g \frac{T}{60} P_g $$

ASCII: `sum over products with T[k] <= T of r[k,g,t] <= ramp[g]*T/60*P[g]`

A `ramp_limit` of 1 or more per snapshot says only that the unit crosses its range within a snapshot: no rate is known, and there is no ramp row. `reserve_max_pu`
then bounds the sum of all products of a direction; for a unit with a rate it bounds the products without a response time. Storage units have no ramp limit.

**Spinning rule** for a unit without a status. There must be an on-share $u$ with $m P u \le p - \sum_D r$ and $p + \sum_U r \le P u$:

$$ m_g \sum_{k \in U,\,spin} r_{k,g,t} + \sum_{k \in D,\,spin} r_{k,g,t} \le (1 - m_g)\,p_{g,t} $$

ASCII: `m*sum_up r + sum_down r <= (1 - m)*p`

**Storage units.** Down is less discharge and more charging. Only the charging needs room in the store:

$$ p^{dis}_{s,t} + \sum_U r_{k,s,t} \le P_s \overline p_{s,t}, \qquad \sum_U h_k r_{k,s,t} / \eta^{dis}_s \le e_{s,t} $$
$$ \sum_D r_{k,s,t} \le p^{dis}_{s,t} + P_s |\underline p_{s,t}| - p^{sto}_{s,t}, \qquad \sum_D h_k r_{k,s,t} \le (E_s - e_{s,t}) / \eta^{sto}_s + \min_{k \in D}(h_k)\, p^{dis}_{s,t} $$

ASCII: `pdis + sum_up r <= P*pmax;  sum_up h*r/eta_dis <= e;  sum_down r <= pdis + P*|pmin| - psto;  sum_down h*r <= (E - e)/eta_sto + min(h)*pdis`

**In PASA** (`pasaReserve`), $R_t$ below is the sum over the upward products. Storage holds the part of the products that allow it, for the longest of their durations.
Downward products leave capacity free for load and count nothing.

Checked by hand with three units of 100 MW at 10, 30 (minimum 50 MW) and 50 per MWh. Load 150 MW, 20 MW down from the second and third: the second unit goes from 50 to
70 MW, and the price is $30 - 10 = 20$. Load 270 MW, 30 and 20 MW up: 30 MW are free, so 20 MW of the product with the lower penalty (200) are missing, and 200 is the price
of both. A unit with 0.6 per hour holds 8 MW within 10 min and 22 of 25 MW within 30 min. MT and ST of one chain give the same two prices (170).

### Reserve from flexible demand

Code: `backend/component/demand/flexible/flex_reserve.py`. Settings: `includeFlexDemand`, `flexDemandNames`, `reserveDurationHours` of each product. Tests:
`backend/tests/component/demand/test_flex_demand_reserve.py`. Without `includeFlexDemand` no variable and no row is added.

Up is less draw from the grid, down is more. A call of product $k$ begins with snapshot $t$, lasts $h_k$ hours and covers the snapshots $t \dots t + m_k$. All products of one
direction may be called together. After a call the resource goes back to its plan before the next one; two calls in a row are not covered, as for storage.

| symbol | meaning | unit |
|---|---|---|
| $r_{k,i,t}$ | reserve held at the grid, by resource, or by site $i$ | MW |
| $R_{k,t}$ | what the draw of one load or `serve` resource gives | MW served |
| $S_{k,t}$, $X_{n,k,t}$ | its parts: energy moved in time, and reduction $n$ | MW served |
| $f_i$ | MWh drawn per MWh served at site $i$; 1 without sites | |
| $g_s$, $\underline p_s$, $\overline p_s$ | draw and its limits | MW |
| $e_s$, $\underline e_s$, $\overline e_s$ | level of the store and its limits (of a `serve` resource: energy done, and what has to be done by then) | MWh |
| $A_s$, $B_s$ | most energy that can be missing, or ahead, after $s$ and still be made up in time | MWh |
| $c_s$ | power for making up, on top of the plan or below it | MW |
| $w_s$, $H_{t,j}$ | hours of a snapshot; hours from the start of $t$ to the end of $t+j$ | h |
| $\rho_s$, $\rho^h$ | rate of change | MW per snapshot, MW/h |

**One MW once.** What the sites give is what the resources of the load give:

$$ R_{k,t} = \sum_i r_{k,i,t}/f_i = S_{k,t} + \sum_n X_{n,k,t} $$

ASCII: `R[k,t] = sum_i r[k,i,t]/f[i] = S[k,t] + sum_n X[n,k,t]`

**Power**, for each snapshot $s = t+j$ of the call, at each site and for the whole draw (two reductions on one load cannot give more than the load draws):

$$ \sum_{k \in U,\,j \le m_k} R_{k,t} \le g_s - \underline p_s, \qquad \sum_{k \in D,\,j \le m_k} R_{k,t} \le \overline p_s - g_s $$

ASCII: `up: sum R[k,t] <= g[s] - pmin[s];  down: sum R[k,t] <= pmax[s] - g[s]`

**The work still finishes.** A call up leaves the level lower by $h S$. It can be caught up only with power that the plan leaves free later, and before the deadline or the closing:

$$ 0 \le A_s \le e_s - \underline e_s, \qquad A_s \le A_{s+1} + w_{s+1}\, c_{s+1}, \qquad c_s \le \overline p_s - g_s, \qquad A = 0 \text{ at a deadline or closing} $$
$$ \sum_k \min(h_k, H_{t,j})\, S_{k,t} \le e_{t+j} - \underline e_{t+j}, \qquad \sum_k h_k S_{k,t} \le A_{t+m} $$

ASCII: `A[s] <= e[s] - elo[s];  A[s] <= A[s+1] + w[s+1]*c[s+1];  c[s] <= pmax[s] - g[s];  sum_k min(h[k],H[t,j])*S[k,t] <= e[t+j] - elo[t+j];  sum_k h[k]*S[k,t] <= A[t+m]`

$A_s$ is the smallest, over the snapshots $\tau \ge s$, of the free level at $\tau$ plus what can be caught up from $s$ to $\tau$. So a missing amount up to $A_s$ that is caught up at full
power never breaks a limit, and it is gone by the closing. Down is the mirror image: $B_s$ with $\overline e_s - e_s$ and $c_s \le g_s - \underline p_s$. A `shift` with a free base $b$ has
$e + b$ and $0 \dots E$ in these rows. A product whose call would not end before the closing is not held then, and energy that a `serve` resource may give up at a cost is not counted on.

**Reductions.** Up is $\sum X \le \overline r_s - r_s$ within the energy the plan leaves in the period, down is $\sum X \le r_s - \underline r_s$:

$$ \sum_k h_k X_{k,t} \le Q, \qquad Q + \sum_s w_s r_s \le E - U $$

ASCII: `sum_k h[k]*X[k,t] <= Q;  Q + sum_s w[s]*r[s] <= E - U`   (U: used by earlier windows)

**Reductions in calls** ($u$ call lasts, $v$ start, $N$ most calls, $n$ calls used). More reduction in a call that lasts through the reserve call, or a call of its own, $z_t \in \{0,1\}$:

$$ \sum_k X_{k,t} + r_s \le \overline r_s (u_s + z_t), \qquad \sum_{s \in N(t)} u_s + |N(t)|\, z_t \le |N(t)|, \qquad z_t + \sum_s v_s \le N - n $$

ASCII: `sum X[k,t] + r[s] <= rhi[s]*(u[s] + z[t]);  sum_{s in N(t)} u[s] + |N|*z[t] <= |N|;  z[t] + sum v <= Nmax - n`

$N(t)$ holds the snapshots of the call (the reserve or `min_call_h`, whichever is longer), the rest before and after it, and the snapshots next to it. The call has to fit `max_call_h`,
the window and the energy, with its least power to its end. A call gives at least its lower limit or its lowest level, which can be more than was asked. Down stays in the call:
$\sum X \le r_s - \underline r_s u_s$. Without on/off variables (LT, MT, Force LP) only the energy and the time in calls are kept, as for the reduction itself:
$\sum_k h_k X_{k,t}/\overline r_t \le$ the hours in calls that are left.

**Rate of change.** Going into the call, coming out of it, catching up and going back to the plan at any moment stay within $\rho$:

$$ g_{t-1} - g_t + R_t \le \rho_t, \quad g_{s} + c_{s} - g_{s-1} + R_t \le \rho_{s}, \quad g_s + c_s - g_{s-1} \le \rho_s, \quad g_{s-1} + c_{s-1} - g_s \le \rho_s, \quad \sum_{T_k \le T} R_{k,t} \le \rho^h T/60 $$

ASCII: `g[t-1] - g[t] + R[t] <= rho;  g[s] + c[s] - g[s-1] + R[t] <= rho (s: first snapshot after the call);  g[s] + c[s] - g[s-1] <= rho;  g[s-1] + c[s-1] - g[s] <= rho;  sum R[k,t] <= rho_h*T/60`

**Rolling windows.** The snapshots after a window are those of the copy that already shows that the work can finish ([Flexible demand](#flexible-demand)), so a call at the end of a window
leaves the next one work that it can do.

Checked by hand: load 100 MW, 40 MWh of work within 20 MW and 4 hours, 30 MW of reserve, a unit of 130 MW at 10 and another at 50 per MWh. Without flexible demand the first unit makes 100 MW and
the total is 6,000. The work holds what it draws, as long as it runs in the first three hours: the first unit makes everything, 4,400, and the reserve price falls from 40 to 0. With 70 MWh
of work only 10 MWh can be caught up; it holds 10 MW in hours 0 to 2 and none in the last. In 8 random cases (`serve` and `shift`, rates of change, products of 1 to 3 hours, rolling windows)
an LP of its own finds a schedule after every call that is held; without the rows for $A$ or for the rate of change it finds none.

PASA does not count flexible demand as a holder of reserve, as it does not know flexible demand at all.

### Reserve by region

Code: `backend/market/market/reserves/regions.py`. Settings: `regionColumn`, `regions`, `regionSharing`, of `reserveConfig` (product 1) and of each entry of `reserveConfig.products`.
Tests: `backend/tests/market/market/test_reserve_regions.py`. With `regionColumn` blank no variable and no row is added: the problem is the one above.

`regionColumn` names a column of the sheet `buses`; its values are the regions. `regions` states what differs from the product in a region (`requirementType`, also `none`, `fraction`,
`requirementMw`, `windError`, `solarError`, `shortfallPrice`; blank = the value of the product). `regionSharing` states `mostMw` that may be held for region `to` in region `from`, or
in all others together (`from` blank). Blank or 0 = none.

| symbol | meaning | unit |
|---|---|---|
| $z$, $y$ | regions | |
| $H_{z,t}$ | reserve held by the generators, storage units, flexible demand and plants at the buses of $z$: $\sum_{g \in z} r_{g,t}$ | MW |
| $x_{y,z,t}$ | part of $H_{y,t}$ that is held for $z$ | MW |
| $s_{z,t}$ | reserve that is missing in $z$, only with a shortfall price | MW |
| $R_{z,t}$ | requirement of $z$, from the load, the largest unit and the wind and solar at its buses, and its fixed MW | MW |
| $\overline X_{y,z}$, $\overline X_z$ | `mostMw` of a pair, and from all others together | MW |
| $\lambda_{z,t}$, $\mu_{z,t}$ | duals of the first and the second row, 0 or more | currency per MW |

$$ H_{z,t} - \sum_y x_{z,y,t} + \sum_y x_{y,z,t} + s_{z,t} \ge R_{z,t}, \qquad \sum_y x_{z,y,t} \le H_{z,t} $$
$$ 0 \le x_{y,z,t} \le \overline X_{y,z}, \qquad \sum_y x_{y,z,t} \le \overline X_z $$

ASCII: `H[z] - sum_y x[z,y] + sum_y x[y,z] + s[z] >= R[z];  sum_y x[z,y] <= H[z];  0 <= x[y,z] <= Xmax[y,z];  sum_y x[y,z] <= Xmax[z]`

A MW is held by one unit and counts for one region. The second row keeps a region from passing on what it received and from lending what is missing there. A region without a
requirement has only the second row, and only when it may hold for another. Units in a region that neither asks nor may lend, and units at buses without a region, hold nothing.

**Several products.** A product by region and one for the whole system can be used together. A MW held for a region does not count for the system, nor the other way round: as between
any two products, the rows above share the headroom, ramp and stored energy of a unit. To have the system requirement contain those of the regions, state only what comes on top of them.

**Prices** (currency per MW and hour):

$$ \pi_{z,t} = \frac{\lambda_{z,t}}{w_t\,\omega_{y(t)}}, \qquad \pi^{held}_{z,t} = \frac{\lambda_{z,t} + \mu_{z,t}}{w_t\,\omega_{y(t)}} $$

ASCII: `price[z] = lambda[z]/(w*omega);  held price[z] = (lambda[z] + mu[z])/(w*omega)`

$\pi_z$ is the cost of one more MW of requirement in $z$. $\pi^{held}_z$ is what one more MW held there is worth, and what its units are paid, also in the day-ahead settlement and in the
company statement (line `reserveIncome`, part of the gross margin). They
differ only where a region lends everything it holds. A region without a requirement reports $\pi^{held}$. In the limit of enough sharing all prices are equal.

**Not modelled: the lines.** Sharing does not ask for free line capacity between the regions. How a call spreads over a meshed network depends on where the units are and on what failed,
so a row on the flow of the plan would be neither safe nor needed in general. `mostMw` is the statement of what the lines allow.

**Refused, with the reason, before the solve:** `regions` or `regionSharing` without a column; a column without values; a region that no bus has; a region or a pair stated twice; no region
that asks for reserve; an electric bus with a load or a unit and no region; the largest unit in a downward product; a region that asks, has nothing that can hold reserve, may not receive any
and has no shortfall price; the auction (`marketSimConfig.engine` = `auction`), which clears each product for the whole system; and `pasaReserve` with `pasaNetwork` other than `off`.

**In PASA** on one bus, $R_t$ is the sum $\sum_z R_{z,t}$: reserve for another region is held once, so sharing does not change it. PASA does not see in which region the reserve is, and
says so. With transmission limits its cuts count reserve that any region may hold, so the two are refused together.

A stored run keeps the reserve of every unit, not $x$. A result derived again from the stored series states the requirement and the reserve held by region; where sharing is allowed it does not
state what was missing.

Checked by hand with two regions of 100 MW of load. North: 150 MW at 10 and 100 MW at 50; south: 150 MW at 20 and 100 MW at 90; only the cheap units hold reserve, so 50 MW are free in each,
and more costs $50 - 10 = 40$ and $90 - 20 = 70$. 60 and 80 MW asked: the prices are 40 and 70. With up to 20 MW from the north the cost falls by $20 (70 - 40) = 600$ per hour and the prices
stay; with up to 100 MW, 30 MW come and both prices are 40. With a shortfall price of 30 in the south, 30 MW are missing there at 30, and the north keeps 40. One region with every bus gives
the result of the system product. LT, MT and ST of one chain hold the same amounts, and LT builds the peak plant in the region where it is cheaper up to the limit of sharing.

### Operating reserve in PASA

Code: `backend/structure/stages/chain/reserve_share.py`, `storage_dispatch` in `backend/results/analysis/reliability/adequacy.py`. Setting: `pasaReserve` (`off` to start, `on`).
Tests: `backend/tests/structure/test_chain_reserve_share.py`. With the setting off, with the reserve option off or with $R_t = 0$, PASA gives the numbers it gave before.

| Symbol | Meaning | Unit |
|---|---|---|
| $R_t$ | reserve asked for, the same function as in a run (`requirement_of_network`); 0 where $L_t = 0$ | MW |
| $L_t$ | load | MW |
| $G_{n,t}$ | power available in outage sample $n$, planned outages taken off, without storage | MW |
| $S_{n,t}$ | discharge of storage, and the reserve it holds | MW |
| $A_{n,t}$ | power left for load | MW |
| $NL_d$ | highest net load of day $d$ | MW |
| $w_t$ | snapshot weight, $H(T)$ their sum | h |
| $H$ | `reserveDurationHours` | h |

$$ A_{n,t} = \max(G_{n,t} + S_{n,t} - R_t,\ 0) $$

$$ LOLE = \frac{8760}{H(T)}\sum_t w_t \frac1N \sum_n \mathbb 1[A_{n,t} < L_t], \qquad
   EUE = \frac{8760}{H(T)}\sum_t w_t \frac1N \sum_n \max(L_t - A_{n,t},\ 0) $$

ASCII: `A = max(G + S - R, 0);  LOLE = 8760/H * sum_t w*share(A < L);  EUE = 8760/H * sum_t w*mean(max(L - A, 0))` (h per year, MWh per year)

The missing firm capacity $\Delta R$, the capacity credits and the ranking of outage samples use the same $A$; the smallest margin of the ranking is
$\min_t(G_{n,t} - R_t - L_t)$. The placement of maintenance levels, per day $d$,

$$ NL_d = \max_{t \in d}\ (L_t - \text{wind and solar}_t + R_t) $$

ASCII: `NL[d] = max over t in d of (load - wind and solar + R)`. The highest daily peaks that a plan reports then include the reserve.

**The largest unit while units are out.** $L$ in $R_t$ is the largest rating (`p_nom`) among the units that may hold reserve and exist at $t$. It does not
fall while that unit is in maintenance or has failed. This is what LT, MT and ST ask for, so all stages use one number, and the reserve stays whole during an
outage. It is the stricter choice: the outage that the reserve is kept for has already happened, and PASA still asks for the full amount. A row counts as one
unit, also with `outage_unit_mw`. If the only unit LT can size is also the largest unit, more of it raises $R_t$ as well, and the target may stay out of reach.

**Storage.** With `includeStorageUnits`, a storage unit first discharges for load that generation cannot serve, then holds reserve from standstill, which uses
no energy:

$$ h_{s,t} = \min\big(R_t - \textstyle\sum h,\ \bar p_{s,t} - d_{s,t},\ e_{s,t}\,\eta_s / H\big) $$

ASCII: `h = min(R - sum h, pmax - d, e*eta/H)` ($d$ discharge in MW, $e$ stored energy in MWh). Generation holds what is left, and storage may discharge for that
with the power and energy that hold no reserve. Without the option, storage serves load only.

**Not checked.** PASA has no dispatch, so it does not check who can hold the reserve (provider choice sets only the size of the largest unit; spinning, minimum
load and `reserve_max_pu` have no effect). With a shortfall price below that of load shedding, ST gives up reserve before load; PASA with the setting on counts
that hour as a shortfall and is then stricter than ST. The reliability studies after a solve do not use the setting.

Checked by hand: 80, 60 and 60 MW, the first two out 10 % and 20 % of the time, load 100 MW. Without reserve only both out is short: LOLE 175.2 h, EUE 7,008 MWh per
year. With `largestUnit` (80 MW) every outage is short: $P = 0.28$, LOLE 2,452.8 h, EUE $8760\,(0.08 \cdot 60 + 0.18 \cdot 40 + 0.02 \cdot 100) = 122{,}640$ MWh.

### Transmission limits in PASA

Code: `backend/results/analysis/reliability/region_cuts.py` (the cuts), `backend/structure/stages/chain/pasa_network.py` (the regions). Settings: `pasaNetwork` (`off` to start, `column`,
`auto`), `pasaRegionColumn`, `pasaRegions`. Tests: `backend/tests/structure/test_pasa_network.py`. Off, PASA gives the numbers it gave before.

| Symbol | Meaning | Unit |
|---|---|---|
| $r$, $A$ | region; a set of regions that is not empty (a cut) | - |
| $L_r$, $G_r$ | load; power available in outage sample and snapshot, without storage | MW |
| $c_{ab}$ | what the ties from region $a$ can bring to region $b$, outages of links taken off | MW |
| $V_A$, $U$ | what the cut lacks; load that cannot be served | MW |
| $R$ | operating reserve, asked of the whole system (`pasaReserve`) | MW |
| $\delta_r$ | what 1 region can give before the shortfall stops falling (above 0), or take before it rises (below 0) | MW |

$$ V_A = \sum_{r \in A} (L_r - G_r) - \sum_{a \notin A,\ b \in A} c_{ab}, \qquad U = \max\big(0,\ \max_A V_A\big) $$

ASCII: `V[A] = sum_{r in A} (L[r] - G[r]) - sum of c[a,b] into A;  U = max(0, max_A V[A])`

By the max-flow min-cut theorem $U$ is the least load that any flow within the capacities leaves unserved. LOLE and EUE use $U$ in the place of $\max(L - G - S, 0)$.

**Regions.** `column`: the values of a column of `buses`; every electric bus that is used needs one. `auto`: buses are joined, the pair with the largest
$\rho_{ab} = c_{ab} / \min(z_a, z_b)$ first, with $z = \max(\text{peak load}, \text{generation and storage})$ in MW, until `pasaRegions` are left. ASCII: `rho = c/min(z_a, z_b)`. A tie with
$\rho \ge 1$ cannot bind. Parts of the network without a tie are never joined: too small a number is an error that says how many are needed.
The regions of `auto` are made anew from the capacities of every LT pass and period, so they can differ between them; `column` keeps them the same.

**Ties.** Lines and transformers carry `s_nom * s_max_pu` both ways (1 MVA counted as 1 MW). Links between electric buses bring `p_nom * p_max_pu * efficiency` to `bus1`, and
`p_nom * -p_min_pu` to `bus0`. Links with an outage rate fail in the samples, partial outages included, and the maintenance schedule counts. Lines and transformers do not fail.

**Storage.** 1 MW in region $r$ lowers $V_A$ of each cut that contains $r$. So

$$ \delta_r = \max_{A \ni r} V_A - \max\big(0,\ \max_{A \not\ni r} V_A\big) $$

ASCII: `delta[r] = max_{A with r} V[A] - max(0, max_{A without r} V[A])`

and a unit in $r$ discharges $\min(\delta_r^+, \text{power}, \text{energy})$ or charges $\min((-\delta_r)^+, \text{power}, \text{room})$. All units discharge, one after the other, before any charges. A unit behind a
full tie can charge while another region is short. Energy, losses and inflow are those of `storage_dispatch`; with one region the rule is the same.

**Reserve.** $R$ belongs to the whole system and comes before load, as on one bus. Generators outside $A$ hold it first, because they cannot help $A$ more:

$$ V^R_A = V_A + \max\Big(0,\ R - \sum_{r \notin A} G_r\Big), \qquad U = \min\Big(\max\big(0, \max_A V^R_A\big),\ \max\big(0, \max_A \textstyle(\sum_{r \in A} L_r - \sum c_{ab})\big)\Big) $$

ASCII: `VR[A] = V[A] + max(0, R - G outside A);  U <= shortfall without any generation`. With `includeStorageUnits`, storage first serves load, then holds reserve in the power and energy left, and
$R$ falls by what it holds, wherever it stands. With several products it holds only those that allow it; what only generators may hold is covered before that. LT, MT and ST also ask for one amount without a place, so a reserve behind a full tie costs PASA nothing either.

**Shortfall of a region.** $U$ is one number; who sheds is a choice. Region $f$ sheds first, up to $\min(\delta_f, L_f)$, then the others in turn; the results with each region first are averaged with
weights $L_f / \sum L$. This can happen within the capacities, adds up to $U$, and is the share of the load when no tie limits and no region loses all its load. The binding cut is the
largest $A$ with $V_A = U$; if it is the whole system, more transmission does not help.

**Missing firm capacity and credits.** $\Delta R$ is firm power that reaches every region: it lowers every $V_A$ and is the least that can be missing. The credit of a dispatchable unit counts
only the hours at risk in which 1 MW more in its region lowers $U$. Wind, solar, storage and assets between regions are searched as before, by the firm MW they replace. LT still has one
requirement for the whole system. Units with a high credit in one region can be built where another region is short; the loop then ends at `maxRounds` and the results say that the target is not met.

**Lower estimate.** Voltage angles, losses of the sending side, reactive power and limits inside a region are left out, so with DC power flow the shortfall is the same or larger.
**Not changed:** the placement of maintenance levels one system-wide net load, and the reliability studies after a solve use one bus.

**Cost.** $2^n - 1$ cuts for $n$ regions, each worked out for every sample and snapshot. Nothing is capped; *Show regions* and `get_pasa_regions` state the number. Measured for one LOLE on 8,760 h and 200 samples
with 20 storage units and rare shortfalls: 1.8 s with 5 regions, 2.9 s with 8, 17 s with 10 (one bus: 3.2 s). When many hours are short it is far slower: 28 s, 100 s and 306 s. The search for $\Delta R$ and each
searched credit measure 10 to 30 times when there is storage.

Checked by hand: 150 MW and 50 MW of load in the north, 60 MW (out 10 % of the time) and 100 MW of load in the south, 80 MW between them. One bus is never short. With regions the south lacks
$100 - 0 - 80 = 20$ MW in 10 % of the hours: LOLE 876 h, EUE 17,520 MWh per year. Random systems of 2 to 5 regions, with and without reserve and storage, give the same shortfall as a linear problem.

## Flexible demand

Code: `backend/component/demand/flexible/` (`flex.py`, `flex_network.py`, `flex_windows.py`, `flex_calls.py`). Sheet: `RAGNAROK_FlexDemand`. Tests: `backend/tests/component/demand/test_flex_demand.py`,
`backend/tests/component/demand/test_flex_demand_time.py`, `backend/tests/component/demand/test_flex_demand_sites.py`, `backend/tests/component/demand/test_flex_demand_calls.py`, `backend/tests/component/demand/test_demand_response_baseline.py`. The fields, and how the old demand response settings map to them: [flexible-demand.md](flexible-demand.md).
The rows up to *Rate of change* are made by ordinary PyPSA components, the ones after it are added to the model.

Sets: snapshots $t$; loads $l$; resources $k$ of kind `reduce`, $K_l$ those on load $l$; $T_0$ and $T$ the first and last snapshot of a window.

| Symbol | Meaning | Unit |
|---|---|---|
| $d_t$ | demand of the load | MW |
| $g_t$ | draw from the grid | MW |
| $r_{k,t}$ | demand that resource $k$ reduces | MW |
| $e_t$ | energy drawn ahead of the demand, from the lowest level of the run | MWh |
| $s_t$ | work done so far | MWh |
| $u_t$ | work given up | MW |
| $\underline p_t$, $\overline p_t$ | `p_min_mw`, `p_max_mw`, fixed or by hour; both 0 outside the window | MW |
| $E$ | `energy_mwh` | MWh |
| $\rho$ | `ramp_mw_per_h` | MW/h |
| $c$ | `cost` | currency/MWh |
| $w_t$ | length of the snapshot, as energy counts it | h |
| $w^{o}_t$ | length of the snapshot in the objective, with the weight of the investment period | h |
| $\Delta$ | length of one time step; the shortest one when they differ | h |

**`shift`: the load is served in full, its draw moves in time**

$$ e_t = e_{t-1} + w_t \Big( g_t + \sum_{k \in K_l} r_{k,t} - d_t \Big), \qquad 0 \le e_t \le E, \qquad \underline p_t \le g_t \le \overline p_t $$

ASCII: `e[t] = e[t-1] + w[t]*(g[t] + sum_k r[k,t] - d[t]);  0 <= e[t] <= E;  pmin[t] <= g[t] <= pmax[t]`

The level before the first snapshot is the level of the last one, in each investment period of a pathway. The start level is free, so energy can be drawn
before or after the demand it belongs to, and the draw plus the reductions adds up to the demand:
$\sum_t w_t (g_t + \sum_k r_{k,t}) = \sum_t w_t d_t$. ASCII: `sum_t w[t]*(g[t] + sum_k r[k,t]) = sum_t w[t]*d[t]`

**`reduce`: a part of the load is not served**

$$ \underline p_{k,t} \le r_{k,t} \le \overline p_{k,t}, \qquad \sum_t w_t\, r_{k,t} \le E_k, \qquad C_k = c_k \sum_t w^{o}_t\, r_{k,t} $$

ASCII: `pmin[k,t] <= r[k,t] <= pmax[k,t];  sum_t w[t]*r[k,t] <= E[k];  C[k] = c[k]*sum_t wo[t]*r[k,t]`

Without `shift` on the load, $e_t$ does not exist and $g_t = d_t - \sum_k r_{k,t}$. As $g_t \ge 0$, the reductions never exceed the load.

**`serve`: an amount of work by a deadline**

$$ s_t = s_{t-1} + w_t (g_t + u_t), \qquad s_0 = 0, \qquad 0 \le s_t \le E, \qquad s_t = E \;\; \forall t \ge T, \qquad \underline p_t \le g_t \le \overline p_t $$

ASCII: `s[t] = s[t-1] + w[t]*(g[t] + u[t]);  s[0] = 0;  0 <= s[t] <= E;  s[t] = E for t >= T;  pmin[t] <= g[t] <= pmax[t]`

With a cost, $u_t \ge 0$ adds $c \sum_t w^{o}_t u_t$ to the objective. Without one $u_t = 0$: all of the work must be done.

**Rate of change**, for $g_t$ of `shift` and `serve` and for $r_{k,t}$ of `reduce`:

$$ |g_t - g_{t-1}| \le \rho\, \Delta $$

ASCII: `|g[t] - g[t-1]| <= rho*Delta`

The power is 0 outside the window, so it also rises and falls at this rate at the edges of the window that lie inside the run.

**Totals per period** (`per`). $k$ is a period, $H_k$ its length (h) and $E_k$ its energy; $\overline\tau_k$ is its last snapshot in the window:

$$ E_k = E\,\frac{\sum_{t \in k} w_t}{H_k}, \qquad \text{serve: } \sum_{j<k} E_j \le s_t \le \sum_{j \le k} E_j \;\; \forall t \in k, \quad s_{\overline\tau_k} = \sum_{j \le k} E_j,
   \qquad \text{reduce: } \sum_{t \in k} w_t r_t \le E_k $$

ASCII: `E[k] = E * sum_{t in k} w[t] / H[k];  serve: S[k-1] <= s[t] <= S[k], s[last of k] = S[k] = E[1]+...+E[k];  reduce: sum_{t in k} w[t]*r[t] <= E[k]`

**`shift` with a period or a window.** The level counts from the demand, and a base $b_k$ (MWh) per period is free:

$$ \tilde e_t = \tilde e_{t-1} + w_t (g_t + \textstyle\sum r_{t} - d_t), \qquad 0 \le b_k + \tilde e_t \le E \;\; \forall t \in k, \qquad \tilde e_{\overline\tau_k} = 0 $$

ASCII: `e~[t] = e~[t-1] + w[t]*(g[t] + sum r[t] - d[t]);  0 <= b[k] + e~[t] <= E;  e~[last of k] = 0`

With one period this is the cyclic store above. Outside the window $\tilde e_t = 0$, so $g_t = d_t - \sum r_t$.

**Cost of moving**, $p_t$ the power of the store (MW):

$$ C = \frac{c}{2} \sum_t w^o_t\, q_t, \qquad q_t \ge p_t, \quad q_t \ge -p_t $$

ASCII: `C = c/2 * sum_t wo[t]*q[t];  q[t] >= p[t];  q[t] >= -p[t]`

**Rolling windows.** Window $W$ ends at $L$. $U_k$ is what earlier windows committed of period $k$, $F$ the energy of the lower limit and $H$ the hours in which the resource can act, in the
window ($W$) and in the rest of the period ($>$):

$$ \sum_{t \in k \cap W} w_t r_t \le F_W + (E_k - U_k - F_W - F_{>})\,\frac{H_W}{H_W + H_{>}} $$

ASCII: `sum_{t in k and W} w[t]*r[t] <= F_W + (E[k] - U[k] - F_W - F_later) * H_W/(H_W + H_later)`

The limits of one hour say nothing about time after $L$. So the window also holds a draw $g'_t$ and a level $e'_t$ for $t > L$, for the resource alone:

$$ e'_L = e_L, \quad g'_L = g_L, \quad e'_t = e'_{t-1} + w_t (g'_t + u'_t - d'_t), \quad \underline e_t \le e'_t \le \overline e_t, \quad \underline p_t \le g'_t \le \overline p_t,
   \quad |g'_t - g'_{t-1}| \le \rho\Delta $$

ASCII: `e'[L] = e[L]; g'[L] = g[L]; e'[t] = e'[t-1] + w[t]*(g'[t] + u'[t] - d'[t]); elo[t] <= e'[t] <= ehi[t]; pmin[t] <= g'[t] <= pmax[t]; |g'[t] - g'[t-1]| <= rho*Delta`

$\underline e, \overline e$ are the bounds of the level stated above, $d'$ the demand less the lower limits of its reductions (0 for `serve`), and $u'$ (MW) what may stay unserved:
the optional reductions of the same load for `shift`, any amount for `serve` with a cost, else 0. The copy does not count $u'$ against the total $E_k$ of a reduction. These rows have no cost. A window that meets
them can be continued by the next one, which has the same rows from its own start, so the deadline and every total hold over the run. What the rows cannot promise is that the grid
has the power: the run then stops at that window. They reach to the end of the period, or with a rate of change to the end of the run.

**Sites.** A demand with sites $i$ has the draw $g_t$ (MW) that its rows above give, or $d_t - \sum r_t$ when it does not move in time. Site $i$ draws $h_{i,t}$ (MW) at its bus, with
$\phi_i$ MWh drawn per MWh served and cost $c_i$:

$$ \sum_i \frac{h_{i,t}}{\phi_i} = g_t, \qquad \underline h_{i,t} \le h_{i,t} \le \overline h_{i,t}, \qquad |h_{i,t} - h_{i,t-1}| \le \rho_i \Delta_t, \qquad
   C_i = \sum_t w^o_t\, c_i\, h_{i,t} $$

ASCII: `sum_i h[i,t]/phi[i] = g[t];  hmin[i,t] <= h[i,t] <= hmax[i,t];  |h[i,t] - h[i,t-1]| <= rho[i]*Delta[t];  C[i] = sum_t wo[t]*c[i]*h[i,t]`

$h_{i,t}$ is added to the demand at the bus of site $i$. Without a rate of change at a site the hours are independent, and the sites only narrow the limits of $g$:

$$ \max\Big(\underline p_t, \sum_i \underline h_{i,t}/\phi_i\Big) \le g_t \le \min\Big(\overline p_t, \sum_i \overline h_{i,t}/\phi_i\Big) $$

ASCII: `max(pmin[t], sum_i hmin[i,t]/phi[i]) <= g[t] <= min(pmax[t], sum_i hmax[i,t]/phi[i])`

These narrowed limits are the ones the checks before the solve and the rows for rolling windows use. With a rate of change the copy for $t > L$ also holds $h'_{i,t}$ with the first set of
rows, to the end of the run.

**Calls of a reduction** (`flex_calls.py`), only for a resource with `max_calls`, `min_call_h`, `max_call_h`, `rest_h` or `levels`. $u_t \in \{0,1\}$: a call lasts; $v_t \in [0,1]$: it begins;
$y_{l,t} \in \{0,1\}$: level $l$ of $L_{l,t}$ MW is in use; $a_t, b_t$: begin and end of snapshot $t$ (h); $N$: `max_calls`; $D_-, D_+, R$: `min_call_h`, `max_call_h`, `rest_h` (h).

$$ u_t - u_{t-1} \le v_t \le \min(u_t, 1 - u_{t-1}), \qquad \underline r_t u_t \le r_t \le \overline r_t u_t \;\text{ or }\; r_t = \sum_l L_{l,t} y_{l,t},\; \sum_l y_{l,t} = u_t $$
$$ \sum_{s \le t:\; s \text{ still covers } t} v_s \le u_t, \qquad \sum_{\tau \in T_t} u_\tau \le |T_t| - 1, \qquad u_t + \sum_{s > t:\; a_s - b_t < R} v_s \le 1, \qquad \sum_{t \in k} v_t \le N $$
$$ r_t - r_{t-1} \le \rho\Delta + \overline r\, v_t, \qquad r_{t-1} - r_t \le \rho\Delta + \overline r\,(1 - u_t) $$

ASCII: `u[t]-u[t-1] <= v[t] <= min(u[t], 1-u[t-1]);  rlo[t]*u[t] <= r[t] <= rhi[t]*u[t]  or  r[t] = sum_l L[l,t]*y[l,t], sum_l y[l,t] = u[t];`
`sum_{s<=t, s covers t} v[s] <= u[t];  sum_{tau in T[t]} u[tau] <= |T[t]|-1;  u[t] + sum_{s>t, a[s]-b[t]<R} v[s] <= 1;  sum_{t in k} v[t] <= N;`
`r[t]-r[t-1] <= rho*Delta + rmax*v[t];  r[t-1]-r[t] <= rho*Delta + rmax*(1-u[t])`

A start $s$ covers the snapshots up to the first $t$ with $b_t - a_s \ge D_-$; where one of them cannot be reduced, or the run ends before, $v_s = 0$. $T_t$ is the shortest stretch that ends with
$t$ and lasts longer than $D_+$. In a window that ends at $L$ the variables go on to the last snapshot that a start in the window covers, and values before the window are results. Of a total $X$
($N$ calls, or $E_k$ MWh) with $U$ used before, the window may use

$$ \min\Big(X,\; s\Big\lceil \frac{X}{s} \frac{H_{\le L}}{H} \Big\rceil\Big) - U, \qquad s = 1 \text{ call, or the energy of the smallest call} $$

ASCII: `min(X, s*ceil(X/s * H[<=L]/H)) - U`

For energy it is the larger of this and the share by hours stated under *Rolling windows*. *Relaxed* (LT and MT of a chain, Force LP), with $n_k$ stretches in period $k$ and no $u, v, y$:

$$ \sum_{t \in k} w_t \frac{r_t}{\overline r_t} \le \min\Big(H_k,\; (N + [k > 0])\,D_+,\; D_+ \frac{H_k + n_k R}{D_+ + R}\Big) $$

ASCII: `sum_{t in k} w[t]*r[t]/rhi[t] <= min(H[k], (N + (k>0))*Dmax, Dmax*(H[k] + n[k]*R)/(Dmax + R))`

**Checked by hand.** Four hours, a load of 100 MW, energy at 10, 60, 90 and 40 per MWh: 20,000 without flexible demand.

| Resource | Solution by hour (MW) | Objective |
|---|---|---|
| `reduce` 30 MW, 40 MWh, cost 50 | reduced 0, 10, 30, 0: the dearest hour first, the energy left in the next | 20,000 - 2,700 - 600 + 2,000 = 18,700 |
| `shift` 15 MWh, draw 90 to 120 MW | drawn 115, 95, 90, 100: 10 MWh leave the third hour, down to the lower limit, and 5 the second | 20,000 + 150 - 900 - 300 = 18,950 |
| `serve` 50 MWh from the second hour on, 5 to 20 MW | drawn 0, 20, 10, 20 | 20,000 + 1,200 + 900 + 800 = 22,900 |
| the same work, 70 per MWh not served | drawn 0, 20, 5, 20: in the third hour only the lower limit, 5 MWh given up | 22,900 - 450 + 350 = 22,800 |
| `shift` as above, cost 60 per MWh moved | drawn 110, 100, 90, 100: moving to hour 1 saves 80 from the third hour, but only 50 from the second | 20,000 + 100 - 900 + 600 = 19,800 |

Rolling, prices 90, 60, 40, 10, `serve` 70 MWh at 20 MW at most: drawn 10, 20, 20, 20 with windows of 1, 2 or 3 hours, as in one solve. The first window sees no reason to start; the 10 MWh are
what the later hours cannot do. A chain test (200 hours, `serve` 2,000 MWh, a `shift`, a `reduce` and an energy limit on the cheap unit) costs 1,040,000 in one solve and in MT and ST, 2,003,900 in windows alone.

Sites, the same prices at bus b and 40 at bus c, demand 100 MW. Site b up to 80 MW; site c up to 60 MW, 1.25 drawn per MWh served, cost 2: a MWh served from c costs 1.25 * (40 + 2) = 52.5. Drawn at b
80, 52, 52, 80 and at c 25, 60, 60, 25. A cluster with one site at b gives the cost and the generation of the same demand at b. When one site may draw 0 in the last hour and changes by 30 MW
an hour, it draws 90, 60, 30, 0 also with windows of one hour.

Calls, 8 hours at 10, 90, 20, 80, 10, 100, 20, 70, a reduction of 10 to 30 MW at 50 per MWh. Two calls: 0, 30, 10, 30, 0, 30, 10, 30, because going on through a cheap hour costs 300 and saves a call.
Two calls of 1 hour: hours 1 and 5. Calls of 1 hour, 4 hours apart: hours 1 and 7 (40 + 20 a MWh, hour 5 alone 50). On 12 hours with random prices the result equals the best of all 4,096 on/off schedules that
keep the limits.

### Value of flexible demand

Code: `backend/component/demand/flexible/flex_alone.py` (the schedules) and `backend/component/demand/flexible/flexibility.py` (the bills). Tests:
`backend/tests/component/demand/test_flex_demand_value.py`.

The value is a difference of cost: with a **reference schedule** that uses no flexibility, and with the flexibility used. Both keep the same limits, so limits that leave no choice give 0.

| symbol | meaning | unit |
|---|---|---|
| $w_t$ | hours of snapshot $t$ | h |
| $r_{n,t}$, $m_{l,t}$ | reduction or work given up; energy moved in time | MW |
| $g_{j,t}$, $g_{i,t}$ | draw of a `serve` resource, draw at a site | MW |
| $k_i$, $f_i$ | place of site $i$ in the order (0 for the own bus or the first site); MWh drawn there per MWh served | |
| $K_r$, $K_m$, $K_e$ | numbers that only set the order of the aims | |
| $P_{b,t}$, $P^{one}_t$ | price at bus $b$, one price for all places | currency/MWh |
| $d_{b,t}$, $D_t$ | draw of the buyer at bus $b$, at all buses | MW |
| $L_{l,t}$ | load $l$ of the run | MW |
| $c$ | costs the resources state: moving, reducing, work given up, sites | currency |

**The reference** serves as much as possible, moves nothing in time, does `serve` work as soon as it can and draws at the own bus or else at the first site, in this order:

$$ \min \sum_t w_t \Big( K_r \sum_n r_{n,t} + K_m \sum_l m_{l,t} + \sum_j t\,K_e\, g_{j,t} + \sum_i \frac{k_i}{f_i}\, g_{i,t} \Big), \qquad K_r > T K_e, \quad K_m, K_e > \max_i k_i $$

ASCII: `min sum_t w[t]*(Kr*sum_n r[n,t] + Km*sum_l m[l,t] + sum_j t*Ke*g[j,t] + sum_i k[i]/f[i]*g[i,t]);  Kr > T*Ke;  Km, Ke > max k[i]`

**For the system.** A run with `flexDemandFixed` holds this schedule as plain loads, and takes the loads of the old settings back too. Its value is
$V = \text{cost(fixed)} - \text{cost(used)}$, from two runs. ASCII: `V = cost(fixed) - cost(used)`. A new MT during ST takes over the rest of the schedule.

**For the buyer**, who takes the prices of one stored run as they are. The one price is what all loads of the run pay on average in that hour, so together they pay the same either way:

$$ P^{one}_t = \frac{\sum_l L_{l,t}\, P_{b(l),t}}{\sum_l L_{l,t}} $$
$$ \text{cost} = \sum_t w_t \sum_b P_{b,t}\, d_{b,t} + c, \qquad V = \text{cost}_{ref} - \min_d \text{cost} $$

ASCII: `Pone[t] = sum_l L[l,t]*P[b(l),t] / sum_l L[l,t];  cost = sum_t w[t]*sum_b P[b,t]*d[b,t] + c;  V = cost_ref - min cost`

When nothing is saved, the buyer keeps the reference. What a contract, a tariff or a target makes of the flexibility is solved with the site of the buyer ([Procurement of a site](#procurement-of-a-site)).

`valueAtLmp` takes the schedule made for the one price and prices it at the buses. Below 0 it says that the one price sends the demand to hours that are dear where it draws.

Checked by hand: prices 10, 60, 90, 40. Work of 50 MWh within 5 to 20 MW in hours 1 to 3 costs 3,400 done at once and 2,900 at its best: value 500, for the buyer and for the system. Two buses, the
other at 50 in every hour: moving 60 MW in space is worth $60 \cdot 10 + 60 \cdot 40 = 3{,}000$ with the price of each bus and 0 with one price.

Limits of this: the buyer knows all prices of the run and does not change them, so for a large buyer the sum is an upper estimate; a run that already used the flexibility has flatter prices and gives less.

## Forced outages with a partial state

Code: `backend/app/outages/sampler.py` (`state_chances`, `first_state`, `next_state`, `walk`, `states`; `sample_outage_masks` for PASA and the studies), `backend/app/outages/samples.py` (the samples of the chain).
Data: columns of `generators` and `links`. Tests: `backend/tests/app/test_partial_outages.py`. A unit is up, partly out or out. It goes from up to either state and from
each back to up, never from one outage state to the other.

| Symbol | Meaning | Column | Unit |
|---|---|---|---|
| $f$ | share of time out in full | `forced_outage_rate` | per unit |
| $q$ | share of time partly out; blank or 0 = no partial state | `partial_outage_rate` | per unit |
| $a$ | capacity that is left when partly out, $0 < a < 1$ | `partial_outage_capacity_pu` | per unit |
| $\tau_o$, $\tau_q$ | mean length of a full and of a partial outage; $\tau_q$ blank = $\tau_o$ | `mean_time_to_repair`, `partial_outage_repair_hours` | h |
| $w_t$ | length of step $t$ by the clock, not the snapshot weight | | h |
| $o_t$ | share of the unit that is out: 0 up, $1-a$ partly out, 1 out | | per unit |

**Step.** The chances of leaving and of entering each state in one step are

$$ p^{rep}_o = \min(1, w_t/\tau_o), \quad p^{rep}_q = \min(1, w_t/\tau_q), \qquad
   p^{fail}_o = p^{rep}_o\,\frac{f}{1-f-q}, \quad p^{fail}_q = p^{rep}_q\,\frac{q}{1-f-q} $$

ASCII: `rep_o = min(1, w/tau_o); rep_q = min(1, w/tau_q); fail_o = rep_o*f/(1-f-q); fail_q = rep_q*q/(1-f-q)`

If $p^{fail}_o + p^{fail}_q > 1$, all four are divided by that sum. In balance as much enters a state as leaves it, $\pi_{up}\,p^{fail}_o = \pi_o\,p^{rep}_o$ and
$\pi_{up}\,p^{fail}_q = \pi_q\,p^{rep}_q$, so $\pi_o = f$, $\pi_q = q$, $\pi_{up} = 1-f-q$. The first step is drawn from these shares. It needs $f + q < 1$.
With $q = 0$ the formulas and the random numbers are those of the chain with two states.

**Draw.** Each single unit $j$ of a row $g$ has its own stream of uniform numbers per sample $k$, $u_{g,j,k,t}$, from the seed, $k$ and the name of the row. ST, the ranking, the LOLE of PASA and the
studies after a solve all use it, so the same seed and $k$ are the same outages everywhere, and another unit in the model changes no other. The weights count only in LOLE and EUE.

**Use.** A run and PASA multiply $\overline p_{g,t}$ and $\underline p_{g,t}$ by $1 - o_{g,t}$. A row of several units (`outage_unit_mw`) takes the mean of its units,
which fail one by one. LT, MT and the setting `outages` = `average`, which must not know when a unit fails, use the mean loss, and so does the credit of a MW:

$$ \bar o = f + q\,(1-a) $$

ASCII: `mean out = f + q*(1-a)`

The minimum output falls with the capacity in the partial state, as in a planned outage of a part. The ranking of samples in PASA and ST use the same drawn events. The
LOLE of the LT-PASA loop is drawn in the same way with its own seed (`loleSeed`). The outage studies after a solve (Monte Carlo, ELCC, convergence) do it
for generators; they do not sample links. When the run they read already obeys a sample or the mean loss, they take $\overline p_{g,t}$ from before that factor, so that it acts once:
$a_{g,t} = \overline p_{g,t}\,(1 - o_{g,t})$ and not $\overline p_{g,t}\,(1 - o^{run}_{g,t})(1 - o_{g,t})$ (ASCII: `avail = p_max_pu*(1-o)`, not `p_max_pu*(1-o_run)*(1-o)`). The physical-risk uplift raises $f$ to at most $0.95 - q$. A partial state that cannot be read, is incomplete, adds
up to $f + q \ge 1$ or belongs to wind, solar or another component stops the run with the reason.

Planned outages act once too. The convergence study can place one for each unit; a unit whose maintenance is decided (a row in `RAGNAROK_MaintenanceSchedule`, `maintenance_source` =
`series`, or an outage that PyPSA placed in the run) gets none, and the MW it has out count as load where the others are placed.

Checked by hand: a 100 MW unit with $f = 0.1$, $q = 0.2$, $a = 0.5$, one of 60 MW with $f = 0.2$, load 100 MW. The pair is short by 50 MW in 0.04 of the time, 40 MW
in 0.08 and 100 MW in 0.02: LOLE $8760 \cdot 0.14 = 1{,}226.4$ h and EUE $8760 \cdot 7.2 = 63{,}072$ MWh per year.

## Pollutants (SOx, NOx, dust)

Code: `backend/run/engine/emission_charges/` (`pollutants.py`; the charge in `term.py`) and `backend/market/policy/carbon/emissions/` (`limits.py`, `report.py`). Input: the
sheets `RAGNAROK_Pollutants`, `RAGNAROK_EmissionFactors`, `RAGNAROK_Abatement` ([project-file.md](project-file.md)). Tests: `backend/tests/market/policy/test_pollutants.py`,
`backend/tests/market/policy/test_pollutants_chain.py`, `backend/tests/market/policy/test_co2_only_baseline.py`. CO2 uses the same rules and keeps its own inputs.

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

$\lambda$ (currency per t) is what one more tonne would save. The limit is a period budget (`market/policy/limits/period_budgets.py`), the form a CO2 limit has in a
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

Code: `backend/market/market/fuel/` (`contracts.py`, `contract_solve.py`). Input: the sheet `RAGNAROK_FuelContracts` ([project-file.md](project-file.md)).
Tests: `backend/tests/market/market/test_fuel_contracts.py`, `backend/tests/market/market/test_no_contract_baseline.py`. All prices and quantities come from the user.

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
yearly limit (`backend/structure/stages/chain/paths.py`), and may never pass the maximum. A duty that MT leaves partly unused is planned as MT uses it. Each single year of a
pathway gets the rows that hold in it.

**Refused, with the reason:** a fuel without a market price, a unit whose fuel cost is not known apart (piecewise costs, `stand_by_cost`), and near-optimal
alternatives, bid strategy, asset swap, merchant, market simulation, stochastic scenarios, power flow and contingency analysis.

**Reported.** Costs of single units and companies stay at the market price of the fuel. The cost breakdown has the lines "Fuel contracts, difference from the market
price" and "Take-or-pay payments", so its sum is the cost of the run.

Checked by hand: load 100 MW in one hour that stands for 8760 h, `coal` 40 per MWh, `gas` $\eta$ = 0.5 with market price 30, so 60 per MWh.

- $c$ = 15, $Q$ = 100 MW × 8760 h: contract gas costs 30 per MWh and gives 50 MW, coal the other 50. $-\mu$ = 0.5 × 40 − 15 = 5.
- $c$ = 25, $T$ = 100 MW × 8760 h, gas unit of 30 MW: 60 MW of fuel used, 40 not. The payment is 25 × 40 × 8760, and $\nu$ = 25.
- The same with a gas unit of 150 MW and $c^u$ = 10: the duty is used exactly, 50 MW of gas, and $\nu$ = 25 − 0.5 × 40 = 5. With $c^u$ = 3 no gas runs and all of $T$ is paid for.

## Plans made again during a rolling run

Code: `backend/structure/stages/chain/mt_update.py`, `expected_shares` in `backend/app/outages/samples.py`, `Path.renew` in `backend/structure/stages/chain/paths.py`. Setting: `mtUpdate` of the chain
(`off` to start: every result is the one of before). Tests: `backend/tests/structure/test_chain_mt_update.py`. How a window follows a plan does not change
([optimisation-chain.md](./optimisation-chain.md) §1.6).

| Symbol | Meaning | Unit |
|---|---|---|
| $t_0$, $e$, $T$ | start of the coming window, its end with the look-ahead, end of the run | instant |
| $B_k$, $B'_k$ | a limit, and what is left of it at $t_0$ | MWh or tCO2 |
| $a_{k,g}$ | use of limit $k$ per MWh of $g$: 1, or its emissions | 1 or tCO2/MWh |
| $w_t$, $p_{g,t}$ | length of a snapshot, output | h, MW |
| $E_{s,t}$ | energy in storage $s$ | MWh |
| $\hat A_k(t)$ | the plan in force: use of a limit since its start, or level of a storage | MWh or tCO2 |
| $o_{g,t}$, $\hat o_{g,t}$ | share of $g$ that is out in this run, and the share the plan in force assumed | per unit |
| $\pi_t$, $P_t$ | chance of each state of a unit (up, out, partly out), and of its steps | per unit |
| $\bar P_g$, $D_t$ | capacity, load | MW |

**State.** The new MT covers $[t_0, T]$ and starts with

$$ B'_k = \max\Big(0,\ B_k - \sum_{t<t_0} w_t \sum_g a_{k,g}\,p_{g,t}\Big), \qquad E'_{s,0} = E_{s,t_0} $$

ASCII: `B' = max(0, B - use before t0); E'[s,0] = E[s,t0]`

A limit over the whole run that is not tracked but spread by hours (carrier shares, energy terms of the constraint language) counts with the share of the hours that is left,
as it does in a window.

Limits that a module keeps itself are handed over by the module (`STATE_HAND_OVER` and `handed_over` in `backend/structure/stages/chain/paths.py`): flexible demand
(`backend/component/demand/flexible/flex_rest.py`) and fuel contracts (`contract_solve.py`). For the period $k$ of a flexible demand that holds $t_0$, and for a contract $c$ in the year of $t_0$:

$$ E'_k = E_k - U_k, \quad N'_k = N - n_k, \quad D' = D - (t_0 - a), \quad R' = R - (t_0 - b), \qquad Q'_c = \max(0, Q_c - F_c), \quad T'_c = \max(0, T_c - F_c) $$

ASCII: `E'[k] = E[k] - U[k]; N'[k] = N - n[k]; D' = D - (t0-a); R' = R - (t0-b); Q'[c] = max(0, Q[c]-F[c]); T'[c] = max(0, T[c]-F[c])`

$E$, $U$: energy of the period and what was done before $t_0$ (MWh; for `serve` with what was given up); $N$, $n$: most calls, calls begun; $D$, $R$: longest call and rest (h); $a$, $b$: start of the call that lasts
at $t_0$, end of the last call; $Q$, $T$, $F$: maximum, take-or-pay and fuel taken (MWh of fuel). Later periods keep their full amounts, and periods given in hours keep their borders. The buffer of a `shift`
starts at its level $e_{t_0}$, and its base keeps the bounds from the lowest and highest level of the period, $-\min e \le b_k \le E - \max e$. Not handed over: the power of a resource in the last snapshot before $t_0$, so
the first step of the new MT has no limit from the rate of change. The plans of contracts are made again with the others. Tests: `backend/tests/structure/test_chain_update_state.py`.

**New plan.** With $\hat A'_k$ the plan of the new MT, which starts at 0 for a limit:

$$ \hat A_k(t) \leftarrow \sum_{t'<t_0} w_{t'} \sum_g a_{k,g}\,p_{g,t'} + \hat A'_k(t) \ \text{(limit)}, \qquad \hat A_s(t) \leftarrow \hat A'_s(t) \ \text{(storage)}, \qquad t > t_0 $$

ASCII: `A(t) = use before t0 + A'(t) for a limit; A(t) = A'(t) for a storage; both for t > t0`. Prices are those of the new MT. Up to $t_0$ the old plan stays.

**Outages.** The coming window sees its own outages, and so does the new MT. What comes later is not known. Its mean follows from the state of each unit at the end of
the window, with the step chances of [the outage model](#forced-outages-with-a-partial-state):

$$ o'_{g,t} = \begin{cases} o_{g,t} & t < e \\ \pi_{g,t}^{out} + (1-a_g)\,\pi_{g,t}^{partial} & t \ge e \end{cases}, \qquad \pi_{g,t} = \pi_{g,t-1}\,P_{g,t} $$

ASCII: `out'[t] = out[t] for t < e, else pi_out[t] + (1-a)*pi_partial[t]; pi[t] = pi[t-1] P[t]`

For a unit with two states and hourly steps this is $f + (x - f)\,(1 - p^{rep} - p^{fail})^{n}$ after $n$ steps, with $x = 1$ if it was out and 0 if not. It tends to the
mean loss $\bar o$, which the first MT used. The mean is taken over the blocks of MT; from where it is within 0.0001 of $\bar o$, $\bar o$ is used.

**When.** With `every`, before window $i$ when at least `mtUpdateWindows` windows have been solved since the plans were made. With `deviation`, when one of these is above its
setting (`mtUpdatePct`, `mtUpdateOutPct`):

$$ 100\,\frac{|A_k(t_0) - \hat A_k(t_0)|}{\max_t |\hat A_k(t)|}, \qquad
   100\,\frac{\big|\sum_{t_0 \le t < e} w_t \sum_g \bar P_g\,(o_{g,t} - \hat o_{g,t})\big|}{\max_t D_t \sum_{t_0 \le t < e} w_t} $$

ASCII: `100*|use or level - plan| / largest value of the plan; 100*|mean over the window of sum_g P[g]*(out - out assumed)| / peak load`

Checked by hand: eight days, load 100 MW. C (10/MWh, 100 MW) may give 9,600 MWh, D (30/MWh, 100 MW) gives the rest, diesel costs 200/MWh. The plan of C is 1,200 MWh a day and D is
out on day 5. With the plan kept, diesel gives 1,200 MWh: $96{,}000 + 252{,}000 + 240{,}000 = 588{,}000$. Made again before day 5, the plan gives C all 2,400 MWh of
that day, and D what C lacks later: $96{,}000 + 288{,}000 = 384{,}000$, the cost of one solve of all eight days.

## Water values from inflow scenarios

Code: `backend/structure/stages/chain/water_values.py` (the mean), `backend/structure/stages/chain/inflow_scenarios.py` (the inflows), `stages.py` (the solves). Tests:
`backend/tests/structure/test_chain_water_values.py`, `test_chain_cascade_values.py`. Setting `inflowScenarios`, off to start with.

MT is solved once for each inflow scenario $k$ with probability $\pi_k$. The value of water in storage $s$ at instant $t$ is the dual of its energy balance, and ST
gets the mean as the price of its storage plan:

$$ \lambda_{s,k}(t) = \max\Big(0, -\frac{\partial C_k}{\partial E_{s,k}(t)}\Big), \qquad \bar\lambda_s(t) = \sum_k \pi_k\,\lambda_{s,k}(t), \qquad
   \sigma_s(t) = \sqrt{\sum_k \pi_k\,\big(\lambda_{s,k}(t) - \bar\lambda_s(t)\big)^2}, \qquad \pi_k = \frac{w_k}{\sum_j w_j} $$

ASCII: `value[s,k,t] = max(0, -dC[k]/dE[s,k,t]); mean[s,t] = sum_k p[k]*value[s,k,t]; sd[s,t] = sqrt(sum_k p[k]*(value[s,k,t] - mean[s,t])^2); p[k] = w[k]/sum(w)`

Planned levels, the use of yearly limits and their prices are averaged the same way. The inflow of asset $a$:

$$ i_{a,k}(t) = f_k \cdot \begin{cases} i_a(t) & \text{model} \\ i_a(t + (Y_k - Y_0)\ \text{years}) & \text{year} \\ \text{column } k{:}a \text{ of } \texttt{RAGNAROK\_InflowSeries} & \text{series} \end{cases} $$

ASCII: `inflow[a,k,t] = f[k] * (inflow[a,t] | inflow[a, same date of year Y[k]] | column "k:a")`

| Symbol | Meaning | Unit |
|---|---|---|
| $C_k$ | cost of the rest of the run in scenario $k$ | currency |
| $E_{s,k}$ | stored energy; water in a reservoir of a cascade | MWh; 1000 m3 |
| $\lambda, \bar\lambda, \sigma$ | value of one more stored unit, its mean and its standard deviation | currency per MWh or per 1000 m3 |
| $w_k, \pi_k$ | the weight the user states, and the probability | - |
| $i_a$ | natural inflow | MW; 1000 m3/h for a dam of a cascade |
| $f_k$ | factor of the scenario | - |
| $Y_k, Y_0$ | year of the scenario; calendar year in which the run window starts | year |

**The mean over time** on the screen and in `get_water_values` without points covers the whole run, each point weighted by the time until the next one. The value at the end of the run is 0, because
nothing comes after it; it covers no time and does not count. The stored lines keep it, and ST uses it when a window reaches the end of the run. Levels (SDDP) run straight between two points:

$$ \bar\lambda = \frac{\sum_{i<n} (t_{i+1} - t_i)\,\lambda(t_i)}{t_n - t_1}, \qquad \bar E = \frac{\sum_{i<n} (t_{i+1} - t_i)\,\tfrac12\,(E(t_i) + E(t_{i+1}))}{t_n - t_1} $$

ASCII: `mean value = sum_i (t[i+1]-t[i])*value[i]/(t[n]-t[1]); mean level = sum_i (t[i+1]-t[i])*(level[i]+level[i+1])/2/(t[n]-t[1])`, with $t$ in h, $\lambda$ in currency per unit, $E$ in MWh or 1000 m3.

**What it leaves out.**

- Each scenario knows its whole future from the first hour. No scenario keeps water back because the future is unknown, so the value of waiting is missing and $\bar\lambda$ is
  usually too low. The next section (`inflowScenarios` = `sddp`) counts it.
- Each value belongs to the level of its own scenario, not to the level ST has. `mtUpdate` starts every scenario from the level of ST again.
- Run-of-river plants without storage (`p_max_pu`) keep the profile of the model in every scenario, and so do load, wind and solar.

**Rules.**

- *No plan in any scenario* (a battery below `minStorageHours`, a store that moves load): ST gets none and its look-ahead decides, as before. The value is still shown.
  A storage that has a plan in one scenario has one in all.
- *Spill:* a storage that spills has the value 0 in that scenario and counts with 0. With 0 in every scenario, ST uses its water freely.
- *Cascades:* a reservoir counts water, so its value is per 1000 m3, and it holds what the water earns at every dam below. ST gets a plan only with the setting
  `cascadePlans`. The highest price is then the share `priceCapShare` of $K_b \cdot VOLL$, with $K_b$ the most energy one unit gives on its way down (MWh per 1000 m3):
  $K_b = \max_{l: b_0(l) = b} \big(\sum_{j \in \text{energy}} \eta_{l,j} + \sum_{j \in \text{water}} \eta_{l,j} K_{b_j(l)}\big)$, in ASCII
  `K[b] = max over links l from b of (sum of efficiencies to energy buses + sum over water buses of efficiency*K[that bus])`. In a scenario with more water than the model expects, a
  spillway and a river without a limit of their own grow by the extra peak inflow above them.
- *Solves:* the MT run itself has the inflow of the model. A scenario with that inflow, or with that of another scenario, is not solved again, so equal scenarios give exactly the
  result of one. A scenario without a solution ends MT: a mean without the driest year would be too low.
- *Made again during ST* (`mtUpdate`): every scenario has the inflow of the model up to the end of the coming window, which ST sees, and its own after it. The water that is in the
  rivers of a cascade is handed over as the mean release over the travel time.

Checked by hand: load 100 MW for 100 h, then 200 MW; D at 30/MWh (100 MW), diesel at 200/MWh, a reservoir of 100 MW with all its inflow in the first 100 h. With 8,000 MWh one more
MWh saves diesel (200), with 12,000 MWh D (30), with 22,000 MWh it is spilled (0). At 25, 50 and 25 %: $\bar\lambda = 65$, $\sigma = \sqrt{6225} = 78.9$. ST with 12,000 MWh and the
method `price` then runs D in the first window and keeps the water: 600,000. In a cascade of two dams with 1 kWh/m3 each and gas at 50/MWh, 1000 m3 are worth $2 \cdot 50 = 100$.

## Water values when the next inflow is not known (SDDP)

Code: `backend/structure/stages/chain/sddp.py` (the method), `sddp_model.py` (from MT to stages and back), `water_cuts.py` (how ST uses the answer), `backend/structure/stages/chain/stages.py`.
Tests: `backend/tests/structure/test_chain_sddp.py`, `test_chain_sddp_mt.py`. Setting `inflowScenarios` = `sddp`, off to start with; `on` is the mean of the section above and is unchanged.

**What is known when.** The run is cut into stages of `sddpStageHours` (168 to start). The inflow of a stage is that of one of the stated scenarios for those dates. It is known when the
stage begins; the inflow of later stages is not. From one stage to the next, with $\pi_j$ the probability of scenario $j$ and $\rho$ = `sddpPersistence`:

$$ P_{ij} = \rho\,[i = j] + (1 - \rho)\,\pi_j $$

ASCII: `P[i,j] = rho*(1 if i == j else 0) + (1 - rho)*p[j]`

$\rho = 0$ (the start) draws each stage anew, and a dry week says nothing about the next. Towards 1 a dry year stays dry. In every stage the chance of scenario $j$ is $\pi_j$, whatever $\rho$ is.
Neither is right for every river, so it is a setting. The inflow is always one of the stated ones: nothing is fitted to past data.

**The problem.** Stages $k = 1 \dots K$. With the levels $\hat y$ it gets and outcome $j$, a stage costs

$$ Q_k(\hat y, j) = \min_{x,\,y^{in},\,\theta}\ c_k^\top x + M^\top |y^{in} - \hat y| + \theta, \qquad A_k x + B_k y^{in} \lesseqgtr b_{k,j},\quad l_{k,j} \le x \le u_{k,j},\quad y = E_k x + F_k y^{in} $$

$$ \theta \ \ge\ \alpha_c + g_c^\top y \quad \forall c \in \mathcal C_{k,j}, \qquad \mathcal Q_{k,i}(y) = \sum_j P_{ij}\, Q_{k+1}(y, j) \ \ge\ \max_c\,(\alpha_c + g_c^\top y) $$

ASCII: `Q[k](y0,j) = min c x + M*|yin - y0| + theta, A x + B yin <=> b[k,j], y = E x + F yin, theta >= alpha + g*y for each cut; sum_j P[i,j]*Q[k+1](y,j) >= max over cuts of (alpha + g*y)`

A cut comes from solving stage $k+1$ at a level $\hat y$ for every outcome, with $\lambda_j$ the dual of $y^{in} = \hat y$:

$$ g = \sum_j P_{ij}\,\lambda_j, \qquad \alpha = \sum_j P_{ij}\,\big(Q_{k+1}(\hat y, j) - \lambda_j^\top \hat y\big) $$

ASCII: `g = sum_j P[i,j]*lambda[j]; alpha = sum_j P[i,j]*(Q[k+1](y0,j) - lambda[j]*y0)`

**Iterations.** Each draws `sddpSamples` paths of outcomes (`numpy.random.default_rng(sddpSeed)`), solves the stages forward along them, then goes back from the last stage and adds
a cut at every level it saw. The lower bound of the expected cost is $\underline z = \sum_j \pi_j Q_1(j)$. When it has risen by no more than `sddpTolerancePct` over `sddpStableIterations`,
`sddpSimulations` paths are simulated and give the mean cost with its interval, $\bar z \pm z_\gamma\, s/\sqrt n$. It ends when

$$ \frac{\bar z - z_\gamma\, s/\sqrt n - \underline z}{|\underline z|} \le \texttt{tolerance} $$

ASCII: `(mean - z*sd/sqrt(n) - bound)/|bound| <= tolerance`

and otherwise at `sddpIterations`, which the result then says. When there are no more possible paths than `sddpSimulations`, all are solved with their probabilities, and the mean is exact.

| Symbol | Meaning | Unit |
|---|---|---|
| $x, c$ | decisions of a stage in MT, and their costs | MW, MWh; currency per unit |
| $y, \hat y$ | states a stage hands on: levels, use of limits, water under way | MWh or 1000 m3; the unit of the limit |
| $Q_k, \theta$ | cost of a stage and all later ones; cost of the later ones | currency |
| $\alpha_c, g_c$ | height and slope of cut $c$; $-g$ is the value of one more stored unit | currency; currency per unit |
| $M$ | price of leaving a level that has no solution: `sddpPenalty` times the highest cost in the problem | currency per unit |
| $\underline z, \bar z, s, n$ | lower bound; mean, standard deviation and number of simulated paths | currency; - |
| $P_{ij}, \pi_j, \rho$ | chance of outcome $j$ after $i$; probability of a scenario; persistence | - |

**What a stage keeps from MT.** Everything: its LP is a part of the LP that MT solved, with the network, reserves, flexible demand and relaxed unit commitment. A row that reaches over a
border makes a state, so every storage, every yearly limit and the water on its way between two dams is handed on without an approximation. The release of an upper dam reaches the lower one in the
stage it arrives in. Two kinds of rows are left out at a border, and hold within a stage: ramp limits and minimum up and down times of relaxed units. `sddp.leftOut` counts them.

**Why the cuts are valid.** Each $Q_k$ is the optimal cost of an LP as a function of its right side, so it is convex, and a dual solution gives a line below it. A problem with whole numbers, SOS sets
or squared costs is refused. MT never has whole-number commitment (`off` or `relaxed`), and ST may have it: the cuts are linear rows there.

**What ST does with it.** The cuts are the sheet `RAGNAROK_WaterCuts`. A storage plan with the method `cuts` has no target level and no price: the window pays for what comes later, at the levels $E$ it ends with,

$$ F_{T,q}(E) = \max_c \Big(\alpha_c - \sum_s v_{c,s}\,(E_s - \hat E_{c,s})\Big), \qquad \min\ \dots + \sum_{T \in \{T_1, T_2\}} w_T \sum_q p_q\, F_{T,q}(E) $$

ASCII: `F(E) = max over cuts of (cost[c] - sum_s value[c,s]*(E[s] - level[c,s])); objective += sum_T w[T]*sum_q p[q]*F[T,q](E)`

with $T_1 \le e \le T_2$ the borders next to the end $e$ of the window (look-ahead included) and $w_{T_1} = (T_2 - e)/(T_2 - T_1)$. $q$ runs over the scenario of the stage before; with $\rho = 0$
there is one. With `sddpWindowEnds` = `on` every window end is a border itself, so nothing is weighted. The inflow of the stage goes on over such a border. Where the run ends, nothing is added, as in MT.

- *Value cap:* $v$ is at most `priceCapShare` times what the unit saves by avoiding load shedding, as for the method `price`. The line then turns around its own level.
- *Other methods:* a link or a plan that states `target`, `hard` or `price` keeps it, with the mean level and the mean value of the simulated paths. In the cuts that storage counts at its planned level.
- *Other states:* a battery, the use of a limit and the water in a river count at their simulated mean. The water under way at the end of a window is not counted by ST.
- *Yearly limits:* their plans are those of the mean over the scenarios, as with `on`.
- *Made again during ST* (`mtUpdate`): SDDP runs again from the levels of ST, with the inflow of the model in the first stage up to the end of the coming window.
- *Investment periods:* each is solved as its own year and has its own cuts.
- *Refused before the run:* no scenario, a run of one stage or less, a cyclic storage, squared costs, a chain that does not pass on the storage levels.

**What it leaves out.** The scenario of a stage is known for the whole stage, so with long stages the value of waiting is a bit low. Only the inflow is uncertain; load, wind and prices are those of the model. ST itself
runs on the inflow of the model. The expected cost counts equally for all paths (no weight on bad years).

Checked by hand: the load of 100 MW for 100 h, then 200 MW, D at 30/MWh (100 MW), diesel at 200/MWh, a reservoir of 100 MW that holds 12,000 MWh, and its inflow in the second half either
22,000 MWh (75 %) or none (25 %). When each scenario knows its future, water in the first half is worth 30 in the dry one and 0 in the other: 7.5. SDDP gives 30. ST with the mean burns the water and, in the dry year, costs 1,900,000. With the cuts it runs D first and
costs 540,000. Against the whole scenario tree as one LP (three outcomes, five stages, two reservoirs, a battery and a yearly limit, $\rho$ = 0 and 0.6; and two dams in a line with 0 and 5 h travel time)
the bound and the exact mean agree within 0.1 %, and no cut lies above the true cost of what comes later.

**Time.** Weekly stages of 4 h steps, three scenarios, four samples, the starting tolerance of 1 %, on a desktop computer, SDDP alone:

| Reservoirs | Stages | Iterations | LPs solved | Seconds |
|---|---|---|---|---|
| 1 | 4 / 13 / 26 / 52 | 6 / 6 / 9 / 9 | 413 / 3,026 / 7,641 / 15,810 | 0.3 / 1.6 / 4.4 / 9.5 |
| 2 / 4 / 8 | 13 | 8 / 15 / 18 | 3,378 / 4,681 / 5,296 | 3.2 / 8.2 / 23 |

It grows in proportion to the stages, and a bit faster than in proportion to the reservoirs, which need more iterations. A larger network makes each LP slower. The scenarios themselves are solved once each before it.

M. V. F. Pereira and L. M. V. G. Pinto (1991), Multi-stage stochastic optimization applied to energy planning. *Mathematical Programming* 52, 359-375.

## Auction clearing

Code: `backend/market/market/rules/` (`auction_engine.py`, `auction.py`, `auction_inputs.py`, `auction_reserves.py`). Tests: `backend/tests/market/market/test_auction.py`,
`backend/tests/market/market/test_auction_reserves.py`.
Switched on with `marketSimConfig.engine` = `auction`; settings in `marketSimConfig.auction`; rows in `RAGNAROK_AuctionOffers`, `RAGNAROK_AuctionBlocks`,
`RAGNAROK_AuctionLimits` and `RAGNAROK_AuctionReserves` ([project-file.md](project-file.md)). The merit-order stack stays the default.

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

**Offers.** A unit without a row for an hour offers its free output at its cost of the hour (fuel, variable O&M, carbon, pollutant and abatement prices included) or at its `bids` entry. What its
blocks offer is taken out of that first; of an exclusive group the largest block counts. All steps and blocks of a unit together stay within $\bar P_{g,t}$.

**Blocks.** $m_b a_b \le r_b \le a_b$, with $m_b = 1$ for all or nothing. A block that depends on another has $r_b \le r_{parent}$. In a group $\sum_b a_b \le 1$.

**Network.** `single`: one zone. `zones`: a transport model, $-F^{back}_e \le f_{e,t} \le F_e$; the capacity is the sum of the lines, transformers and links between two zones, or
the sheet. `nodes`: every bus is a zone and lines follow the linear power flow, $X_e f_{e,t} = \theta_{start,t} - \theta_{end,t}$ ($X_e$ scaled, which changes no flow or price).

**Unit limits (optional).** $\underline P_{g,t} u_{g,t} \le P_{g,t} \le \bar P_{g,t} u_{g,t}$, $u_{g,t} - u_{g,t-1} = y_{g,t} - x_{g,t}$, minimum times
$\sum_{\tau = t - T^{up} + 1}^{t} y_{g,\tau} \le u_{g,t}$ and $\sum_{\tau = t - T^{down} + 1}^{t} x_{g,\tau} \le 1 - u_{g,t}$, and ramps
$P_{g,t} - P_{g,t-1} \le R^{up}_g u_{g,t-1} + R^{start}_g (u_{g,t} - u_{g,t-1})$, the same downwards. All ramp limits are in MW per snapshot. Unit and storage state goes from one auction to the next.

**Storage.** `rule`: a first clearing without storage gives the prices, the price quantiles of the market simulation set the schedule in the zone of the storage, and the market is cleared again with it. `cleared`: charge $c_t$ and discharge $g_t$ (MW), level $e_t$ (MWh), inflow $i_t$ (MW):
$e_t = (1 - \ell)^{h_t} e_{t-1} + h_t (\eta^{in} c_t - g_t / \eta^{out} + i_t - \text{spill}_t)$. An auction gives no value to energy left at its end.

**Reserve.** The products of `reserveConfig` (`reserveConfig.products`, up and down) are cleared in the same problem, for the whole system also when there are zones.
Requirement, providers, response time, duration, ceilings and the spinning rule are those of the reserves module, read with its own functions.

| Symbol | Meaning | Unit |
|---|---|---|
| $R_{k,t}$, $m_{k,t}$ | requirement of product $k$; the part that is missing (variable, only with a shortfall price) | MW |
| $\rho_{j,t}$, $c_{j,t}$ | accepted quantity of reserve offer $j$ (variable, up to its quantity); its price | MW, currency per MW and hour |
| $r_{g,k,t}$ | reserve that unit $g$ holds of product $k$, the sum of its accepted offers | MW |
| $\Pi_k$ | shortfall price | currency per MW and hour |
| $\mu_{k,t}$ | reserve price | currency per MW and hour |
| $\sigma_g$ | least stable load, share of the available output (spinning products) | - |
| $H_k$ | hours a storage unit must sustain the reserve | h |

$$ \text{objective} \;\; - \sum_{k,t} w_t \Big( \sum_{j \in k} c_{j,t} \rho_{j,t} + \Pi_k m_{k,t} \Big), \qquad \sum_{j \in k} \rho_{j,t} + m_{k,t} \ge R_{k,t} \quad (\mu_{k,t}) $$

$$ P_{g,t} + \sum_{k\,up} r_{g,k,t} \le \bar P_{g,t}, \qquad P_{g,t} - \sum_{k\,down} r_{g,k,t} \ge 0 $$

$$ \text{spinning: } \sigma_g \sum_{k\,up} r_{g,k,t} + \sum_{k\,down} r_{g,k,t} \le (1 - \sigma_g) P_{g,t}, \qquad \text{response: } \sum_{k:\,\tau_k \le \tau} r_{g,k,t} \le \text{ramp}_g\, \tau $$

ASCII: `held + missing >= required;  output + up <= available;  output - down >= 0;  s*up + down <= (1-s)*output;  reserve within the response time <= ramp * time`

With unit commitment the room downwards is $P_{g,t} - \sum r \ge \underline P_{g,t} u_{g,t}$ and a unit holds spinning reserve only while it runs. **Without unit commitment minimum output
is not part of the clearing**, so the room downwards goes to 0. Storage units hold reserve only with `storage` = `cleared`: charge, discharge and reserve share the power,
and energy stored covers $H_k$ hours ($H_k r / \eta^{out} \le e_t$ upwards, free space downwards).

*Reserve offers* are rows of `RAGNAROK_AuctionReserves`, at 0 or more. A unit without a row offers all it can hold at the holding cost of the product (`reserveCost`, 0 when blank).
That is all that holding costs. The energy margin a unit gives up is not part of an offer: the clearing finds it, and an offer that had it would count it twice.

*Reserve price.* The price is the dual of the requirement: the offer of the dearest holder plus the energy margin it gives up by not producing,
$\mu = c + (\lambda - b)$ for a unit that would otherwise produce at cost $b < \lambda$. Reserve and energy prices are chosen from the same set of dual solutions: first the energy prices
as below, then the lowest reserve prices that go with them. With blocks these can be spread over the hours of a block in many ways; the lowest peak is taken.
$\mu \le \Pi$ where reserve is missing, and there energy costs $\Pi$ more too, because each MWh takes a MW of reserve. Missing reserve is counted, not paid.

*Blocks.* A block may run only because its unit has to produce to hold spinning or downward reserve. What the unit earns with that reserve is credited to the block in the loss
below (`reserveSurplus`), shared over the output of the unit in the hour. With `payAsBid` a block is paid its own offer, so both `surplus` and `reserveSurplus` are 0 and no block is at a loss.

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
accepted offers and start-up, shut-down and stand-by costs, and the load pays it. Reserve counts on both sides: $R_g$ has its payment, the costs its accepted offers:

$$ M_g = \max\Big(0,\; \sum_t w_t \sum_{k \in g} b_{k,t} q_{k,t} + \sum_{b \in g} p_b Q_b r_b \sum_{t \in T_b} w_t + \sum_t (S_g y_{g,t} + D_g x_{g,t} + w_t N_g u_{g,t}) - R_g \Big) $$

ASCII: `M = max(0, accepted offers + start, stop and stand-by cost - revenue)`

Reserve is paid $\sum w_t \mu_{k,t} r_{g,k,t}$ (`uniform`) or $\sum w_t c_{j,t} \rho_{j,t}$ (`payAsBid`) and the load pays it on top (`reservePayment`). Under pay-as-bid a holder gets its own offer
only, not the margin it gave up, so a unit that offers at 0 gets nothing.

**Demand, contracts and prices of other modules.** Refused with a reason: flexible demand resources (`RAGNAROK_FlexDemand`), loads that can be moved in time (fix them with
`flexDemandFixed`), fuel contracts, and limits on CO₂ or pollutants, because all of them need the whole period in one optimisation. Prices on CO₂ and pollutants, abatement cost and fuel
prices are in the cost of the hour. Price-elastic load blocks are given up at their willingness to pay. Electric vehicle fleets are storage units that lose energy to driving: they
need `storage` = `cleared`, and `hours` = 0 when their level must return to the start.

**Different from the stack on purpose.** When only a part of an elastic demand step is served, the auction price is the willingness to pay of that step; the stack takes
the last accepted supply offer. When $V$ is below an offer, the auction leaves demand unserved; the stack still uses the offer.

**Not in the auction:** reserve requirements per zone, reserve from flexible demand, reserve offers that depend on an energy offer, demand blocks, flow-based zone limits, Stores and piecewise cost curves,
the optimised size of extendable units (`p_nom` is used), strategic bidding, investment periods, rolling and stochastic runs.

Checked by hand: `coal` 300 MW at 20 in North, `gas` 300 MW at 50 in South, load 50 and 200 MW, 100 MW between them. Coal gives 150, gas 100; prices 20 and 50; load
pays 50 × 20 + 200 × 50 = 11,000, units receive 3,000 + 5,000, the rent is 100 × 30 = 3,000 per hour. Checked by counting: small random block problems (partial,
dependent and exclusive blocks) have the welfare of the best of all combinations. Checked against PyPSA: nodal prices, unit commitment, ramps and storage without blocks.

Reserve by hand: `a` 100 MW at 10, `b` 100 MW at 50, load 90, 20 MW of reserve that only `a` may hold. `a` gives 80, `b` 10 and the price is 50; a MW held costs `a` 50 − 10 = 40,
which is the reserve price, and `a` earns (80 + 20) × 40 = 4,000 per hour as if it had sold everything as energy. With an offer of 5 the price is 45. Reserve against PyPSA: five products (up
and down, response times, spinning, ceilings, storage) without blocks give its cost, its energy prices and its reserve prices; where more than one reserve price is possible the
auction has the lowest, which equals what a slightly smaller requirement saves. With unit commitment the cost is compared.

## Economic retirement and the capacity market

Code: `backend/app/retirement/`, `backend/market/market/capacity/`. Run options: `retirementConfig`, `capacityMarketConfig`, both off to start: the problem and the
results are then those of before. Tests: `backend/tests/app/test_retirement_capacity_market.py`, `backend/tests/app/test_retirement_chain.py`.

They work where capacity is chosen: a single run, and the LT stage of a chain. Both are in one solve, because the income from capacity decides which units stay.

| Symbol | Meaning | Unit |
|---|---|---|
| $\bar P_i$ | capacity of unit $i$ today, `p_nom` | MW |
| $\underline P_i$ | least capacity that is kept, `p_nom_min`, else 0 | MW |
| $P_i$ | capacity that is kept (old unit) or built (new unit); the variable | MW |
| $F_i$ | fixed cost, `fom_cost` | currency per MW and year |
| $y$ | length of the run, $\sum_t w_t / 8760$ (PyPSA's `nyears`) | years |
| $\kappa_i$ | capacity credit, 0 to 1 | - |
| $\eta_i$ | electric output per MW of `p_nom`: 1 for a generator, `efficiency` for a link that feeds the electric system | - |
| $R$ | requirement | MW of credited capacity |
| $s$ | capacity that is missing | MW |
| $\pi^s$ | `shortfallPrice` | currency per MW and year |
| $\pi$ | capacity price, or the stated `payment` | currency per credited MW and year |

### Retirement

A unit that may retire becomes a size with an upper limit of today's capacity:

$$ \underline P_i \le P_i \le \bar P_i, \qquad \text{cost} \; {+}{=} \; y \sum_i F_i P_i, \qquad \text{retired}_i = \bar P_i - P_i $$

```
P_min[i] <= P[i] <= P_today[i];   cost += y * sum(F[i] * P[i]);   retired[i] = P_today[i] - P[i]
```

- `capital_cost` or `overnight_cost` of the row is sunk: it is paid whether the unit stays or not. It is in no cost of the run and is reported as `sunkCostPerYear`.
- $F_i$ is `fom_cost`, the one fixed cost of a unit, and it is never made up. `build_network` multiplies it by $y$ for PyPSA, whatever part of the time axis runs. The older column
  `retirement_fixed_cost` is read only where `fom_cost` is blank or 0; where both state a cost and differ, `fom_cost` holds and a note names the units. The market simulation closes on the same cost, and its ledger books the same cost (`app/retirement/fixed_cost.py`). A unit without any cost cannot retire and is listed with the reason. When none has a cost, the run stops.
- Whole units (`wholeUnits`): $P_i = n_i U_i$ with $n_i$ an integer and $U_i$ from `p_nom_mod`, else `outage_unit_mw`, else $\bar P_i$. $\bar P_i$ and $\underline P_i$ must be multiples of $U_i$.
- Generation, renewables and storage register their assets (`backend/<part>/retirement/hooks.py`); each may state its own `enabled`, `units`, `rules` and `wholeUnits` in
  `retirementConfig.parts`, else the common value holds.
- Age, one rule for every reader (`app/retirement/age.py`), as PyPSA reads it: asset $i$ is there in year $Y$ when $b_i \le Y < b_i + L_i$ (`build <= Y < build + life`), with $b_i$ = `build_year` (blank =
  0) and $L_i$ = `lifetime` in years (blank = no end).
- Every closing is an entry of its own (`app/retirement/closings.py`): the unit, the year, the MW $Q_i$, the rule and the fixed cost that ends, $E_i = F_i Q_i$ (`E = F * Q`,
  currency per year). Rules: `economics` (chosen by the run, by the owner or by the least-cost plan), `age` ($b_i + L_i$ is reached: within the investment periods of a run, or as the
  stated closing year of a plant in the market simulation) and `stated` (any other closing year given with the fleet). A run has them in `retirement.closings`; the market simulation in the table `retirements` and in its
  ledger as `retirement_<rule>` with the amount 0 and $E_i$ as its quantity, so no sum of money changes.
- The market simulation does not close a plant by `lifetime` alone: it closes by a decision or in its `retire_year`.
- The answer is the best capacity for the modelled period. It is not a year of closure: that needs a size per year, so investment periods are refused.

A MW stays when what it earns above its running cost covers its fixed cost. With $\mu_{i,t} \ge 0$ the value of one more MW in row $t$:

$$ \sum_t \mu_{i,t}\, a_{i,t} + y\,\pi\,\kappa_i\eta_i = y F_i \quad \text{for } \underline P_i < P_i < \bar P_i $$

```
sum_t(mu[i,t] * a[i,t]) + y * price * credit[i] * eta[i] = y * F[i]      ($a$ = share of capacity available)
```

The left side is smaller for a unit that retires whole, and larger for one that stays whole.

### Capacity market with a requirement (`mode` = `clearing`)

$$ \sum_i \kappa_i \eta_i P_i + s \ge R, \qquad s \ge 0, \qquad \text{cost} \; {+}{=} \; y\,\pi^s s $$

```
sum_i(credit[i] * eta[i] * P[i]) + s >= R;   s >= 0;   cost += y * shortfallPrice * s
```

The sum is over **all** units with a credit. A unit whose size is fixed counts with `p_nom`, moved to the right side. Without `shortfallPrice` there is no $s$.
$R$ is the highest load of the run window × (1 + `marginPct`/100), or `requirementMw`. The highest load is read from the workbook's own rows, so coarse LT steps do not lower it.

The dual of the row is money per MW for the whole run, so the price of a year is $\pi = \text{dual} / y$. It is the missing money of the marginal unit, and at most $\pi^s$. With whole
units there is no dual: the sizes hold, `price` is `null`, and `priceReason` says so.

### Reliability target of a chain (`requirement` = `target`)

The chain asks LT for firm capacity of the units it chooses ([optimisation-chain.md](./optimisation-chain.md), adequacy loop). Fixed units are on both sides of that row:

$$ \sum_{i \in \text{chosen}} c_i P_i \ge N \iff \sum_{i \in \text{all}} c_i P_i \ge N + \sum_{i \in \text{fixed}} c_i P_i $$

```
sum_chosen(c[i] * P[i]) >= N    is the same as    sum_all(c[i] * P[i]) >= N + sum_fixed(c[i] * P[i])
```

$N$ is `requiredMw` of the pass and $c_i$ PASA's credit (MW firm per MW). The same constant is on both sides, so the dual is the same. So there is no second row: the price is the dual of the
chain's row divided by $y$, and the shown requirement is the right side of the second form. When the first build already meets the target, nothing was required and the price is 0.

### Stated payment (`mode` = `fixed`)

$$ \min \; \text{cost} - y\,\pi \sum_{i \in \text{chosen}} \kappa_i \eta_i P_i $$

```
minimise   cost - y * payment * sum_chosen(credit[i] * eta[i] * P[i])
```

This is the problem above with the row replaced by its price, so the same $\pi$ gives the same decision. At exactly the price of the marginal unit, that unit is indifferent and
any size of it is optimal. A new unit without an upper limit whose payment covers its fixed cost would be built without end, so the run is refused.

### Income and cost

$$ \text{income}_i = \pi\,\kappa_i\eta_i P_i \;\text{(per year)}, \qquad \text{income in the run} = y\,\text{income}_i $$

```
income[i] = price * credit[i] * eta[i] * P[i]   per year;   in the run: y * income[i]
```

Consumers pay the sum. It is a transfer, so it is **not** in the system cost or its breakdown; the solver's own objective value does hold it in the `fixed` mode. The cost of missing
capacity, $y\,\pi^s s$, is a cost and has a line of its own. In the company results the income is the line `capacityIncome`; a unit that could retire has no investment there, only its yearly fixed cost. Of a
link the company results hold the capacity income only: they count neither its energy nor its fixed cost.

**In a chain.** LT decides. MT and ST take the sizes as fixed `p_nom`, and the ST run carries LT's result blocks with `from` = `LT`. Income per year does not depend on the length of the stage.

**Refused before the run (HTTP 400, with the reason).** Both: investment periods, stochastic, N-1, power flow, contingency, market simulation, near-optimal (MGA), bidding, asset swap,
merchant, iterative expansion, two-stage. Retirement: rolling without a chain, a chain without LT, an expansion limit that would count today's MW of the same carriers as new, whole units with relaxed
commitment. Requirement: rolling without a chain, a chain without LT, no unit with a credit whose size is chosen, `target` without the adequacy loop, `peak` or `mw` with it (two requirements).
A number that is needed and blank, a credit outside 0 to 1, or a carrier no unit has is refused too.

Checked by hand (100 h, $y$ = 100/8760; load 100 MW, 150 MW in 10 h; `base` 100 MW at 10; `old` 100 MW at 50; unserved load 1,000): one MW of `old` earns 10 × 950 = 9,500 while
load needs it. With a fixed cost of 5,000 in the run 50 MW stay, with 10,000 none. A requirement of 130 MW then brings back 30 MW, at a price of 10,000 − 9,500 = 500 for the run; one of
165 MW brings back 65 MW, and the price is the whole fixed cost, because its last MW never runs.

## Procurement of a site

Code: `backend/market/procurement/` (`terms.py` prices, `tariff.py` and `months.py` the tariff, `solve.py` the problem, `choice.py` the choice of a tariff, `target.py` the renewable target, `programs.py` the programs, `years.py` several years, `least.py` the least size, `risk.py` and `scenarios.py` the risk, `figures.py` the comparison, `bill.py` the result). Run option: `procurementConfig.enabled`. Tables: `RAGNAROK_BuySites`, `RAGNAROK_BuyOffers`,
`RAGNAROK_BuyTariffs`, `RAGNAROK_BuyTargets`, `RAGNAROK_BuyPrograms`, `RAGNAROK_BuyRisk`, `RAGNAROK_BuyScenarios`, `RAGNAROK_BuySeries`. Tests: `backend/tests/market/procurement/`. The run takes the buses of the site out of the model and solves them alone; the rest of the model is not in it.

**Price of an offer**, by its structure:

$$ P_t = \pi_t + h(\pi_t) + b, \qquad P_t = \pi_t + m \;(\text{index}), \qquad \tau_t = \sum_{l:\, t \in l} \tau_l $$

```
P = pi + h(pi) + b;   index: P = pi + m;   tau = sum of the prices of the tariff lines that hold in the hour
```

$h$ is the payment to the seller in a power purchase agreement (`results/analysis/contracts/ppa.py`): fixed $K - \pi$, floor $\max(K - \pi, 0)$, cap $-\max(\pi - C, 0)$, collar both. So fixed gives $K$, floor
$\max(\pi, K)$, cap $\min(\pi, C)$. $b$: premium, $m$: margin [currency/MWh]. A settled offer delivers nothing; the buyer pays $h(\pi) + b$ for each MWh of its profile.

**Problem** (added to the PyPSA model of the site, whose own equipment keeps its costs and limits):

$$ \min \sum_t w_t \Big( \tau_t i_t + \sum_k \big[(P_{k,t} + c_k)\, q_{k,t} + (P_{k,t} - \epsilon_k \pi_t)\, s_{k,t}\big] - \pi^x_t e_t \Big) + \sum_k \big( n f_k x_k + \bar P_k u_k \big) + \sum_j x_j \sum_t w_t g_{j,t} h_{j,t} + n F $$

$$ q_{k,t} + s_{k,t} \le g_{k,t} x_k, \qquad u_k \ge \theta_k \sum_t w_t g_{k,t} x_k - \sum_t w_t (q_{k,t} + s_{k,t}), \qquad \underline{x}_k z_k \le x_k \le \overline{x}_k z_k, \qquad e_t \le \sum_{own} p_t $$

```
min sum_t w*( tau*i + sum_k [(P + c)*q + (P - eps*pi)*s] - px*e ) + sum_k ( n*f*x + Pm*u ) + sum_j x*sum_t(w*g*h) + n*F
q + s <= g*x;   u >= theta*sum(w*g*x) - sum(w*(q + s));   xmin*z <= x <= xmax*z;   e <= own output;   q, s, u, i, e >= 0
```

| Symbol | Meaning |
|---|---|
| $x$, $z$ | power signed [MW]; signed or not |
| $q$, $s$ | output of an offer that the site takes, and that it does not use and is sold on [MW] |
| $i$, $e$ | power bought under the tariff, and own surplus sold [MW] |
| $u$ | energy paid for and not taken [MWh], at $\bar P$, the mean price over the profile, not below 0 |
| $\pi$, $\pi^x$, $\tau$, $c$ | market price, export price, tariff price, charges of the offer [currency/MWh] |
| $f$, $F$ | fixed cost of an offer [currency/MW/year]; fixed part of the tariff [currency/year] |
| $g$, $\epsilon$, $\theta$ | profile, `excess_share`, `take_share` [-] |
| $w$, $n$ | hours of a snapshot [h]; hours of the run / 8760 [year] |

A variable exists only where a value asks for it: $s$ with `excess_share`, $u$ with `take_share`, $z$ with `min_mw`, `choose_one` or several years to begin in, whole lots with `lot_mw`. Without $z$, lots and tiers with a falling price the problem is linear.

**One offer of a group** $G$ (`choose_one`): $\sum_{k \in G} z_k \le 1$, and 0 when one of them is in force already. ASCII: `sum of z over the group <= 1`.

**Demand charge.** $M_m$ is the highest power in month $m$, in the hours of the line: $i_t$ bought under the tariff, or with `demand_of` = `meter` all power through the meter, $i_t + \sum_k q_{k,t}$ (ASCII: `i + sum of q`); $P_m$ the power that is paid:

$$ M_m \ge i_t \;\; \forall t \in m, \qquad P_m = \begin{cases} M_m & \text{month} \\ \max\big(M_m,\, \rho \max_{m-n \le m' < m} M_{m'}\big) & \text{last months} \\ \max_{m'} M_{m'} & \text{contracted} \end{cases},
   \qquad C = \kappa \sum_m s_m P_m $$

```
M[m] >= i[t] for t in m;   P = M | max(M[m], rho*max(M of the n months before)) | max of M over the year;   C = kappa*sum(s*P)
```

**Tiers.** $Q_m$ is the energy of month $m$ in the hours of the lines, $a_j$ to $b_j$ the tier $j$:

$$ Q_{m,j} = \min\big(\max(Q_m - s_m a_j,\, 0),\; s_m (b_j - a_j)\big), \qquad C = \sum_{m,j} \tau_j Q_{m,j} $$

```
Q[m,j] = min(max(Q[m] - s*a, 0), s*(b - a));   C = sum of tau[j]*Q[m,j]
```

Where prices rise, the cheap tiers fill first by themselves. Where one falls, a binary $y_j$ keeps the order: $Q_j \le \bar Q_j y_j$ and $Q_{j-1} \ge s (b_{j-1} - a_{j-1})\, y_j$ (ASCII: `Q[j] <= Qmax*y[j]; Q[j-1] >= width[j-1]*y[j]`),
with $\bar Q$ from the most the site can draw.

**Levy** of share $r$ on the lines $L$: $C = r \sum_{l \in L} C_l$ (ASCII: `C = r*sum of the cost of the lines`). In the problem each price is multiplied by 1 plus its levies.

**One tariff of a group.** $T^* = \arg\min_T \big( \min C(x, q, i, \dots \mid T) + n F_T \big)$ (ASCII: `T* = the tariff with the least cost of the best plan under it`). The site is solved once with each tariff, for the plan
differs under each; the same use billed under another tariff would overstate that tariff.

| Symbol | Meaning |
|---|---|
| $s_m$ | part of month $m$ in the run: hours of the run in it / hours of the month [-] |
| $\kappa$, $\rho$, $n$ (last months) | demand price [currency/MW/month]; `floor_share` [-]; `look_back_months` |
| $a_j$, $b_j$, $\tau_j$ | limits of a tier [MWh/month] and its price [currency/MWh] |

A demand charge needs every hour: sampled, averaged or left out hours are refused.

**Renewable target** of share $\sigma$ over a period $T$ (the run, or each month), or matched in each hour:

$$ \sum_{t \in T} w_t R_t + N_T + s_T \ge \sigma \sum_{t \in T} w_t D_t, \qquad m_t \le R_t,\; m_t \le D_t,\; \sum_t w_t m_t + s \ge \sigma \sum_t w_t D_t $$

```
sum(w*R) + N + s >= sigma*sum(w*D);   by hour: m <= R, m <= D, sum(w*m) + s >= sigma*sum(w*D)
```

| Symbol | Meaning |
|---|---|
| $D$ | power used: loads, net charging of storage, and power into another carrier such as heat [MW] |
| $R$ | renewable power taken from offers and own equipment, less what is sold or given to a program (unless `counts` has `sold`) [MW] |
| $N$, $s$ | certificates, and what is missing (0 without `shortfall_price`) [MWh] |

When the problem has no solution, the target is solved for the largest $\sigma$ that has one, and the message names both.

**Gas and heat.** Gas is bought like power: offers and a tariff with their own generators on the gas bus. A boiler gives $\eta$ MWh of heat for each MWh of gas, a heat pump $COP$ for each MWh of power, so a heat pump pays when

$$ \frac{\tau^{gas}}{\eta} > \frac{\tau^{power}}{COP} + \frac{K}{\sum_t w_t h_t} $$

```
p_gas/eta > p_power/COP + K/sum(w*h)
```

with $K$ its yearly cost for the part of the run and $h$ its heat [MW]. This is not entered anywhere: it follows from the one objective. The change against today is the plan less the same problem with the chosen sizes held at what stands.

**Program** $k$ that pays own equipment, with $x$ promised [MW], $a$ the share called [-] (an input), $r$ kept ready, $v$ delivered and $u$ missed [MW]:

$$ \max\; A x + \sum_t w_t (\beta v_t - \gamma u_t), \qquad v_t + u_t = a_t x, \qquad \sum_i r_{i,t} \ge (1 - a_t)\, x, \qquad p_{i,t} + \sum_k r_{i,k,t} \le \overline p_{i,t} P_i, \qquad \sum_k v_{i,k,t} \le p_{i,t}, \qquad \sum_k L_k r_{i,k,t} / \eta_i \le e_{i,t} $$

```
income = A*x + sum w*(b*v - g*u);  v + u = a*x;  sum_i r >= (1 - a)*x while it can be called;  p + sum_k r <= pmax*P;  sum_k v <= p;  sum_k L*r/eta <= e
```

$A$: payment for 1 MW over the run; $\beta$, $\gamma$: `delivered_price`, `penalty`; $p$, $P$: output and size of equipment $i$; $e$: energy in its store [MWh]; $L$: `call_hours` [h]. The sums over $k$ keep 1 MW from being sold twice.
$v$ leaves the site at the meter, so it lowers neither what is bought nor the demand.

**The price at which an offer that is not taken would be.** One MW of it is worth, at a price changed by $d$ [currency/MWh]:

$$ d^* = \max_{Y} \frac{\sum_{t \le Y} w_t g_t m_t - (\theta G - Y)^+ \bar P - n f}{\max(Y, \theta G)}, \qquad m_t = \max(\lambda_t - P_t - c,\; \epsilon \pi_t - P_t) $$

```
d = max over Y of ( sum of w*g*m over the best hours up to Y - max(theta*G - Y, 0)*Pm - n*f ) / max(Y, theta*G)
```

$\lambda$: marginal price at the meter in this run; $G$: energy of 1 MW of the profile [MWh]; $Y$: energy taken, the best hours first. The stated price is today's price (or margin, or premium) plus $d^*$.
It holds for the first MW: a larger size changes $\lambda$. With whole numbers there is no $\lambda$, and the field is empty with the reason.

**Several years.** Each investment period $p$ is one modelled year, and the run minimises

$$ C = \sum_p \omega_p\, C_p, \qquad U = \sum_p Y_p\, C_p, \qquad P_{k,p} = P_k\, (1 + \rho_k)^{y_p - b_k} $$

```
C = sum of omega[p]*C[p];   U = sum of Y[p]*C[p];   price in the year p = P*(1 + rho)^(y[p] - b)
```

$C_p$: cost of the year $p$ as above, with equipment [currency]; $\omega_p$: objective weight of the period, typed or $\sum_{j=0}^{Y_p-1} v^{\,y_p - y_1 + j}$ with $v = 1/(1+r)$ and $r$ the social discount rate
(ASCII: `omega = sum over j of v^(y[p] - y[1] + j)`); $Y_p$: years it stands for; $U$: the same undiscounted; $\rho_k$: `indexation` or `change`; $b_k$: `price_year`.

An offer is there once for each start year $s$, in force in $A_s = \{p : s \le y_p < s + n\}$ with $n$ its `term_years`, and is signed once. PyPSA charges one capital cost in each of these years, so costs by MW that differ by year are levelled:

$$ \sum_s z_{k,s} \le 1, \qquad \kappa_s = \frac{\sum_{p \in A_s} \omega_p\, \kappa_{s,p}}{\sum_{p \in A_s} \omega_p} $$

```
sum over s of z <= 1;   kappa = sum over A of omega*kappa[p] / sum over A of omega
```

$\kappa_{s,p}$: fixed cost and settlement of 1 MW in the year $p$ [currency/MW]. Dual values by hour are divided by $w_t\, \omega_p$, so $\lambda$ is a price of its year. The price at which an offer would be taken is then the change $d$ of the price of $b_k$ with

$$ \sum_{p \in A} \omega_p \max_{Y} \big( v_p(Y) - d\, f_p \max(Y, \theta G_p) \big) = 0 $$

```
sum over A of omega[p] * max over Y of ( v[p](Y) - d*f[p]*max(Y, theta*G[p]) ) = 0
```

with $v_p$ the numerator of the formula above and $f_p = (1 + \rho)^{y_p - b}$. The sum is convex, piecewise linear and falls with $d$; Newton from the lowest yearly value finds the root in finite steps.

Checked by hand (`test_procurement_years.py`, $r$ = 5 %, three periods of 5 years): 10 MW at 40 with a term of 10 years, then a tariff of 50: the years cost 400, 400 and 500 a modelled hour and the total is $\sum \omega_p C_p$. A peak of
10 MW in December 2030 sets 8 MW in January 2031 with a share of 0.8.

**The least size.** Where a size costs nothing, every size up to its most gives the same $C^*$. A second solve takes

$$ \min \sum_{j \in F} a_j x_j \quad \text{s.t. the same problem}, \; C \le C^* (1 + 10^{-9}) $$

```
min sum of a[j]*x[j] over the free sizes F,  cost <= C*(1 + 1e-9)
```

$F$: offers without fixed cost, take-or-pay that is paid, settlement or resale that pays; equipment without investment cost; programs without a payment for readiness. $a_j$: modelled years in which an offer is in force, else 1. Other choices with yes or no stay as they were, and prices by
hour are those of the first solve. So 6 MW offered and 5 needed are reported as 5, with "up to 6 MW costs the same".

**Risk.** The plan is solved for the prices that are entered. The same problem is then solved again for each level of risk, with the cost of every scenario as a row of it, so least sizes, lots, groups, contracts in force, targets and
take-or-pay hold in every mix. Own equipment keeps its size and its operation in all scenarios. The price of scenario $s$:

$$ \pi_{s,t} = a_s\, \pi_{\tau_s(t)} + b_s, \qquad a_s = e^{\sigma z_s - \sigma^2/2}, \quad \sigma^2 = \ln(1 + v^2), \quad z_s \sim N(0, 1) $$

```
pi[s,t] = a[s]*pi[tau[s,t]] + b[s];  a = exp(sig*z - sig^2/2), sig^2 = ln(1 + v^2): mean 1, standard deviation v
```

Cost of a scenario and the mix for a weight $\lambda$ of risk (Rockafellar and Uryasev, *Optimization of conditional value-at-risk*, Journal of Risk 2 (2000) 21-41):

$$ c_s = C + \sum_{j,t} \big(W_{s,t} P_j(\pi_{s,t}) - w_t P_j(\pi_t)\big)\, y_{j,t}, \qquad R = \zeta + \tfrac{1}{(1-\alpha) S} \sum_s u_s, \quad u_s \ge c_s - \zeta, \; u_s \ge 0 $$
$$ \min \; (1-\lambda)\, \tfrac{1}{S} \sum_s c_s + \lambda R \qquad \text{or} \qquad \min \tfrac{1}{S} \sum_s c_s \;\; \text{with } R \le B $$

```
c[s] = C + sum of (W[s,t]*P(pi[s,t]) - w[t]*P(pi[t]))*y[t];  R = zeta + sum(u)/((1 - alpha)*S);  u >= c - zeta
min (1 - lam)*mean(c) + lam*R,  or  min mean(c) with R <= B
```

| Symbol | Meaning | Unit | Column |
|---|---|---|---|
| $\tau_s(t)$ | place of the run that stands at $t$ in scenario $s$: whole blocks are drawn and keep the hour of the day | | `scenarios`, `seed`, `block_hours` |
| $v$, $b_s$ | spread of the level of the price, and what a stated scenario adds | , currency/MWh | `price_spread`, `price_adder` |
| $W_{s,t}$, $w_t$ | what 1 of money in the hour counts: in the plan hours times the weight of the year; in the scenario the same, or with `draws` = `all` the sum over the places where the day of $t$ is drawn | h | `draws` |
| $P_j$, $y_{j,t}$ | price of the energy of offer $j$ by its terms, energy taken | currency/MWh, MW | |
| $\alpha$, $\lambda$, $B$ | level of the CVaR, weight of risk, most CVaR | , , currency | `cvar_level`, `risk_weight`, `cvar_most` |
| $S$, $u_s$, $\zeta$ | scenarios, all equally likely; excess over and value at risk | , currency | |

Load and output that differ (`load_spread`, `volume_spread`, factors of stated scenarios) are balanced at the energy price of the tariff, and without one at the market price; under a tariff no more can be left out than is bought.
Several years count with their present value. Terms that a scenario cannot hold (tiers with a change of load or output, or with `draws` = `all`) are refused by name.

Checked by hand (`test_procurement_risk.py`): a market price of 50 that becomes 30, 40, 50 or 80. 1 MW fixed costs the same in all four, 1 MW of index has all of the spread, a cap of 45 cuts only the two dear ones. With $\alpha$ = 0.75 a MW of index
costs $50 + 30\lambda$ and a fixed one 60, so the mix changes at $\lambda = 1/3$. The mixes of the former hedging function are the same to the cent ([plan](./plan-procurement.md#65-step-5-as-built)).

*A buyer that changes the price* (`grid.py`, `loop.py`; [plan](./plan-procurement.md#66-step-6-as-built)). Grid model and site are solved in turns by a loop of Flow. Pass $k$:

$$ \pi^k = P(L^k), \qquad A^k = D(\pi^k) - O^k, \qquad L^{k+1} = L^k + \theta\,(A^k - L^k), \qquad L^1 = \text{present load} $$

$$ d(a,b) = \frac{\max_t |a_t - b_t|}{\max_t \max(|a_t|, |b_t|)}, \qquad c^k = \max_{\text{sites}} \max\big( d(A^k, L^k),\; d(\pi^k, \pi^{k-1}) \big) $$

ASCII: `price = P(load); answer = draw(price) - outside; next load = load + theta*(answer - load)`; `c = max over the sites of the change of price and of the gap between answer and load`, each the largest difference over the largest size.

| Symbol | Meaning | Unit | Input |
|---|---|---|---|
| $L$, $A$ | load that stands for the site in the grid run; its answer | MW | |
| $\pi$ | price at the bus of the site: dual value of its balance | currency/MWh | |
| $D$ | power through the meter: tariff and delivered offers, less export and programs | MW | |
| $O$ | energy of offers from outside the grid model | MW | `in_grid` = `no` |
| $\theta$ | damping, above 0 to 1 | - | `damping`, blank = 1 |
| $c$ | what is compared with the tolerance, from pass 2 on | - | `tolerance`, `maxIterations` |

The loop has settled when $c^k$ is within the tolerance. $d(A^k, L^k)$ holds the answer against the load of the same pass, so a small $\theta$ does not make $c$ small. The end point is a fixed point: each side answers the last answer of the other. That is a plan of a
buyer who takes the price as given; a buyer who counts on lowering the price could do better, and another start can end elsewhere.

**Not in it.** The effect of the purchase on the market price within one run (the loop above is for that), and what a peak near the end of the run raises in the months after it. The run knows every hour before it comes, so a battery lowers the peak by more than in operation. The
result says so.

Checked by hand (one day, one bus; `test_solar_battery_two_offers_and_a_tariff`): an offer of 3 MW at 45 in force, one at 80 to choose, a tariff of 30 at night and 70 by day, solar and a battery. The offer at 80 is
not taken and would be at 70; the bill equals the sum by line. Demand charge, tiers, levies and groups: `test_procurement_tariff.py`. Targets: `test_procurement_target.py`. Heat and gas (10 MW of gas at 40, boiler 0.9, heat pump of COP 3, power at 50: it pays below 83.33 an hour for 1 MW): `test_procurement_heat.py`. Programs: `test_procurement_programs.py`.

## Day-ahead and real time

Code: `backend/run/engine/day_ahead.py`, settings in `backend/run/engine/day_ahead_config.py`, results in `backend/market/market/day_ahead/results.py`. Run option: `dayAheadConfig`, off to
start: a rolling run is then the one of before. Tests: `backend/tests/market/market/test_day_ahead.py`, and `backend/tests/market/market/test_day_ahead_together.py` for the features that carry something
from window to window.

Every rolling window is one day-ahead decision. It is solved with the forecast of load, wind and solar. That fixes the on/off state of the slow units for the rows the window
commits. These rows are then solved again in short intervals with the actual values. The storage levels and unit states that real time leaves are the start of the next window.
The results of the run are those of real time.

| Symbol | Meaning | Unit | Setting |
|---|---|---|---|
| $[s, c)$, $[s, e)$ | rows a window commits, rows it solves | rows | `rollingConfig` |
| $k$, $h$ | interval of real time, end of its look-ahead | rows, row | `intervalHours`, `lookaheadHours` |
| $m$ | rows after the interval whose actual values are known | rows | `knownHours` |
| $D_{i,t}$, $a_{g,t}$ | load, available share of capacity; a hat is the forecast | MW, per unit | |
| $u_{g,t}$, $S$ | on/off state, the slow units | 0/1 | `slowMinUpHours`, column `day_ahead_slow` |
| $p$, $r_{g,t}$, $R_t$ | output, reserve held, requirement | MW | `reserveConfig` |
| $\sigma$ | share of the requirement still held in the interval that is settled | per unit | `reserveHeldPct` |
| $\varsigma$, $\rho$, $\kappa$ | standard deviation of the error, its persistence per hour, correlation between assets | per unit | `...ErrorPct`, `errorPersistence`, `errorCorrelation` |
| $w_t$ | length of a row | h | |
| $C$ | cost of a window: energy, starts, carbon, load shedding, reserve | currency | |
| $\lambda$, $\pi$ | energy price, reserve price | currency/MWh, currency per MW and h | |

**Day-ahead.** The problem of a rolling window with $\hat D$ and $\hat a$. It gives $\hat u$, $\hat p$, $\hat r$, $\hat\lambda$, $\hat\pi$.

**Real time**, for $\tau = s, s+k, \dots < c$, over $[\tau, h)$ and keeping $[\tau, \tau+k)$:

$$ \min C(u,p,r) \quad \text{with} \quad u_{g,t} = \hat u_{g,t}\ (g \in S,\ t < c), \qquad (D_t, a_t) = \begin{cases} \text{actual} & t < \tau+k+m \\ \text{forecast} & \text{else} \end{cases},
   \qquad \sum_g r_{g,t} \ge \begin{cases} \sigma R_t & t < \tau+k \\ R_t & \text{else} \end{cases} $$

ASCII: `u[g,t] = u^[g,t] for slow g and t < c; actual values for t < tau+k+m, else the forecast; sum_g r[g,t] >= sigma*R[t] in the interval, R[t] after it`

- Without `lookaheadHours`, $h = e$. With a number, storage follows its day-ahead level by the rule for chain plans ([optimisation-chain.md](./optimisation-chain.md) §1.6), priced at the
  day-ahead value of a stored MWh, with the band `storageBandPct`. A storage that follows a plan of a chain keeps that plan.
- When no solution keeps $\hat u$, the interval is solved without that condition. The units that left their state are free for the rest of the window and are listed in `dayAhead.released`.
- A limit that a rolling run spreads by hours gives real time what is left of the window's share (next part).
- Demand that flexible demand can move or cut follows the load a solve knows (part after that).
- Outages of a sample (`outages`): `known` puts them into both stages. With `surprise`, a solve knows only those that began before the end of its known rows, with their end.
- A problem with on/off decisions is solved once more with them fixed, for its prices (`pricing`).

**Limits.** A limit over the run or a period gives each window a share $B_{[s,e)}$. All real-time solves of the window use this one share (`backend/run/engine/rolling.py`, `Share`):

$$ B_{[s,e)} = (B - U_s)\,\frac{H_{[s,e)}}{H_{[s,T)}}, \qquad \sum_{t \in [\tau,h)} w_t\,a\,p_t \;\le\; B_{[s,e)} - \sum_{t \in [s,\tau)} w_t\,a\,p_t - \sum_{t \in [h,e)} w_t\,a\,\hat p_t $$

ASCII: `share = (B - used before s) * hours[s,e) / hours[s,T); use in the solve <= share - use of real time in [s,tau) - use the plan still has in [h,e)`

$B$: the limit (MWh, MWh of fuel or t), $U_s$: used before the window by real time, $H$: hours of the period inside the rows (h), $T$: end of the period, $a$: use per MWh. The last sum is
empty without `lookaheadHours`. The rule holds for period budgets, emission limits, annual limits, custom and typed constraints, fuel contracts (maximum and take-or-pay), totals and calls
of flexible demand, monthly RFNBO matching and co-firing over the run. Earlier each interval got a new share, so a limit could be left unused, kept hour by hour, or passed.

After a wrong forecast it can be too late to keep a limit: hydrogen was made for wind that did not come. The interval then has no solution, and it is solved again with
$\sum w_t\,a\,p_t - s \le B$ (for a minimum $+s \ge B$) and $s$ priced at $VOLL/a_{max}$, so the limit is missed by as little as possible (`rolling.py`, `missed`). The run notes and
`dayAhead.missedLimits` say which limit and by how much. A period budget gets the amount back: $U$ is what was really used, and later windows share all that is left. Without load shedding in the
run there is no such price, and the run stops there. A limit that already has no solution with the forecast stops the run too, as in a rolling run.

**Flexible demand.** Its limits depend on the load, so they are built for both loads and every solve takes each row from the version it knows (`flex_forecast.py`):

$$ x_t = \begin{cases} x_t(D) & t < \tau+k+m \\ x_t(\hat D) & \text{else} \end{cases} \qquad x \in \{\underline p,\ \overline p,\ \text{levels},\ \text{call sizes},\ \text{ramps}\} $$

ASCII: `x[t] = x[t](actual load) for t < tau+k+m, else x[t](forecast load)`

Work done, energy, calls, running calls, rests and buffer levels are read from the rows before $\tau$, which hold what real time did. A buffer that was filled or emptied for the forecast can
leave a `shift` without a schedule. With load shedding in the run, demand that the draw cannot cover is then lost, and the draw may fall below its lower limit by $s_t$, both at $VOLL$:
$g_t + s_t \ge \underline p_t$. The run notes say by how many MWh. Without load shedding the run stops there. With `flexDemandFixed`, the day-ahead schedule is the one of the forecast load.

**Forecast.** A column of the sheet `RAGNAROK_ForecastLoad` (MW) or `RAGNAROK_ForecastAvailability` (share of capacity) is used as it is. All others come from

$$ \hat D_{i,t} = \max\big(0,\ D_{i,t}(1+\varsigma z_{i,t})\big), \qquad z_{i,t} = \sqrt{\kappa}\,x_t + \sqrt{1-\kappa}\,y_{i,t}, \qquad x_t = \rho^{w_t}x_{t-1} + \sqrt{1-\rho^{2w_t}}\,\xi_t $$

ASCII: `D^ = max(0, D*(1 + s*z)); z = sqrt(kappa)*x + sqrt(1-kappa)*y; x[t] = rho^w x[t-1] + sqrt(1-rho^(2w)) * noise`

$y_i$ follows the same rule with its own noise, $\xi$ is standard normal. Wind and solar are the same for $\hat a$, kept between 0 and the larger of 1 and the highest actual share. The numbers
depend on `seed` and the name of the asset only. Each hour has one forecast; it is not renewed during the day. Hydro inflow has no error.

**Settlement.** An asset that puts $p$ into bus $b$ (load and charging are negative) gets

$$ \sum_t w_t\big(\hat\lambda_{b,t}\hat p_t + \lambda_{b,t}(p_t - \hat p_t)\big) + \sum_t w_t \hat\pi_t \hat r_t $$

ASCII: `sum w*(price_DA * p_DA + price_RT * (p - p_DA)) + sum w * reserve price_DA * reserve_DA`

$\hat r$ includes reserve held by flexible demand. The cost of both stages includes what fuel contracts cost beyond the market price, take-or-pay payments and the cost of moving demand.

A link sums the first part over its buses. The payments of all assets at one bus add up to 0 apart from the reserve.

**What the result can be compared with.**

- *Perfect forecast = the rolling run.* With forecast = actual, $h = e$, $\sigma = 1$ and no surprise outages, the rest of an optimal plan is optimal for the rest of the window, so the cost
  equals that of the rolling run, up to the solver gap and equally good solutions. Two exceptions: a terminal storage target acts in every window that reaches the end of the run (the rolling
  run sets it in the first of them), and equally good solutions of one window can leave a different start for the next.
- *Errors cost the same or more* when one window covers the run, $h = e$ and the same reserve is held: real time is then one of the solutions the solve with full knowledge could choose. With several
  windows this holds only against one solve of the whole run. A rolling run is itself short-sighted, so an error can be cheaper by chance.
- *With `lookaheadHours`* the schedules can differ even with a perfect forecast: storage and buffers follow a level and a value of energy, not the whole plan. Limits are used the same.
- With $\sigma < 1$ the reserve requirement is lower than in the rolling run, so the cost can be lower too.

Checked by hand: 6 h, load 60 MW, forecast 20 MW. Coal: 100 MW, at least 40 MW when on, 10/MWh, 1,000 per start, slow. Gas: 100 MW, 50/MWh. Day-ahead leaves coal off, so gas serves the
load: $6 \cdot 60 \cdot 50 = 18{,}000$. With the load known, coal runs: $1{,}000 + 6 \cdot 60 \cdot 10 = 4{,}600$. With forecast 60 and load 20 MW, coal at 40 MW fits no solution. It is
switched off and gas gives $6 \cdot 20 \cdot 50 = 6{,}000$.

## Discounting, annuity, rate of return and WACC

`backend/app/discounting`. Tests against analytical solutions: `backend/tests/app/test_discounting.py`. These formulas stand here once. The modules build their own cash flows and refer to this section.

**Discount factor and present value.** A flow $F_k$ at the time $t_k$, in years from the day of the value; $t_k < 0$ is before that day, and $t_k$ need not be whole:

$$ v_t = (1+r)^{-t}, \qquad PV = \sum_k F_k\,(1+r)^{-t_k} $$

ASCII: `v[t] = (1+r)^-t; PV = sum over k of F[k]*(1+r)^-t[k]`

With the investment among the flows, $PV$ is the net present value (NPV).

**Capital recovery factor** (annuity), and the worth of 1 at the end of each of $n$ years:

$$ c(r,n) = \frac{r}{1-(1+r)^{-n}}, \quad c(0,n) = \frac1n, \quad c(r,\infty) = \max(r,0), \qquad a(r,n) = \sum_{t=1}^{n}(1+r)^{-t} = \frac{1}{c(r,n)} \ \text{ for whole } n $$

ASCII: `c = r/(1 - (1+r)^-n); c = 1/n where r = 0; c = max(r,0) where n is infinite; a = sum_{t=1..n} (1+r)^-t = 1/c for whole n`

It is the formula of `pypsa.costs.annuity`, with which PyPSA prices `overnight_cost` in the solve. A test holds the two together.

**Level loan.** Payment $S$, interest $J_t$ and balance $D_t$ over the term $n$:

$$ S = c(r,n)\,D_0, \qquad J_t = r\,D_{t-1}, \qquad D_t = D_{t-1} - (S - J_t), \qquad D_n = 0 $$

ASCII: `S = c*D[0]; J[t] = r*D[t-1]; D[t] = D[t-1] - (S - J[t]); D[n] = 0`

**Rate of return** (IRR), by bisection between two stated ends, and **payback** $T$:

$$ r^*:\ \sum_k F_k (1+r^*)^{-t_k} = 0, \quad r^* \in [r_{lo}, r_{hi}], \qquad C_t = \sum_{s \le t} F_s (1+r)^{-s}, \quad T = \tau - 1 + \frac{-C_{\tau-1}}{C_\tau - C_{\tau-1}}, \quad \tau = \min\{t \ge 1: C_t \ge 0\} $$

ASCII: `PV(r*) = 0 with r_lo <= r* <= r_hi; C[t] = sum_{s<=t} F[s]*(1+r)^-s; T = tau - 1 + (-C[tau-1])/(C[tau] - C[tau-1]), tau = first t >= 1 with C[t] >= 0`

A project that costs first and earns after has one rate. Flows that change sign several times can have several or none; the answer then depends on the range. There is no answer where the present value has the same sign at both ends.

**Weighted average cost of capital:**

$$ w = d\,r_d\,(1-\theta) + (1-d)\,r_e $$

ASCII: `w = d*r_d*(1 - tax) + (1 - d)*r_e`

| Symbol | Meaning | Unit |
|---|---|---|
| $F$, $PV$, $C$ | flow, present value, value so far | currency |
| $r$, $r^*$, $r_d$, $r_e$, $w$ | rate, rate of return, rate of the debt, return of equity, WACC | 1/yr |
| $r_{lo}$, $r_{hi}$ | ends of the search | 1/yr |
| $t$, $n$, $T$ | time, years of payment, payback | yr |
| $v$ | discount factor | - |
| $c$, $a$ | capital recovery factor, annuity factor | 1/yr, yr |
| $D$, $S$, $J$ | balance of the loan (currency), payment, interest | currency/yr |
| $d$, $\theta$ | share of debt, tax rate | - |

Real flows need a real rate and nominal flows a nominal one. What each user of these formulas states:

| Used by | Time 0 | Investment at | Yearly flows at | Range of the IRR | Tax in the WACC |
|---|---|---|---|---|---|
| Company finance, battery business case (`analysis/company`) | the investment | 0 | 1, 2, ... | -90 % to 1000 %, raised tenfold at a time to $10^9$ | - |
| Physical risk (`results/analysis/climate_risk/finance.py`) | the investment | 0 | 1, 2, ... | -95 % to 100 % | none |
| Carbon cost (`results/analysis/climate_risk/transition.py`) | first year of the price path | - | 0, 1, 2, ... | - | - |
| Candidate project (`market/companies/project_finance`) | start-up day | middle of each building year | 1, 2, ... | -50 % to 100 %, doubled up to $2^{19}$; own search | the tax rate, in `wacc_first_year` only |
| Grid (`market/market/companies/project_finance/grid.py`) | first day of operation | end of each building year | 1, 2, ... | - | - |
| Optimisation baselines (`structure/stages/market_baseline`) | first solved year | - | 0, 1, 2, ... | - | - |

The WACC of a candidate project is found by Brent's method in `cashflow.py`: where the flows have several rates, it can return another of them than the bisection. Company finance and physical risk end the search for the IRR once the present value is within $10^{-6}$ currency of 0. The cost-benefit figures of physical risk are discounted by CLIMADA in its own environment, not here.

## Finance of a candidate project (market simulation)

`backend/market/market/companies/project_finance`. The needed price of a project, its cost of capital, its loan and what a policy does to them. All amounts are per MW. The basic formulas are in
[Discounting, annuity, rate of return and WACC](#discounting-annuity-rate-of-return-and-wacc). Tables:
[market-exchange.md](market-exchange.md).

**Time and money.** Time 0 is the first day of the start-up year $Y$. Operating year $t = 1..L$ is paid on its last day. With $B$ building years, equal parts of the
investment are paid at $\tau = -(B-\tfrac12), \dots, -\tfrac12$; without them all is paid at 0. Real terms: $i = 0$. Nominal terms: costs are in money of 1 January of `money_year` $m$, and

$$ x(t) = (1+i)^{Y-m+t}, \qquad p_t = p\,(1+i)^t $$

ASCII: `x(t) = (1+i)^(Y-m+t); price in year t = p * (1+i)^t`

$i$: inflation (1/yr), $p$: price in money of time 0 (currency/MWh). A contract price is a fixed amount in nominal terms. Real and nominal rows are never mixed: the calculation stops.

**Cash flow.**

$$ R_t = p_t E + C_t, \quad O_t = x(t)(F + vE), \quad T_t = \theta\,[R_t - O_t - W_t - J_t]^{*}, \quad CFADS_t = R_t - O_t - T_t $$

ASCII: `R = p*E + C; O = x*(F + v*E); T = tax*(R - O - W - J); CFADS = R - O - T`

$E$: energy that is paid for (MWh/MW/yr), $C$: capacity contracts (currency/MW/yr), $F$: fixed cost (currency/MW/yr), $v$: variable cost, with $co2 \cdot$ carbon price where a policy has one
(currency/MWh). A policy with a floor, a paid share or free allowances gives a cost of carbon for each year instead (see [Carbon price with a floor and free allowances](#carbon-price-with-a-floor-and-free-allowances-market-simulation)). $\theta$: tax rate, $W$: straight-line depreciation of the net investment and the interest during building (currency/MW/yr), $J$: interest (currency/MW/yr). $[\cdot]^*$ treats losses as
`tax_losses` says: carried on, refunded, or lost.

Energy of a site: $E = 8760\,\bar a\,\sigma\,(1 - \kappa(1-c))$ with $\bar a$ the mean availability, $\sigma$ the share sold (1, or the hours with a price of at least $v$), $\kappa$ the share the grid holds
back and $c = 1$ where `constrained_off` is `lost_margin`, else 0. A curtailed MWh with $c = 1$ earns $p - v$, the same as one that is sold.

**Which row of a policy holds.** Of the rows of the policy set $\pi$ that are switched on (`active` blank or yes), each instrument $k$ takes one for a subject $j$ in year $y$. A subject is a candidate project with the actor who would build it, or a plant that stands with its owner:

$$ r_k(j,y) = \arg\min_{r \in \pi_k(j,y)} \big(n(r), g(r)\big), \qquad \pi_k(j,y) = \{r \in \pi_k:\ from_r \le y \le to_r,\ target_r \ni j,\ bus_j \in region_r,\ j \notin leave\_out_r\} $$

ASCII: `row = the smallest (n, g) among the rows that are on, hold in year y, name j or its kind, have its bus in their region, and do not leave it out`

$n$: 1 plant, 2 project, 3 actor, 4 type, 5 carrier, 6 `all`. $g$: 0 for a row with a region, 1 for one without (blank = every bus). The target decides first, the region only between rows with the same target; one region is not narrower than two.
Two rows with the same $(n, g)$ stop the calculation. A blank `from_year` or `to_year` is no bound. $y$ is the year of the decision for a project, and the year of operation for a plant; a contract goes by `decided_year` where the plant has one.
Where the set says that a policy is not mandatory, its row holds only for a project that was given it (`state_awards`), and for a plant without an award only if the policy is automatic.
The one implementation is `exchange/policy_reach.py`. The finance, the carbon price of the daily market, the contracts of the ledger and the baselines use it, and the card *Policies* and `list_policy_sets` show it.

The parts of a block (policy loan, guarantee, foreign capital, certificates) are taken one by one in this way, and the block must then be whole; what a guarantee needs depends on `loan_terms`. A row that is off counts as if it were not there, with one
exception: a contract named by any `long_contract` row, on or off, is in force only under a policy with such a row that is on, and is then settled for the plants whose row names it. A project no row reaches is worked out as without a policy.

**Loan.** With net investment $I = $ capex + connection − public connection cost $C_{pub}$ − subsidy and parts $k$ (market loan, policy loan) with share $s_k$, rate $r_k$, tenor $N_k$:

$$ g_k = \tfrac1B\sum_\tau (1+r_k)^{-\tau}, \qquad D_0 = \min\Big(\delta I \sum_k s_k g_k,\ \sum_k\sum_{t \le N_k} \frac{S^{max}_{k,t}}{(1+r_k)^t}\Big), \qquad
\sum_k S^{max}_{k,t} \le \max(CFADS^{P}_t, 0)\Big(\frac{q_t}{d_c} + \frac{1-q_t}{d}\Big) $$

ASCII: `g = mean((1+r)^-tau); D0 = min(delta*I*sum(s*g), PV of S_max); sum S_max <= CFADS_P*(q/d_c + (1-q)/d)`

$\delta$: most debt share, $g$: growth of the drawn loan by interest during building, $CFADS^P$: with $E$ times `debt_energy` (P90), $d$, $d_c$: DSCR without and with a contract, $q_t$: share of the
energy under a contract. In nominal terms $I$ is each part in money of its day. The service is $S_{k,t} = S^{max}_{k,t}\,D_0/D^{max}$, so every year keeps its DSCR; with a level CFADS this is an annuity.
Two loans share the capacity in a fixed proportion while both run, and the longer one has all of it afterwards; the proportion gives each its share $s_k g_k$ of $D_0$. Interest changes tax, tax changes CFADS, and CFADS changes the
loan, so this is repeated until the interest stands still.

$$ r_{mkt} = base + s + f - support, \qquad r_{market} = (1-h)\,r_{mkt} + h\,(r_f + c_h) $$

ASCII: `r_mkt = base + s + f - support; r_market = (1-h)*r_mkt + h*(r_f + c_h)`

$s$: spread, $f$: guarantee fee, a rate on all of the domestic market loan and not on its guaranteed part, $h$: foreign share of the market loan, $r_f$: rate abroad, $c_h$: cost of hedging (rates in 1/yr).
Support, fee and guarantee belong to the domestic part. With `loan_terms = stated` (or blank), $s = \bar q\,s_c + (1-\bar q)\,s_u$ of the stated spreads, $\bar q$ the mean of $q_t$ over the tenor. The loan
rows for the ledger hold one loan at the blended rate, paid to `lender`; fee and foreign lender are not split there.

**Loan terms from risk** (`loan_terms = from_risk`, `risk.py`). Yearly output $Q = E(1 + c_Q\,x)$ and market price $P(1 + c_P\,y)$ with $x, y$ of mean 0, standard deviation 1 and correlation $\varrho$. A contract
fixes the price of the share $q_t$ of what is produced. To first order in $x, y$:

$$ \sigma_t^2 = a_t^2c_Q^2 + b_t^2c_P^2 + 2\varrho\,a_tb_t\,c_Qc_P, \quad a_t = E(p_t - v_t), \quad b_t = E(1-q_t)P_t, \quad cv_t = \eta\,\sigma_t/CFADS_t $$

ASCII: `sigma^2 = (a*cQ)^2 + (b*cP)^2 + 2*rho*a*b*cQ*cP; a = E*(p-v); b = E*(1-q)*P; cv = eta*sigma/CFADS`

$c_Q, c_P$: standard deviation / mean of a year's output and of its mean market price, certificates included (-), $p_t$: mean price of all energy, contracts included, $P_t$: market price, $v_t$: variable cost
(currency/MWh). At the needed price $p_t = P_t$. $\eta = 1-\theta$ where losses are refunded; else 1: the tax of the year is taken as expected, which puts $cv$ too high by at most $1/(1-\theta)$. The dropped term is
$E^2(1-q)^2P^2c_Q^2c_P^2(1+\varrho^2)$ in the variance, and the mean is not moved by $\varrho$. Costs are certain. Fixed cost and certain income are in $CFADS$ and not in $\sigma$, so fixed cost makes $cv$ larger than the volatility of revenue.

With `volatility = stated` the user gives $cv$ of CFADS without a contract, $u$, and with all energy under one, $o \le u$. The first has the risk of output and of price, the second only that of output, so

$$ u^2 = o^2 + z^2 + 2\varrho\,oz, \qquad cv_t^2 = o^2 + ((1-q_t)z)^2 + 2\varrho\,o(1-q_t)z $$

ASCII: `z = -rho*o + sqrt((rho*o)^2 + u^2 - o^2); cv^2 = o^2 + ((1-q)*z)^2 + 2*rho*o*(1-q)*z`

It assumes the same mean CFADS with and without the contract. With $\varrho = 0$, $cv^2 = o^2 + (1-q)^2(u^2-o^2)$.

$$ \chi_t = \Phi\Big(-\frac{1-1/DSCR_t}{cv_t}\Big), \quad PD = k\,\bar\chi, \quad s = (1-\phi)\,PD\cdot LGD + m, \quad DSCR^{req}_t = \frac{1}{1 + cv_t\,\Phi^{-1}(PD^*)} $$

ASCII: `chance = PHI(-(1-1/DSCR)/cv); PD = k*mean(chance); s = (1-phi)*PD*LGD + m; DSCR_req = 1/(1 + cv*PHI^-1(PD*))`

$\chi_t$: chance that CFADS is below the debt service of year $t$, with $DSCR_t$ the expected CFADS over the service the project really has, above the required one where the debt share binds; its mean runs over the years with
service. **It is no default probability**: $k$ (-) is the user's calibration, without a default. $\phi$: guaranteed share, $LGD$: loss share, $m$: margin of the lender (1/yr), $PD^*$: accepted chance (`accepted_shortfall`,
between 0 and 0.5). CFADS is taken as normal and each year by itself. The DSCR is stated (`dscr_rule = stated`; then `debt_energy` cuts the energy the loan is sized on) or follows from $PD^*$ (`from_shortfall`; then
the loan is sized on the expected CFADS, because $cv$ holds the risk of output already). Where $1 + cv\,\Phi^{-1}(PD^*) \le 0$ in a year of the loan no DSCR is enough: the calculation stops at the needed price, and at the expected prices such a year
carries no debt. With the same accepted chance, $\chi = PD^*$ wherever the DSCR binds, so the spread hardly moves and a contract acts mainly through more debt.

Spread, debt, tax, interest, DSCR and price depend on each other. $(s, 1/DSCR_t)$ is repeated from $s = m$ upwards, with a smaller step when it swings, until nothing moves by more than $10^{-11}$; after 500 tries it stops with a message. The
terms are found once at the needed price and once at the expected prices; the loan of a plant that is built has the second. Another solution with a dearer loan is not looked for.

**Needed price** $p^*$: the root of

$$ -\Big(1 - \frac{D}{I}\Big)\frac{I}{B}\sum_\tau (1+r_e)^{-\tau} + \sum_{t=1}^{L}\frac{CFADS_t - S_t}{(1+r_e)^t} = 0 $$

ASCII: `-(1 - D/I) * I * mean((1+r_e)^-tau) + sum((CFADS - S)/(1+r_e)^t) = 0`

$D$: money lent (currency/MW), $r_e$: required return of equity after tax (1/yr), an input. It is that of the finance row, or the one the policy of the run states for the project (`equity_return`); $r_e$ is the value in force wherever it appears in this chapter. Where a policy sets it, a part of the difference in $p^*$ and $w$ comes from that stated return; the comparison lists it with both values.

**Required return of equity from risk** (`equity_return_rule = from_risk`, `risk.py`; blank or `stated`: $r_e$ is `equity_return`). A policy may set it too, with `equity_risk_price`, and may state $r_f$ with `risk_free_rate`:

$$ r_e = r_f + \lambda\,v_E, \qquad v_{E,t} = \frac{\eta\,\sigma_t}{E_t} = cv_t\,\frac{CFADS_t}{E_t}, \qquad E_t = CFADS_t - S_t, \qquad v_E = \frac{1}{|Y|}\sum_{t\in Y} v_{E,t} $$

ASCII: `r_e = r_f + lambda*v_E; v_E,t = eta*sigma_t/E_t = cv_t*CFADS_t/E_t; E_t = CFADS_t - S_t; v_E = mean of v_E,t over the years Y`

$r_f$: risk-free rate the owners start from (1/yr), `risk_free_rate`, such as a long government bond yield in their currency. It is not the base rate of the loan (`base_rate`), and neither is read for the other: a policy that makes the
loan cheaper moves $r_e$ only through $S_t$ and so $v_E$. $\lambda$: price of one unit of risk (1/yr per unit of $v_E$), `equity_risk_price`. $v_E$: volatility of the equity cash flow (-). $\eta$, $\sigma_t$
(currency/MW/yr) and $cv_t$ (-): as for the loan, from the same `volatility` columns. $E_t$: what is left for equity (currency/MW/yr). Debt service is certain, so equity bears the whole $\sigma_t$, and more debt raises $v_E$. $Y$ by `equity_risk_years`:
`operating` all operating years, `first` the first one, `loan` the years 1 to the longest tenor.

At a given price the cash flow, the loan and so $v_E$ and $r_e$ do not depend on $r_e$. So the root for $p^*$ is searched once, with $r_e(p)$ worked out at each price that is tried; where the loan terms follow from risk too, this search is the one inside their repetition.
A price at which $E_t \le 0$ in a year of $Y$ is too low. The search widens 60 times and then takes 500 steps at most. If the equity is then not worth 0, it stops and names the project and the last price, $r_e$, $v_E$ and worth. If $E_t \le 0$ in a year of $Y$ at the price found, it
stops and names the project and the year. With $\lambda = 0$ the price is that of a stated $r_e = r_f$. The $r_e$ found at the needed price holds at the expected prices too.

**WACC is a result.** It is the discount rate $w$ at which the cash flow without loans, at $p^*$, is worth 0:

$$ -\frac{I}{B}\sum_\tau (1+w)^{-\tau} + \sum_t \frac{R_t - O_t - T^0_t}{(1+w)^t} = 0 $$

ASCII: `-I*mean((1+w)^-tau) + sum((R - O - T0)/(1+w)^t) = 0`

$T^0$: tax without interest. Before tax, $T^0 = 0$. The [usual formula](#discounting-annuity-rate-of-return-and-wacc) with the debt share $D/I$ is given beside it as `wacc_first_year`: it takes the debt share of the first day for the whole life, so an annuity at it does
not give $p^*$.

**Yearly cost for a capacity optimisation**, found backwards: $A = (p^* - v)\,E$, fixed cost included (currency/MW/yr). It gives $p^*$ exactly. `yearly_cost` holds the connection cost and `yearly_cost_without_connection` does not: use the second where
the connection is a variable of the optimisation.

**Expected price.** The market price of the start-up year by the outlook (without simulated days: [Price outlook without a daily market](#price-outlook-without-a-daily-market)), held (nominal: rising with $i$) over the life. With contracts, the one price with the same worth at $r_e$:

$$ \bar p = \frac{\sum_t (q_t P_t + (1-q_t)\,p_t)(1+r_e)^{-t}}{\sum_t (1+i)^t (1+r_e)^{-t}} $$

ASCII: `p_bar = sum((q*P + (1-q)*p)/(1+r_e)^t) / sum((1+i)^t/(1+r_e)^t)`

$P_t$: contract price (currency/MWh). With `rec_price` and `rec_weight` the market price of the energy without a contract is $P = SMP + w\,P^{REC}$, and the daily ledger pays the second part (Market ledger, Certificates). $SMP$ is from past `prices`, which hold no certificates, so they count once. Curtailed energy that earns its margin ($c = 1$) earns no certificates: then $w\,P^{REC}$ is multiplied by the share that is let out. This is one possible way to treat the RPS. The obligation as a quantity
is an open decision of the user and is not modelled. A contract price is taken as the whole income of its energy, certificates included. So a contract acts once on each side: its risk on the loan, in $p^*$; its price on the income, in $\bar p$. Comparing $\bar p$ with $p^*$ is exact without debt and tax; the exact test with them is
`equity_value_at_expected_price`, the worth of equity at the expected prices.

**Guarantee.** With guaranteed share $\gamma$ of the balance $b_{t-1}$, default rate $\pi$ (1/yr), loss share $\lambda$, price of risk $\rho$ (1/yr) and base rate $r_b$:

$$ G = \sum_t \frac{\pi\lambda\,\gamma b_{t-1}}{(1+r_b)^t}, \qquad G^{risk} = \sum_t \frac{(\pi\lambda + \rho)\,\gamma b_{t-1}}{(1+r_b)^t} $$

ASCII: `G = sum(pi*lambda*gamma*b[t-1]/(1+r_b)^t); G_risk = sum((pi*lambda + rho)*gamma*b[t-1]/(1+r_b)^t)`

Under `from_risk` $\pi = PD$ and $\lambda = LGD$ of above. These and the other sums of `public_money` are at the base rate, on the domestic part $(1-h)$ of the loan.

**Who pays** (`payers.py`), at the stated discount rate of the payer $\rho$ (`payer_discount_rate`), on the start-up day, for the loan at the needed price. With $V[x] = \sum_t x_t(1+\rho)^{-t}$ and $b_t$ the domestic balance:

$$ V[support\cdot b],\quad \sum_\tau \frac{L_\tau}{(1+\rho)^\tau} - V[S^{pol}],\quad V[(\phi\,PD\,LGD - f)\,b],\quad V[\rho_g\phi\,b],\quad V[(P^{strike} - SMP)\,Q],\quad V[w\,P^{REC}E(1-q)] $$

ASCII: `V[support*b]; sum L/(1+rho)^tau - V[S_pol]; V[(phi*PD*LGD - f)*b]; V[rho_g*phi*b]; V[(P_strike - SMP)*Q]; V[w*P_REC*E*(1-q)]`

In order: interest support, cheap policy loan ($L$ lent, $S^{pol}$ its service), guarantee less fee (mean loss), its price of risk $\rho_g$ (1/yr) on top, CfD, certificates. Subsidy and $C_{pub}$ are paid with the investment. Against a comparison
policy (`against`) with certificates, what was paid for them there is booked as avoided. Support and fee on the interest during building are counted on the start-up day, losses only from then on. Losses on the policy loan and taxes are left out.
Grid financing, tariffs and refunds are not project finance and are not here.

**Building.** A decided plant waits until the yearly limits of its carrier and its bus let it begin, first decided first; nobody behind a waiting plant in the same queue goes first. It comes online `lead_years` after it begins. Its loan is made
at that moment, sized at the expected prices, with every payment to the end; later rates and policies do not change it.

**Greatest total at a place** (`backend/market/market/companies/build_limits/total_limits.py`, rows of `RAGNAROK_SimBuildLimits` with `kind` `total`). A row $k$ names a carrier or `all`, a bus, regions or neither, a capacity and years. A plant of project $p$ that comes
online in $Y$ may begin only when its whole capacity fits in every year in which it would stand:

$$C_{k,y} = \sum_{i \in k:\ on_i \le y < off_i} P_i, \qquad R(p, Y) = \min_{k \ni p}\ \min_{y \ge Y,\ y \in k} \left( \bar C_k - C_{k,y} \right), \qquad P_p \le R(p, Y)$$

ASCII: `C[k,y] = sum of P[i] over the assets of k with on[i] <= y < off[i]`; `R(p,Y) = min over the rows k of p and the years y >= Y of k: Cmax[k] - C[k,y]`; begin when `P[p] <= R(p,Y)`

| Symbol | Meaning | Unit |
|---|---|---|
| $\bar C_k$, $C_{k,y}$ | the limit; what it counts in year $y$ | MW |
| $P_i$ | capacity: `mw` of `state_assets`, for a storage its output `p_nom` (not its MWh), for a link that makes power `p_nom` x `efficiency` | MW |
| $on_i$ | first year of operation: always for what stands, `online_year` for what is being built, the first year it can be online for what is decided and waits | yr |
| $off_i$ | the year it retires (`retire_year`); its place is free from that year on | yr |
| $R(p,Y)$ | room left; below 0 where more stands than the limit: nothing is torn down and nothing begins | MW |

A plant that retires by $Y$ leaves its place to the new one, though both are on the books while the new one is being built. A limit that is stated to fall later binds a new plant from now on. A decision that does not fit is never cut. It waits when
a known retirement or the end of the limit will make room, keeps its place from then on and holds up nobody behind it; otherwise it ends (`retired` without `online_year`, the reason in `note`, `not_begun_mw` to its owner). Decisions are taken in
the order of the queue. Lines, and links that make no power on an electric bus, are not counted.

Checked by hand (`backend/tests/app/test_market_total_limits.py`): 10 GW at a bus with 6 GW of solar leave 4 GW for wind, whose own limit is 5 GW; 80 MW that close in 2032 let 100 MW decided in 2030 with a lead of 2 years begin at once.

Checked by hand (`backend/tests/market/market/test_market_project_finance.py`): 1,000 per MW, 10 MWh/yr, 2 years, half lent for 1 year at 5 %, tax 20 % with refund, $r_e$ 10 %. $605 = 0.88R - 462 + 0.8R + 100$, so $R = 575.60$ and $p^* = 57.56$.
From risk: 1,000 per MW, 1 year, half lent, $r_e$ 10 %, base 3 %, $m$ 1 %, $k$ 0.5, $LGD$ 0.4 and $cv = 0.3974$. With $s = 3\,\%$ the service is $500 \cdot 1.06 = 530$ and $R = 550 + 530 = 1{,}080$, so $1 - 1/DSCR = 550/1{,}080 = 1.2816\,cv$,
$\chi = 0.1$, $PD = 0.05$ and $s = 0.05 \cdot 0.4 + 0.01 = 3\,\%$ again: $p^* = 108$ for 10 MWh.

**Formulas and references.** From the registry `project_finance/formulas.py`, which the (i) on the screen and the MCP tool `get_finance_formulas` read too. Written by `scripts/gen_finance_formulas_doc.py`.

<!-- finance-formulas:start -->

| Formula | Kind | References (what was seen, what it supports) |
|---|---|---|
| **Cash flow available for debt service** `CFADS = revenue - operating cost - tax` | definition | National Renewable Energy Laboratory (opened): Takes cash available for debt service as earnings before interest, depreciation, taxes and amortisation, less reserve funding. It leaves tax out; here tax is taken off.<br>Breaking Into Wall Street (opened): Defines CFADS as EBITDA less maintenance investment, change in working capital and cash taxes. |
| **Size of the loan** `D0 = min(share * investment, sum(CFADS / DSCR / (1 + r)^t))` | practice | Breaking Into Wall Street (opened): Gives the largest debt service of a period as CFADS / DSCR. It sizes the loan as the present value of CFADS over the loan life coverage ratio, and calls the two ways equal apart from advanced cases.<br>National Renewable Energy Laboratory (opened): Says that SAM sizes debt from cash available for debt service, the loan rate and a constant DSCR. The equation is a picture and was not read.<br>Yescombe, E. R. 2014 (record): Only the bibliographic record was confirmed; the text was not read. Listed for further reading, not as support. |
| **Needed price** `equity spent = sum((CFADS - debt service) / (1 + r_e)^t) at the price p*` | definition | Sánchez Canales, J.; Hirth, L. 2026 (opened): Solves for the support level at which debt service is just covered and expected dividends at the return of equity just pay the equity (equations 13 and 14, section 3.3). |
| **WACC as a result** `0 = -investment + sum((CFADS without interest) / (1 + w)^t) at the price p*` | definition | Steffen, B. 2020 (record): Only the bibliographic record was confirmed; the text was not read. Listed for further reading, not as support.<br>No reference found: No text was read that defines it this way. It is used because the debt share changes every year, so no single weighted average gives the needed price back. |
| **WACC by the usual formula** `WACC = D/I * r * (1 - tax) + (1 - D/I) * r_e` | practice | May, N.; Neuhoff, K. 2017 (opened): Writes the cost of capital as r_debt * d + r_equity * e, without tax (equation 3, page 12).<br>University of Delaware (opened): Names Modigliani and Miller (1963) for the point that interest lowers tax. Does not state this formula in its text.<br>Modigliani, F.; Miller, M. H. 1963 (record): Only the bibliographic record was confirmed; the text was not read. Listed for further reading, not as support.<br>Steffen, B. 2020 (record): Only the bibliographic record was confirmed; the text was not read. Listed for further reading, not as support. |
| **Volatility of CFADS from price and output** `cv = eta * sqrt((a*cQ)^2 + (b*cP)^2 + 2*rho*a*b*cQ*cP) / CFADS, a = E*(p - v), b = E*(1 - q)*P` | assumption | National Institute of Standards and Technology (opened): Gives the first-order rule for the variance of a function of several quantities, with their covariance. The use on CFADS is our own.<br>Sánchez Canales, J.; Hirth, L. 2026 (opened): Measures risk by standard deviation / mean, but of yearly revenue, not of CFADS (equation 11, section 3.2). |
| **Volatility of a part-covered project** `cv^2 = o^2 + ((1-q)*z)^2 + 2*rho*o*(1-q)*z, with u^2 = o^2 + z^2 + 2*rho*o*z` | assumption | National Institute of Standards and Technology (opened): Gives the first-order rule for the variance of a sum with covariance. The split into output and price is our own.<br>No reference found: No source was found for the mix. It assumes the same mean CFADS with and without the contract, and a contract that covers a share of what is produced. |
| **Chance of a shortfall in a year** `chance = PHI(-(1 - 1/DSCR) / cv)` | assumption | National Institute of Standards and Technology (opened): Defines the normal distribution function PHI. Says nothing about CFADS.<br>No reference found: No source was found for this formula. It follows from taking CFADS as normally distributed, each year by itself. Real cash flows have other tails, and bad years come together. |
| **Default rate** `PD = k * mean(chance)` | assumption | No reference found: No source was found for a value or for a factor of this form. k must be calibrated to observed defaults or spreads by the user, so there is no default value. |
| **Spread from risk** `spread = (1 - phi) * PD * LGD + margin` | assumption | Basel Committee on Banking Supervision 2005 (opened): Writes expected loss, as a share of the exposure, as PD * LGD (section 2, page 4). Says that banks treat it as a cost and cover it by pricing and provisions (page 2).<br>Basel Committee on Banking Supervision 2020 (opened): Sets expected loss as PD * LGD for exposures not in default (paragraph 35.3).<br>Merton, R. C. 1974 (record): Only the bibliographic record was confirmed; the text was not read. Listed for further reading, not as support.<br>No reference found: No source was read for the step from expected loss to a spread with one constant margin, nor for the factor 1 - phi. Both are simplifications. |
| **Stated spread** `spread = q * contract_spread + (1 - q) * spread` | assumption | May, N.; Neuhoff, K. 2017 (opened): Says that long contracts and steady revenue lower what lenders ask for (section 4.1). Gives no such mix.<br>No reference found: No source was found for a linear mix of the two spreads. |
| **Rate of the market loan** `r_mkt = base + spread + fee - support` | practice | Egli, F.; Steffen, B.; Schmidt, T. S. 2018 (record): Only the bibliographic record was confirmed; the text was not read. Listed for further reading, not as support.<br>Steffen, B. 2020 (record): Only the bibliographic record was confirmed; the text was not read. Listed for further reading, not as support.<br>No reference found: No text was read that writes the rate this way. Base rate plus margin is how loans are quoted; fee and support are defined here. |
| **Foreign capital** `r = (1 - h) * r_mkt + h * (foreign rate + hedging cost)` | practice | Farooquee, A. A.; Shrimali, G. 2015 (opened): Adds the yearly cost of hedging to a foreign loan and finds it nearly as dear as a domestic one in India (section 1, page 2). Gives no formula for a mix. |
| **DSCR from an accepted chance** `DSCR = 1 / (1 + cv * PHI^-1(PD*))` | assumption | Sánchez Canales, J.; Hirth, L. 2026 (opened): Names debt set so that the chance of missing a minimum DSCR stays below a threshold as a possible extension (page 18). Does not do it; its own rule is a DSCR of at least 1 in every year.<br>No reference found: No source was found for this formula. It is the shortfall formula solved for the DSCR and shares its assumptions. |
| **Terms that agree with each other** `(spread, DSCR) = f(price, debt, tax, interest) of the project with that spread and DSCR` | assumption | No reference found: This is a way of solving, not a finding. A second point with a dearer loan could exist and is not looked for. |
| **Return of equity from risk** `r_e = r_f + lambda * v_E, v_E,t = eta * sigma_t / E_t, E_t = CFADS_t - debt service` | assumption | No reference found: No source was read for it. The user chooses this way in place of a stated return and states lambda. |
| **Public connection cost** `I = capex + (connection - C_pub) - subsidy` | definition | No reference found: It is bookkeeping: who pays an amount. |
| **Income from certificates** `P = SMP + weight * REC` | practice | Kim, Y. 2015 (opened): States the revenue of renewable developers under the Korean RPS as REC price * multiplier + SMP (slide 7). |
| **Income from the obligation (RPS)** `P = SMP + weight * p_c` | assumption | No reference found: It takes the last price for all later years and all certificates as sold. Neither is a forecast. |
| **Price of a new PPA** `p = p_low + sigma * (p_high - p_low)` | assumption | No reference found: Where in the range two parties meet is a choice of the user. |
| **Carbon price in the variable cost** `v = variable cost + co2 * carbon price` | definition | No reference found: It is bookkeeping: a price times a quantity. |
| **Carbon price with a floor** `p = max(P, F); with a receiver of the floor: allowance price a = P, charge on top u = max(F - P, 0); without: a = max(P, F), u = 0` | definition | HM Revenue & Customs 2023 (opened): Describes a floor collected as a charge: the carbon price floor for power plants is made by taxing the fuels they burn (sections 1.1 and 2.1). Gives no formula with a market price.<br>No reference found: No text was read for the formula itself. It is the meaning of a floor. |
| **What a plant pays for carbon** `C = p * max(E - N, 0) - sold * a * max(N - E, 0); N = (1 - beta) * (b * Q + A), or (1 - beta) * E where no b and A are stated` | definition | European Commission (opened): Says that free allocation is worked out from benchmarks for each product and may change when production changes much. Its rule has more factors than this one, and it is about industry.<br>No reference found: No text was read for the share beta on top of a benchmark. It is bookkeeping with what the user states. |
| **Carbon in the offered cost** `c = p * r * (beta + s * (1 - beta)); with a benchmark or an amount: c = p * (r - (1 - beta) * b), or -sold * a * ((1 - beta) * b - r) below 0` | assumption | Fabra, N.; Reguant, M. 2013 (opened): Finds in its abstract that emissions costs are almost fully passed through to power prices. Only the abstract was read; it does not state this formula.<br>No reference found: No text was read for a share between full and paid. It is a rule the user states. |
| **Present value of who pays** `V = sum(x_t / (1 + rho)^t)` | definition | No reference found: It is the definition of present value. The rate is an input. |
| **Cost of a cheap loan** `C = sum(lent / (1 + rho)^tau) - sum(service / (1 + rho)^t)` | definition | No reference found: It is the present value of the loan's own payments. |
| **Guarantee, mean loss less fee** `C = sum((phi * PD * LGD - fee) * balance / (1 + rho)^t)` | practice | Basel Committee on Banking Supervision 2005 (opened): Writes expected loss, as a share of the exposure, as PD * LGD (section 2, page 4). The guarantee itself is not treated there.<br>Merton, R. C. 1977 (record): Only the bibliographic record was confirmed; the text was not read. Listed for further reading, not as support. |
| **Guarantee with a price of risk** `C_risk = C + sum(phi * price of risk * balance / (1 + rho)^t)` | assumption | Congressional Budget Office 2012 (record): Only the bibliographic record was confirmed; the text was not read. Listed for further reading, not as support.<br>Merton, R. C. 1977 (record): Only the bibliographic record was confirmed; the text was not read. Listed for further reading, not as support.<br>No reference found: No text was read that supports a constant yearly rate on the guaranteed balance. It keeps the mean loss and the risk apart. |
| **Contract for difference** `C = sum((P_strike - SMP) * Q / (1 + rho)^t)` | definition | Government of the United Kingdom 2014 (opened): Says that generators receive or pay the product of metered output and the difference between strike and reference price (page 2).<br>United Kingdom 2013 (opened): Describes payments in both directions between strike and reference price (paragraphs 12 and 13). |
| **Avoided certificates** `avoided = -sum(weight * REC * Q_market / (1 + rho)^t) of the comparison policy` | assumption | No reference found: It is our bookkeeping. It assumes that the certificates of the project would have been bought at the stated price and are not replaced by others. |
| **Tariff that follows cost** `a' = a + f * (share * T * w / sum(w * MWh) - s - a), k' = k + f * ((1 - share) * T * w / sum(w * MW) - k)` | assumption | Lazar, J. 2016 (opened): Divides the revenue requirement by sales to get rates (Figure 12-1), and calls the time between a change of cost and a change of rates regulatory lag (12.1.3). Its demand charge goes by the highest metered use of a billing period (Glossary).<br>No reference found: The stated share of the gap, and one year as the lag, are choices of this model. |
| **Deficit of the seller** `D = (1 + mu) * (sum(paid - received) + G) + E - R, E' = sum(D of the last n years / n)` | definition | No reference found: It is bookkeeping: cost less income. |
| **Refund** `x = (F + H) * b / sum(b), F = min(W, what is left of the incomes)` | definition | No reference found: It is a division of a stated sum. |
| **Yearly cost of a line** `A = (V_own + sum(V_i * crf(r_i, T_i) * a(rho, T_i))) / a(rho, L)` | assumption | HOMER Energy (opened): States that the factor turns a present value into equal yearly payments, and that 1000 at 7 % over 5 years is paid back with 243.90 a year. Its equation is a picture and was not read.<br>Lazar, J. 2016 (opened): Gives a utility's yearly need as rate base times rate of return plus operating expenses (Figure 8-1). There the need falls as the investment is written off; here it is level.<br>No reference found: Joining sources of different rates and terms into one level amount is worked out here, not taken from a text. |
| **Lines of a year in which the actors decide** `min sum(A * e) + sum_t(w * (sum(c * q) + V * u)), e >= plan, e <= most MW left` | assumption | No reference found: It is the problem of the optimisation baselines of this model with the lines as the only decisions. |
| **Debt limit** `debt + balance + drawn later + max(0, still to pay - loans to come - cash) <= limit` | definition | No reference found: It is a sum of what is owed. |

`opened`: the text was read. `record`: only the bibliographic record was confirmed.

- National Renewable Energy Laboratory. Debt and Equity. System Advisor Model (SAM) Help. <https://samrepo.nlr.gov/help/mtf_debt_and_equity.html> [opened]
- Breaking Into Wall Street. Debt Sculpting vs Debt Sizing in Project Finance: Full Tutorial. training site. <https://breakingintowallstreet.com/kb/project-finance/debt-sculpting-vs-debt-sizing/> [opened]
- Yescombe, E. R. (2014). Financial Structuring. Principles of Project Finance, 313-343, Elsevier. <https://doi.org/10.1016/b978-0-12-391058-5.00012-6> [record]
- Sánchez Canales, J.; Hirth, L. (2026). De-risking renewable energy investments: Assessing contract design and project finance using operational wind park data. arXiv preprint 2605.23400, version 1. <https://arxiv.org/abs/2605.23400> [opened]
- Steffen, B. (2020). Estimating the cost of capital for renewable energy projects. Energy Economics 88, 104783. <https://doi.org/10.1016/j.eneco.2020.104783> [record]
- May, N.; Neuhoff, K. (2017). Financing Power: Impacts of Energy Policies in Changing Regulatory Environments. DIW Discussion Paper 1684, DIW Berlin. A later version is in The Energy Journal 42(4), 131-152, 2021, 10.5547/01956574.42.4.nmay (record only). <https://www.diw.de/documents/publikationen/73/diw_01.c.565302.de/dp1684.pdf> [opened]
- University of Delaware. Debt and Taxes I, page 2 (lecture notes FINC851). University of Delaware. <https://www1.udel.edu/Finance/dandeli/FINC851/lectures/l5/l5p2.htm> [opened]
- Modigliani, F.; Miller, M. H. (1963). Corporate Income Taxes and the Cost of Capital: A Correction. American Economic Review 53(3), 433-443. <https://typeset.io/papers/corporate-income-taxes-and-the-cost-of-capital-a-correction-5bwwtbe3ad> [record]
- National Institute of Standards and Technology. Combining uncertainty components. The NIST Reference on Constants, Units and Uncertainty. <https://physics.nist.gov/cuu/Uncertainty/combination.html> [opened]
- National Institute of Standards and Technology. 1.3.6.6.1. Normal Distribution. NIST Engineering Statistics Handbook. <https://www.itl.nist.gov/div898/handbook/eda/section3/eda3661.htm> [opened]
- Basel Committee on Banking Supervision (2005). An Explanatory Note on the Basel II IRB Risk Weight Functions. Bank for International Settlements. <https://www.bis.org/publications/explanatory-note-basel-ii-irb-risk-weight-functions.pdf> [opened]
- Basel Committee on Banking Supervision (2020). CRE35, IRB approach: treatment of expected losses and provisions (in force from 1 January 2023). Basel Framework, Bank for International Settlements. <https://www.bis.org/basel_framework/chapter/CRE/35.htm?inforce=20230101&published=20200327> [opened]
- Merton, R. C. (1974). On the Pricing of Corporate Debt: The Risk Structure of Interest Rates. The Journal of Finance 29(2), 449-470. <https://doi.org/10.1111/j.1540-6261.1974.tb03058.x> [record]
- Egli, F.; Steffen, B.; Schmidt, T. S. (2018). A dynamic analysis of financing conditions for renewable energy technologies. Nature Energy 3(12), 1084-1092. <https://doi.org/10.1038/s41560-018-0277-y> [record]
- Farooquee, A. A.; Shrimali, G. (2015). Reaching India's Renewable Energy Targets Cost-Effectively: A Foreign Exchange Hedging Facility. Technical Paper. Climate Policy Initiative. <https://www.climatepolicyinitiative.org/wp-content/uploads/2015/06/Reaching-Indias-Renewable-Energy-Targets-Foreign-Exchange-Hedging-Facility_Technical-Paper.pdf> [opened]
- Kim, Y. (2015). Slides on Korean policy for photovoltaics (the slides carry no title). Asia Clean Energy Forum, Asian Development Bank. <https://asiacleanenergyforum.adb.org/wp-content/uploads/2015/06/kim-yeonji-150611_ADB_%EB%B0%9C%ED%91%9C3.pdf> [opened]
- HM Revenue & Customs (2023). Excise Notice CCL1/6: a guide to carbon price floor. GOV.UK. <https://www.gov.uk/government/publications/excise-notice-ccl16-a-guide-to-carbon-price-floor/excise-notice-ccl16-a-guide-to-carbon-price-floor> [opened]
- European Commission. Allocation to industrial installations. EU Emissions Trading System, Climate Action. <https://climate.ec.europa.eu/areas-action/carbon-markets/eu-emissions-trading-system-eu-ets/free-allocation/allocation-industrial-installations_en> [opened]
- Fabra, N.; Reguant, M. (2013). Pass-through of Emissions Costs in Electricity Markets. NBER Working Paper 19613. <https://www.nber.org/papers/w19613> [opened]
- Merton, R. C. (1977). An analytic derivation of the cost of deposit insurance and loan guarantees. Journal of Banking & Finance 1(1), 3-11. <https://doi.org/10.1016/0378-4266(77)90015-2> [record]
- Congressional Budget Office (2012). Fair-Value Accounting for Federal Credit Programs. Congressional Budget Office. <https://www.cbo.gov/publication/43027> [record]
- Government of the United Kingdom (2014). CfD - Metering Policy: Baseload Dual Scheme Facilities and Biomass Conversions. GOV.UK. <https://assets.publishing.service.gov.uk/government/uploads/system/uploads/attachment_data/file/289356/CfD_Metering_-_Baseload_Duel_Scheme_Facilities_and_BioConversions_finalised.pdf> [opened]
- United Kingdom (2013). Energy Act 2013, Explanatory Notes, Chapter 2: Contracts for difference. legislation.gov.uk. <https://www.legislation.gov.uk/ukpga/2013/32/notes/division/2/2/2?view=plain> [opened]
- Lazar, J. (2016). Electricity Regulation in the US: A Guide. Second Edition. The Regulatory Assistance Project. <https://www.raponline.org/wp-content/uploads/2023/09/rap-lazar-electricity-regulation-US-june-2016.pdf> [opened]
- HOMER Energy. Capital Recovery Factor. HOMER Pro 3.16 documentation. <https://homerenergy.com/products/pro/docs/latest/capital_recovery_factor.html> [opened]

<!-- finance-formulas:end -->

## Choosing among policies and sharing out their limits (market simulation)

`backend/market/policy/support/policy_choice`, with the rules read in `exchange/policy_rules.py`. A policy here is a block of instruments. Where every policy of the set is mandatory it runs only for a company with a rule for `apply`, and then gives what `build` gives.

**Combinations.** $A$: automatic policies with a row for the project, in the order of the list, $C$: chosen ones, $F$: forbidden pairs, $m$: most policies of a project (none = $\infty$), $R$: automatic policies that have refused it.

$$ g(R) = \text{the greedy pick from } A \setminus R:\ a \text{ joins if } |g| < m \text{ and } \{a, b\} \notin F\ \forall b \in g, \qquad
\mathcal{O}(R) = \{\, g(R) \cup S : S \subseteq C,\ |g(R) \cup S| \le m,\ \text{no pair in } F \,\} $$

ASCII: `g = automatic ones, taken in order while they fit; options = g with every set of chosen ones that keeps the number and has no forbidden pair`

With $R = \emptyset$ these are open at once; the others only after the refusals. Without pairs, $n$ policies that are not mandatory give at most $\sum_{k \le m} \binom{n}{k}$ combinations, $2^n$ without $m$: each more policy
doubles them, $m = 2$ gives $1 + n(n+1)/2$. The finance is solved once for each different set of terms, so equal projects and combinations with the same terms cost nothing more. Measured here for one project with stated
loan terms: 16 combinations 0.2 s, 64 in 0.8 s, 256 in 2.8 s (about 11 ms each); with `loan_terms` from risk about 35 ms each. There is no cap: the check before a run says how many there are.

**What a selection uses.** Per MW of project $i$ and policy $p$, from the finance of its combination: $c_{ip}(y)$ cost in year $y$ (currency/MW), $e_{ip}$ energy reached in the first year of operation (MWh/MW). $D$: year of the decision, $q$: MW.

$$ \text{MW: } \sum_i q_i \le L^{MW}_p(D), \qquad \text{MWh: } \sum_i e_{ip} q_i \le L^{MWh}_p(D) $$

$$ \text{commitment: } \sum_i q_i \sum_y c_{ip}(y) \le L^{cost}_p(D), \qquad \text{spending: } \sum_i q_i\, c_{ip}(y) \le L^{cost}_p(y) - B_p(y)\ \ \forall y \ge D $$

ASCII: `commitment: sum q*(all payments) <= limit of the year; spending: sum q*payment(y) <= limit(y) - promised before(y), for every year y that has a limit`

$L_p(y)$: limit stated for year $y$, $B_p(y)$: payments promised in earlier years (`state_award_costs`). With carry-over a year has $L_p(y) + \ell_p(y-1)$, where $\ell_p$ is what was left; for spending the sum of payments up to each year is
held against the sum of the limits up to it. A year without a limit passes $\ell_p$ on. The costs are those expected at the decision: the subsidy and public connection cost at start-up, the support $s \cdot$ balance of each year, the
policy loan as the money lent (repayments are not netted), the guarantee as the mean loss, a CfD, a capacity contract and certificates as what their payer pays, income of the payer not netted. `base_rate`, `equity_return`, `equity_risk_price`, `risk_free_rate`, `foreign_capital` and `carbon_price` have no cost here.

**Sharing out.** `bids` and `priority`: down the list, lowest number first, ties by the order of the decisions; what fits whole is taken, what does not is refused, and the next is tried. `pro_rata`, with $q_i$ asked and $u_{ik}$ the use of limit $k$ per MW:

$$ x_i = \lambda_i q_i, \qquad \lambda = \min_k \frac{L_k - \sum_{i\ stopped} u_{ik} x_i}{\sum_{i\ running} u_{ik} q_i} $$

ASCII: `raise one share for all until a limit is full; those that use it stop there, the others go on`

Money and energy are linear in MW: the finance of a project is not solved again for the MW after a cut. A request that is refused, or gets less than its `least_mw`, goes to its next choice and all are shared out again, so the
number of rounds is at most the number of choices. A request with several limited policies gets the least any of them gives; what the others then have left is not shared out again. At the end a request moves up to a better choice where that fits whole beside all others.

**What a selected project is paid** (`pays`, for a policy shared out by bids). $v_p$: value stated in the policy, $b_i$: bid, $S$: those selected, $\bar b_p$: highest bid allowed (none = $\infty$), all in the unit of the value (currency/MWh, currency/MW or currency/MW/a). Bids with $b_i > \bar b_p$ are refused first.

$$ \pi_i = \begin{cases} v_p & \text{stated} \\ b_i & \text{own bid} \\ \max_{j \in S} b_j & \text{last bid} \end{cases} $$

ASCII: `paid = stated value, or the own bid, or the highest bid among those selected`

$\pi_i$ takes the place of $v_p$ in the finance, so the loan, the profit and $c_{ip}(y; \pi_i)$ follow from it, and in the ledger as the price of the contract or the certificate. With one price for all the cost of those already taken grows
with each further bid. In the order of the bids $j$ is taken if all hold at its price,

$$ \sum_{i \in S \cup \{j\}} u_{ik}(b_j)\, q_i \le L_k \quad \forall k $$

ASCII: `take j if sum over those taken and j of use(price = bid of j) * q <= limit; else refuse j and try the next`

and the price is that of the last one taken. When a selected project leaves because another policy refused it, prices and uses are found again from the start. Where a budget is the limit, one price needs the finance of each selected project at each later bid, so at
most $n(n+1)/2$ solves for $n$ bidders, each different price once; a limit in MW or MWh needs one solve per project at the final price. A bid is accepted only for amounts of money (`bid` in `policy_instruments.json`), and a grant only up to the investment it is for.
**A ppa among the policies** (`partners.py`, `step.py`, `market_contracts/matching.py`). $C_i$: the combinations of project $i$ without a ppa that are not paid by a bid, $W_i(c)$: value of its equity on the start-up day
in combination $c$ at the expected prices (currency/MW). The lowest price of the seller is judged against

$$ NPV^E_{0,i} = \max\Big(0,\ \max_{c \in C_i} W_i(c)\Big) $$

ASCII: `NPV_E0[i] = max(0, max of W[i](c) over combinations c without a ppa)`

The first look matches $\{i\}$ alone and gives the energy $Q^1_i$ (MWh in the first year): it assumes that no other new project of the year wants the same buyers. The answer that counts matches all selected projects $A$
at once and gives $Q_i(A)$ and the largest MW taken $q_i(A)$. Project $i$ keeps its ppa where

$$ Q_i(A) \ge Q^1_i \quad \text{or} \quad q_i(A) \ge q^{least}_i, \qquad Q_i(A) > 0 $$

ASCII: `keeps it if Q_i(A) > 0 and (Q_i(A) >= Q1_i or q_i(A) >= least_mw_i)`

Otherwise the choice is refused, and limits and partners are shared out again. Of several that got less only the first to sign is refused in a round, since the others may be short because of it; when a limit puts out a
project that had a partner, those refused before are tried once more. Each round refuses a choice or lets one that is out stay out, so it ends. As with the matching itself this is a rule, not a search for the largest sum.
$q^{least}$: `least_mw` of the application (MW). Tests by hand: `backend/tests/market/policy/test_market_policy_ppa.py`.

**When a plant that stands would sell** (`market_contracts/ranges.py`, where its outlook sells `in_merit`). The lowest price of its owner is what the market pays in the hours $t$ with

$$ \pi_t \ge c + c^{CO2}(r), \qquad r = \frac{e}{\eta} $$

ASCII: `sells in t if price[t] >= c + c_CO2(r); r = e / eta`

$c$: running cost without carbon (currency/MWh), $e$: `co2_emissions` of the carrier (t/MWh of fuel), $\eta$: efficiency (-), $r$: emissions (t/MWh; `co2` of the project where it was built from one), $c^{CO2}$: the carbon its offer
holds in the year (currency/MWh), with the floor and the paid share (see [Carbon price with a floor and free allowances](#carbon-price-with-a-floor-and-free-allowances-market-simulation)). Tests by hand: `backend/tests/market/market/test_market_contract_matching.py`.

**What a company is shown to bid and compare with** (`break_even.py`, `options.py`). $NPV_E(b)$: value of the equity on the start-up day at the expected prices with the bid $b$ in the place of the stated value [currency/MW], $\underline b, \overline b$: the least and the most the policy can pay
(a grant: 0 and what it is for), $s_\tau$: money spent after grants at the time $\tau \le 0$ [currency/MW], $r_e$: return of equity [1/yr], $d$: debt share, $Y$: start-up year, $y$: year of the decision.

$$ b^* = \min\{ b \in [\underline b, \overline b] : NPV_E(b) \ge 0 \}, \qquad I = \sum_\tau s_\tau (1+r_e)^{-\tau}, \quad I_E = (1-d)\,I, \qquad NPV_0 = NPV_E\,(1+r_e)^{-(Y-y)} $$

ASCII: `b* = the lowest bid at which the equity is worth at least 0; I = sum s*(1+r_e)^-tau; I_E = (1-d)*I; NPV_0 = NPV_E/(1+r_e)^(Y-y)`

$b^*$ is found on the line between a bid that is too low and one that is enough, with a halving every third step, to $10^{-10}$ of the investment. It takes up to about 15 more solves for each combination that needs a bid; measured here
a price took about 20 ms, a grant about 5 ms or less. A policy that pays a rate or a share has the needed price of the combination as its bid. Tests: `backend/tests/market/policy/test_market_policy_break_even.py`.

**What a project earns at the amount it is paid** (`bid_profit.py`), where a policy pays the own or the last bid. $\Pi(b)$: $NPV_0$ when the project is paid $b$ [currency/MW], and likewise $I(b)$, $I_E(b)$, are given at points $b^* = b_0 < b_1 < \dots$ and read on lines:

$$ \Pi(b) \approx \Pi_k + \frac{\Pi_{k+1}-\Pi_k}{b_{k+1}-b_k}(b-b_k), \qquad \text{last } b = \begin{cases} \min(\text{highest bid},\ \overline b) & \text{where there is one} \\ \max(\text{stated value},\ b^*+|b^*|) & \text{else} \end{cases} $$

ASCII: `profit(b) = P[k] + (P[k+1]-P[k])/(b[k+1]-b[k])*(b-b[k]); last b = min(highest bid, most it can pay), else max(stated, b* + |b*|)`

A span is cut in three until the numbers at both cuts are within $10^{-4} I(b^*)$ of the line, or it is $10^{-3}$ of the whole. Without tax and loan $\Pi$ is one line: per unit of a price $E\,a(r_e, n)(1+r_e)^{-(Y-y)}$ and of a grant
$(1+r_e)^{-(Y-y)}$ ($E$ energy [MWh/MW/yr], $a$ annuity factor of $n$ years). Losses carried forward and the size and terms of the loan bend it. Measured: 4 solves without them, 40 to 70 with them (0.05 to 0.3 s, 1.6 s for a grant with loan
terms from risk) for each combination. Checked against a full recalculation at two bids: `backend/tests/market/policy/test_market_policy_break_even.py`.

Contracts with several plants at different prices are settled per plant; a fixed quantity over several plants is paid their mean price of the hour, weighted by output. Tests: `backend/tests/market/policy/test_market_policy_bids.py`.

**Total capacity and policies.** A combination is worked out for the MW there is room for: $\min(\text{MW left of the project},\ R(p, Y))$ with the room $R$ of the limits of kind `total`. When companies decide at the same time,
what one of them asked for may find no room. Such a plant never begins, so it is refused whatever it asked for, and the policies, the yearly limits and the buyers of ppas are shared out again without it, until all that is
selected begins or waits. ASCII: `mw = min(max_mw - built, R[p, Y])`; tests `test_market_policy_choice.py`, and all parts together `test_market_together.py`.

## One day of the market simulation

One day of supply for a demand that is already decided (`backend/structure/stages/market_dispatch`). PyPSA dispatches; who decides, and settlement, are elsewhere. The network holds
one load per bus and no company or use. Tables and settings: [market-exchange.md](market-exchange.md).

**Demand** (`demand.py`). A demand that nobody decided on is its base demand; decisions replace it for the whole day, and the hours of the look-ahead are always the base demand:

$$ D_{d,t} = \frac{E_d}{H_y}\,\frac{s_{d,t}}{\bar s_{d,y}}, \qquad L_{b,t} = \sum_{d,\,p:\,b(p)=b} \begin{cases} q_{d,p,t} & \text{decided} \\ D_{d,t}\,[p = \text{home of } d] & \text{not decided} \end{cases} $$

ASCII: `D[d,t] = E[d]/H[y] * s[d,t]/mean(s[d] in y);  L[b,t] = sum of the decided q[d,p,t], or of D[d,t] at its own site`

$E$: annual use (MWh/a), $H_y$: hours of the year (h), $s$: shape (-), $\bar s$: its mean over the year, weighted by hours, $q$: decided demand (MW), $D, L$: demand and load (MW).

**Supply** (`supply.py`). Every charge is part of one cost, which the dispatch, the price and the settlement share. A unit gives at most what it offers:

$$ c_{g,t} = m_{g,t} + \kappa_{g,t} + \pi r_{g,t}, \qquad \pi_{g,t} = \begin{cases} c_{g,t} & \text{offer\_rule = cost} \\ b_{g,t} & \text{offer\_rule = offer} \end{cases}, \qquad \bar P_{g,t} = \min(\bar p_{g,t} P_g,\ q_{g,t}) $$

ASCII: `c = m + kappa + carbon price * r;  price = c or the offer b;  Pmax = min(pmax*P, q)`

$m$: fuel and O&M, $\kappa$: charges on pollutants, $b$: price of the offer (currency/MWh), $\pi$ without an index: carbon price of the policy (currency/t), $r$: emission (t/MWh), $P$: size (MW),
Where a policy has more than a carbon price, the cost of carbon by year ([own section](#carbon-price-with-a-floor-and-free-allowances-market-simulation)) takes the place of $\pi r_{g,t}$.
$\bar p$: available share after outages, $q$: offered quantity (MW). With offers, start and no-load costs do not count in the dispatch: the offer stands for them. A sold reduction is a unit
at the bus of the demand with its stated quantity and price; lost load at a bus is at most the load less what is sold there.

**The two solves** (`problem.py`). With $x$ the dispatch, $X$ what units and storage can do, $N$ the grid, and $R$ the must-run rules and the reserve:

$$ x^M = \arg\min_{x \in X} C(x), \qquad x^A = \arg\min_{x \in X \cap N \cap R} C(x), \qquad C(x) = \sum_t w_t \Big( \sum_g \pi_{g,t}\,p_{g,t} + z_g\,u_{g,t} + V\,\ell_t \Big) + \sum_{g,t} K_g\,v_{g,t} $$

ASCII: `market: min C over X;  actual: min C over X, N and R;  C = sum w*(pi*p + z*u + V*lost) + sum K*start`

$p$: output (MW), $u$: on, $v$: start, $z$: no-load cost (currency/h), $K$: start cost (currency), $V$: stated value of lost load (currency/MWh), $\ell$: lost load (MW), $w$: length of a
row (h). Under `price_rule = uniform` both are solved, on one written problem: for $x^M$ each electric bus is also joined to a hub without limits. Under `zonal` only $x^A$ is solved.

Many schedules can cost the same, and a difference between two of them is no constraint. So the actual dispatch is the one closest to the market among those of least cost:

$$ \min \sum_{g,t} w_t\,|p^A_{g,t} - p^M_{g,t}| \quad \text{s.t.}\quad C(x^A) \le C^{A*},\ u = u^{A*} $$

ASCII: `min sum w*|pA - pM| subject to C(xA) <= C*, on/off as solved`. When $x^M$ fits $N$ and $R$ at the same cost, it is the actual dispatch itself.

**Three markets.** Cost based: `offer_rule = cost`. Auction: `offer_rule = offer`, and all accepted energy is paid the market price. Paid as offered: also `payment_rule = as_offered`.
The dispatch and the published price do not depend on the payment rule; the ledger pays $\sum_t w_t\,p^M_{g,t}\,b_{g,t}$ in place of $\sum_t w_t\,p^M_{g,t}\,SMP_t$. An offer outside
`price_floor` and `price_cap` stops the day with its row; it is never cut. A unit whose own cost $c$ is above the cap may offer up to $c$ if `offer_above_cap = at_cost`. Companies are told the same $c$ before they offer (`cost` of `seen`), with the carbon price and the charges in it.

**What was refused** (`day.py: _refused`), in MW. The order of prices refuses a unit that is not below the price; the grid refuses what the market took, or what another bus would have paid for:

$$ r^{price}_{g,t} = [\pi_{g,t} \ge SMP_t]\,(\bar P_{g,t} - p^M_{g,t})^+, \qquad r^{grid}_{g,t} = [\text{grid binds}]\,(p^M_{g,t} - p^A_{g,t})^+ \qquad (\text{uniform}) $$

$$ r^{price}_{g,t} = [\pi_{g,t} \ge \max_b \lambda_{b,t}]\,(\bar P_{g,t} - p^A_{g,t})^+, \qquad r^{grid}_{g,t} = [\lambda_{b(g),t} \le \pi_{g,t} < \max_b \lambda_{b,t}]\,(\bar P_{g,t} - p^A_{g,t})^+ \qquad (\text{zonal}) $$

ASCII: `uniform: r_price = (Pmax - pM)+ where pi >= SMP;  r_grid = (pM - pA)+ where the grid binds`
ASCII: `zonal: r_price = (Pmax - pA)+ where pi >= max lambda;  r_grid = (Pmax - pA)+ where lambda(own bus) <= pi < max lambda`

$\lambda$: price of a bus (currency/MWh). The grid binds in an hour in which a line or link is at its limit, and always when there is neither a rule nor a reserve that only the actual
dispatch holds. In an hour with both a full line and such a rule, what the rule displaced is counted as the grid too. What is in neither was held by the unit's own limits, a rule or the reserve.

**Look-ahead and state.** The problem has the rows of the day and `lookahead_hours` more; only the day is kept. On/off and hours in that state, last output and stored energy go to the
next day, so days solved in turn are the rolling optimisation with that window. The value of water after the window is the user's plan (`RAGNAROK_ChainPaths`).

**Must-run rules** (`rules.py`, sheet `RAGNAROK_SimMustRun`), in the actual solve only. Rule $k$ with units $G_k$, in the hours in which it holds:

$$ \sum_{g \in G_k} u_{g,t} + s_{k,t} \ge v_k, \quad \sum_{g \in G_k} p_{g,t} + s_{k,t} \ge v_k, \quad \sum_{g \in G_k} p_{g,t} - s_{k,t} \le v_k \ \text{ or } \ v_k \sum_{g \in G_k} P_g $$

ASCII: `min_units: sum u + s >= v;  min_mw: sum p + s >= v;  max_mw: sum p - s <= v;  max_share: sum p - s <= v * sum P`

$v$: value of the rule (units, MW or share), $s$: what is missing, at `miss_cost`; without a stated cost $s = 0$. The cost of the rules is $C(x^A)$ with them less $C(x^A)$ without them, both
at evaluated cost on the day itself.

**Price** (`price.py`). Under `uniform` the price is a rule on the market schedule, not a dual. Of the units $S$ that may set it (`price_setters`), those count that run and could have given less:

$$ SMP_t = \max\big\{ \pi^+_{g,t} : g \in S,\ p_{g,t} > \max(\underline P_{g,t} u_{g,t},\ p_{g,t-1} - \rho^-_g,\ p_{g,t+1} - \rho^+_g,\ 0) \big\} $$

ASCII: `SMP[t] = max of pi+[g,t] over the setters with p[g,t] > max(Pmin*u, p[t-1] - rampdown, p[t+1] - rampup, 0)`

A unit held up by its minimum load or a ramp does not set the price; one at its full output can. If none is left, the cheapest setter that runs and can give more sets it, then the cheapest
one that is available. In an hour with lost load the price is $V$, unless `shortage_sets_price` is no. What it costs to be on enters by `commitment_in_price`:

$$ \pi^+_{g,t} = \pi_{g,t}\ (\text{none}), \qquad + \frac{z_g}{p_{g,t}}\ (\text{no\_load}), \qquad + \frac{K_g}{\sum_{\tau \in B} w_\tau p_{g,\tau}}\ (\text{no\_load\_and\_start}) $$

ASCII: `pi+ = pi;  + z/p;  + K / (MWh of the run B that the start began)`. A run that began on an earlier day has no start cost left in it. $\underline P$: minimum load (MW), $\rho^\pm$: ramps (MW per row).

Under `zonal` the price of a bus is the dual of its balance, with the on/off decisions fixed as solved.

**What it does not do.** A day holds a limit over a month or a year (budgets, global constraints, pollutants) only by a plan of [MT](#optimised-stages-in-a-run-of-the-market), and no fuel contracts; a remark names what was left out, in the check before a run and once in the run itself. The check also refuses cyclic storage and says when `loads` and `RAGNAROK_SimDemands` are both served. Cost curves, cyclic
storage and start costs by hours of rest stop with the reason. Storage does not set the uniform price.

**Checked by hand** (`backend/tests/structure/test_market_dispatch*.py`). 130 MW by cost: 100 at 10 and 30 at 30, price 30; with offers of 40, 35 and 60 the second goes first, the price is 40 and the
third is priced out; paid as offered the hour costs $30 \cdot 40 + 100 \cdot 35 = 4{,}700$ in place of 5,200. The two-region example gives its dispatch and prices under both rules. One unit must be on in a region: gas gives its minimum of 30 MW
for 4 h at 80 in place of coal at 40, so the rule costs $4 \cdot 30 \cdot (80-40) = 4{,}800$ and the price stays 40. A unit of 60 MW for 4 h with a start of 1,200 and 300/h at 20/MWh sets 20, 25 or 30.
Days solved in turn equal `optimize_windows` with the same window, with unit commitment, ramps, storage and wind, hour by hour within $2 \cdot 10^{-5}$ MW.

### Rules the user can choose for a day

`RAGNAROK_SimMarket`; without a row a day is as described above. Tests with values by hand: `test_market_dispatch_open_rules.py`.

- `price_setting` = `balance`: $SMP_t = \frac{1}{w_t}\,\partial C^M / \partial L_t$, the dual of the market balance. ASCII: `SMP[t] = (dC/dL[t]) / w[t]`. A shortage sets `shortage_value`, a battery what its energy cost over its efficiency.
- `price_setting` = `dearest`: $SMP_t = \max_{g:\,p_{g,t}>0} \pi_{g,t}$, a unit held up by its minimum included. ASCII: `max pi[g,t] where p[g,t] > 0`.
- `fuel_price_rule` = `mean_used`: $\pi^F_t = \sum_i f_{i,t} c_{i,t} / \sum_i f_{i,t}$. ASCII: `sum(f*c)/sum(f)`; $f$: MW of a supply, $c$: its price (currency/MWh of fuel).
- `market_schedule_limits` = `links`: one hub for each area that lines join; between areas $\underline p_l \le p_{l,t} \le \overline p_l$ and $\eta_l p_{l,t}$ arrives. ASCII: `pmin <= p <= pmax`, `eta*p` arrives.
- `weight` of a must-run rule: $\sum_g h_g u_{g,t} \ge v$ (on) or $\sum_g h_g p_{g,t} \ge v$ (MW). ASCII: `sum h*u >= v`, `sum h*p >= v`; $h_g$: the value in the named column.
- `technical_like` of a project: start, stop and no-load cost $K_{new} = K_{like} P_{new} / P_{like}$. ASCII: `K_new = K_like * P_new / P_like`; $P$: size (MW).

## Price outlook without a daily market

Code: `backend/structure/stages/market_price_outlook/`. Where neither a simulated day (ST) nor a stated price serves a project, its yearly decision rests on a price worked out from costs and the market structure. A project decided in year $Y$ with a lead of $L$ years sells from $y = Y + L$, and only these years are looked at.

**Fleet and offers.** What is known on the first day of $Y$ goes on to $y$: plants on their way begin and finish within the yearly limits of building, those whose retirement is decided leave. No new decision, no random outage. Every plant offers its variable cost, also where `offer_rule` is `offer`:

$$ G_y = \{\, g : on_g \le y < off_g \,\}, \qquad b_{g,t} = c_{g,t} = m_{g,t} + \kappa_{g,t} + \pi_y\, r_{g,t} $$

ASCII: `G[y] = plants with online year <= y < retirement year; b[g,t] = c[g,t] = m[g,t] + kappa[g,t] + pi[y]*r[g,t]`

**Dispatch and price.** The days $d$ of `RAGNAROK_SimOutlookDays`, each for $w_d$ days, are solved one after the other by the day of the section above, with the market rules in force on that day (price rule, network, price cap, value of lost load):

$$ (p_d, \lambda_d, s_d) = \mathrm{dispatch}(G_y,\, b,\, D_d,\, s_{d-1}) $$

ASCII: `(p[d], lambda[d], s[d]) = dispatch(G[y], b, D[d], s[d-1])`

**What finance reads.** The hours of a chosen day count $w_d h_t$, as those of a simulated day do. For a project that can give the share $a_t$ of its capacity (with `sells = in_merit` only where $\lambda_t$ is at least its variable cost):

$$ \bar\lambda_y = \frac{\sum_d w_d \sum_{t\in d} h_t\, a_t\, \lambda_t}{\sum_d w_d \sum_{t\in d} h_t\, a_t} $$

ASCII: `mean price[y] = sum(w*h*a*lambda) / sum(w*h*a)`

| Symbol | Meaning | Unit |
|---|---|---|
| $on_g$, $off_g$ | first year in service, first year out of service | year |
| $b$, $c$, $m$, $\kappa$ | offer, variable cost, fuel and operation, other charges | currency/MWh |
| $\pi_y$, $r$ | carbon price of the policy in $y$, emission factor | currency/t, t/MWh |
| $p$, $D$, $\lambda$ | output, demand, price | MW, MW, currency/MWh |
| $s$ | storage levels and on/off state | MWh, - |
| $h_t$, $w_d$ | hours of a snapshot, days that a chosen day stands for | h, - |

**One price for the life.** The cash flow takes one price level, so a project is judged at the price of its first year, held for its life. Plants known to come or leave later are named in a note and are not in the price. Prices are money of 1 January of $Y$, since the costs are those known then.

**Nothing counted twice.** A plant the outlook knew is in its price. `building = counted` then lowers the price only by what was decided after the outlook, in $Y$ itself. A plant decided earlier but not begun is in the fleet, so also in the price its own loan is sized at.

**What the market structure does to it**

- As-offered payment: each plant would be paid only its cost. The project is still judged at the dearest accepted offer, and a note says so.
- A price of variable costs does not repay the fixed cost of the plant that sets it. What repays it is a capacity contract (`RAGNAROK_SimContracts`, `kind = capacity`), which finance reads as income and which leaves the energy price as it is, or a shortage price (`shortage_value`). No mark-up is added.
- Load that cannot be met without a stated `shortage_value` stops the outlook with the year, the day and what to state.

**Limits.** Demand, weather and fuel series of a later year are those of $Y$ moved to its dates; only the demand path, carbon price, contracts and rules by date change. Chosen days that do not follow each other hand storage levels and on/off state to the next chosen day as if they did, so storage over seasons is not in the price; a note counts the gaps. One dispatch is solved per day and year (two where the price rule is `uniform`), so the time grows with days times start-up years.

**Checks** (`backend/tests/structure/test_market_price_outlook.py`): coal 100 MW at 30 and gas 100 MW at 70 with loads of 80, 150, 80 and 80 MW in 12 h snapshots, days of weight 100 and 265: $\bar\lambda = 310800/8760 = 35.48$, by hand. All days of a year equal the prices and dispatch of a real run at cost, a battery included. The same rows as days of a past year give the same finance.

## Optimisation baselines and the three ways (market simulation)

`backend/structure/stages/market_baseline`. The same system is run three times through the same clock, daily dispatch and ledger; only who decides differs.

| Way | Who decides | What it knows |
|---|---|---|
| `whole` | one optimisation of all years to `last_year` | everything that will ever be known |
| `yearly` | an optimisation made again every year | what is known in that year |
| `actors` | the actors by their rules | what `seen` holds |

**Decisions.** $b_{p,v}$ and $e_{\ell,v}$ are the MW of project $p$ and of line $\ell$ decided in year $v$; $z_{g,y} \in \{0,1\}$ says whether plant $g$ still stands in year $y$ (a plant closes as a whole).

$$\min \sum_y \beta_y \Big[ \sum_{p,\,v+\ell_p \le y} A_{p,v,y}\,b_{p,v} + \sum_{\ell,\,v+\ell_\ell \le y} A_\ell\,e_{\ell,v} + \sum_g F_g P_g z_{g,y} + \sum_{t \in y} w_t \Big( \sum_g c_{g,t} q_{g,t} + V u_t \Big) \Big]$$

subject to the hourly balance and flow equations of PyPSA and

$$q_{p,t} \le a_{p,t} \sum_{v+\ell_p \le y(t)} b_{p,v}, \qquad q_{g,t} \le a_{g,t} P_g z_{g,y(t)}, \qquad |f_{\ell,t}| \le a_{\ell,t}\Big(S_{\ell,y(t)} + \sum_{v+\ell_\ell \le y(t)} e_{\ell,v}\Big)$$

$$\sum_v b_{p,v} \le \bar B_p, \qquad \sum_{p \in k} b_{p,v} \le M_{k,v}, \qquad \sum_{v+\ell_\ell \le y} e_{\ell,v} \ge \Pi_{\ell,y}, \qquad z_{g,y+1} \le z_{g,y}$$

$$\sum_{p \in k,\ v \le u,\ v+\ell_p \le y} b_{p,v} \le \max\Big(0,\ \bar C_k - C_{k,y} - \sum_{g \in k} P_g\, z_{g,\min(y,\,u+\nu)}\Big) \qquad \forall\, k, y, u$$

ASCII: `min sum_y beta*( sum A*b + sum A*e + sum F*P*z + sum_t w*(sum c*q + V*u) )`; `q[p,t] <= a*sum(b decided by y - lead)`; `q[g,t] <= a*P*z`; `|f| <= a*(S + sum e)`;
`sum_v b <= Bmax`; `sum over limit k of b[.,v] <= M[k,v]`; `sum e >= Pi`; `z[y+1] <= z[y]`;
`sum of b of k decided by u and online by y <= max(0, Cmax[k] - C[k,y] - sum P*z[g, min(y, u + nu)])`

| Symbol | Meaning | Unit |
|---|---|---|
| $\bar C_k$, $C_{k,y}$ | greatest total of limit $k$; what it counts already, without the plants that may close ([greatest total at a place](#finance-of-a-candidate-project-market-simulation)); $y$ runs over the solved years and the later ones in which either changes | MW |
| $u$, $\nu$ | year of a decision; years a closing is told ahead (`retire_years`): a plant takes the place of one whose closing is known when it is decided | yr |
| $\ell_p$, $\ell_\ell$ | years from decision to operation | yr |
| $A_{p,v,y}$ | yearly cost of a project; only its fixed cost after `life_years` | currency/MW/yr |
| $A_\ell$ | $I_\ell\, r / (1-(1+r)^{-N}) + F_\ell$ (`capex`, `rate`, `life_years`, `fixed_cost`); with `RAGNAROK_SimGridFinance` the yearly cost as financed (Grid finance, below) | currency/MW/yr |
| $F_g$, $P_g$ | avoidable fixed cost (`fom_cost`), size | currency/MW/yr, MW |
| $S_{\ell,y}$ | size of a line with what is being built | MW |
| $\bar B_p$, $M_{k,v}$ | MW left of a project; MW that may still begin under limit $k$ in year $v$, after the plants that wait | MW |
| $\Pi_{\ell,y}$ | stated line plan up to year $y$ less what is there or being built | MW |
| $q$, $f$, $u$, $a$ | output, flow, load not served, available share | MW, MW, MW, - |
| $c$, $V$ | running cost with the carbon price of the run's policy, or the offered cost of carbon where free allowances are stated; `shortage_value` | currency/MWh |
| $w_t$ | hours of the year that a row stands for | h |
| $\beta_y$ | $(1+r)^{-(y-first)}$ for `whole` (`discount_rate`), 1 for `yearly` | - |

**Cost of a project.** From the project finance part, so the optimiser pays what the cheapest builder needs: $A = (p^* - v\,x_0)\,E / x_0$, with needed price $p^*$, variable cost $v$ (currency/MWh), $E$ the MWh of a MW in a year and
$x_0$ the money of the start-up day per money of `money_year`. ASCII: `A = (needed_price - var_cost*x0)*E/x0`. A capacity contract is a payment between actors and is not taken off.

**Yearly way.** In year $Y$, for each lead time $L$ in rising order: solve year $Y+L$ with everything of a lead time $\le L$ open. Keep only what has exactly the lead time $L$ and is decided in $Y$: the rest can still be decided later. What is kept is
fixed in the solves of the longer lead times. Nothing that comes online after `last_year` is decided, in either optimisation. A single solved year does not see later years: this is what `whole` does better.

**Known use.** `RAGNAROK_SimDemandPath` can state the use of a year more than once, with the year from which each value is known. `yearly` uses the latest value known when it decides, `whole` the last one, and the last one is what happens.

**Hours.** `time` = `all` solves every snapshot. With `periods` the stated runs of days are solved in their true hours, and the days of highest use (`peak_days`) are added as periods that stand for themselves:

$$w_t = h_t m_t \frac{H_y - \sum_{peak} h}{\sum_{t \notin peak} h_t m_t}, \qquad w_t = h_t \text{ on an added peak day}, \qquad s_{first-1} := s_{last} \text{ in each period}$$

ASCII: `w = h*m*(H - hours of peak days)/sum(h*m)`; `w = h` on a peak day; storage ends a period as it began it. $h$: hours of a row, $m$: days that a day of the period stands for, $H$: hours of the year, $s$: energy in storage (MWh).

What this loses is reported, not assumed: `all_hours` fixes the decisions, solves every hour, and gives the difference in cost, generation, emissions and load not served. The comparison gives the same difference against what the days of the run did.

**Comparison.** For each year, from what the runs did:

$$S_y = \sum n_t h_t\, q\, c + \sum n_t U + \sum_{old} F P + \sum_{new} A\, b + \sum_\ell A_\ell e + V \sum n_t h_t u, \qquad \Delta^{foresight} = S^{yearly} - S^{whole}, \qquad \Delta^{actors} = S^{actors} - S^{yearly}$$

ASCII: `S = sum n*h*q*c + sum n*U + sum F*P + sum A*b + sum A*e + V*sum n*h*u`. $c$: running cost without any charge of a policy (currency/MWh), $U$: start and no-load cost (currency), $n$: days that a simulated day stands for.

Transfers (carbon payments, taxes, supports, contracts) are not in $S$. A new plant costs the same per MW in every way; a dearer loan of an actor shows in what gets built, not as a cost of the system. The effects are switched on in the order foresight, then
actors. They act on each other, so another order would share them differently; only their sum does not depend on it. The result says so. In one year `yearly` can be cheaper than `whole`: `whole` is the cheapest over all years together, by the solve's own hours.

**Not in the investment solve:** on/off decisions with their start costs and minimum outputs, ramps, reserves, and limits over a year or month. The days of the run have the first three. A project is a generator, so storage is not a candidate. The reactance of a line does
not change when it is widened. Plants built from projects do not close before the end.

Checked by hand (`backend/tests/structure/test_market_baseline.py`): a project of 180,485 per MW and year that saves 876,000 is decided two years ahead and once; use that falls from 100 to 10 MW after the decision leaves 40 of 50 MW idle in `yearly` and builds 10 in
`whole`; a line whose MW saves 350,400 a year is widened by exactly the 40 MW that are short at 90 % of that cost and not at 101 %; without surprises both ways decide the same.

### Settings of the baselines

`RAGNAROK_SimBaseline`; tests `test_market_open_rules.py`.

- `storage_cycle` = `as_stated`: a storage that is not cyclic has $e_0 = e^0 + \Delta_0$ and $e_t = (1-\sigma)^{h_t} e_{t-1} + \Delta_t$, also over the end of a year. ASCII: `e[0] = e0 + d[0]; e[t] = (1-loss)^h * e[t-1] + d[t]`. $e$: level (MWh), $\Delta$: in less out (MWh), $\sigma$: loss per hour.
- `peak_less_carriers`: `peak_days` are those with the highest $N_t = L_t - \sum_g \bar p_{g,t} P_g$. ASCII: `N[t] = L[t] - sum(pmax[g,t]*P[g])` over the named carriers.

## Optimised stages in a run of the market

`backend/structure/stages/market_optimise`. Each of LT, PASA, MT and ST is off, optimised or simulated, in any combination. An optimised stage is solved for the least cost of the whole
system with the parts of the [optimisation chain](optimisation-chain.md) and gives the tables that the simulated one gives.

| Function | Takes besides the project's sheets | Gives |
|---|---|---|
| `lt(tables, step, way)` | `state_assets`, `state_memory`; `way` = `yearly` or `whole` | `decisions` (`build`, `retire`, `annual_demand`), `state_memory` |
| `pasa(tables, step, settings)` | `state_assets`, outages that are dated already | `decisions` (`outage`, time = first day/last day), `pasa`, `state_memory` |
| `mt(tables, step, lookahead_hours, settings)` | `state_assets`, `state_operation`, outages | `RAGNAROK_ChainPaths`, `state_memory` |
| `st(tables, step, window_hours, lookahead_hours, settings)` | the same, `demand`, the plan of MT | `dispatch`, `prices`, `shortage`, `state_operation`, `state_memory` |
| `settle(tables, step)` | what `st` gave, contracts, accounts | `ledger`, `state_accounts`, `state_balances` |

A step may have any length. `settings` are settings of the chain by name over those of the project. `state_memory` has the notes: what the stage could not do and which policy did not reach it.

**LT** (`lt.py`). The model of [the baselines](#optimisation-baselines-and-the-three-ways-market-simulation). `yearly` decides year $v$ with what is known in it; a step over the years $v_1 \dots v_n$
is decided at once with what is known in $v_1$, for the target years $\{v+\ell : v_1 \le v \le v_n\}$, $\ell$: lead times (yr). `whole` solves all years at once.

**PASA** (`pasa.py`). The placement of the [chain](optimisation-chain.md) for the fleet of the year, one calendar year at a time, then the shortage of [market PASA](#market-pasa) with old and new
outages. Dated outages stay. The chain can solve LT again when reliability is missed; here nothing is built or kept, whoever decided LT, and the shortage is reported.

**MT** (`mt.py`). The stage MT of the chain on the stretch $T$ from the start of the step to the end of its look-ahead. For a limit $B$ over a period $Y$ (a calendar year when none is stated):

$$ \min_p \sum_{t \in T} w_t \Big( \sum_g c_{g,t}\,p_{g,t} + V\,\ell_t \Big) \quad \text{s.t.} \quad \sum_{t \in T \cap Y} w_t \sum_g a_g\,p_{g,t} \le (B - U)\,\frac{H(T \cap Y)}{H(Y \setminus \text{past})}, \qquad e_0 = E $$

ASCII: `min sum w*(sum c*p + V*l)  s.t.  use in T and Y <= (B - U) * H(T and Y)/H(rest of Y);  storage starts at E`

$c$: running cost with charges and the carbon price of the policy (currency/MWh), $p$: output (MW), $w$: length of a step (h), $\ell$: lost load (MW), $V$: its price (currency/MWh), $a$: use per MWh
(1, or t/MWh), $U$: used before (MWh or t), $H$: hours of the project's snapshots (h), $E$: stored energy (MWh). A yearly amount counts as $B = B_{year}\,H(Y)/8760$.
The rows of a limit count from the start of its period; where the stretch reaches a new year they count on.

**A day that follows the plan of a limit** (`market_dispatch/limits.py`). With the plan $\hat A$ and its price $\hat\lambda$, a day $[s,e)$ that stands for $W$ days gets a limit and a plan of its own:

$$ B^{day} = \frac{B - U}{W}, \qquad \hat A^{day}(t) = \min\Big(\hat A(t) - \hat A(s) + \frac{\hat A(s) - U}{W},\ B^{day}\Big), \qquad U' = U + W \sum_{t \in [s,e)} w_t \sum_g a_g\,p_{g,t} $$

ASCII: `Bday = (B - U)/W;  Aday(t) = min(A(t) - A(s) + (A(s) - U)/W, Bday);  U' = U + W * sum w*a*p`

*Chosen days.* Where a run solves only some days $r$ and each stands for $W_r$, use and calendar do not run alike: after one week that stands for a year, all of the year is used and the calendar is
still in January. The days then share what they represent of the limit in its period $Y$ (of $H_Y$ hours), in the proportions of the plan:

$$ T = B\,\frac{24 \sum_{r \in Y} W_r}{H_Y}, \qquad c = \frac{T - U}{\sum_{r \ge s} W_r\,\Delta\hat A_r}, \qquad \hat A^{day}(t) = c\,\big(\hat A(t) - \hat A(s)\big), \qquad B^{day} = \frac{T - U}{W} $$

ASCII: `T = B*24*sum(W_r)/H_Y;  c = (T - U)/sum over days left of W_r*dA_r;  Aday(t) = c*(A(t) - A(s));  Bday = (T - U)/W`

$\Delta\hat A_r$: what the plan uses on day $r$ ($24B/H_Y$ outside the plan). Together the days use $T$, which is $B$ when they stand for the whole period. An optimised ST without a plan shares $T$ by hours.
A limit from above ends with the last chosen day, and what must be used at least is used within each day: a day that put it off to its look-ahead would do so every day.

The day follows its limit and plan by the rule of a rolling run (`structure/stages/chain/paths.py`: `apply_limit_path`). With every day solved and $W = 1$ that is the rule itself. For $\ge$ and $=$ the minimum with $B^{day}$ is left out. $U$ is a row
`limit: <name>` of `state_operation` (`used`, `until`); once `until` has passed it is 0. Held are limits of `RAGNAROK_PeriodBudgets`, `RAGNAROK_AnnualBudgets`, `global_constraints`,
`e_sum_min` / `e_sum_max` and `RAGNAROK_Pollutants`; without rows of kind `yearly_limits` a day holds none of them and says so. A row of `RAGNAROK_PeriodBudgets` whose `start` and `end` lie within one day needs no plan: that day holds it as stated, whatever number of days it stands for. Dates of limits are not moved with `seriesYear`; the check names limits dated outside the years of the run. Fuel contracts, output caps by hour and own constraints get no plan and are not held.

*The price.* A binding limit adds $a_g \hat\lambda$ to what a unit costs the dispatch. Under `zonal` the price of a bus is a dual, so it holds that amount when such a unit is marginal. Under `uniform` the
price is the cost or offer of the unit that sets it, without $a_g \hat\lambda$: the limit moves the price only when another unit sets it.

**ST** (`st.py`). The windows of the chain (`run/engine/rolling.py`) one after the other, each with the problem $x^A$ of [a day](#one-day-of-the-market-simulation) under `offer_rule = cost`:

$$ \lambda_{b,t} = \frac{\partial C}{\partial d_{b,t}}, \qquad \lambda_t = \frac{\sum_b d_{b,t}\,\lambda_{b,t}}{\sum_b d_{b,t}}\ (\text{uniform}) $$

ASCII: `lambda[b,t] = dC/dd[b,t];  smp[t] = sum d*lambda[b] / sum d (the plain mean where nothing is used)`

$C$: cost of the window (currency), $d$: load (MWh), prices in currency/MWh, on/off fixed as solved. $\lambda_t$ is what one more MWh costs when every load grows in proportion; without a full line it is the
price of every bus. It is a marginal cost, not the rule $SMP_t$ of a simulated day: a unit held at its minimum or by a limit gives another number. A limit without a plan gets the part of $B - U$ that belongs to the hours solved.

*What does not exist.* Nobody offers, and nothing is solved without the grid, so `market_mw`, `offer_price`, `offer_mw`, `refused_*` and `market` of `shortage` are absent and not 0. The ledger then takes
what was sold as what was made: no `constrained_on` or `constrained_off`. `payment_rule = as_offered` stops, since it pays offers.

*Settlement.* `settle` closes the books day by day in the order of time, so a payment has the date of its day, and limits of contracts and accounts go on from one day to the next.

**Policy.** A planner sees what is part of a cost:

| Instrument | LT | MT, ST |
|---|---|---|
| `carbon_price` | running cost | running cost |
| `investment_subsidy`, `public_connection`, `interest_support`, `policy_loan_*`, `guarantee*`, `foreign_*`, `hedging_cost`, `base_rate`, `equity_return`, `equity_risk_price`, `risk_free_rate` | yearly cost of the project (not with `project_cost = no_policy`) | - |
| `long_contract` | only through the loan terms that come with it | - |
| `rec_price`, `rec_weight` | - | - |

A contract for difference, a tariff, a certificate and a capacity payment move money between actors and not cost, so they cannot change a least-cost plan. The ledger settles them all the same. PASA has no cost.

**Checked by hand** (`backend/tests/structure/test_market_optimise_*.py`). Coal at 10 and gas at 50 serve 50 MW for four days, and coal may give 2,400 of the 4,800 MWh: the plan ends at 2,400 with the price 40, and four days, simulated under
either price rule or optimised, use 2,400. Over a new year with 1,200 MWh a year, two days use 1,200 on each side. A lake of 960 MWh is kept for the dear days. Three simulated days with cost offers and an
optimised ST with windows of a day give the same dispatch and cost, with a unit that has starts and minimum times. Loads of 100 and 50 MW at 10 and 40 give one price of 20.

One price of an optimised ST under `uniform` (`optimised_price`): $\sum_b L_b \lambda_b / \sum_b L_b$ (`load_mean`), $\frac{1}{|B|}\sum_b \lambda_b$ (`plain_mean`), $\max_b \lambda_b$ (`highest`) or
$\lambda_{b^*}$ (`bus`). ASCII: `sum(L*price)/sum(L)`; `mean(price)`; `max(price)`; the price at `optimised_price_bus`.

## Market clock

Code: `backend/structure/stages/market_clock/`, use of demands in `backend/app/exchange/demands.py`. Tables: [market-exchange.md](market-exchange.md).
Tests: `backend/tests/structure/test_market_clock.py`, `test_market_runs.py`, `test_market_stages.py`, `test_market_timing.py`,
`test_market_stage_mix.py` (all 81 ways to set the stages), `test_market_stage_mix_values.py`.

When nothing else is set, a year $y$ is one LT step, one MT step per month that has simulated days, one ST step per simulated day, and its closing. The step numbers of a plan are
fixed by the settings alone.

**Stages.** The project setting `stages` gives each of LT, PASA, MT and ST one of `off`, `optimise` and `simulate`, in any combination; one that is not stated is simulated. The clock runs every stage that is not off.
"Runs" below means either; what an optimised stage does in its step is [below](#optimised-stages-in-the-clock). Within a year the order never changes:

| Step of a year | When | What it does |
|---|---|---|
| begin | LT runs | finance, actors, finance with their decisions, PASA of the year if PASA runs |
| begin | LT is off | finance alone, without decisions: what is due by date |
| PASA of the year | PASA runs and neither LT nor MT does | every snapshot of the year; nobody is asked |
| each month | MT runs | actors, PASA of the month if PASA runs. Without ST: every month that has snapshots |
| each day | ST runs | actors, dispatch, ledger |
| end | LT or ST runs | ledger of the year |

A month and a day have the same number whichever other stages run, in either order and at every interval, so the seed of a day is the same with and without LT, PASA or MT. A step of several months or
days has the number of its first one.

<a id="optimised-stages-in-the-clock"></a>
**Optimised stages in the clock** (`optimised.py`; the solves are [above](#optimised-stages-in-a-run-of-the-market)). The step asks nobody, so the run needs no seed, no source of decisions and no company rules for it.

| Stage | What its step does | Timing |
|---|---|---|
| LT | `lt` in the place of the actors, with the sheets of all years; its decisions are checked and carried out by finance as those of companies are. With `every` = $n$ it decides $n$ years, and the decisions for a later year wait and are carried out when that year begins. `ltPlan`: `yearly` or `whole`; not stated, `whole` when `order` is `once` | `ahead` has no effect: it looks to `last_year` of `RAGNAROK_SimBaseline`. `hours`: time steps of the solve |
| PASA | at the begin of each year (after LT, or in a step of its own) `pasa` places the maintenance; MT and ST have these outages. After MT it only looks at what is short | a whole year; `every` and `ahead` have no effect |
| MT | `mt` plans storage and the limits over a longer time; the days that follow, simulated or optimised, hold to the plan. The project's own `RAGNAROK_ChainPaths` are not read | `ahead`: how far the plan reaches. It must cover what ST looks at |
| ST | the days of the step are one solve, `st`, with the look-ahead of the step; `settle` pays | `every`: days solved together |

A shortage after an optimised LT or MT is reported and nobody is asked about it. An expected price is needed only to size a loan. A need of maintenance (`maintainable`) is placed by an optimised PASA only;
without one it is left out of the run, and the check says so. The check refuses, with the reason, `payment_rule` `as_offered` and a market rule that changes inside a step with an optimised ST, inflow scenarios with an
optimised MT, a `last_year` before the last year that a `whole` plan decides, and a plan of MT that ends before the time ST looks at.

A stage that is off gives nothing. What the later ones take in its place:

| Off | In its place |
|---|---|
| LT | the fleet of `RAGNAROK_Sim_state_assets`, or of the component sheets. Nobody decides to build or retire. On its date and as bookkeeping, a plant under construction comes into service (`online_year`), a stated `retire_year` ends one, a `waiting` project begins in its turn, and loans are served |
| PASA | nothing: no shortage is looked for and no operator is asked |
| MT | the outages of `RAGNAROK_MaintenanceSchedule` on their own dates (they count with MT too), and the yearly energy of a demand with its shape |
| ST | nothing: no prices, dispatch or income. Balances stay as stated, and interest on the account `debt` is not worked out. With LT on, the ledger has the yearly payments that need no income: fixed cost, building, loans |

**Past prices of LT.** For the earlier years a project looks back at, ST's results come first, then the rows of `RAGNAROK_SimOutlookValues`. A project for which one of these years has neither takes the price outlook of
its own start-up year in the place of all of them ([Price outlook without a daily market](#price-outlook-without-a-daily-market)); it is not mixed with the years that are there. For project $p$ decided in $Y$ with the
years $B_p$ to look back at, the simulated years $K$ and the stated years $V_p$:

$$ \text{years read}_p = \begin{cases} B_p & B_p \subseteq K \cup V_p \\ \{Y + L_p\} \text{ of the outlook} & \text{otherwise} \end{cases} $$

ASCII: `years[p] = B[p] if every y in B[p] is in K or V[p], else {Y + L[p]} of the price outlook`; $L_p$: lead (years).

The outlook is worked out once per LT step, for the start-up years of such projects only, and its remarks are in the notes of the step. So with `loop` the first year has the outlook and the next one the simulated days;
with `once`, or without ST, every year has it. Without LT it is asked for plants that wait to be built, whose loan is sized at that price. With no rows in `RAGNAROK_SimOutlookDays` there is no outlook: with ST after LT the
check stops the run and names both ways, `RAGNAROK_SimOutlookValues` and `RAGNAROK_SimOutlookDays`. Without ST such a project has a WACC and a needed price and no expected price; a rule that reads the expected price
leaves it out of the choice, and a loan that is sized at that price stops the run with the sheets, row and columns that are missing. A part of one's own is `outlook(tables, step, years)`, which gives the tables `prices`,
`dispatch` and `step` in the shape of ST's results, and remarks.

**Order of the years.** Setting `order`. `loop`, also when it is not stated: LT, PASA, MT and ST of a time, then the next LT, which sees their results. `once`: LT (with PASA) decides all years first; then the
years are run one by one, each with the fleet, the loans and the books LT left for it. LT then has no result of ST: it reads the rows of `RAGNAROK_Sim_seen`, `RAGNAROK_SimOutlookValues` and the price outlook.
The policy set is a setting of the whole run in both.

**How often and how far.** Setting `timing`, for each stage that runs:

| Stage | `every` (not stated) | `ahead` | `hours` |
|---|---|---|---|
| LT | years (1) | years; the last day is given to finance, the price outlook and the actors (`look_to` of the step). No rule reads it yet, and the check says so | time steps of PASA of the year; finance uses those of ST where it reads ST's results, else these |
| PASA | months (12), only where neither LT nor MT runs; otherwise it follows them | months, same condition | time steps of PASA, not stated = those of the stage it follows |
| MT | months (1) | months: PASA looks at them too, with the outages decided so far | time steps of the PASA of the month |
| ST | days (1) | days: the dispatch solves them too and only the step's own days are kept, which matters to storage, starts and ramps | time steps of demand, dispatch, prices and ledger |

One round of the loop is the interval of LT, without LT the longest interval of the stages that run. A stage above must not decide more often than one below. Steps stay within a calendar year. An ST step holds
days that follow each other and stand for the same number of days, and ends where MT decides again. What an owner learns of "yesterday" is then of the whole step, its payments carry the date of its first day, and the
rules of the market are read on that day. A step over the end of a month gives each month its own energy, and shares the money by energy. `ahead` counts calendar days and ends with the last snapshot of the year. Where
`lookahead_hours` of `RAGNAROK_SimMarket` is stated too, the longer one counts. A `monthly_demand` or an `outage` of an MT step of several months names its month in `time`; a blank one stops the run.

**Longer time steps.** For a block $B$ of snapshots of one day:

$$ \bar x_B = \frac{\sum_{t \in B} h_t\,x_t}{\sum_{t \in B} h_t}, \qquad h_B = \sum_{t \in B} h_t, \qquad \sum_B h_B \bar x_B = \sum_t h_t x_t, \qquad \max_B \bar x_B \le \max_t x_t $$

ASCII: `mean[B] = sum(h*x)/sum(h) over the block; h[B] = sum(h); energy stays; the peak is at most the old one`

$x_t$ is any series ($h_t$ in h). A block with a blank value stays blank. Ramp limits and minimum times are changed as in the optimisation chain (`loosen`). The input check gives the highest demand before and after. A
time step that is finer than the snapshots, or not a whole number of them, is refused. Nothing is picked: every hour counts, and a shortage or a price that lasts less than a step is not seen.

**Years between two decisions of LT.** With LT every $N > 1$ years the years between are run as always, without a decision to build or retire; PASA of the year is not repeated in them. Setting `years` runs fewer: year $r$ of
the $N$ (1 = the year of LT) stands for itself and the $n_r - 1$ years after it, with $\sum_r n_r = N$; a later year is not known before. A year $y$ that is not run is kept in the books like this:

| Of year $y$ | From |
|---|---|
| service dates, retirements, begin of building, loans drawn, interest and repayment of loans | its own dates and balances |
| fixed cost, building, opening and closing balances | its own fleet and books |
| payments of the days (energy, fuel, tariffs, contracts, taxes) | those of the year that stands for it, $L_{y,m} = \sum_{k \in m(r)} w_k\,L_{r,k}$, one row per month $m$ (`time` `YYYY-MM`) |
| settlement periods of a contract, certificates and obligations, carbon of the year, tariffs that follow cost, refunds | the quantities of $r$, with the terms and balances of $y$: [below](#years-not-run) |
| the lines: what is due by date, a stated plan, what a debt limit held back; yearly cost and grid fees | its own; no line is newly decided by least cost |
| interest on the account `debt` | its own balances, month by month |
| dispatch, prices, demand | not stored again. LT, statements and comparisons read those of the year that stands for it, dated in $y$; 29 February is left out where $y$ has none |

ASCII: `L[y,m] = sum over the days k of month m in year r of w[k]*L[r,k]`, $L$ in currency.

So a plant that comes into service in a year that is not run pays its fixed cost and loan from its own date and earns nothing until a year is run, and a retired one still shows its income. The step says which plants and
contracts differ from the year that stands for it. State more years where that matters.

<a id="years-not-run"></a>
**What goes on from year to year in a year $y$ that is not run** (`market_ledger/stand_in.py`; $r$ is the year that stands for it; test `test_market_year_not_run.py`). Copying the payments of $r$ would count a balance
twice, and leaving them out would lose it, so each is worked out for $y$:

| Of | Rule |
|---|---|
| a ppa settled by month or year | the sums $S_{c,p}$ of the period are those of $r$; the charge is worked out anew with the terms of $y$ and the credit that $y$ begins with |
| a ppa settled by hour | the payments of $r$; no more energy is made up than was paid for: $Y_c^y = \min(Y_c^r,\ K_c + X_c^r)$. Hours have lost their order, so a credit left over stays open |
| certificates, obligations | issued and counted energy as in $r$; share, penalty and bank of $y$. A certificate ends as many years after its issue as in $r$ |
| carbon paid by the year | the payments of the days of $r$ and what its end gave back or sold, once. The terms are those of $r$, since the prices and the output of its days go with them; a remark names the policy rows that differ in $y$ |
| a tariff that follows cost | the use of $r$ at the addition of $y$, below; its capacity part, the grid fees, the deficit and the tariff of $y+1$ from the sums of $y$ |
| refunds | those that the days of $r$ paid are of the year before $r$ and are left out; what $y-1$ left is paid on the use of $y$, and the end of $y$ works out its own |

$$ T_u^{y} = T_u^{r} + M_u^{r}\,(a_{g,y} - a_{g,r}) $$

ASCII: `T[u,y] = T[u,r] + M[u,r]*(a[g,y] - a[g,r])`. $T_u$: bill of a use (currency), $M_u$: its energy (MWh), $a_g$: addition of the rule to the stated tariff of its group (currency/MWh), $K$: energy paid for and not
taken, $X$: paid for and not taken in the year, $Y$: made up (MWh). Years with as many hours have exactly the payments they have when they are run with the same prices and output; a leap year differs by its day.

| Symbol | Meaning | Unit |
|---|---|---|
| $E_d$ | yearly energy of a demand, `annual_mwh` | MWh/year |
| $s_{d,t}$ | its shape at snapshot $t$ | - |
| $h_t$ | hours of a snapshot, column `generators` of `snapshots`, blank = 1 | h |
| $H_y$, $H_m$ | hours of the calendar year and month | h |
| $E_{d,m}$ | energy decided for month $m$ (`monthly_demand`) | MWh |
| $w_k$ | days that simulated day $k$ stands for | - |
| $S$, $n$ | seed of the run, number of the step | - |

**Use before it is moved.**

$$ P_{d,t} = \frac{E_d}{H_y}\,\frac{s_{d,t}}{\bar s_{d,y}}, \qquad \bar s_{d,y} = \frac{\sum_{t \in y} s_{d,t} h_t}{\sum_{t \in y} h_t} $$

ASCII: `P[d,t] = E[d]/H[y] * s[d,t]/mean_y(s[d]); mean weighted by h[t]`

A month with a decided energy keeps its shape and is scaled to that energy:

$$ P'_{d,t} = P_{d,t}\,\frac{E_{d,m}}{\bar P_{d,m}\,H_m}, \qquad \bar P_{d,m} = \frac{E_d}{H_y}\,\frac{\bar s_{d,m}}{\bar s_{d,y}} $$

ASCII: `P'[d,t] = P[d,t] * E[d,m] / (mean_m(P[d]) * H[m])`

The mean is over the snapshots of the series that exist, so a series with representative days gives the power of those days and not less.

**Weights.** With `days` = `all`, $w_k = 1$. With stated periods it is the weight of the period. Only the ledger multiplies by it: amounts and quantities of the day
are $w_k$ times those of one day. Yearly costs are for the whole year. When $\sum_k w_k$ is not the number of days of the year, the check says so; nothing is scaled.

**Seed.** Step $n$ gets the first 32-bit word of NumPy's `SeedSequence([S, n])`. It depends on nothing drawn before, so a run that is stopped and goes on
gives the same rows.

**What an owner learns.** For each of its assets, over yesterday (ST), a finished month (MT) or last year (LT):

$$ A_g = w\sum_t h_t m_{g,t}, \qquad I_g = \sum \text{payments received for } g - \text{payments made for } g, \qquad V_g = \text{fuel} + \text{commitment}, \qquad \text{margin} = \frac{I_g - V_g}{\sum_t h_t q_{g,t}} $$

ASCII: `A = sum h*m (MWh);  I = received - paid without fuel and commitment;  V = fuel + commitment;  margin = (I - V)/output`, in LT per MW and year

Yesterday is one day: its sums are divided by $w$. The owner also gets its own offers of yesterday (`offer_mw`, `offer_price`) and its output per snapshot
(`output_mw`), and what it could not sell in each: too dear (`refused_price_mw`) or held back by the grid (`refused_grid_mw`), as the dispatch gives them; everyone gets what all generators sold without grid limits, $\sum_g m_{g,t}$ (`sold_mw`). On a day $D$ on which `offers_published` is `yes`, all see the
offers of the newest simulated day $D'$ with $D' + N \le D$ (`offered_mw`, `offered_price`; $N$ = `offers_published_after_days`); on any other day a row that shows them stops
the step. What the rules of the actors learn from this they keep in `state_memory`, and what they draw comes from the seed of the step.

**The first day.** Where demand goes is decided by prices of an earlier day. On a day with no such price in `seen` the `demand` rules are handed over switched off, and all use
stays as it is. A user who wants the first day decided states a first price in `RAGNAROK_Sim_seen` (name `price`, time a snapshot of an earlier day).

**Adequacy.** The clock calls a PASA function with the decisions carried out. When a returned shortage is above 0 MW, the actor named `operator` is asked once more,
and its answer replaces its first one. There is no second round. Every row PASA gives is kept in the table `pasa`, before and after that question, and each shortage is a
remark of the step with its region, MW, month and worst snapshot. Without an operator, or when it changes nothing, the run goes on and says so. A day of that month then loses
load at `shortage_value`, or stops when none is stated, and the error repeats what PASA found. Equations: [Market PASA](#market-pasa).

## Market PASA

Code: `backend/structure/stages/market_pasa/`, on the regions and cuts of the chain's PASA ([Transmission limits in PASA](#transmission-limits-in-pasa)).
Tests: `backend/tests/structure/test_market_pasa.py`, `test_market_all_parts.py`.

After the decisions of a year (LT) and of a month (MT) it asks whether load can be served in every snapshot that the year or month has, simulated or not. Nothing is optimised.
With one of the two off it looks after the other alone; with both off it looks once at every snapshot of each year, with the fleet and the outages the project states, and a shortage is reported without a question.

| Symbol | Meaning | Unit |
|---|---|---|
| $L_{r,t}$ | load of region $r$: the use of its demands before anyone moves it, a decided energy of the month in it | MW |
| $m$ | `pasa_margin`; 0 when it is not stated | share of the load |
| $P_g$, $\bar p_{g,t}$ | size of a plant with status `running`, and its available share | MW, - |
| $o_{g,t}$ | share that is out: `outage` decisions and `RAGNAROK_MaintenanceSchedule` | - |
| $S_{r,t}$ | what storage gives, from its level at the start of the step, charged from surplus only | MW |
| $c_{ab,t}$ | what lines, transformers and links carry from region $a$ to $b$ | MW |
| $h_t$ | hours of the snapshot | h |

For every set $A$ of regions, and with $k$ a month:

$$ V_{A,t} = \sum_{r \in A}\Big((1+m)L_{r,t} - \sum_{g \in r} P_g\,\bar p_{g,t}(1-o_{g,t}) - S_{r,t}\Big) - \sum_{a \notin A,\,b \in A} c_{ab,t}, \qquad U_t = \max\big(0, \max_A V_{A,t}\big) $$

$$ \sum_r U_{r,t} = U_t, \qquad \text{value}_{r,k} = \max_{t \in k} U_{r,t}, \qquad \text{mwh}_{r,k} = \sum_{t \in k} h_t U_{r,t} $$

ASCII: `V[A,t] = sum_{r in A}((1+m)*L - sum P*pmax*(1-o) - S) - sum c[a,b] into A;  U[t] = max(0, max_A V);  value[r,k] = max_t U[r,t];  mwh = sum_t h*U[r,t]`

$U_t$ is the least load that must be lost when power flows as in a transport network. Where one region alone is behind its lines, all of $U_t$ is its own. Where several could be
the one without, they share it: each region is first in line with the share of its load. The values of two regions may belong to different snapshots, so their sum can be above $U_t$.

**Regions.** Every bus, or the values of a column of `buses` (`pasa_region_column`), or a number of regions joined over the strongest ties (`pasa_regions`). $n$ regions have $2^n-1$ sets;
a list that does not fit into the free memory of the machine stops with that text. Limits inside a region are not seen.

**Counted only when stated.** `pasa_margin`; and with `pasa_reserve` = `yes` the operating reserve of the market (`reserve.<item>`), held as in the chain's PASA.

**Not counted.** Random outages, also those of `outage_sample`; voltage angles and losses of lines; ramps, minimum output and must-run or maximum rules (`RAGNAROK_SimMustRun`); how much fuel
there is; demand that could move or be reduced; a store without a link to an electric bus. The first five leave a shortage that a day can still have; the last two one that a day may avoid.

Checked by hand: S uses 210 MW and has 100 MW and a line of 100 MW, so with 200 MW out it lacks 10 MW while N has power to spare; without the 300 MW of N the system lacks 10 of 310 MW; 10 % margin on
231 MW leaves 31; a battery of 60 MWh halves a shortage of 10 MW over 12 h. In the three-year run the load that the real dispatch loses is what PASA found before.

**Margin in MW.** The load of the test is $(1+m)L_{r,t} + M\,L_{r,t}/\sum_q L_{q,t}$. ASCII: `(1+m)*L + M*L/sum(L)`. $m$: `pasa_margin`; $M$ (MW): `pasa_margin_mw`, plus the size of the largest generator that runs with `pasa_margin_largest`.

## Market ledger

Code: `backend/market/market/companies/market_ledger/`. Tests: `backend/tests/market/market/test_market_ledger.py` (two regions, a loan, a contract for difference; all by hand).
Every payment has a payer and a receiver, so all payments add up to 0 with `outside` counted.

| Symbol | Meaning | Column | Unit |
|---|---|---|---|
| $q_{g,t}$, $m_{g,t}$ | output, and output without grid limits | `dispatch.mw`, `market_mw` | MW |
| $\hat q_{g,t}$ | what it could produce | `dispatch.available_mw` | MW |
| $\pi_{b,t}$ | price at the bus of $g$: `smp` (`uniform`) or `zone` (`zonal`) | `prices.value` | currency/MWh |
| $c_{g,t}$ | running cost: `dispatch.cost`, blank = from the plant | | currency/MWh |
| $K_g$ | start-up and other costs of the day not per MWh | `dispatch.commitment_cost` | currency |
| $P_{d,b,t}$ | use of a demand at a site | `demand.mw` | MW |
| $\kappa$, $Q$ | contract price and quantity | `price`, `quantity` | currency/MWh or currency/MW/year; MW or MWh/year |
| $h_t$, $w$ | hours of a snapshot, days the day stands for | `step.weight` | h, - |

**Energy.** What no contract has taken is sold to and bought from the market's `buyer`:

$$ R_g = w\sum_t h_t \big[ \min(q_{g,t}, m_{g,t})\,\pi_{b,t} + \max(q_{g,t}-m_{g,t}, 0)\,u_{g,t} + \max(m_{g,t}-q_{g,t}, 0)\,\max(\pi_{b,t}-c_{g,t}, 0) \big] $$

ASCII: `R[g] = w * sum_t h[t] * ( min(q,m)*price + max(q-m,0)*u + max(m-q,0)*max(price-c,0) )`

$u$ is $c$, $\pi$ or 0 for `constrained_on` = `cost`, `price`, `none`. The last term is there only with `constrained_off` = `lost_margin`. Storage is paid for what it
does ($m = q$). A link from a fuel to an electric bus is a plant: $q$ is what it delivers at `bus1`, $b$ is `bus1`, and $c$ must come from the dispatch, with the fuel in it. The plant pays $w(\sum_t h_t \max(q,0)\,c + K_g)$ to `outside`. A user pays $w\sum_t h_t P_{d,b,t}\,\pi_{b,t}$.

**As offered.** With `payment_rule` = `as_offered` the seller's own offer $o_{g,t}$ (`dispatch.offer_price`, currency/MWh) takes the place of $\pi_{b,t}$ in $R_g$, and
every user, also storage that charges, pays the same mean price of the hour in all regions:

$$ \bar\pi_t = \frac{\sum_g o_{g,t}\,m_{g,t} + \sum_c \kappa_c x_{c,t}}{\sum_{d,b} P_{d,b,t}} $$

ASCII: `mean[t] = (sum_g o*m + sum_c k*x) / sum P`

Here $m$ is without the output that a contract took, $x_{c,t}$ is the output the market's `buyer` took under a `ppa`, and $P$ is without the use a `ppa` covers. So users
pay the sum of the accepted offers, and what the grid changes stays with the `buyer`, as with a market price. A `cfd` still compares with $\pi$. Storage and other
plants without an offer have their running cost as $o$, so storage earns nothing above that cost.

**Contracts**, in this order; $x_t$ is what the contract covers in an hour, at most $Q$ MW, or everything from the first hour of the year until $Q$ MWh are used up:

| Kind | Covers | Payment for the day |
|---|---|---|
| `ppa` | output of the seller; with a consumer as buyer, at most its use in the same hour | $w\sum h_t x_t \kappa$, in place of the market |
| `tariff` | use of the buyer | $w\sum h_t x_t \kappa$; a seller other than the market's `buyer` pays that one $w\sum h_t x_t \pi$ |
| `reduction` | reduction that was called | $w\sum h_t x_t \kappa$, in place of the market |
| `cfd` | output or use it names, or a fixed $Q$ MW | $w\sum h_t x_t (\kappa - \pi)$; below 0 the seller pays |
| `capacity` | $\hat q$ of the seller | $w\sum h_t x_t \kappa$ |

ASCII: `cfd = w * sum_t h*x*(k - price)`; the others `w * sum_t h*x*k`

With a price per MW and year (`tariff`, `reduction`, `capacity`) the payment is $\kappa\,w\sum_t h_t x_t / H_y$. ASCII: `k * w * sum_t h*x / H[y]`

**Certificates.** Where the policy has `rec_price`, `rec_weight` and `rec_payer` for a plant, the payer pays, beside the market price,

$$ C_g = w\,w_g P^{REC}_g \sum_t h_t \max\big(\min(q_{g,t}, m_{g,t}) - x_{g,t},\ 0\big) $$

ASCII: `C[g] = w * weight * P_rec * sum_t h * max(min(q,m) - x, 0)`

$P^{REC}_g$: `rec_price` (currency/MWh), $w_g$: `rec_weight` (-), $x_{g,t}$: output of $g$ under a `ppa` or a `cfd` (MW). A contract price is the whole income of its energy. What the grid asks for beyond
the market ($q > m$) and what it holds back earn none. The reason in the ledger is `certificates` and the subject is the plant, so its owner sees it in `income` and `margin`; `price` does not hold it.
The rows are those of the year the plant was decided where that is known, else of the year of operation, and the amount is paid as stated, without inflation, like a contract price. Offers and dispatch do not change.

**Moved demand.** Its owner pays to `outside`, with `factor` the MWh used at the other site per MWh taken away from home:

$$ w\sum_t h_t \frac{P_{d,b,t}}{\text{factor}}\,\text{cost} \ \text{(to site } b), \qquad w\,\text{shift\_cost}\sum_t h_t \max(P^{base}_{d,t} - P^{done}_{d,t}, 0) $$

ASCII: `move = w * sum_t h*P/factor*cost;  shift = w * shift_cost * sum_t h*max(base - done, 0)`, done = work of the hour at all sites (MW at home)

**End of the year.** For a plant of $M$ MW with fixed cost $f$ (currency/MW/year), building cost $\chi$ and connection cost $\chi^c$ (currency/MW), online in year $o$, and `building_years` $n$:

$$ F = f M \ \text{(running plants)}, \qquad C_y = \frac{(\chi+\chi^c) M}{n} \ \text{for } o-n \le y < o, \qquad C_o = (\chi+\chi^c) M \ \text{if } n \text{ is blank} $$

ASCII: `F = f*M;  C[y] = (chi + chi_c)*M/n for o-n <= y < o;  all in o when n is blank`

A loan moves the amounts of its rows in `state_loan_payments`: `drawn` to the borrower, `interest` and `repaid` to the lender. The account `debt` pays its balance
times `rate` (1/year).

**Balances.** With the net payments $N_a$ of a call (currency):

$$ \text{cash}' = \max(0,\ \text{cash} + N_a), \qquad \text{debt}' = \text{debt} + \max(0,\ -(\text{cash} + N_a)) $$

ASCII: `cash' = max(0, cash + N);  debt' = debt + max(0, -(cash + N))`

Cash left over does not repay `debt` by itself. In a statement, the change of cash less the change of debt less the net payments is 0.
Not booked: subsidies and taxes. A carbon price alone reaches the books through the running cost (`fuel`, to `outside`); with a floor, a paid share, free allowances or a receiver it is booked by itself, and then it is not in `fuel`.

Checked by hand: the two regions of [market-exchange.md](market-exchange.md) §6, day 1 at one price and day 2 at zonal prices.

## Carbon price with a floor and free allowances (market simulation)

Code: `market/policy/carbon/carbon.py` (every formula here), used by `market_dispatch/supply.py`, `project_finance/`, `market_baseline/system.py` and `market_ledger/allowances.py`. Tests by hand: `test_market_carbon.py`.
A plant or project that only has `carbon_price` does not come here: every tonne costs that price, in the running cost, as before.

**Price of a tonne** in year $y$:

$$ p = \max(P, F), \qquad (a, u) = \begin{cases} (P,\ \max(F-P, 0)) & \text{the floor has a receiver of its own} \\ (\max(P,F),\ 0) & \text{else} \end{cases} $$

ASCII: `p = max(P, F);  a = P, u = max(F - P, 0) with carbon_floor_receiver;  else a = max(P, F), u = 0`

**What a plant pays in a year**, with its free allowances $N$:

$$ N = \begin{cases} (1-\beta)(b\,Q + A) & \text{a benchmark or an amount is stated} \\ (1-\beta)\,E & \text{else} \end{cases}, \qquad C = p\,\max(E - N, 0) - \sigma\,a\,\max(N - E, 0) $$

ASCII: `N = (1-beta)*(b*Q + A), or (1-beta)*E;  C = p*max(E-N, 0) - sigma*a*max(N-E, 0)`

So $C = p\,(E-N)$ as long as the plant is short. What is left is sold at the allowance price $a$, not at $p$: the charge on top is a tax on emissions, and nobody gets it back for an allowance.

**What the offered cost holds** for one MWh with emissions $r$:

$$ c = \begin{cases} p\,r\,(\beta + s(1-\beta)) & \text{no benchmark, no amount} \\ p\,(r - (1-\beta) b) & r \ge (1-\beta) b \\ -\sigma\,a\,((1-\beta) b - r) & \text{else} \end{cases} $$

ASCII: `c = p*r*(beta + s*(1-beta));  with b or A: c = p*(r - (1-beta)*b), or -sigma*a*((1-beta)*b - r) below 0`

- A **benchmark** comes with every MWh, so it lowers the cost of one more MWh and can change the merit order.
- A **yearly amount** $A$ is the same whatever the plant does. It is not in $c$: dispatch and price are those without it, and the plant is only richer. An allowance used is one not sold, so $c$ keeps the full price.
- With a **share** alone the free part follows the emissions of the plant itself. Whether its value is in the offer is the market rule `carbon_in_offer`: `full` ($s = 1$, what the allowance would bring), `paid` ($s = 0$), `share` ($s$ = `carbon_offer_share`).
  The rule changes the offers, the price and who runs, never what a tonne costs: the ledger always books $C$.

| Symbol | Meaning | Where | Unit |
|---|---|---|---|
| $P$, $F$ | market price, floor | `carbon_price`, `carbon_floor` | currency/t |
| $a$, $u$, $p$ | allowance price, charge on top, both together | | currency/t |
| $\beta$ | share to be bought; without a row 1, or 0 where a benchmark or an amount is stated | `carbon_paid_share` | - |
| $b$, $A$ | free allowances per MWh, per year (per MW: times the size) | `carbon_free_benchmark`, `carbon_free_amount` | t/MWh, t/yr |
| $\sigma$ | 1 with a buyer of what is left, else 0 (it lapses) | `carbon_surplus_buyer` | - |
| $E$, $Q$, $r$ | emissions, output, emissions per MWh | `co2`, or `co2_emissions` of the carrier over the efficiency | t, MWh, t/MWh |
| $s$ | counted share of the value of free allowances | `carbon_in_offer`, `carbon_offer_share` | - |

**Ledger.** Every payment is between the owner of the plant and the stated receiver, so all payments add to 0. With the year so far (days with the days they stand for), a day pays for the change of what is short:

$$ B_d = (E_{1..d} - N_{1..d})^+, \qquad \text{carbon} = a\,(B_d - B_{d-1}), \qquad \text{carbon\_floor} = u\,(B_d - B_{d-1}) $$

ASCII: `B[d] = max(E - N, 0) of the year so far; carbon = a*(B[d] - B[d-1]); carbon_floor = u*(B[d] - B[d-1])`

A change below 0 is given back by the receivers under the same reason, with a quantity (t) below 0, so what a receiver got less what it paid under a reason is its income. The end of the year counts the yearly amount, gives back what was paid for it, and books the sale of what is left, `carbon_surplus` $= \sigma a (N-E)^+$ (ASCII: `sigma*a*max(N-E, 0)`).
Together the payments of a year are $C$. The sums of the year so far are kept in `state_carbon`.
Of a year of which only a part is simulated, the same part of $A$ counts: hours simulated, with their weights, over the hours of the year. `market_ledger.allowances.carbon_income(ledger)` gives, by receiver and year, what came in, what was given back and paid for bought allowances, and the net amount.

**Finance.** For operating year $t$ of a project, with the index $x(t)$ of the other running costs:

$$ O_t = x(t)\,\big(F_{fix} + v\,E^{paid} + C_{Y+t-1}(E^{paid},\ r\,E^{paid})\big), \qquad v^{level} = v\,x(0) + \frac{\sum_t x(t)\,C_{Y+t-1}\,(1+r_e)^{-t}}{E^{paid} \sum_t (1+i)^t (1+r_e)^{-t}} $$

ASCII: `O = x*(F_fix + v*E + C[year]);  v_level = v*x(0) + sum(x*C/(1+re)^t) / (E * sum((1+i)^t/(1+re)^t))`

$E^{paid}$: energy (MWh/MW/yr), $r_e$: return of equity, $v^{level}$: the constant variable cost of the same worth, used for the yearly cost of a project in the baselines. An amount in t/year is for the whole project and is shared over its MW.
Whether a project would have run last year (`sells` = `in_merit`) is asked with $c$ of the year, not with $C$. A plant that stands is judged by the payments of its ledger, so its `margin` holds $C$, also what is settled at the end of the year.

*After the last stated year.* These rows hold by year of operation, for projects too. A row without `to_year` holds for all later years. In a year without a `carbon_price` row a tonne costs nothing, and the result names those years.
A policy with only `carbon_price` keeps its old rule for a project: the price of the year of the decision holds for the whole life.

**Not in it.** The baselines count $c$ in the choice and $\beta p r$ (or the marginal cost with a benchmark) as carbon payments; a yearly amount is not in that sum, and the result says so. Allowances are not kept for later years, and $P$ is stated, not found from a cap.
Benchmarks and amounts are for plants, not for the supply of a fuel: there they stop the run.

## PPAs and the RPS (market simulation)

Code: `market/market/contracts/contract_terms.py`, `market/market/companies/market_ledger/periods.py` and `certificates.py`, `market/market/companies/project_finance/coverage.py`, `contract_price.py` and
`certificate_income.py`, `market/contracts/market_contracts/`. Tests by hand: `test_market_contract_terms.py`, `test_market_contract_finance.py`, `test_market_contract_matching.py`, `test_market_obligations.py`.

**A settlement period of a ppa.** Sums over the simulated hours of an hour, month or year, each with the days it stands for:

$$ Q^{st} = \sum_t w h_t \bar q_t, \quad Q^{of} = \sum_t w h_t s_t, \quad Q^{tk} = \sum_t w h_t \min(s_t, d_t), \quad Q^{c} = \min(Q^{of}, Q^{st})\ \text{as produced, or}\ Q^{st}\ \text{fixed} $$

ASCII: `Q_st = sum w*h*q; Q_of = sum w*h*s; Q_tk = sum w*h*min(s,d); Q_c = min(Q_of, Q_st) or Q_st`

$$ M = \min(\alpha Q^{c}, Q^{of}), \quad X = \max(M - Q^{tk}, 0), \quad Y = \min(K, \max(Q^{tk} - M, 0)), \quad B = p\,(Q^{tk} + X - Y), \quad K' = K + X - Y $$

ASCII: `M = min(top*Q_c, Q_of); X = max(M - Q_tk, 0); Y = min(K, max(Q_tk - M, 0)); bill = p*(Q_tk + X - Y); K' = K + X - Y`

$$ S = \max(\beta Q^{st} - Q^{of} - G,\ 0), \qquad \text{penalty } p^{pen} S, \quad \text{or the seller pays } \bar\pi S \text{ and the buyer } p\,S $$

ASCII: `S = max(least*Q_st - Q_of - G, 0); penalty = p_pen*S; replacement: seller pays mean(price)*S, buyer pays p*S`

| Symbol | Meaning | Column | Unit |
|---|---|---|---|
| $\bar q_t$, $s_t$, $d_t$ | stated quantity, output offered, use of the buyer | `quantity` | MW |
| $\alpha$, $\beta$ | take-or-pay share, minimum supply | `take_or_pay`, `min_supply` | - |
| $M$, $X$, $Y$, $K$ | least energy paid for, paid and not taken, taken against credit, credit (only `carry_over`, else 0) | | MWh |
| $G$ | output the grid held back, where `curtailment_counts` | `refused_grid_mw` | MWh |
| $S$ | energy missing from the minimum supply | | MWh |
| $p$, $p^{pen}$, $\bar\pi$ | contract price, penalty, mean market price of the hours in which it was missing | `price`, `shortfall_price` | currency/MWh |
| $w$, $h_t$ | days a day stands for, hours | | -, h |

$Q^{tk}$ is paid day by day, the rest when the period is over: a month on the first simulated day after it, a year and whatever is open at the end of the year. Hours that are not simulated are in none of the
sums. Energy paid for and not taken is sold in the market; the money goes to the seller, or with `untaken` = `buyer` to the buyer. A credit left when the contract ends lapses. Reasons in the ledger: `ppa`,
`take_or_pay`, `carry_over`, `resale`, `shortfall`, `replacement`, `grid_charge` (energy through the grid), `other_charge` (all energy taken). An on-site ppa gives its site $\min(s_t, d^{site}_t)$ whatever the
price is (a floor under the output of the plant, which is at the bus of the site); the market has the rest.

**The same in the finance.** Before a project is built its ppas are laid over a typical year in the order of the table, each on what the ones before left:

$$ s_{c,t} = \min\Big(\sum_{g \in c} \big(P_g a_{g,t} - \sum_{k<c} x_{k,g,t}\big),\ Q_c\Big), \qquad x_{c,t} = \min\Big(s_{c,t},\ d_{b,t} - \sum_{k<c} x_{k,b,t}\Big) $$

ASCII: `s[c,t] = min(output left, Q[c]); x[c,t] = min(s[c,t], use left of the buyer)`

$P$: size (MW), $a$: availability (-), $x$: taken (MW). A project whose ppas state none of the optional terms keeps the older rule: its ppas cover its energy up to their quantity, whatever the buyer uses.

**Lowest price of a seller.** For a project, $NPV^E(p)$ is the profit of equity at the contract price $p$ with the loan the contract brings, and $NPV^E_0$ that of its best other way:

$$ p^{low}:\ NPV^E(p^{low}) = NPV^E_0 \ \text{ if } NPV^E_0 \ge 0, \qquad NPV^E(p^{low}) = 0 \ \text{ else} $$

ASCII: `p_low: NPV_E(p_low) = NPV_E0 if NPV_E0 >= 0, else NPV_E(p_low) = 0` (currency/MW)

For a plant that stands, whose investment is spent, with $F^0 + F^1 p$ the penalties and the payments for energy not taken, $Q^s$ the energy that leaves the market and $r^o$, $r^c$ its certificate income
in the market and under the ppa (currency/MWh):

$$ p^{low} = \frac{\sum_y (\pi + r^{o})\,Q^{s}_y - \sum_y (F^0_y + r^{c}\,Q^{tk}_y)}{\sum_y (Q^{s}_y + F^1_y)} $$

ASCII: `p_low = (sum (pi + r_o)*Q_s - sum (F0 + r_c*Q_tk)) / sum (Q_s + F1)`

**Highest price of a buyer.**

$$ p^{high} = \frac{\sum_y v^y \Big[\sum_t h_t\big(x^{on}_t T^{on}_{y,t} + x^{gr}_t (T_{y,t} - g)\big) + (u - o)\,Q^{tk}_y + R_y\Big]}{\sum_y v^y\,Q^{p}_y}, \qquad v = \frac{1}{1+\rho} $$

ASCII: `p_high = sum v^y*[sum h*(x_on*T_on + x_gr*(T - g)) + (u - o)*Q_tk + R] / sum v^y*Q_p`

$T$: supply tariff no longer paid, by hour and year (currency/MWh), $x^{on}$, $x^{gr}$: MW taken at the site and through the grid, $g$, $o$: grid and other charges, $u$: `renewable_value` (0 where the seller keeps
the certificates; currency/MWh), $R$: penalties, replacement and resale received (currency), $Q^p$: energy paid for (MWh), $\rho$: `discount_rate` (1/yr), needed where the years differ.

**Who signs.** Of the pairs with $p^{low} \le p^{high}$ the one with the largest gain signs, and every pair with the same plant or buyer is worked out again on what is left, until none fits:

$$ G_{ij} = (p^{high}_{ij} - p^{low}_{ij})\,Q_{ij}, \qquad p = p^{low} + \sigma\,(p^{high} - p^{low}) $$

ASCII: `gain = (p_high - p_low)*Q; price = p_low + sigma*(p_high - p_low)`

$Q$: energy taken in the first year (MWh), $\sigma$: share of the seller (0, 1, 0.5 or `ppa_seller_share`). This takes the best pair at each step; it does not search for the set of contracts with the largest sum.

**Obligation and certificates.** Over the simulated days of a year,

$$ I_k = \omega_k \sum_t w h_t q_{k,t}, \qquad O_{a,o} = \alpha_o \sum_t w h_t b_{a,t}, \qquad D(p) = \sum_{o:\,P_o \ge p} (O_{a,o} - H_a)^+, \qquad S(p) = \sum_{k:\,a_k \le p} I_k $$

ASCII: `issued = weight*sum(w*h*q); owed = share*sum(w*h*base); D(p) = still owed at penalties >= p; S(p) = offered at p or less`

$$ p^* = \max P_o \ \text{of who is not served, when certificates are short}; \quad \text{else the last ask that is traded}; \quad 0 \ \text{when nobody buys} $$

ASCII: `price = highest penalty left unserved, else last ask traded, else 0`

$\omega$: `weight` (certificates/MWh), $q$: output (MW), $\alpha$: `share` (-), $b$: generation, use or sales under a tariff (MW), $P$: `penalty_price`, $a$: `ask_price` (currency/certificate), $H$: certificates the
actor holds itself, which serve first. With `certificate_price_rule` = `stated` the price is typed; who has a penalty of at least the price buys, who asks no more sells, and the longer side is cut in proportion.
What is missing pays $P$. Reasons in the ledger: `certificates` and `certificate_shortfall`, at the end of the year.

One MWh gives certificates once. $q$ is the output without a contract; energy under a ppa or cfd gives them to whom `under_ppa` and `under_long_contract` say; and energy for which a policy pays `rec_price` gives
them to its payer. A project expects

$$ r_y = \frac{\omega\,p^{c}}{E}\Big[(E\lambda - Q^{ppa}_y - Q^{cfd}_y)^+ + Q^{ppa}_y\,[\text{seller}] + Q^{cfd}_y\,[\text{seller}]\Big] $$

ASCII: `r = weight*price/E*[max(E*let_out - Q_ppa - Q_cfd, 0) + Q_ppa*(seller has them) + Q_cfd*(seller has them)]`

in currency/MWh, with $E$ the energy paid for and $Q$ that under contracts (MWh/MW/yr), $\lambda$ the share the grid lets out (-) and $p^c$ the stated price or the one found last. The first term is 0 where a policy pays for the certificates.

Checked by hand: a plant that makes 960 MWh a day against an obligation of 600 (ask 10, penalty 40: price 10; ask 50: nobody buys, $600 \cdot 40$) and of 1,200 (price 40, 240 missing).

## Grid finance, tariffs that follow cost, and refunds (market simulation)

Code: `market/market/companies/project_finance/grid.py`, `debt.py`, `structure/stages/market_baseline/line_answer.py` and `market/market/companies/market_ledger/grid.py`, `supply_tariff.py`, `refunds.py`; the rules and who is in a group: `market/market/contracts/tariff_rules.py`, `refund_rules.py`.
Tests by hand: `test_market_grid_finance.py`, `test_market_line_answer.py`, `test_market_supply_tariff.py`, `test_market_refunds.py`. Without their sheets nothing of this is done.

**Yearly cost of the grid.** An investment of $K$ is paid in equal parts at the end of its $n$ years of building. A share $s_i$ comes from source $i$. With interest while it is built, and with what the
loans and the owner's money need over the life $L$:

$$ V_i = \frac{s_i K}{n} \sum_{j=0}^{n-1} (1+r_i)^j, \qquad A = \frac{V_{own} + \sum_i V_i\,c(r_i, T_i)\,a(\rho, T_i)}{a(\rho, L)} $$

ASCII: `V[i] = s[i]*K/n*sum_{j<n} (1+r[i])^j; A = (V_own + sum V[i]*c(r[i],T[i])*a(rho,T[i]))/a(rho,L)`

$c$ and $a$ are the capital recovery factor and the annuity factor of [Discounting, annuity, rate of return and WACC](#discounting-annuity-rate-of-return-and-wacc).

$$ G_y = \sum_{\text{in operation}} (A + o\,P) $$

ASCII: `G[y] = sum (A + o*MW)`

| Symbol | Meaning | Column | Unit |
|---|---|---|---|
| $K$ | cost of the MW added, or the value left of what stands | `capex`, `value` | currency |
| $s_i$, $r_i$, $T_i$ | share, rate and term of a source | `share`, `rate`, `years` | -, 1/yr, yr |
| $\rho$ | rate of the owner's own money; where there is none, the mean rate of the loans by share | `rate` | 1/yr |
| $n$, $L$ | years to build, life | `lead_years`, `life_years` | yr |
| $A$, $G$ | recovery of one investment, yearly cost of the grid | `recovery`, `cost` | currency/yr |
| $o$, $P$ | operation, size | `fixed_cost` | currency/MW/yr, MW |

The public part of a policy set comes first and the owner's sources share the rest: with a public share $g$ source $i$ has $s_i (1-g)$. A grant is in no recovery; a public loan is, at its own rate. Costs
are without inflation, so the rates are real ones. Reasons in the ledger: `building`, `grant`, `loan`, `interest`, `principal`, `fixed_cost`.

Checked by hand: 1,000 over 2 years at 10 % costs $1000/(1/1.1 + 1/1.21) = 576.19$ a year, with own money and with a loan of the same term.

**Which lines are widened.** The user states only what a MW of a line costs, its life, lead time and finance; which line, when and how many MW comes from LT, and cost, debt and tariff follow from what is
begun. An optimised LT decides the lines itself. Where the actors decide, the owners of the lines answer after all companies have decided (and after an operator who is asked again), by `line_rule` of
`RAGNAROK_SimMarket`; the actors see the wider lines in the next year.

* `plan`: the MW of `RAGNAROK_SimLinePlan` that are due by the year in which the line would come online and that nobody has begun. What is late begins at once, with a note.
* `optimise`: the problem of the optimisation baselines with the lines as the only decisions, for the year $y + n$ in which they come online, with the hours and settings of `RAGNAROK_SimBaseline`
  (`time`, `demand`, `series_year`, `last_year`, ...). Plants, what is being built, the decisions of this year and demand are given; nothing after $y + n$ is looked at. Lines with different lead times are
  solved one after the other, the shortest first.
* Not chosen: `plan` where a plan is stated, otherwise no line. The check of the inputs says which.

$$ \min_{e \ge 0} \sum_\ell A_\ell e_\ell + \sum_t w_t \Big(\sum_g c_{g,t} q_{g,t} + V u_t\Big), \qquad \Pi_\ell \le e_\ell \le \bar E_\ell $$

ASCII: `min sum A*e + sum_t w*(sum c*q + V*u); plan <= e <= most MW left`

$A_\ell$ (currency/MW/yr) is the yearly cost above for 1 MW begun this year where the project says who finances the grid, and the annuity at `rate` where not, in every way of LT alike. The other symbols are those of
the optimisation baselines.

**Debt limit.** The same for every actor, for plants and for lines. Something is begun only if

$$ D = b_0 + \sum_{\text{loans}} \Big(B + \sum_{v \ge y} d_v\Big) + \max\Big(0,\ \sum_{v \ge y} c_v - \sum_{v \ge y} (d_v - i_v) - M\Big) \le \bar D $$

ASCII: `D = debt account + sum over loans (balance + drawn later) + max(0, still to pay - loans to come - cash) <= limit`

$b_0$: the account `debt`, $B$: principal on the first day of the year, $d$, $i$: drawn in a later year of building and the interest lent with it, $c$: payments for what is being built less grants, $M$: cash (all currency).
Without a cash account the last term is left out. A plant that does not fit waits with the reason in `note` of `state_assets`, and the next in the queue may go; a line is `held` in `state_grid`. Both are due again
the next year. What each line would add is linear in its MW, so with `optimise` the limit is a constraint of the problem when the first answer does not fit: the solver then keeps the MW that save most for the money. Only
then is what is left used for the stated plan of that owner, by its year. With `plan` nothing is solved and the lines go by the year of their plan, then by their row; a line that does not fit waits as a whole.

Checked by hand: a MW that saves 40 × 8,760 = 350,400 a year is begun at a yearly cost of 0.9 of it and not at 1.1; two lines that save 40 and 20 per MWh under one limit; two owners and two sellers from building cost to
loan, grid fee and tariff.

**A tariff that follows cost.** What a seller had to cover in year $y$, what it missed, and what is due again:

$$ C_y = (1+\mu)\Big(\sum_{r \in costs} (paid_r - received_r) + G_y\Big), \qquad D_y = C_y + E_y - R_y, \qquad E_{y+1} = \sum_{v=y+1-n}^{y} D_v / n $$

ASCII: `C[y] = (1+mu)*(sum (paid - received) + G[y]); D[y] = C[y] + E[y] - R[y]; E[y+1] = sum of D[v]/n over the last n years`

The tariff that would have covered it, by group $g$, and the step towards it:

$$ e^*_g = \frac{\sigma T w_g}{\sum_h w_h M_h}, \quad k^*_g = \frac{(1-\sigma)\,T w_g}{\sum_h w_h \hat P_h}, \quad T = C_y + E_{y+1} - F_y; \qquad a' = a + f\,(e^*_g - s_g - a), \quad k' = k + f\,(k^*_g - k) $$

ASCII: `e*[g] = share*T*w[g]/sum(w*M); k*[g] = (1-share)*T*w[g]/sum(w*P); T = C[y]+E[y+1]-F[y]; a' = a + f*(e* - s - a); k' = k + f*(k* - k)`

With a limit $\ell$ both steps are cut in the same proportion until $|\Delta(s+a) + \Delta k\,\hat P_g/M_g| \le \ell\,|s + a + k\,\hat P_g/M_g|$.

| Symbol | Meaning | Column | Unit |
|---|---|---|---|
| $\mu$, $\sigma$, $f$, $n$, $\ell$ | margin, energy part, share of the gap closed in a year, years to recover, limit | `margin`, `energy_share`, `follow`, `recover_years`, `most_change` | -, -, -, yr, 1/yr |
| $C$, $R$, $D$, $E$ | cost, income under tariffs, deficit, what is due of earlier ones | `cost`, `income`, `deficit`, `due` | currency |
| $G$ | yearly cost of the lines of each owner the rule names (`line_owners`) less the grid charges that owner got; sellers that name the same owner share it by their sales | `grid` | currency |
| $F$ | income of tariffs that are stated per MW | | currency |
| $w$, $M$, $\hat P$ | weight, energy, sum of the highest MW of each use | `weight` | -, MWh, MW |
| $s$, $a$, $k$ | mean stated price of the next year, what is added to it, price of the highest MW | `stated`, `adder`, `capacity_price` | currency/MWh, currency/MWh, currency/MW/yr |

The added part is the same in every hour, so a tariff by hour keeps its shape. **The loop over the years:** the cost of $y$ sets the tariff of $y+1$; consumers see it when that year begins, in their
decisions and in their highest price for a ppa; what they then use sets the cost and the sales of $y+1$, and so the tariff of $y+2$. Nothing is solved again inside a year and no equilibrium is looked
for. Where consumers leave, the same cost falls on fewer MWh and the tariff rises again a year later; a small $f$ or a limit slows this down, and the deficit stays with the seller. The tariff may also
swing around cost, because it always answers to the year before.

Checked by hand over three years: following fully, by half and not at all, with the deficit each leaves.

**Refunds.** With the incomes $I$ of the payer under the stated reasons, less what it paid under them:

$$ W = \theta I \ \text{or}\ \bar W, \quad F = \min(W,\ I - \text{taken before}), \quad H = W - F \ \text{if somebody pays the rest, else } 0, \qquad x_u = (F + H)\,\frac{b_u}{\sum_v b_v} $$

ASCII: `W = share*I or the stated amount; F = min(W, what is left of I); H = W - F with a rest_payer, else 0; x[u] = (F+H)*b[u]/sum(b)`

$\theta$: `share` (-), $\bar W$: `amount` (currency), $b_u$: customers, sites, MWh bought or bill (currency) of a use $u$, $x_u$: its refund (currency). By the bill nobody gets more than its bill.

| `way` | `year_end` | `next_year` |
|---|---|---|
| `customer`, `site` | lump sum | lump sum on the first simulated day |
| `mwh` | lowers the price of a further MWh | lowers it, at a fixed rate until the money is used up |
| `bill` | lowers it, by $(F+H)/\sum b$ of the price | lump sum, by the bill of the year before |

What lowers the price at the margin is in `refund_per_mwh` of `seen` and in the highest price for a ppa; a lump sum is in `refund_lump` and in neither. When a consumer decides, a refund of the running year
is not known, so the rate of the last one is used. MWh under a ppa get no refund per MWh.

## The offers of a day as a game (market simulation)

Code: `backend/structure/stages/market_game/`. The search is Mago's (`model_game_players`, over `mago_ragnarok.game`); Ragnarok says what each set of markups earns.
Tests: `backend/tests/structure/test_market_game.py`, all by hand.

The players are the companies whose offer rule has a list of markups (`markup/1`, `markup/2`, ... in `RAGNAROK_SimRuleValues`). A profile $m$ is one markup of each.
All other decisions of the day stay as the rules make them.

| Symbol | Meaning | Unit |
|---|---|---|
| $m_i$, $M_i$, $n_i$ | markup of company $i$, its list, the length of it | currency/MWh, -, - |
| $\Pi_i(m)$ | payoff of company $i$ | currency/day |
| $A_r(m)$ | payment $r$ in the ledger of the day with these offers | currency |
| $w$ | days the simulated day stands for | - |
| $P$, $k$, $R$ | companies, starts, most rounds | - |

**Payoff.** The day is dispatched and settled as in a run, and a company earns what its statement would count for it, receipts less payments:

$$ \Pi_i(m) = \frac{1}{w}\Big(\sum_{r:\,to_r=i} A_r(m) - \sum_{r:\,from_r=i} A_r(m)\Big) $$

ASCII: `payoff[i](m) = ( sum of the payments to i - sum of the payments from i ) / w`

So line limits, contracts, `payment_rule`, both price rules, constrained-on and constrained-off payments, fuel and start-up costs count. Yearly and monthly payments are no
part of a day. An equilibrium is a profile with

$$ \Pi_i(m_i, m_{-i}) \ge \Pi_i(x, m_{-i}) \qquad \text{for every } i \text{ and every } x \in M_i $$

ASCII: `payoff[i](m) >= payoff[i](m with x in place of m[i]) for every company i and every listed x`

It holds for the listed markups and for that day only. It says nothing about markups between or beyond them, about offers that differ by hour or plant in ways the rule does not make, or
about what companies learn over many days.

**The state before the day.** From a stored run it is the state the run kept before that day (runs made before this feature did not keep it and say so). From the project it is the opening
state: no earlier day and no yearly or monthly decision has happened. Neither is changed; the game works on a copy.

**How many dispatches.** With $C = \prod_i n_i$ and $S = \sum_i (n_i - 1)$:

$$ N \le \min\big(C,\; k\,(F + R\,\rho)\big) + 1 $$

ASCII: `N <= min(C, k*(F + R*rho)) + 1`

| Search | $F$ | $\rho$ |
|---|---|---|
| `all` | $N = C + 1$ | |
| `round`, in turn | $1 + S$ | $(P-1)S$ |
| `least`, in turn | $1$ | $S$ |
| at once | $0$ | $1 + S$ |

The last dispatch is the day with every offer at the evaluated cost of its plant, to compare prices, running cost and payoffs with. Where the market does not take such offers (a
`price_floor` above a cost) the reason is shown in its place. There is no limit in Ragnarok; Mago takes at most 20,000 profiles for `all`. Only `all` proves which pure equilibria there are;
the other searches find where companies stop, or that they go round, or that they did not settle in $R$ rounds.

**Equal offers.** When two offers are equal, the costs are the same however the output is split, and the solver takes one split, not one in proportion. What a tie pays is therefore the
solver's choice. In the example below, 10 and 10 give 600 and 400 and not 500 each. The equilibria of the example do not depend on it, but others can: with a line limit that gives both companies the same
margin alone, whether a tie is an equilibrium depends on who gets the larger part. Where that matters, look at the payoffs of the profiles with equal offers, or make costs differ by a small stated amount.

**Rounding of payoffs.** MW are kept to 6 digits, so payoffs that are equal by hand can differ by about $10^{-6}$ MW times price and hours. Mago compares them exactly. `roundTo` (currency/day) rounds them first;
without it they have 6 digits. `gain` is what a company must win to move at all in a search by rounds.

**Example.** Two companies, 60 MW each at cost 10; use 100 MW for one hour; markups 0, 10, 20; one price. The dearer offer sells 40 MW and sets the price, the cheaper sells 60. Payoffs of A, B:

| A \ B | 0 | 10 | 20 |
|---|---|---|---|
| 0 | 0, 0 | 600, 400 | 1200, 800 |
| 10 | 400, 600 | 600, 400 or 400, 600 | 1200, 800 |
| 20 | 800, 1200 | 800, 1200 | 1200, 800 or 800, 1200 |

At a tie the company with 40 MW gains by moving, so the four equilibria are (20, 0), (20, 10), (0, 20), (10, 20). With `payment_rule` = `as_offered` the only one is (20, 20): 800 for the smaller part, against 600 for 60 MW at a markup of 10.

**A line changes it.** A at cost 10 in N, B at cost 12 in S with the use, price by zone. Without a limit the same four. With 50 MW from N to S, A cannot use the price of B: below it, A is paid its own offer for 50 MW
(0, 500, 1000), so (0, 20) and (10, 20) are gone, and (20, 0) and (20, 10) are left with 800 for A and 1080 for B.

## Renewable potential shared among buses

Code: `backend/component/renewables/siting/` (`sphere.py`, `share.py`, `raster.py`, `availability.py`, `mix.py`, `mix_plan.py`, `cut.py`, `plan.py`, `entry.py`, `hooks.py`). Tests: `backend/tests/component/renewables/test_siting_potential.py`, `test_siting_files.py`, `test_siting_cases.py`, `test_siting_mix.py`, `test_siting_mix_plan.py`, `test_siting.py`.
Ragnarok does not work out a potential. The user gives places $i$ (points or areas), each with a carrier and a greatest capacity; Siting shares them among buses, cuts what a bus gets into
plants, and writes the plants.

| Symbol | Meaning | Unit |
|---|---|---|
| $P_i$ | greatest capacity of place $i$, less what is built there where the user says so | MW |
| $u_i$, $v_b$ | place and bus as unit vectors from the centre of the sphere | - |
| $R$ | radius of the sphere, 6371 | km |
| $d_{i,b}$ | distance | km |
| $D$ | greatest distance the user states, or none | km |
| $A_i$, $A_{i,b}$ | surface of an area, and of its part nearest to bus $b$ and within $D$ | km2 |
| $s_{i,b}$ | share of place $i$ that bus $b$ gets | - |
| $L_b$ | mean load at a bus | MW |
| $B_i$ | buses that take part and have the region of place $i$ | - |
| $S$ | greatest size of one plant, or none | MW |
| $m_{k,j}$ | MW that plant $k$ holds of part $j$ | MW |
| $x$ | availability in a snapshot (0-1), distance (km) or overnight cost (currency/MW) | |
| $c_k$, $r$, $K_k$ | overnight cost of a plant, connection cost per distance, both together | currency/MW, currency/MW/km, currency/MW |
| $\bar P_k$, $P_{k,y}$ | size of plant $k$; capacity of its copy of building year $y$ | MW |
| $S_{b,c}$ | what stands at bus $b$ of carrier $c$ | MW |

**Distance** is that of the sphere, never of degrees:

$$ d_{i,b} = 2R \arcsin\frac{|u_i - v_b|}{2} $$

ASCII: `d[i,b] = 2 R arcsin(|u[i] - v[b]| / 2)`

**Nearest bus.** A point goes whole to its nearest bus. An area is split along the lines that are as far from one bus as from another. On the sphere such a line is a great circle, the
plane $u \cdot (v_b - v_a) = 0$. In a gnomonic projection great circles are straight, so the split is a cut of polygons by half-planes and has no error beyond rounding. The surface of each part is
measured in the Lambert azimuthal equal-area projection around the area. The MW go with the surface:

$$ s_{i,b} = \frac{A_{i,b}}{A_i}, \qquad A_{i,b} = \big|\{u \in i : u \cdot v_b \ge u \cdot v_{b'}\ \forall b',\ d(u, v_b) \le D\}\big| $$

ASCII: `s[i,b] = A[i,b] / A[i];  A[i,b] = surface of place i that is nearest to bus b and within D of it`

Edges are straight lines in the projection of the file's corners, that is, great circles between them. The circle of $D$ is a polygon whose surface is that of the circle. An area that reaches more than 60
degrees from its centre is refused.

**By region.** Only the buses of the same region take part, and within $D$ of the place (its middle, for an area) where a distance is stated. Inside the region the nearest bus takes it as above, or

$$ s_{i,b} = \frac{1}{|B_i|} \quad\text{(equally)}, \qquad s_{i,b} = \frac{L_b}{\sum_{b' \in B_i} L_{b'}} \quad\text{(by load)} $$

ASCII: `s[i,b] = 1 / |B[i]|   or   L[b] / sum of L over B[i]`

What no bus takes is left out with its MW and the reason. Nothing is lost:

$$ \sum_b P_i\, s_{i,b} + \text{left out}_i = P_i $$

ASCII: `sum over b of P[i] s[i,b] + left out[i] = P[i]`

**Rasters.** The user says what the value $x_i$ of a cell is. With the surface $A_i$ (km2) of the cell and the capacity density $\rho$ (MW/km2) of usable surface,

$$ P_i = x_i \;\text{(MW)}, \qquad P_i = x_i A_i \;\text{(MW/km2)}, \qquad P_i = x_i\,\rho\,A_i \;\text{(share of the surface, 0-1)} $$

ASCII: `P[i] = x[i]   or   x[i] A[i]   or   x[i] rho A[i]`

The surface is that on the WGS84 ellipsoid, never that of the map's plane. With the authalic latitude $\beta$ (rad), latitude $\varphi$ (rad), longitude $\lambda$ (rad), eccentricity $e$ and $R_q$ = 6371.0072 km, a cell between two meridians
and two parallels has

$$ \sin\beta = \frac{q(\varphi)}{q(90^\circ)}, \quad q = (1-e^2)\Big[\frac{\sin\varphi}{1-e^2\sin^2\varphi} + \frac{\operatorname{artanh}(e\sin\varphi)}{e}\Big], \quad A_i = R_q^2\,\Delta\lambda\,|\sin\beta_1 - \sin\beta_2| $$

ASCII: `sin(beta) = q(phi) / q(90 deg);  A[i] = Rq^2 dlon |sin(beta1) - sin(beta2)|`

Any other cell (metres, turned) is two spherical triangles between its corners at $(\beta, \lambda)$, each with $A = R_q^2 \Omega$ and $\tan(\Omega/2) = a \cdot (b-a) \times (c-a) / (1 + a \cdot b + b \cdot c + c \cdot a)$, where $a, b, c$ are
unit vectors and $\Omega$ is the solid angle (sr).

A cell whose four corners are nearest to one bus is whole at that bus: the area nearest to a bus is convex. On the line between two buses $f(u) = u \cdot (v_1 - v_2)$ is linear, and a triangle with one corner above it,
$f_p > 0 \ge f_1, f_2$, has the part

$$ \frac{f_p^2}{(f_p - f_1)(f_p - f_2)} $$

ASCII: `part = fp^2 / ((fp - f1) (fp - f2))`

on the side of bus 1. On the circle of $D$ the cell is cut into $k \times k$ parts first, $k = \lceil\sqrt{s/(12 D \varepsilon)}\rceil$ with the size $s$ of the cell (km) and $\varepsilon = 10^{-5}$, because a circle is not straight. Cells that meet three
buses or more, or a border and the circle at once, are divided like areas. The raster is read in windows. What a bus gets is kept by class and by steps of 0.001 of availability, so memory does not grow with the file: the
averages are exact, and only the order inside one step is lost. The second raster gives its value at the middle of a cell of the first.

**The best mix within a stated total** (optional; existing plants and market projects). The user states a total for a carrier, for all buses or in each region of a column of the sheet `buses`. The MW $P_i$ taken of each
place $i$ at its bus are then chosen:

$$ \min_P \; -\alpha \frac{G(P)}{G^u - G^n} + \beta \frac{F(P)}{F^n - F^u}, \qquad 0 \le P_i \le \bar P_i, \qquad \sum_{i \in g} P_i = T_g \;\; \forall g $$

ASCII: `min -alpha G / (Gu - Gn) + beta F / (Fn - Fu);  0 <= P[i] <= Pmax[i];  sum of P[i] in group g = T[g]`

$$ G = \sum_t h_t\, w^1_t \sum_i a_{i,t} P_i, \qquad R_{b,t} = L_{b,t} - S_{b,t} - \sum_{i \in b} a_{i,t} P_i $$

ASCII: `G = sum of h[t] w1[t] a[i,t] P[i];  R[b,t] = L[b,t] - S[b,t] - sum of a[i,t] P[i] over the places i of b`

| Symbol | Meaning | Unit |
|---|---|---|
| $\bar P_i$ | what the bus gets of the place, less what stands there | MW |
| $g$, $T_g$ | a carrier, or a carrier in a region; its stated total | -, MW |
| $a_{i,t}$ | availability | 0-1 |
| $h_t$ | weight of the snapshot (column `generators`, else `objective`, else 1) | h |
| $w^1_t$, $w^2_t$ | the user's weights by month and hour of the model's clock, 1 where blank | - |
| $\alpha$, $\beta$ | the user's weights of the two terms; blank or 0 = the term is off | - |
| $b$ | the whole system, or one region, as the user states | - |
| $L_{b,t}$ | active loads at the buses whose carrier is that of the buses that get places | MW |
| $S_{b,t}$ | $p^{nom}$ times availability of the generators in the model whose carrier the user names, plus the places of carriers without a stated total | MW |

What counts of the residual load $R$ is stated too:

| Choice | $F$ | Unit |
|---|---|---|
| squares | $\sum_{b,t} h_t\, w^2_t\, R_{b,t}^2$ | MW2h |
| above zero | $\sum_{b,t} h_t\, w^2_t \max(R_{b,t}, 0)$ | MWh |
| peak | $\sum_b \max(0, \max_t w^2_t R_{b,t})$ | MW |

ASCII: `F = sum of h w2 R^2   or   sum of h w2 max(R, 0)   or   sum over b of max(0, greatest w2[t] R[b,t])`

The plain sum of $R$ is not offered. It is $\sum h\,w^2 (L - S)$, which nothing changes, less the generation weighted by $w^2$: the generation term again. For the peak a weight scales the MW of its hour: at 0.5, 100 MW count
like 50 MW elsewhere, and an hour of weight 0 is not looked at. The length $h_t$ of a snapshot does not enter a peak. Squares count a surplus like a shortage of the same size.

*Ranges.* $G$ and $F$ have different units, so each is divided by its own range. $G^u$ (utopia) and $F^n$ (nadir) are the values where only generation counts, $F^u$ and $G^n$ those where only the residual load counts, so with $\alpha = \beta = 1$ the whole
way from the worst to the best of one term is worth that of the other. Of solutions that are equally good in one term the best in the other is meant. For generation this is exact: places at the margin with the same value are chosen for $F$. For
the residual load, generation counts with $10^{-6}$ of its size, which moves the squares by less than that. If a range is below $10^{-7}$ of its term, one solution is the best in both; it is taken, whatever the weights, and the screen says so.

*Solution.* Generation alone fills the places in the order of $v_i = \sum_t h_t w^1_t a_{i,t}$. The rest is a linear problem, or a convex quadratic one for the squares, solved with HiGHS. It never sees all places and hours at once: a working set
holds the places near the margin and the hours that can bind. The marginal values $y_{b,t} = \partial F / \partial R_{b,t}$ (for the linear problems, the duals) then price every place. With $c_i$ the part of generation in the objective,

$$ v_i = c_i + \sum_t a_{i,t}\, y_{b(i),t}, \qquad \text{gap} = \max_{P'} \sum_i v_i P'_i - \sum_i v_i P_i \;\;\text{(squares)}, \qquad \text{bound} = \sum_{b,t} y_{b,t} (L_{b,t} - S_{b,t}) - \max_{P'} \sum_i v_i P'_i \;\;\text{(linear)} $$

ASCII: `v[i] = c[i] + sum of a[i,t] y[b,t];  gap = best fill by v - fill of P;  bound = sum of y (L - S) - best fill by v`

where the best fill $P'$ is again a sort. What breaks the bound joins the set, until solution and bound meet within $10^{-8}$ of the objective. So the result is proven for all places and hours; a gap above $10^{-6}$ would be said. Places with the same
total, region and series are one variable, shared out in the order of the cut. The active-set method of HiGHS stalls on squares of a few hundred places, so its interior-point method is used.

Measured (2026-12-24, one thread for the matrix work, 8,760 hours, a different random series for each place, both single solutions and the mix together): 1,000 places 0.6 to 1.6 s for the whole system; 4,000 places 2 to 4 s, and 13 to 21 s with five
regions on their own.

*What it does not see.* Neither the grid nor any cost: a place behind a full line counts like any other. Where $\sum_i \bar P_i < T_g$ nothing is solved, and the MW that are short are said. The MW not taken are in *left out* with their reason, so attached
and left out still add up to what was given. A place without an hourly series has the same output in every hour: it can be ranked for generation, but the residual load cannot tell when it produces. Without snapshots or load only generation can
count. With investment periods the snapshots of all periods count together, each with its own load and with the plants built and not yet at the end of their life in it. For expansion the mix is not offered: the run chooses
the MW there with costs and grid, and a prior choice could only make its result worse.

*Checked by hand.* Two places with profiles (1, 0) and (0, 1), load (30, 50) MW, 40 MW in all: squares give 10 and 30 MW, with 20 MW left in each hour. Profiles (1, 0) and (0, 0.5), load (100, 90), 25 MW: the peak is lowest at 15 and 10 MW, 85 MW. With
weight 0.5 on the first hour all 25 MW go to the second place.

**Cutting into plants.** The parts of one bus and carrier (and class, where asked) stand in a row: highest mean availability first, then the best class where the user says which one that is, then the shorter distance, then the earlier row of the file.
The row is cut every $S$ MW, and a plant has the mean of its parts by MW:

$$ m_{k,j} = \big|[C_{j-1}, C_j] \cap [(k-1)S, kS]\big|, \quad C_j = \sum_{j' \le j} P_{j'}, \qquad x_k = \frac{\sum_j m_{k,j}\,x_j}{\sum_j m_{k,j}} $$

ASCII: `m[k,j] = length of [C[j-1], C[j]] within [(k-1) S, k S];  x[k] = sum of m[k,j] x[j] / sum of m[k,j]`

950 MW with $S$ = 100 MW are nine plants of 100 MW and one of 50 MW. Plants with the same availability, cost and bus are one plant to a linear run: their sum is all that counts. They add variables and
change nothing. A size matters where the parts differ, or when a plant is built whole (`p_nom_mod` = $\bar P_k$), which makes the run an integer problem.

**Into the model.** For expansion and for the market the connection is part of the investment:

$$ K_k = c_k + r\,d_k $$

ASCII: `K[k] = c[k] + r d[k]`

For expansion a plant is a generator with `p_nom_max` = $\bar P_k$ and `overnight_cost` = $K_k$, which PyPSA turns into a yearly cost with the stated life and discount rate. In the market simulation it is a
project with `max_mw` = $\bar P_k$, `capex` = $c_k$ and `connection_cost` = $r\,d_k$.

**The potential over the years.** PyPSA holds `p_nom_max` for each generator alone. A plant that can be built in several years has a copy for each, so two years would give twice the potential. Every run
adds, for each plant $k$ and investment period $t$,

$$ \sum_{y:\ y \le t < y + n_k} P_{k,y} \le \bar P_k $$

ASCII: `sum of P[k,y] over the copies y that stand in period t <= Pmax[k]`

with $n_k$ the life in years. When a copy has reached the end of its life, its place can be built again. Summed over the plants of a bus and carrier this is their potential in every period. Studies that build a model of
their own without the limits of the run are refused with such plants. In the market simulation the total at a bus is held by a row `total` of `RAGNAROK_SimBuildLimits`:

$$ \bar C_{b,c} = S_{b,c} + \sum_k \bar P_k $$

ASCII: `Cmax[b,c] = S[b,c] + sum of Pmax[k]`

**What stands.** The user says whether the potential of the file still has it in: no (`none`), as a column of the file (taken off each place), or as the plants of the same carrier at the bus in the model (taken off
the best places first, or off all in proportion).

**Example.** An area of 100 MW lies half on each side of the line between buses A and B: 50 MW each. At A a point of 60 MW (availability 0.30) and the half area (0.20) are cut at 100 MW: plant 1 holds
60 + 40 MW with (60 x 0.30 + 40 x 0.20) / 100 = 0.26, plant 2 holds 10 MW with 0.20.

## Settings of a run that replace a fixed rule

Each of these is off, or as before, while its setting is blank.

### Weights of the investment periods from a social discount rate

`pathwayConfig.socialDiscountRate` (`backend/run/engine/pathway.py`). The typed objective weights are then not used, and the run notes state the computed ones.

$$ \omega_p = \sum_{k=0}^{Y_p - 1} \frac{1}{(1+r)^{\,y_p - y_1 + k}} = v^{\,y_p - y_1}\,\frac{1 - v^{Y_p}}{1 - v}, \qquad v = \frac{1}{1+r} $$

ASCII: omega[p] = v^(y[p] - y[1]) * (1 - v^Y[p]) / (1 - v), v = 1 / (1 + r); omega[p] = Y[p] at r = 0

| symbol | meaning | unit |
|---|---|---|
| omega[p] | objective weight of period p | years |
| y[p], y[1] | year of the period, of the first period | year |
| Y[p] | years the period stands for (`yearsWeight`) | years |
| r | social discount rate, above -1 | 1/year |

### Where rolling windows start

`rollingConfig.windowAnchor` and `rollingConfig.monthStartDay` (`backend/run/engine/rolling.py`). Every window after the first starts a whole number of steps from the anchor.

$$ a = \left\lceil \frac{(\tau - t_0) \bmod (S\,w)}{w} \right\rceil $$

ASCII: first = ceil(((anchor - t0) mod (S * w)) / w); the first window settles `first` rows, or a whole step when it is 0

tau: anchor; t0: first snapshot of the run; S: step (window less overlap, rows); w: hours of a row. A month window with start day d takes the rows whose
date less (d - 1) days is in the month.

### Emission factors per GJ and MMBtu

$$ f\,[\mathrm{t/MWh}] = f\,[u] \cdot m_u / e_u $$

ASCII: f[t/MWh] = f[unit] * m / e

m: tonnes in the mass of the unit (g 1e-6, kg 1e-3, lb 0.45359237e-3); e: MWh in its energy (MWh 1, GJ 1/3.6, MMBtu 0.29307107).

## Shapes and ratings a user states for components

**Electrified heat and EV energy of a driver forecast** (`backend/component/demand/forecast/drivers.py`). The energy $E$ [MWh] of a part goes to the
snapshots $t$ by the weight $s_t$, with $\Delta$ the hours of a snapshot:

$$ P_t = \frac{E}{\Delta} \frac{s_t}{\sum_u s_u}, \qquad s_t = a_{m(t)}\, b_{h(t)} $$

ASCII: `P[t] = E / dt * s[t] / sum(s)`, `s[t] = a[month of t] * b[hour of t]`. For heat $a$ is `heat_months` (12 weights), else
$(1 + \cos(2\pi (m - k)/12))/2$ with the peak month $k$ (`heat_peak_month`, 1 = January when not stated); $b$ is `heat_profile` or `ev_profile`
(24 weights), else the template of the module. EV charging of a fleet size takes `home_profile` and `work_profile` in the same way.

**Driving of an EV fleet by hour of the week** (`backend/component/demand/ev/fleet.py`). With 168 values $v_h$, hour 0 = Monday 00:00, the share of a
day's driving in hour $h$ is $s_h = 7 v_h / \sum_k v_k$, so a week takes seven days of driving. ASCII: `s[h] = 7 * v[h] / sum(v)`.

**Overload after an outage** (`backend/component/network/security/contingency.py`). Branch $b$ is overloaded when $|f_b| > \rho\, S_b$, with the flow
$f_b$ [MW] after the outage, $S_b$ = `s_nom` [MVA] and $\rho$ = `contingencyConfig.ratingFactor` (1 when not stated). ASCII: `|f| > rho * s_nom`.

**Line rating by month** (`backend/component/network/line_rating/on_log.py`). $\bar f_{l,t} = R_{l,m(t)} / S_l$, times the existing `s_max_pu` when
composed; $R_{l,m}$ [MVA] the rating of month $m$. ASCII: `s_max_pu[l,t] = R[l, month of t] / s_nom[l]`.

**Power-to-X costs in the currency of the project** (`backend/component/demand/p2x/technologies.py`). A cost in `params` is taken as it is. Nothing is converted.

## Limits as the user writes them

`backend/market/policy/constraints/constraint_dsl.py`, `scenario_view.py`, `backend/market/policy/limits/`.

**A term on any component.** For the elements $i$ of a component whose columns fulfil every condition of the selector,

$$ T = \sum_i \sum_t w_t\, x_{i,t} \quad\text{(a series)} \qquad\text{or}\qquad T = \sum_i X_i \quad\text{(a size or a fixed value)} $$

ASCII: `T = sum_i sum_t w[t] x[i,t]`, or `T = sum_i X[i]`

with $w_t$ the hours a snapshot stands for (h), $x_{i,t}$ the attribute (MW; so $T$ is in MWh) and $X_i$ in the unit of the attribute. Where the solve decides the attribute it is the variable, elsewhere the input. A line of the
language is $\sum_k a_k T_k \le b$ (also $\ge$, $=$).

**In a stochastic run** each limit holds in every scenario $s$ by itself: $\sum_k a_k T_{k,s} \le b$ for all $s$ (not on the average).

**The year of a yearly amount.** A yearly amount $A$ over a run of $H$ hours is

$$ B = A\, H / H_y $$

ASCII: `B = A * H / Hy`

with $H_y$ the hours of a year: 8760 when nothing is stated, the hours the user states, or those of the calendar year of each snapshot (`calendar`), so a run of a whole leap year gets $B = A$.

## Policy settings as the user writes them

`backend/market/policy/carbon/carbon.py`, `backend/market/policy/support/policy_reach.py`, `policy_rules.py`, `policy_choice/outlay.py`, `policy_choice/step.py`.

**A ceiling on the price of a tonne.** With the market price $P$, the floor $F$ and the ceiling $K$ (currency/t):

$$ p = \min(\max(P, F), K) $$

ASCII: `p = min(max(P, F), K)`

Where the floor is a charge on top with a receiver of its own, the allowance costs $a = \min(P, K)$ and the charge is $u = \min((F - P)^+, K - a)$. Example: $P$ = 20, $F$ = 30, $K$ = 25 give $a$ = 20 and $u$ = 5.

**What is left of free allowances** is sold at its own price $a_s$ where one is stated, else at $a$.

**Which row holds.** Of the rows of an instrument that reach a project in a year, the one with the smallest `priority` holds, then the narrowest target, then the narrower region. A row without a priority comes after those that have one.

**A policy that needs another.** A set of policies $S$ can be chosen when, for every pair "$a$ needs $b$", $a \in S \Rightarrow b \in S$.

**A budget that counts net.** With `cost_basis` = `net`, the cost of a policy in year $y$ is what is paid out less what comes back in that year:

$$ c_y = o_y - r_y $$

ASCII: `c[y] = o[y] - r[y]`

with $o_y$ the money that goes out and $r_y$ what a contract pays back, a policy loan repays with interest, or a guarantee fee brings in (all currency). `gross` (the default) counts $o_y$ alone.

**A limit on the number of projects.** Each selected project uses 1 of the limit $n$, whatever its size, in the order of the bids. It cannot be combined with `pro_rata`, which cuts every project instead of choosing among them.

## Market simulation and reserve settings as the user writes them

`backend/market/market/rules/simulation.py`, `settings.py`, `backend/market/market/reserves/reserves.py`.

**The price rule on a storage unit** (stack, and auction with `storage: rule`). With the stored energy $e \le E$ (MWh), $w_t$ hours per snapshot, inflow $f_t$ (MW), standing loss $\lambda_t$ (per hour), efficiencies $\eta^+_t, \eta^-_t$ and power limits $\bar c_t, \bar d_t$ (MW):

$$ e \leftarrow \min(E,\ e(1-\lambda_t)^{w_t} + f_t w_t) $$

$$ c = \min(\bar c_t,\ (E-e)/(\eta^+_t w_t)),\ e \leftarrow e + c\,\eta^+_t w_t \qquad d = \min(\bar d_t,\ e\,\eta^-_t/w_t),\ e \leftarrow e - d\,w_t/\eta^-_t $$

ASCII: `e = min(E, e (1-loss)^w + f w); c = min(C, (E-e)/(ein w)), e += c ein w; d = min(D, e eout/w), e -= d w/eout`

It charges at a price up to the charge quantile (when the spread pays for the losses) and discharges from the discharge quantile on. It starts with `state_of_charge_initial`, or, when it is cyclic, with the level it ends with. Spilled inflow is named in the notes.

**Demand steps above the load.** Steps with shares $f_k$ of the load $L_t$ leave $\max(0, 1 - \sum_k f_k) L_t$ of firm demand; with $\sum_k f_k > 1$ up to $\sum_k f_k L_t$ is bought.

**An offer as a share of the cost** (`basis` = `cost_share`): $b = c + s\,|c|$ with the unit's cost $c$ (currency/MWh) and the stated share $s$.

**Reserve requirement.** The largest unit counts $c$ times (`largestUnitCount`, blank = 1), $R^{unit}_t = c \max_g P_g$, also with a size the run chooses. A carrier with a share $\epsilon_k$ in `carrierErrors` adds $\epsilon_k \sum_{g \in k} P_g \bar p_{g,t}$ (MW), whatever its name.

## Fuel costs as entered

`backend/market/market/fuel/plan.py`, `inputs.py`.

$$ c = p_f / \eta + v, \qquad p_f = p_u / e_u $$

ASCII: `c = p_f / eta + v; p_f = p_u / e_u`

with $p_f$ the fuel price (currency/MWh thermal), $\eta$ the efficiency (-), $v$ the variable O&M (currency/MWh, below 0 allowed), $p_u$ the price in a unit of the user (currency/unit) and $e_u$ the energy of that unit (`fuel_unit_mwh`, MWh/unit). An efficiency below 0 is used as entered and named in a note; at 0 there is no quotient. The variable O&M of a storage unit is on what it discharges.

## Contract prices, turns and the basis of a return

`backend/market/market/contracts/contract_terms.py`, `companies/market_ledger/`, `companies/project_finance/`.

**A price that rises.** With `escalation` $e$ (1/year) and the year $y_0$ the price $p$ is stated for (`price_year`, else `from_year`):

$$ p_y = p\,(1+e)^{y-y_0} $$

ASCII: `p[y] = p * (1 + e)^(y - y0)`

The accounts of a day, a period that ends after its year, the finance of a project and the search for partners all use $p_y$. Without `escalation` the price is $p$ in every year. Example: 50 stated for 2028 at 10 % is 60.5 in 2030.

**Turns.** Contracts are settled by `priority`, the smallest first; blank = 2 ppa, 3 reduction, 4 tariff, 5 cfd, 6 capacity. Each covers what the earlier ones left.

**A return before tax.** With `return_basis` = `before_tax` the needed price makes

$$ -E_0(1+r_e) + \sum_t \frac{CFADS_t + T_t - S_t}{(1+r_e)^t} = 0 $$

ASCII: `-E0 (1 + re) + sum (CFADS + T - S) / (1 + re)^t = 0`

with $E_0$ the equity, $T_t$ the tax, $S_t$ the debt service (currency/MW) and $r_e$ the stated return (1/year).

## Company studies: yearly flows, loan and battery margin

`backend/results/analysis/company/` (`cashflow.py`, `finance.py`, `ess.py`, `asset_swap.py`). The terms are fields of `options.financeConfig`; what is not stated leaves the same margin every year, no tax, all built in
year 0, nothing left at the end and a level repayment.

$$ M_t = M\,(1+g)^{t-1}, \quad D_t = C/n_d \;(t \le n_d), \quad T_t = \tau\,B_t, \quad CF_0 = -C, \quad CF_t = M_t - T_t + s\,C\,[t = L] $$

ASCII: `M[t] = M*(1+g)^(t-1); D[t] = C/nd for t <= nd; T[t] = tau*B[t]; CF[0] = -C; CF[t] = M[t] - T[t] + s*C at t = L`

$M$: margin of the first year [currency/yr], $g$: its growth [1/yr], $C$: overnight investment [currency], $n_d$: depreciation term [yr], $\tau$: tax rate, $s$: salvage share, $L$: lifetime [yr]. The taxable amount $B_t$ is
$M_t - D_t$ after the losses of before (`carry`), as it is (`refund`), or not below 0 (`lost`). Interest is not deducted: the flow is that of the project, before finance.

**Window to year.** $M = m \cdot H_y / H_w$ with $m$ the margin of the window, $H_w$ its hours and $H_y$ the stated hours per year (8760 when not stated). ASCII: `M = m * Hy / Hw`

**Loan.** Interest $J_t$ and repayment $R_t$ on the balance $\Lambda_t$, principal $P$, rate $i$, tenor $n$, balloon $P_b$. `annuity`: level payment; `equal`: $R_t = (P - P_b)/n$; `bullet`: all at $n$; `sculpted`: the
cover ratio $d$ is the same in every year. In the grace years only interest is paid.

$$ J_t = i\,\Lambda_{t-1}, \quad \Lambda_t = \Lambda_{t-1} - R_t, \qquad R_t = \frac{A_t}{d} - J_t, \quad d = \frac{\sum_t A_t (1+i)^{-t}}{P - P_b (1+i)^{-n}} $$

ASCII: `J[t] = i*L[t-1]; L[t] = L[t-1] - R[t]; R[t] = A[t]/d - J[t]; d = sum(A[t]/(1+i)^t) / (P - Pb/(1+i)^n)`

$A_t$: flow of the year. `dscr` is the lowest yearly $A_t/(J_t + R_t)$, `dscrAverage` their mean.

**Battery.** With $\eta_c, \eta_d$ one way (both $\sqrt{\eta}$ when only a round trip is stated), buy adder $a$, sell deduction $b$ and variable cost $v$ [currency/MWh], the margin is

$$ m = \sum_t w_t \left[ (\pi_t - b - v)\,q_t - (\pi_t + a)\,c_t \right], \quad e_t = e_{t-1} + \Delta_t\,(\eta_c c_t - q_t/\eta_d) $$

ASCII: `m = sum w*((p - b - v)*q - (p + a)*c); e[t] = e[t-1] + dt*(eta_c*c - q/eta_d)`

$q, c$: discharge and charge at the grid [MW], $w$: hours the snapshot stands for, $\Delta$: length of the step [h]. The battery is a price taker that knows the prices of the window.

**Payback of a swap.** Investment over the operating cost saved, or (`paybackBasis` = `margin`) over the change of revenue at nodal prices less operating cost of the units taken out and put in.

## Contracts and price setters

`backend/results/analysis/contracts/` and `backend/results/analysis/prices/`.

**PPA.** The payment to the seller over the run, with power $q_t$ [MW], hours $w_t$ [h], settlement price $\pi_t$, strike $K$ and cap $C$ [currency/MWh]:

$$ S = \sum_t w_t\,q_t\,h(\pi_t), \quad h = K - \pi \text{ (cfd)}, \; (K-\pi)^+ \text{ (floor)}, \; -(\pi-C)^+ \text{ (cap)}, \; (K-\pi)^+ - (\pi-C)^+ \text{ (collar)} $$

ASCII: `S = sum w*q*h(p); cfd K-p; floor max(K-p,0); cap -max(p-C,0); collar = floor + cap`

$\pi_t$ is the price at the bus of each unit (or the mean of all buses for a block), at a stated bus, or the load-weighted price of the electricity buses. A block may have 24 factors by hour of the day.

**Procurement.** Besides PPA, forward and retail, any number of contracts of $x$ MW between a least and a most value (below 0 = sold). With profile $g_{st}$, strike $K$ and premium $m$ [currency/MWh] the cost of scenario $s$ gains

$$ x \sum_t h_t\,g_{st}\,\{K + m - P_{st} \;(\text{swap}), \;\; m - (P_{st}-K)^+ \;(\text{cap}), \;\; m - (K-P_{st})^+ \;(\text{floor})\} $$

ASCII: `x * sum h*g*(K+m-P | m-max(P-K,0) | m-max(K-P,0))`, with $h_t$ the hours each price stands for. All are linear in $x$, so the mix stays one linear program.

*Scenarios* (`procurement/scenarios.py`). Price $P$, load $L$ and every profile $g$ are resampled together. The axis is cut into blocks of $B$ hours with first snapshot $a_j$ and $n_j$ snapshots; each is replaced by a
block that starts at the same hour of the day and has the same steps:

$$ \sigma_{sj} \sim U\{ i : \theta_i \equiv \theta_{a_j} \ (\mathrm{mod}\ 24),\ h_{i+k} = h_{a_j+k}\ \forall\, 0 \le k < n_j,\ i + n_j \le T \}, \quad \tau_s(a_j+k) = \sigma_{sj} + k, \quad (P, L, g)_{st} = (P, L, g)_{\tau_s(t)} $$

ASCII: `tau[s, a_j+k] = sigma[s,j] + k, clock(sigma) = clock(a_j), equal steps; P[s,t] = P[tau[s,t]], same tau for L and g`

$\theta_i$: hours from the first price to snapshot $i$ [h], $T$: number of snapshots. Observed and stress cases have $\tau_s(t) = t$. A series of one day or less has nothing to exchange; the notes of the result say so.

**Who sets the price.** `marginalCarrier` is the most expensive generator that runs. `setterCarrier` is a unit strictly inside its limits, since only such a unit could give one MWh more or less:

$$ I_t = \{u : \underline p_{u,t} < p_{u,t} < \bar p_{u,t},\ p_{u,t} \ne 0\}, \qquad u^*_t = \arg\min_{g \in I_t} |c_{g,t} - \pi_{b(g),t}| $$

ASCII: `I[t] = units with pmin < p < pmax and p != 0; setter = generator of I[t] with cost nearest to its price, else the storage unit, store or link of I[t] with the most power`

An hour in which every unit is at a limit names none.

## What the reliability studies count

Code: `backend/results/analysis/reliability/scope.py`. Settings: Outage Monte Carlo, "For every reliability study" (`options.outageMcConfig`), and the column `weather_driven` of the `carriers` sheet.

A unit of a weather-driven carrier has its profile only. A unit that states an outage rate is drawn, and keeps its profile. With *Electricity only*, demand and generators of other buses are left out, and a link that brings another carrier to an electricity bus is a unit of its own:

$$ A_{m,t} = \sum_{g} P_g\, a_{g,t}\, u_{m,g,t} + \sum_{l} P_l\, a_{l,t}\, u_{m,l,t} \sum_{b \in B^{el}} \eta_{l,b}, \qquad \mathrm{LOLE} = \frac{H}{\sum_t w_t} \sum_t w_t\, \Pr\left(A_{m,t} < D_t\right) $$

ASCII: `A[m,t] = sum_g P[g]*a[g,t]*u[m,g,t] + sum_l P[l]*a[l,t]*u[m,l,t]*sum_b eta[l,b]`; `LOLE = H / sum(w) * sum_t w[t]*Pr(A[m,t] < D[t])`

Symbols: `A` available power (MW), `P` capacity (MW), `a` availability (per unit), `u` share of the unit that is up in member `m` (1 without a stated rate for links), `eta` efficiency to electricity bus `b` (per unit), `D` demand that counts (MW), `w` hours of snapshot `t`, `H` hours of a year (`hoursPerYear`, 8760 when blank).

## Climate risk: carbon cost in the project's currency, tax and loan

Code: `backend/results/analysis/climate_risk/transition.py`, `finance.py`, `backend/physical_risk_worker/_params.py`. Settings: Climate risk, Scenarios and Finance (`scenario.usdRate`, `carbonPrices`, `sectorFactors`, `financialProfile`), MCP `physical_risk_set_scenario`.

$$ C_i(t) = E_i\, p(t)\, x, \quad E_i = \frac{V_i}{x\,10^6} f_s \text{ (not reported)}; \qquad T_t = \tau \max(E_t - D_t, 0), \quad E_t = E (1+g)^{t-1}, \quad \mathrm{DSCR} = \min_{t \le n} \frac{E_t - T_t}{DS_t} $$

ASCII: `C[i,t] = E[i]*p[t]*x; E[i] = V[i]/x/1e6*f[s]`; `T[t] = tau*max(E[t]-D[t],0); E[t] = E*(1+g)^(t-1); DSCR = min over t<=n of (E[t]-T[t])/DS[t]`

Symbols: `C` carbon cost (project currency/yr), `E_i` emissions (tCO2e/yr), `p` price (USD2010/t), `x` project currency per USD (1 when not stated), `V` asset value (project currency), `f_s` sector factor (tCO2e per million USD), `E_t` EBITDA and `T` tax (currency/yr), `tau` tax rate (-), `D` straight-line depreciation (currency/yr), `g` growth (1/yr), `DS` debt service (currency/yr), `n` tenor (yr).

Losses of several countries, whose events are independent, are read from one curve: events sorted by loss, `nu(x) = sum of f[e] with loss >= x`, loss at return period `T` where `1/nu = T`.


## Forge energy, weather profiles and imported costs as stated

Code: `backend/tools/forge/resolver.py`, `backend/app/upstream/conversion.py`, `backend/tools/data/databases/openmeteo_renewable`, `openmeteo_demand`, `climatewatch_policy`, `kpg193`. Settings: Tools > Forge (`ui:forge:wind-*`) and the settings of each dataset under Import data; MCP `attach_renewable_profiles`, `import_dataset` filters. A value the formula needs and nobody states stops the import with its name; empty `b`, `k_c`, `k_h` are 0, an empty performance ratio is 1 and an empty hub height is the height of the source.

$$ E = \sum_t w_t\, x_t; \qquad v_h = v_{100} \left(\frac{z_0}{100}\right)^{1/7} \left(\frac{h}{z_0}\right)^{\alpha}; \qquad s_t = b + \frac{1}{P} \sum_{j} \left(k_c \max(0, T_{j,t} - T_c) + k_h \max(0, T_c - T_{j,t})\right) $$

$$ C_y = E_b\,10^6 \left(1 - \frac{r_y}{100}\right) \frac{H}{H_y}; \qquad K(p) = k\,(c_1 p + c_2 p^2); \qquad \bar{e} = \frac{E_g}{\eta_d \sum_u P_u}, \quad \eta_s = \frac{\eta}{\eta_d} $$

ASCII: `E = sum w[t]*x[t]`; `v_h = v100*(z0/100)^(1/7)*(h/z0)^a`; `s[t] = b + mean over j of (kc*max(0,T-Tc) + kh*max(0,Tc-T))`; `C[y] = Eb*1e6*(1 - r[y]/100)*H/H_y`; `K(p) = k*(c1*p + c2*p^2)`; `max_hours = Eg/(eta_d*sum P); eta_s = eta/eta_d`

Symbols: `E` energy an edit in MWh counts, `w` snapshot weighting (h), `x` series (MW); `v_h` wind at the hub (m/s), `v_100` wind the source gives for 100 m, `z0` height of its measurement (m), `h` hub height (m), `a` shear exponent (-); `s` demand before it is scaled to mean 1, `b` base part (-), `k_c`, `k_h` response per degree of cooling and heating (1/K), `T_j` temperature at point `j` of `P` (degC), `T_c` comfort temperature (degC); `C_y` limit of year `y` (t), written only by `climatewatch_co2_limit` from the reduction the user states, `E_b` emissions of the baseline year (Mt), `r_y` cut (%), below 0 for growth and above 100 for net removal, `H` hours the snapshots stand for (h), `H_y` hours of the year (h); `K` cost of a unit (project currency/h), `k` project currency per unit of the source's currency, `c1`, `c2` cost terms of the case; `E_g` energy a pumped-storage group can generate (MWh), `P` turbine power (MW), `eta` round-trip, `eta_s` storing and `eta_d` generating efficiency (-).
