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
