# Flexible demand: one common format

Stage F1 of [STATUS.md](STATUS.md) 2.0. One record describes one flexible demand resource: a lift that can stop, a training job that can wait, a
load that can move by some hours. The demand response settings that existed before are read into the same record, and F2 to F6 build on it.
The equations and symbols are in [ALGORITHM.md](ALGORITHM.md#flexible-demand).

Code: `backend/component/demand/flexible/` (`flex.py` the format, `flex_network.py` the PyPSA components, `shift.py` the old settings,
`routes_flex.py` the API). Screen: Settings, Demand response, *Flexible demand resources*. MCP: `list_flex_demand`, `set_flex_demand`,
`remove_flex_demand`, `preview_flex_demand`.

## 1. Where it is stored

In the project, as model sheets. They travel with `project.db`, the Excel export and a stored run.

| Sheet | Kind | Rows |
|---|---|---|
| `RAGNAROK_FlexDemand` | static | one row per resource, columns below |
| `RAGNAROK_FlexDemandMin` | series | `snapshot` and one column per resource: lower limit in MW |
| `RAGNAROK_FlexDemandMax` | series | `snapshot` and one column per resource: upper limit in MW |

An hour with a value in a series sheet uses it; an hour without one uses the fixed value of the row.

The run builds the resources from these sheets. Nothing is written into the PyPSA sheets, so there is no apply step.

## 2. The fields

| Column | Unit | Meaning |
|---|---|---|
| `name` | - | unique name |
| `kind` | - | `shift`, `reduce`, `serve` or `site` |
| `load` | - | the load it belongs to (`shift`, `reduce`); the load or the `serve` resource it draws for (`site`) |
| `bus` | - | the bus it draws from (`serve`, `site`) |
| `p_min_mw` | MW | lower power limit, 0 when blank |
| `p_max_mw` | MW | upper power limit, needed (fixed or as a series) |
| `energy_mwh` | MWh | the energy, see below |
| `per` | - | period of the energy: `day`, `week` (from Monday), `month`, `year`, or hours such as `36h`, counted from `start` or the start of the run. Blank: the whole run |
| `start`, `end` | snapshot | first and last snapshot in which it may act. `end` is the deadline: the work is done when that snapshot ends. Blank: the ends of the run |
| `ramp_mw_per_h` | MW/h | largest change of power, up and down. Blank: no limit |
| `cost` | currency/MWh | see below |
| `factor` | MWh/MWh | only `site`: energy drawn there per energy served, for loss or overhead. Blank: 1 |
| `max_calls` | - | only `reduce`: most calls in the run, or in each `per` |
| `min_call_h`, `max_call_h` | h | only `reduce`: shortest and longest call |
| `rest_h` | h | only `reduce`: least time from the end of a call to the start of the next |
| `levels` | MW or % | only `reduce`: the only reductions it can make, `10, 20` in MW or `10%, 20%` of the load in that hour |

What the power, the energy and the cost belong to:

| `kind` | Power limits | `energy_mwh` | `cost` |
|---|---|---|---|
| `shift`: the load is served in full, its draw moves in time | the draw from the grid | the most energy that can be ahead or behind, needed | per MWh moved, blank for free |
| `reduce`: a part of the load is not served | the reduction | the most that is reduced in the run or in each period, blank for no limit | per MWh reduced, needed (0 is allowed) |
| `serve`: work that needs an amount of energy | the draw from the grid | the energy the work needs, once or in each period, needed | per MWh not served by the deadline; blank: all of it must be served |
| `site`: a place where one of these may draw | the draw from the grid there, loss included | must be blank, as `per` | per MWh drawn there, blank for 0 |

**`per`.** For `serve` the energy is needed in every period, no more and no less: the pace of a factory. For `reduce` it is the most of every period.
For `shift` it says how often what moved is settled: at the end of each period the load has drawn what it used in it. `energy_mwh` of `shift` stays the
size of the buffer. A period that the run or the window covers in part counts with that part of its hours: half a day needs half of a daily total. In a run with
sampled days the hours each snapshot stands for count, except for `serve`, which works through the hours that are modelled.

**A window on `shift`.** Outside `start` to `end` the load draws what it uses. At `end` everything that moved is settled.

**The cost of `shift`.** A cost on the link would be the same in every solution, because the total draw is fixed, and a cost on the store cancels between
charge and discharge. So the solve gets a variable for the size of the store's power. Half of it is the energy moved: what goes in comes out.

**`site`.** All sites with the same `load` form a cluster: together they serve its demand in every hour. Each has its own limits, by hour too, rate of change, window, cost and
`factor`. The sites replace the bus the demand had. A load at bus A with sites at B and C no longer draws at A; add a site at A if it may. The notes of the run say so. What moves in space
can also move in time: a `shift` or `reduce` row on the load, or the `serve` row, stays as it is and its limits count for the cluster as a whole.

**Calls.** A call is a stretch of hours with a reduction. Any of the last five columns makes a `reduce` resource come in calls: it reduces nothing, or at least `p_min_mw`, or one of its
levels. So `p_min_mw` has another meaning here: not a reduction that always happens, but the least while a call lasts. It has to be above 0, or `levels` given; otherwise an hour with no
reduction could count as a call. `ramp_mw_per_h` then holds inside a call; a call begins and ends at any power. A call lies wholly inside the run, its window, its investment period and its
sampled block, and counts in the period in which it begins. Two calls with no hour between them are one call. A level above `p_max_mw`, below `p_min_mw` or above the load is not available in
that hour. Levels suit slower inference: `20%, 40%` of the load.

Several `reduce` rows may name the same load: that is a stepped curve. One load can have one `shift`.

## 3. What it becomes in PyPSA

```
shift, reduce:   bus of the load --link drlink_<load>--> bus dr_<load> --> the load
                                                          |-- store drstore_<load>                    (shift)
                                                          |-- generator load_shedding_elastic_<name>  (reduce)

serve:           bus --link flexlink_<name>--> bus flex_<name> --> store flexstore_<name>
                                                          |-- generator load_shedding_elastic_<name>  (when cost is given)

sites:           bus of site 1 --link flexsite_<name 1>--+
                 bus of site 2 --link flexsite_<name 2>--+--> bus flexnode_<load or serve name> --> one of the two pictures above, or the load itself
```

A site link has efficiency 1 / `factor` and the cost of the site. The link only runs towards the load, so a reduction can never be larger than the load and never sells energy to the grid.

`flex_windows.py` adds what no component can state, and only where it is needed: totals per period of `reduce`, the cost of moving, the free start level of a
`shift` that closes at the end of periods, and the condition below for rolling runs. A resource without `per`, without a window or cost on `shift`, in a run that is solved in
one go, is made of components alone.

`flex_calls.py` adds the on/off variables for calls, for the resources that state such a limit and no others. A run with them takes longer and has no shadow prices, like a run with unit
commitment, and its notes say so. PyPSA's own unit commitment is not used, because it has no longest run, no number of starts and no levels.

`flex_forecast.py` builds the resources a second time with the forecast load, when a run has a day-ahead stage ([ALGORITHM.md](./ALGORITHM.md#day-ahead-and-real-time)). Every solve takes
each hour from the version it knows, and what is left of energy, calls and buffers follows real time.

### Operating reserve

A reserve product with `includeFlexDemand` may be held by `shift`, `reduce` and `serve` resources, all or those in `flexDemandNames` (Settings, Operating reserve, for the first product and under
*More products*; MCP `set_run_settings`). Up is less draw, down is more. A resource holds only what it can give for `reserveDurationHours` and still do its work: a `shift` or `serve` has to catch
up before its closing or deadline, a `reduce` keeps its energy and its limits on calls. With sites the reserve is held at the sites, in MW at the grid. Loads that move by the old settings
(section 5) hold none; add a resource for them. A hold in a run with calls needs one more on/off variable per snapshot.

Results: the block `reserve` lists the resource or site under *Flexible demand*, with its mean MW and revenue. By the hour: series `links-r_flex` (`shift`, `serve`, sites) and
`generators-r_flex` (`reduce`), in MW, with `r2_flex` and so on for further products. Equations: [ALGORITHM.md](ALGORITHM.md#reserve-from-flexible-demand).

### Runs that are cut into pieces

| Run | What happens |
|---|---|
| Rolling windows, ST of a chain | Every limit holds over the whole run. Stores carry their level from window to window. A window may use only what earlier windows left of a `reduce` total, in proportion to its hours. And each window contains the resource alone for the time after it, without the grid and without a cost: it has to be able to finish. So a deadline three windows ahead is met, also with a rate of change |
| MT of a chain | One solve, as before. It makes a level plan of `serve` work, which ST follows like any storage plan. That gives long work its best time. `reduce` totals and `shift` get no plan |
| Calls in rolling windows and ST | Exact. A window reads the calls before it from the results: whether one lasts, since when, and when the last one ended. It begins a call only if the call can reach its shortest length, also after the window, and leaves the energy for that. Of `max_calls` and `energy_mwh` it may use a part in proportion to the hours so far, rounded up to whole calls |
| Calls in LT and MT of a chain, and with Force LP | Relaxed, with a note and `callsRelaxed` in the result. These runs are linear on purpose: LT for its size, MT for the prices of its plan, and their long blocks could not show a call of an hour. Only the longest time that calls can last in all is kept, with the upper limit and the energy. The use is an upper estimate, so LT may count on more reduction than ST can deliver |
| Plans made again during ST (`mtUpdate` of the chain) | The new MT gets what is left of each resource: its energy, its calls, the hours a running call may still last, and the level and base of a `shift` buffer |
| Rolling without a chain | A window does not see later prices. Work with a far deadline waits until it has to run, or runs where the window happens to be cheap. State `per`, or use a chain |
| A run over a part of the snapshots | A total without `per` counts for the run, whatever its length. With `per` it is scaled. `start` or `end` outside the run stops the run if one energy amount belongs to the whole window |
| Investment periods, sampled days | `per` is needed for `serve` and `reduce` with an energy. `shift` closes in every investment period |

In a rolling run, and where a `shift` has a period or a window, the level of `drstore_<load>` counts from the demand: above 0 the load has drawn ahead, below 0 it is behind.

## 4. When a run stops

A row is never skipped. The run stops before it solves, and names the resource and the reason, when

- a column is unknown, a number cannot be read, a needed field is blank, or a field does not belong to the kind;
- a name is used twice, or a series column names no resource;
- the load or bus does not exist, or the load already moves by the old settings;
- a lower limit is above the upper one, the window is empty or outside the run, or the energy cannot be reached or avoided with the limits;
- the sites of a demand can serve less than it needs in an hour, or their lower limits more than it takes; `load` of a site is unknown, or is both a load and a `serve` resource;
- a limit on calls is on another kind, has no least reduction, or leaves no possible call (the longest shorter than a snapshot or than the shortest, the smallest call above `energy_mwh`);
- the run type cannot honour it: in a pathway and in sampled days one energy amount of `serve` or `reduce` would count again in every part, so `per` is needed; stochastic runs change the load after the limits are checked; power flow, contingency and
  the rule-based market simulation solve no optimisation.

One case is a note and not a stop: a resource whose window lies outside the run, or a `reduce` whose limit is 0 there, has nothing to do. (`serve` and `reduce` with one energy amount for
the whole window stop, see above.) A rolling run that fails in a window names flexible demand as a possible cause.

## 5. The old settings

`demandResponseConfig` stays as it is, in projects, scenarios, the screen and the MCP tools. It is read into the format for each chosen load $l$ with
peak $\hat d_l$:

| Setting | Record |
|---|---|
| `enabled`, `shiftFraction` $f$, `maxShiftHours` $h$ | `shift`, `load` = $l$, `p_min_mw` = 0, `p_max_mw` = $\hat d_l (1+f)$, `energy_mwh` = $f \hat d_l h$ |
| `elasticEnabled`, `elasticFraction` $q$, `wtpMax` $v$ | four `reduce` records, `load` = $l$, `p_max_mw` = $q \hat d_l / 4$, `cost` = $v\,(1 - (k + 0.5)/4)$ for $k = 0..3$ |
| `loads` | which loads get records; empty for all with a demand above 0 |

Two differences are kept so that results do not move. The old elastic blocks sit on the bus of the load and not behind the link, so in an hour with
little demand they can take off more than the load uses. And the apply step still writes `dr_*` rows into the workbook. A name in `loads` that is not in the
model is still passed over, but the notes of the run now say so.

`backend/tests/component/demand/test_demand_response_baseline.py` compares with results captured from the code before this step.

## 6. What the later steps add

| Step | Uses | Adds |
|---|---|---|
| F2 time shifting (done) | `shift` with `energy_mwh`, `start`, `end`, `ramp_mw_per_h`; `serve` with its deadline | `per`; window and cost for `shift`; rolling runs, chains and investment periods |
| F3 spatial shifting (done) | every kind, with its limits for the cluster | kind `site` and `factor` |
| F4 reduction limits (done) | `reduce`, its limits, energy, cost and `per` | `max_calls`, `min_call_h`, `max_call_h`, `rest_h`, `levels` |
| F5 reserves (done) | the distance of the power from its limits, its level and what is left of its energy and calls, `ramp_mw_per_h` | no column: a reserve product says who holds it (`includeFlexDemand`, `flexDemandNames`) |
| F6 value and purchasing (done) | every limit, and `cost` | no field; the run option `flexDemandFixed` and a study (section 7) |

Each of these columns is added with its step and not before.

## 7. What it is worth

| For | How | Where |
|---|---|---|
| the buyer | the power bill of the resources without and with their flexibility, at one price for all places and at the price of each bus; at spot, with a PPA, and with a price for energy that is not matched in its hour | Results, Post-analysis, Procurement strategy, *Value of flexible demand*; MCP `value_flexible_demand`; `POST /api/procurement/flexibility` |
| the system | the difference in total cost between two runs, one of them with *Flexible demand stands still* (`flexDemandFixed`) | Settings, Solver, Advanced; MCP `set_run_settings`; then as above, with the second run to compare with |

Without flexibility means: loads are served as they come, `serve` work is done as soon as its limits allow, nothing is reduced that does not have to be, and a demand with sites draws at its own bus, or at
its first site if the own bus is not one of them. Both schedules keep the same limits, so a resource that has no choice is worth 0. The fixed run holds the schedule as loads (`flexfixed_<name>` for work and
further sites), keeps the loads of the old settings where they were, and has no `flexDemand` block.

Take the prices from the fixed run: in a run that already used the flexibility they are flatter. A run with on/off decisions stores no prices and is refused, as are runs with investment periods or
scenarios. The settings of the screen are saved in the project. Equations: [ALGORITHM.md](ALGORITHM.md#value-of-flexible-demand).

## 8. EV fleets

A fleet that sells to the grid (V2G) stays on its storage unit in the EV module: the format has no discharge to the grid, and a fleet stays at one bus there. A fleet that only charges can
be stated in the format, and then it can charge in several places. Nothing is converted by itself; the EV module and its results are as before.

| Fleet | Format |
|---|---|
| driving energy by hour, taken from the battery (MW) | a load |
| battery of the whole fleet (MWh) | `shift` on that load, `energy_mwh` = the battery, `p_max_mw` = all chargers |
| chargers at a place x share of the fleet plugged in there, by hour | a `site`, with its hourly upper limit |
| charging efficiency | `factor` = 1 / efficiency |

`backend/tests/component/demand/test_flex_demand_sites.py` runs one fleet both ways, over a day, and the costs are equal. As in the EV module the fleet is one battery: the shares limit the power, not which
car holds the energy. Driving energy that is known only as a total by a deadline is `serve`.
