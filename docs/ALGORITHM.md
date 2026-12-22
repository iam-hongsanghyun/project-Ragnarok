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

### Operating reserve in PASA

Code: `backend/app/run/chain/reserve_share.py`, `storage_dispatch` in `backend/app/studies/adequacy/adequacy.py`. Setting: `pasaReserve` (`off` to start, `on`).
Tests: `backend/tests/test_chain_reserve_share.py`. With the setting off, with the reserve option off or with $R_t = 0$, PASA gives the numbers it gave before.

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

Code: `backend/app/studies/adequacy/region_cuts.py` (the cuts), `backend/app/run/chain/pasa_network.py` (the regions). Settings: `pasaNetwork` (`off` to start, `column`,
`auto`), `pasaRegionColumn`, `pasaRegions`. Tests: `backend/tests/test_pasa_network.py`. Off, PASA gives the numbers it gave before.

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
$R$ falls by what it holds, wherever it stands. LT, MT and ST also ask for one amount without a place, so a reserve behind a full tie costs PASA nothing either.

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

Code: `backend/app/modules/demand_response/` (`flex.py`, `flex_network.py`, `flex_windows.py`). Sheet: `RAGNAROK_FlexDemand`. Tests: `backend/tests/test_flex_demand.py`,
`backend/tests/test_flex_demand_time.py`, `backend/tests/test_flex_demand_sites.py`, `backend/tests/test_demand_response_baseline.py`. The fields, and how the old demand response settings map to them: [flexible-demand.md](flexible-demand.md).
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

## Forced outages with a partial state

Code: `backend/pypsa/chain/outages.py` (`state_chances`, `first_state`, `next_state`), `sample_outage_masks` in `backend/app/studies/adequacy/outage_mc.py`.
Data: columns of `generators` and `links`. Tests: `backend/tests/test_partial_outages.py`. A unit is up, partly out or out. It goes from up to either state and from
each back to up, never from one outage state to the other.

| Symbol | Meaning | Column | Unit |
|---|---|---|---|
| $f$ | share of time out in full | `forced_outage_rate` | per unit |
| $q$ | share of time partly out; blank or 0 = no partial state | `partial_outage_rate` | per unit |
| $a$ | capacity that is left when partly out, $0 < a < 1$ | `partial_outage_capacity_pu` | per unit |
| $\tau_o$, $\tau_q$ | mean length of a full and of a partial outage; $\tau_q$ blank = $\tau_o$ | `mean_time_to_repair`, `partial_outage_repair_hours` | h |
| $w_t$ | length of step $t$ | | h |
| $o_t$ | share of the unit that is out: 0 up, $1-a$ partly out, 1 out | | per unit |

**Step.** The chances of leaving and of entering each state in one step are

$$ p^{rep}_o = \min(1, w_t/\tau_o), \quad p^{rep}_q = \min(1, w_t/\tau_q), \qquad
   p^{fail}_o = p^{rep}_o\,\frac{f}{1-f-q}, \quad p^{fail}_q = p^{rep}_q\,\frac{q}{1-f-q} $$

ASCII: `rep_o = min(1, w/tau_o); rep_q = min(1, w/tau_q); fail_o = rep_o*f/(1-f-q); fail_q = rep_q*q/(1-f-q)`

If $p^{fail}_o + p^{fail}_q > 1$, all four are divided by that sum. In balance as much enters a state as leaves it, $\pi_{up}\,p^{fail}_o = \pi_o\,p^{rep}_o$ and
$\pi_{up}\,p^{fail}_q = \pi_q\,p^{rep}_q$, so $\pi_o = f$, $\pi_q = q$, $\pi_{up} = 1-f-q$. The first step is drawn from these shares. It needs $f + q < 1$.
With $q = 0$ the formulas and the random numbers are those of the chain with two states, and every result is the one of before.

**Use.** A run and PASA multiply $\overline p_{g,t}$ and $\underline p_{g,t}$ by $1 - o_{g,t}$. A row of several units (`outage_unit_mw`) takes the mean of its units,
which fail one by one. LT, MT and the setting `outages` = `average`, which must not know when a unit fails, use the mean loss, and so does the credit of a MW:

$$ \bar o = f + q\,(1-a) $$

ASCII: `mean out = f + q*(1-a)`

The minimum output falls with the capacity in the partial state, as in a planned outage of a part. The ranking of samples in PASA and ST use the same drawn events. The
LOLE of the LT-PASA loop uses the same steps with its own seed, as before. The outage studies after a solve (Monte Carlo, ELCC, convergence) use the same
states for generators; they do not sample links. The physical-risk uplift raises $f$ to at most $0.95 - q$. A partial state that cannot be read, is incomplete, adds
up to $f + q \ge 1$ or belongs to wind, solar or another component stops the run with the reason.

Checked by hand: a 100 MW unit with $f = 0.1$, $q = 0.2$, $a = 0.5$, one of 60 MW with $f = 0.2$, load 100 MW. The pair is short by 50 MW in 0.04 of the time, 40 MW
in 0.08 and 100 MW in 0.02: LOLE $8760 \cdot 0.14 = 1{,}226.4$ h and EUE $8760 \cdot 7.2 = 63{,}072$ MWh per year.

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
