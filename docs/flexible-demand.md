# Flexible demand: one common format

Stage F1 of [STATUS.md](STATUS.md) 2.0. One record describes one flexible demand resource: a lift that can stop, a training job that can wait, a
load that can move by some hours. The demand response settings that existed before are read into the same record, and F2 to F6 build on it.
The equations and symbols are in [ALGORITHM.md](ALGORITHM.md#flexible-demand).

Code: `backend/app/modules/demand_response/` (`flex.py` the format, `flex_network.py` the PyPSA components, `shift.py` the old settings,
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

### Runs that are cut into pieces

| Run | What happens |
|---|---|
| Rolling windows, ST of a chain | Every limit holds over the whole run. Stores carry their level from window to window. A window may use only what earlier windows left of a `reduce` total, in proportion to its hours. And each window contains the resource alone for the time after it, without the grid and without a cost: it has to be able to finish. So a deadline three windows ahead is met, also with a rate of change |
| MT of a chain | One solve, as before. It makes a level plan of `serve` work, which ST follows like any storage plan. That gives long work its best time. `reduce` totals and `shift` get no plan |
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

`backend/tests/test_demand_response_baseline.py` compares with results captured from the code before this step.

## 6. What the later steps add

| Step | Uses | Adds |
|---|---|---|
| F2 time shifting (done) | `shift` with `energy_mwh`, `start`, `end`, `ramp_mw_per_h`; `serve` with its deadline | `per`; window and cost for `shift`; rolling runs, chains and investment periods |
| F3 spatial shifting (done) | every kind, with its limits for the cluster | kind `site` and `factor` |
| F4 reduction limits | `reduce`, its limits, energy and cost; several rows on one load as levels | number and length of calls |
| F5 reserves | the distance of the power from `p_min_mw` and `p_max_mw`, and `ramp_mw_per_h` | a column that lets a resource offer reserve |
| F6 value and purchasing | `cost`, and the result block `flexDemand` | runs with and without the resources; no field |

Each of these columns is added with its step and not before.

## 7. EV fleets

A fleet that sells to the grid (V2G) stays on its storage unit in the EV module: the format has no discharge to the grid, and a fleet stays at one bus there. A fleet that only charges can
be stated in the format, and then it can charge in several places. Nothing is converted by itself; the EV module and its results are as before.

| Fleet | Format |
|---|---|
| driving energy by hour, taken from the battery (MW) | a load |
| battery of the whole fleet (MWh) | `shift` on that load, `energy_mwh` = the battery, `p_max_mw` = all chargers |
| chargers at a place x share of the fleet plugged in there, by hour | a `site`, with its hourly upper limit |
| charging efficiency | `factor` = 1 / efficiency |

`backend/tests/test_flex_demand_sites.py` runs one fleet both ways, over a day, and the costs are equal. As in the EV module the fleet is one battery: the shares limit the power, not which
car holds the energy. Driving energy that is known only as a total by a deadline is `serve`.
