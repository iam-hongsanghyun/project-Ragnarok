# Algorithms

The equations Ragnarok adds to or writes into the PyPSA problem, with their assumptions. So far this file covers the hydro cascade, the
operating reserve, outages with a partial state, plans made again during a run, and day-ahead with real time; the other modules are described in [backend.md](./backend.md) and in the docstrings of their code.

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

### Several reserve products

Code: `backend/app/modules/reserves/products.py`. Settings: the fields of `reserveConfig` are product 1, upward; `reserveConfig.products` lists the others. Tests:
`backend/tests/test_reserve_products.py`. Without a list and without `responseMinutes`, no variable and no row is added: the problem is the one above.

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

## Plans made again during a rolling run

Code: `backend/app/run/chain/mt_update.py`, `expected_shares` in `backend/pypsa/chain/outages.py`, `Path.renew` in `backend/pypsa/chain/paths.py`. Setting: `mtUpdate` of the chain
(`off` to start: every result is the one of before). Tests: `backend/tests/test_chain_mt_update.py`. How a window follows a plan does not change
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

## Day-ahead and real time

Code: `backend/pypsa/day_ahead.py`, settings in `backend/pypsa/day_ahead_config.py`, results in `backend/app/run/day_ahead/results.py`. Run option: `dayAheadConfig`, off to
start: a rolling run is then the one of before. Tests: `backend/tests/test_day_ahead.py`.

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
- A limit that a rolling run spreads by hours gives real time what is left of the window's share.
- Outages of a sample (`outages`): `known` puts them into both stages. With `surprise`, a solve knows only those that began before the end of its known rows, with their end.
- A problem with on/off decisions is solved once more with them fixed, for its prices (`pricing`).

**Forecast.** A column of the sheet `RAGNAROK_ForecastLoad` (MW) or `RAGNAROK_ForecastAvailability` (share of capacity) is used as it is. All others come from

$$ \hat D_{i,t} = \max\big(0,\ D_{i,t}(1+\varsigma z_{i,t})\big), \qquad z_{i,t} = \sqrt{\kappa}\,x_t + \sqrt{1-\kappa}\,y_{i,t}, \qquad x_t = \rho^{w_t}x_{t-1} + \sqrt{1-\rho^{2w_t}}\,\xi_t $$

ASCII: `D^ = max(0, D*(1 + s*z)); z = sqrt(kappa)*x + sqrt(1-kappa)*y; x[t] = rho^w x[t-1] + sqrt(1-rho^(2w)) * noise`

$y_i$ follows the same rule with its own noise, $\xi$ is standard normal. Wind and solar are the same for $\hat a$, kept between 0 and the larger of 1 and the highest actual share. The numbers
depend on `seed` and the name of the asset only. Each hour has one forecast; it is not renewed during the day. Hydro inflow has no error.

**Settlement.** An asset that puts $p$ into bus $b$ (load and charging are negative) gets

$$ \sum_t w_t\big(\hat\lambda_{b,t}\hat p_t + \lambda_{b,t}(p_t - \hat p_t)\big) + \sum_t w_t \hat\pi_t \hat r_t $$

ASCII: `sum w*(price_DA * p_DA + price_RT * (p - p_DA)) + sum w * reserve price_DA * reserve_DA`

A link sums the first part over its buses. The payments of all assets at one bus add up to 0 apart from the reserve.

**What the result can be compared with.**

- *Perfect forecast = the rolling run.* With forecast = actual, $h = e$, $\sigma = 1$ and no surprise outages, the rest of an optimal plan is optimal for the rest of the window, so the cost
  equals that of the rolling run, up to the solver gap and equally good solutions. Two exceptions: a terminal storage target acts in every window that reaches the end of the run (the rolling
  run sets it in the first of them), and equally good solutions of one window can leave a different start for the next.
- *Errors cost the same or more* when one window covers the run, $h = e$ and the same reserve is held: real time is then one of the solutions the solve with full knowledge could choose. With several
  windows this holds only against one solve of the whole run. A rolling run is itself short-sighted, so an error can be cheaper by chance.
- With $\sigma < 1$ the reserve requirement is lower than in the rolling run, so the cost can be lower too.

Checked by hand: 6 h, load 60 MW, forecast 20 MW. Coal: 100 MW, at least 40 MW when on, 10/MWh, 1,000 per start, slow. Gas: 100 MW, 50/MWh. Day-ahead leaves coal off, so gas serves the
load: $6 \cdot 60 \cdot 50 = 18{,}000$. With the load known, coal runs: $1{,}000 + 6 \cdot 60 \cdot 10 = 4{,}600$. With forecast 60 and load 20 MW, coal at 40 MW fits no solution. It is
switched off and gas gives $6 \cdot 20 \cdot 50 = 6{,}000$.
