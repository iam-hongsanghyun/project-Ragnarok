# Tables that Ragnarok and the power pack exchange

Stage 0a of the [concept of the market simulation](market-simulation-concept.md). [tables.json](../backend/app/exchange/tables.json) is the source of the table definitions, and `scripts/gen_market_exchange_doc.py` makes the tables below from it. How to choose rules without editing the tables by hand is in [3a](#3a-where-to-choose-rules). The example is [two_regions.json](market-exchange/two_regions.json). The clock (`market_clock`) and the ledger (`market_ledger`) work with these tables. The equations are in [ALGORITHM.md](ALGORITHM.md#market-clock).

## 1. Principles

- **Numbers are only in Ragnarok.** The pack turns the tables into mago's format and turns the answer back into tables. mago knows neither electricity nor these tables.
- **One call is one step.** The pack remembers nothing. The same tables give the same answer.
- **An actor sees only what it may see.** A value that is not in `seen` cannot be used in a rule. This is what keeps the costs of others and tomorrow's real demand from leaking.
- **What is blank is not made up.** If a value that a rule needs is missing, the run stops and says which row of which table it is.
- **Types of actors, rules and policy instruments are values in the tables.** Adding a new type does not change the shape of the tables.
- The tables of PyPSA (`generators`, `buses`, `lines` and so on) and those that already exist (`RAGNAROK_FuelContracts` and so on) are used as they are. The same value is not written in two places.

## 2. Order of the exchange

> LT (every year) → PASA → MT (every month) → PASA → ST (every day: day-ahead market, same-day adjustment if needed, settlement)

| Stage | When it is asked | `kind` in `decisions` | What Ragnarok does with the answer |
|---|---|---|---|
| LT | Once a year | `build`, `apply`, `retire`, `annual_demand`, `open_site`, `close_site`, `sign`, `expand_line` | Changes `state_assets`, brings finished plants into service, checks with PASA |
| MT | Once a month | `outage`, `monthly_demand`, `monthly_fuel` | Puts the outages in and checks again with PASA |
| ST | Once a day | `demand`, `offer`, `sell_reduction` | Adds up by bus and dispatches with PyPSA, works out prices and settlement, stores the state |

When PASA says that capacity is short, what to do (put off a retirement, move an outage, secure capacity) is the decision of the market operator. The same step is asked once more, of the market operator only. This time `decisions` has the outages of the month with the PASA region of each plant (`place`), and outages that were put off to this month before are shown again too. `postpone_largest_outages` of the power pack moves outages of the region that is short to the next month, the largest first, until they cover the shortage. There is no repetition to find a balance. `operator` in `RAGNAROK_SimMarket` names the market operator, and the second question also gives it the `decisions` of everybody in this step. It may then decide `retire` and `outage` for the plants of other actors too.

PASA (`backend/market/structure/stages/market_pasa`) looks at whether each region can meet its demand in every snapshot of the year or month. It counts the size and the available share of running plants, the outages decided up to that month, stored energy, and the transmission limits between regions. Plants that are not in service yet or are retired are not counted. Random forced outages, ramps, minimum output, `RAGNAROK_SimMustRun`, the amount of fuel, and demand that could be moved or reduced are not counted either. The results are kept in the table `pasa` by region and month, and a shortage is written in the notes of the step with its region, MW, month and worst snapshot. If there is no market operator, or it changes nothing, the run goes on. A day of that month is then solved with the shortage at `shortage_value`; without that value it stops and also names the shortage PASA found. The equations are in [ALGORITHM.md](ALGORITHM.md#market-pasa).

`links` from a fuel bus to an electric bus are settled as plants. They are paid the price at `bus1`, and their cost is `dispatch.cost`, with the fuel in it. They need an `owner`. Their size and the MW of an outage are on the side that goes in (`bus0`), as in PyPSA. The `cost` of such a plant is not in `seen`. A generator that only supplies fuel sells no electricity. It may have no `owner`, and with one it is still not in `state_assets`, so nobody offers it.

The clock calls the parts in this order.

1. **LT**: finance (without `decisions`: loans that go on into the year, plants that come into service, needed prices) → combinations of policies (`policy_options`, `policy_bid_points`) → actors → allocating the requests → finance (with `decisions`: building and retirement) → PASA → the owners of the lines answer, and finance begins their lines
2. **MT**: actors → PASA
3. **ST**: actors → dispatch → ledger
4. **End of the year**: the ledger is called once more with the LT `step` of the year. It books fixed costs, building costs, the money of the grid, loans and interest on debt, and settles what goes by the year: contract periods that are open, obligations and certificates, free allowances for carbon, tariffs that follow cost, and refunds.

Where neither days of ST nor stated values give a project the past prices it needs, the **price outlook** (`backend/market/structure/stages/market_price_outlook`) takes their place before the first finance of LT. `outlook(tables, step, years)` dispatches the days of `RAGNAROK_SimOutlookDays` with the plants and costs of the start-up year, and gives `prices`, `dispatch` and `step` in the same shape as the days of a past year, with remarks. Every plant offers its variable cost, and the rules of `RAGNAROK_SimMarket` set the price. What happens when no days are stated is under "Past prices that LT sees" below. Equations and limits: [ALGORITHM.md](ALGORITHM.md#price-outlook-without-a-daily-market).

Finance gets the `prices` and `dispatch` of the past years; the `weight` of those days is in the past ST rows of `step`. The dispatch also gets the outages (`outage`) and the monthly fuel decisions of the year as `decisions`; the `step` of these rows is the number of the step in which they were decided. No decision and a quantity of 0 are not the same: without a row things go on as before, and `demand` 0 is the decision to use nothing.

**Switching stages on and off.** The project setting `stages` gives each of LT, PASA, MT and ST one of `off`, `optimise` and `simulate`. Any combination works, and a stage that is not stated is simulated. No company decides in an optimised stage: it takes the answer of least cost for the whole system, so `seed`, `actors` and company rules are not asked for. An optimised LT is solved with the settings of `RAGNAROK_SimBaseline`, and `ltPlan` says whether every year is solved anew (`yearly`) or all years at once (`whole`). An optimised PASA places the maintenance of units with `maintainable` on, every year. The days follow the plan of an optimised MT. An optimised ST is solved with the grid and without offers, and settled at its prices. A stage that is off leaves no results, and the later stages use what the model states.

- **With LT off**, only finance is called each year, without `decisions`. Plants under construction come into service, stated retirements happen and loans are repaid, each on its date. The actors are not asked.
- **With MT off**, outages are on the dates of `RAGNAROK_MaintenanceSchedule`.
- **With only PASA on, or only PASA and ST**, PASA looks once a year at every snapshot of the year, with the plants and outages the model states. Nobody is asked about a shortage.
- **With ST off**, there are no prices, no dispatch and no income of companies. With LT on, the end of the year books only fixed costs, building costs, the money of the grid and loans. Account balances stay as stated.

When not all four stages run, `step` has the column `stages` (such as `LT, ST`). When one of them is optimised, it has the column `optimised`. The rules of a stage that is off or optimised are handed over in `RAGNAROK_SimRules` with `active` off, so the row numbers do not change.

**Order and interval.** With the setting `order` = `loop`, LT, PASA, MT and ST go round once and the next LT sees the results. This also holds when nothing is stated. With `once`, LT decides all years first, and then MT and ST run year by year with those decisions. LT then does not see the results of ST and uses the stated values and `outlook`.

The setting `timing` has three values for each stage. When not stated, LT is 1 year, MT 1 month and ST 1 day.

- `every`: how often the stage decides. LT in years, MT in months, ST in days. PASA follows LT or MT and uses its own interval (months) only when both are off. `start` and `end` of `step` are that far apart. When one MT step has several months, each monthly decision names its month in `time`.
- `ahead`: how much further it looks. It is handed over as `look_to` of `step`. In ST the dispatch solves those days too and keeps only its own. In MT, PASA looks at those months too. In LT it is only handed to finance, `outlook` and the actors, and no rule reads it yet.
- `hours`: the time step. All series are handed over as means weighted by hours. The energy stays the same and the peak gets lower. It cannot be finer than the snapshots of the model.

When LT decides every few years, the setting `years` can choose which years in between are run. A year that is not run still has one LT row in `step` and an end of the year, and the row of the end has `like` (the year that stands for it). Plants coming into service, retirements, loans, fixed costs and building costs are booked by the dates of the year itself, and the payments of the days are those of the year that stands for it, one row per month. What goes on from year to year is worked out for the year itself, from the quantities of the year that stands for it: the settlement periods of a ppa with the credit it begins with, and the obligations and certificates with its own share, penalty and certificates left over. The details are in [ALGORITHM.md](ALGORITHM.md#market-clock).

**Past prices that LT sees.** For a year that ST worked out, its results are used, otherwise `RAGNAROK_SimOutlookValues`. If even one of the years a project looks back at has neither, the project uses the price outlook of its start-up year in place of the past years. The outlook dispatches the days of `RAGNAROK_SimOutlookDays` at cost and is handed over as `prices`, `dispatch` and `step` of that year. So with `loop` the first year uses the outlook, and the later years the days that were worked out. If no days are stated either, a run with ST names both tables and stops before it starts. With ST off there are only a WACC and a needed price, and `expected_price` is not in `seen`. A `build` rule that reads that price leaves the project out of the choice (it is handed over with `buildable_mw` 0).

**One step of a day (ST)**

1. Ragnarok hands over `step`, the states and `seen`. `seen` has the prices up to yesterday, the actor's own profit and loss, and the forecast for tomorrow.
2. The pack gives back `decisions` and the changed `state_memory`.
3. Ragnarok checks the answer (section 4). It adds up demand by bus. Companies and uses are not passed to PyPSA.
4. PyPSA solves the dispatch. Under the market rule `uniform` it solves once without the transmission limits and once with them.
5. Ragnarok sets the prices by the rules of `RAGNAROK_SimMarket` and writes `ledger`.
6. It stores the state and goes on to the next day.

**Money of the grid, tariffs that follow cost, refunds** (only where their tables are filled in)

At the end of a year the order is: book all of the ledger of the year → yearly cost of the grid and `grid_fee` → the tariff on the highest MW (`tariff_capacity`) → refunds → the tariffs of the next year.

- **Lines.** Each year, after every company has decided, the owners of the lines answer (`line_rule`): `plan` begins the lines of `RAGNAROK_SimLinePlan` in time for their year, `optimise` widens the lines that lower the cost of wider lines and dispatch together, with the plan as the least. An optimised LT decides the lines itself. What somebody decided by `expand_line` is part of the plan. Cost, loans, yearly cost and tariff follow from the lines that are begun.
- **Money for the grid.** On when `RAGNAROK_SimGridFinance` has rows. The public part comes from the policy set (`grid_grant_*`, `grid_loan_*`) and goes first; the sources of the owner share the rest. The cost of a connection belongs to the project and is not in it.
- **Debt limit** (`RAGNAROK_SimDebtLimits`). The same for every actor. A plant or line with which its owner would owe more is not begun, a note says why, and it is due again the next year.
- **Tariffs.** The first year has the tariffs as stated. The cost of year y sets the tariff of year y+1, consumers see that tariff when year y+1 begins and decide by it, and what they use in that year sets the tariff of year y+2. Nothing is solved again inside a year. When a higher tariff makes consumers leave, fewer MWh share the same cost, so the tariff can rise again a year later. A small `follow` or a stated `most_change` slows this down, and the deficit until then stays with the seller as less cash or more debt.
- **Refunds.** A refund per MWh, and one by the bill at the end of the same year, lower the price of one more MWh (`refund_per_mwh`). A refund per customer or per site, and one by the bill in the next year, do not (`refund_lump`). MWh received under a PPA get no refund per MWh. Two refunds do not share out the same income twice.

The equations are in [ALGORITHM.md](ALGORITHM.md#grid-finance-tariffs-that-follow-cost-and-refunds-market-simulation).

Each day the actors get only the tables that the step needs. The hourly series are read once, when the run starts, and are not handed to the actors.

### Names in `seen`

| Name | `item` | Who may see it |
|---|---|---|
| `price` | Bus. Blank with one price for the whole market | `all` |
| `load_forecast`, `availability_forecast` | Bus, generator | `all` |
| `cost` | Plant (generator or storage). Running cost of the day, currency/MWh. Where a rule decides offers it is the cost of the dispatch, with the carbon price of the policy and charges on fuel and pollutants | Owner |
| `margin` | Plant | Owner. Unit currency/MWh or currency/MW/year |
| `output`, `constrained_mwh` | Plant | Owner |
| `needed_price` | Project. `time` is the start-up year | Actors that may build the project |
| `expected_price` | Project. Value of the start-up year. With contracts, one unit price that joins the contract price and the market price | Actors that may build the project |
| `buildable_mw` | Project. MW that can still be built: the smaller of what is left of `max_mw` and what the total limits leave from the start-up year on. 0 when there is no energy to sell or no price can meet the financing terms | Actors that may build the project |
| `room_mw` | Total limit (`total` in `RAGNAROK_SimBuildLimits`). A carrier and a place, such as `solar@bus:N`, `all@region:north`, `wind@everywhere`. MW that may still be added there from the year in `time` on. 0 when it is exceeded. Only for places with a limit | `all` |
| `not_begun_mw` | Plant. MW of a decision that ended this year or last year without being built, because of a total limit. The reason is in `note` of `state_assets` | Owner |
| `tariff`, `tariff_capacity` | Demand. The tariff to be paid in the year in `time`, where there are tariff rules (`RAGNAROK_SimTariffRules`): the mean of the energy tariff (currency/MWh) and the tariff on the highest MW (currency/MW/year). Not there in the first year | Owner |
| `refund_per_mwh` | Demand. What comes back for one more MWh bought (currency/MWh). It lowers the marginal price. For a refund paid at the end of the year, the rate of last year | Owner |
| `refund_lump` | Blank. Amount received whatever is used (currency). `time` is the year in which it is received; for a refund paid at the end of the year, last year | The actor that receives it |
| `under_construction` | Carrier. MW that are decided but do not run yet (`waiting` and `building`) | `all` |
| `accepted_mwh` | Plant. Energy accepted in the dispatch without transmission limits | Owner |
| `income`, `variable_cost` | Plant. Money received for the plant (currency), and its fuel, start-up and no-load costs and what it pays for carbon where that is booked by itself (currency) | Owner |
| `output_mw` | Plant. Actual output in each snapshot of yesterday (MW). 0 for a plant that has just come into service | Owner |
| `offer_price`, `offer_mw` | Plant or demand. The actor's own `offer` and `sell_reduction` of yesterday. For an offer for the whole day `time` is the date | Owner |
| `offered_price`, `offered_mw` | Plant. The `offer` of all generators, by snapshot, of the most recent day that is public | `all`. Only on days on which `offers_published` is `yes` |
| `sold_mw` | Blank. Sum of what generators sold without transmission limits in each snapshot of yesterday (MW). Without storage and reductions | `all` |
| `refused_price_mw`, `refused_grid_mw` | Plant or demand. In each snapshot of yesterday, what was not sold because it was too dear and what could not be delivered because of the transmission limits (MW) | Owner |
| `capacity_short` | Region. Shortage in MW from PASA. `time` is the month that is short; in LT there is one row for each month | Market operator. Can be made public |
| `base_demand` | Demand. Hourly MW before anything is moved | Owner |

**Total limits and rules.** A rule reads `buildable_mw` for each project, and `room_mw` when it chooses a place and a technology. A decision that is larger than `buildable_mw` is not cut and built smaller. If a retirement that is already decided or the end of a limit makes room, it waits until that year (`note` has the year and the reason); otherwise the decision ends. While it waits, later decisions can still build as much as the room that is left. A decision that ended can be made again the next year.

A project that is fully built and one with `buildable_mw` 0 have no price rows, and the power pack leaves both out of the choice. `buildable_mw` is counted without the policies that are chosen. An actor that decides LT by an `apply` rule only, without a `build` rule, gets the largest `buildable_mw` among the combinations of `policy_options`. Names can be added. If a name that a rule asks for is not in `seen`, the run stops.

### Names of the market rules (`RAGNAROK_SimMarket`)

The source is [market_names.json](../backend/app/exchange/market_names.json); the market screen, MCP, the dispatch, the clock, the ledger and PASA all read this list. Without a name that has `yes` under `Needed` nothing is run. A further reserve product is written as `reserve.<product>.<item>`.

<!-- market-names:start -->

| Group | Name | Unit | Needed | Value |
|---|---|---|---|---|
| Dispatch | `offer_rule` | - |  | What the plants are dispatched by. `cost`: by evaluated cost. `offer`: by the prices of the `offer` decisions. Needed when ST is simulated. |
| Dispatch | `lookahead_hours` | h |  | Hours solved beyond the day. Only the day itself is kept as a result. Blank = 0. |
| Dispatch | `mip_gap` | 0-1 |  | Largest relative gap of an on/off problem. Blank = the default of HiGHS. |
| Dispatch | `outage_sample` | - |  | Number of the forced outage sample (`RAGNAROK_OutageSamples`). Blank = no forced outage. |
| Dispatch | `carbon_in_offer` | - |  | Whether the value of free allowances counts in the dispatch cost. Free allowances per MWh lower the cost whatever is chosen here, a yearly amount never does. Needed where `carbon_paid_share` is below 1 and no such free allowances are stated. `full`: yes, every tonne counts at the full price. `paid`: no, only what is paid counts. `share`: the share `carbon_offer_share` of it. |
| Dispatch | `carbon_offer_share` | 0-1 |  | Share of the value of free allowances that counts in the cost: 0 = only what is paid, 1 = the full price. Needed when `carbon_in_offer` is `share`. |
| Dispatch | `missing_offer` | - |  | What a generator gives in an hour for which it states no quantity. `full`: all it can give. `none`: nothing. With offer_rule offer this also holds for a generator without any offer. Needed when a generator states no quantity for some hour. |
| Dispatch | `missing_price` | - |  | A generator without an offered price where offer_rule is offer. `refuse`: the run stops and names it. `at_cost`: it offers its own variable cost. Blank = `refuse`. |
| Dispatch | `offer_covers` | - |  | What an offered price stands for where offer_rule is offer. `all`: energy, starts and being on: no other cost counts in the dispatch. `energy`: energy only: starts and being on count at cost beside it. Needed when offer_rule is offer and a unit has start-up or no-load costs. |
| Dispatch | `fuel_price_rule` | - |  | The fuel price of a link plant with several supplies on its fuel bus. `dearest_used`: that of the dearest supply in use. `cheapest_used`: that of the cheapest supply in use. `mean_used`: the mean of those in use, by what each gives. Needed when such a plant burns fuel from several supplies in the same hour. |
| Dispatch | `market_schedule_limits` | - |  | What the schedule without the grid (price_rule uniform) keeps of the grid. `none`: nothing: every bus reaches every other one without limits and losses. `links`: the limits and losses of links between areas; lines and transformers have none. Blank = `none`. |
| Price | `price_rule` | - | yes | How the price is set. `uniform`: one price for the whole market, set without the limits of the grid. `zonal`: a price for each bus. |
| Price | `price_cap` | currency/MWh |  | Highest price of an offer or a sold reduction. A price beyond it is not changed: the run stops and names the row. Blank = none. |
| Price | `price_floor` | currency/MWh |  | Lowest price of an offer or a sold reduction. A price beyond it is handled as with the cap. Blank = none. |
| Price | `offer_above_cap` | - |  | The offer of a plant whose own cost is above the cap. Needed when there is such an offer. `at_cost`: accepted up to its own cost. `refuse`: the run stops. |
| Price | `commitment_in_price` | - |  | How start-up and no-load costs enter a `uniform` price. Needed when a plant has such costs. `none`: neither is in it. `no_load`: the no-load cost. `no_load_and_start`: the no-load and the start-up cost. |
| Price | `price_setters` | - |  | Carriers that may set a `uniform` price. Commas between several. Blank = every generator and every sold reduction. |
| Price | `price_setting` | - |  | How a uniform price is found. `units`: the dearest unit that runs and could have given less. `dearest`: the dearest unit that runs, also one held up by its minimum load or a ramp. `balance`: what one MWh more of load would cost: storage and shortage set it too, and price_setters has no part in it. Needed when price_rule is uniform and ST is simulated. |
| Price | `optimised_price` | - |  | The one price of a uniform market in an optimised ST, which finds a price for each bus. `load_mean`: the mean of the buses, weighted by their load. `plain_mean`: the plain mean of the buses. `highest`: the highest price of a bus. `bus`: the price at optimised_price_bus. Needed when price_rule is uniform, ST is optimised and the market has several buses. |
| Price | `optimised_price_bus` | - |  | Bus whose price is the one price of an optimised ST, where optimised_price is bus. Blank = none; it must be stated for bus. |
| Price | `shortage_value` | currency/MWh |  | Value of load that is not served. Blank = no shortage is allowed, and the run stops if there is one. |
| Price | `shortage_sets_price` | - |  | Whether a snapshot with a shortage has that value as its price. `yes`, `no`. Needed when shortage_value is stated and load is not met in some hour. |
| Payments | `constrained_on` | - | yes | What is paid for output above the market plan, given because of the grid. `cost`: the cost of the plant. `price`: the market price. `none`: nothing. |
| Payments | `constrained_off` | - | yes | What is paid for output in the market plan that was not let out because of the grid. `lost_margin`: the price less the cost. `none`: nothing. |
| Payments | `buyer` | - | yes | Actor that buys the power and sells it on. |
| Payments | `payment_rule` | - |  | What accepted power is paid. The dispatch is the same under both. `market_price`: the market price, for all. `as_offered`: to each the price it offered (`dispatch.offer_price`); users share the sum by their use. Only with `offer_rule` = `offer`. Needed when offer_rule is offer. |
| Published offers | `offers_published` | - |  | Whether everyone sees the past offers of generators. The value in force on the day of the step counts. `yes`, `no`. Blank = `no`. |
| Published offers | `offers_published_after_days` | day |  | Days from an offer to its publication. Needed when offers_published is yes. |
| Signing PPAs | `ppa_price_rule` | - |  | Where the price of a new PPA lies between the lowest price of the seller and the highest of the buyer. `seller_lowest`: the lowest price of the seller. `buyer_highest`: the highest price of the buyer. `middle`: the middle of the two. `share`: `ppa_seller_share` of the difference goes to the seller. Without it no PPA is matched, and the run says so. |
| Signing PPAs | `ppa_seller_share` | 0-1 |  | Share of the gain of a new PPA that the seller gets. Needed when `ppa_price_rule` is `share`. |
| Certificates | `certificate_price_rule` | - |  | How the price of a certificate is set. Needed when `RAGNAROK_SimObligations` or `RAGNAROK_SimCertificates` has rows. `stated`: `certificate_price`. `found`: the price where the obligation meets the supply, with the penalty as the upper limit. Not used when both sheets are empty. |
| Certificates | `certificate_price` | currency/certificate |  | Price of a certificate. Needed when `certificate_price_rule` is `stated`. With `found`, what a project expects as long as no price has been found. |
| Reserve | `reserve_in_market` | - |  | Whether the market plan without the limits of the grid holds the reserve too. `yes`, `no`. Blank = `no`. |
| Reserve | `reserve.requirementType` | - |  | What sets the amount of reserve. Needed when any other `reserve.<item>` is stated. `fraction`: a share of the load. `largestUnit`: the largest generator. `both`: the sum of the two. `fixed`: a stated number of MW. |
| Reserve | `reserve.fraction` | 0-1 |  | Share of the load held as reserve. Needed when `requirementType` is `fraction` or `both`. |
| Reserve | `reserve.requirementMw` | MW |  | MW added to the requirement. With `fixed` it is all of it. Blank = 0. |
| Reserve | `reserve.windError` | 0-1 |  | Share of the available wind output that is added. Blank = 0. |
| Reserve | `reserve.solarError` | 0-1 |  | Share of the available solar output that is added. Blank = 0. |
| Reserve | `reserve.largestUnitCount` | - |  | How many times the largest unit counts, with `largestUnit` or `both`. Blank = 1. |
| Reserve | `reserve.direction` | - |  | Direction of a named product. The first reserve is upward. Needed for every product. `up`: upward. `down`: downward. |
| Reserve | `reserve.name` | - |  | Name of the first reserve in the results. Blank = `Reserve`. |
| Reserve | `reserve.providers` | - |  | Generators that may hold reserve. `all`: every generator. `thermal`: generators other than variable renewables. Blank = `all`. |
| Reserve | `reserve.providerSelector` | - |  | Only the generators that fit: `column=value\|value&column2=value`. Blank = all. |
| Reserve | `reserve.spinning` | - |  | Whether only running generators may hold it. Needs `reserve.minStableLoad`. `yes`, `no`. Blank = `no`. |
| Reserve | `reserve.minStableLoad` | 0-1 |  | Least output of a running generator, as a share of what it can give. For all products. Needed when `spinning` is `yes`. |
| Reserve | `reserve.responseMinutes` | min |  | A generator holds at most what it can ramp up or down in this time. Blank = no limit. |
| Reserve | `reserve.includeStorageUnits` | - |  | Whether storage may hold it too. `yes`, `no`. Blank = `no`. |
| Reserve | `reserve.reserveDurationHours` | h |  | Hours for which storage and flexible demand must be able to keep giving it. Needed when storage or flexible demand may hold it. |
| Reserve | `reserve.includeFlexDemand` | - |  | Whether flexible demand may hold it too. `yes`, `no`. Blank = `no`. |
| Reserve | `reserve.flexDemandNames` | - |  | Names of the flexible demands that hold it. Commas between several. Blank = all. |
| Reserve | `reserve.reserveCost` | currency/MW/h |  | Cost of holding 1 MW for 1 hour. Blank = 0. |
| Reserve | `reserve.shortfallPrice` | currency/MW/h |  | Value of 1 MW that is missing for 1 hour. Blank = the reserve must be held. |
| Reserve | `reserve.regionColumn` | - |  | Column of `buses` that holds the region, when each region has its own reserve. Blank = one for the whole system. |
| Adequacy | `pasa_margin` | 0-1 |  | Margin PASA asks for beyond the load (a share of the load, 0.1 is 10 %). Blank = 0: only whether the load can be served. |
| Adequacy | `pasa_margin_mw` | MW |  | Margin PASA asks for beyond the load in MW, for the whole system; the loads share it by their size. It is added to pasa_margin. Blank = 0. |
| Adequacy | `pasa_margin_largest` | - |  | Whether the size of the largest generator that runs is a margin of PASA too, on top of pasa_margin and pasa_margin_mw. `yes`, `no`. Blank = no. |
| Adequacy | `pasa_region_column` | - |  | Column of `buses` that holds the regions of PASA. Blank = every bus is a region. |
| Adequacy | `pasa_regions` | - |  | Number of regions to make from the grid. Not together with `pasa_region_column`. One more region doubles the work. |
| Adequacy | `pasa_reserve` | - |  | Whether PASA keeps the reserve of the market (`reserve.<item>`) free too. `yes`, `no`. Blank = `no`. |
| Market operator | `operator` | - |  | Actor that is asked once more when PASA finds a shortage. Without it nobody is asked, and the run says so. |
| Lines of the grid | `line_rule` | - |  | How the owners of the lines decide each year, after the companies. An optimised LT decides the lines itself and does not read this. `plan`: the stated plan is begun in time for its year. `optimise`: least yearly cost of wider lines and dispatch, with plants, demand and the decisions of the year given and the plan as the least; settings of `RAGNAROK_SimBaseline`. Blank: `plan` where a line plan is stated, otherwise no line is widened. |
<!-- market-names:end -->

An actor without a contract buys at the market price. With a `tariff` contract it buys at that price.

### Names of the policy instruments (`RAGNAROK_SimPolicies.instrument`)

Only the rows of the run's `policy` are used. A row holds where both its target (`applies_to`) and its region (`region`, blank = everywhere) fit and `leave_out` does not have the name. "Only the solar of one region" is `applies_to` = `solar` and `region` = that region. Several regions are separated by commas; for several carriers there is one row each.

When several rows of one instrument fit, only the narrowest is used. The target comes first, in this order: standing plant, project, actor, type, carrier, `all`. With the same target, a row with a region goes before one without. So `solar` goes before "`all` of one region", and the name of a project always goes before "`solar` of one region". A row with one region and a row with two are equally narrow. If two rows are equally narrow, nothing is chosen: the calculation stops and names the numbers of both. This rule is in one place, `backend/market/policy/support/policy_reach.py`, and finance, the daily market, the settlement of contracts and the baseline optimisation all use it.

A region is a value in a column of `buses`: the columns that `pasa_region_column` and `reserve.regionColumn` of `RAGNAROK_SimMarket` name. If no column is named, every bus is a region, as in PASA. The region of a project or a plant is that of its `bus`. A region or a name that does not exist stops the calculation.

Most instruments act only when something is decided or financed, so they do not hold for standing plants, and choosing a standing plant as the target says so. These act on standing plants too: `carbon_price` and the other carbon instruments (below), `long_contract`, and REC income (`rec_price`, `rec_weight`, `rec_payer`). The instruments `grid_grant_*` and `grid_loan_*` act on lines, by the year in which the line is begun. The year that counts is the year of the decision for a project and the year of operation for a standing plant. For `long_contract` and REC income it is the year of the decision where the plant has `state_assets.decided_year`. A contract that a policy opens is settled only for the energy of the plants its row holds for. The REC price is paid only for energy sold in the market without a contract, day by day, by `rec_payer` (`ledger.reason` = `certificates`). If there is no actor to pay it, the check before the run says so and the run does not start. It is in the `income` and `margin` that the owner sees, and not in `price`. Offers and dispatch do not change.

**Carbon price floor and paid allocation.** With `carbon_price` alone nothing changes: every tonne costs that price, which goes to `outside` with the fuel cost. As soon as one of the rows below reaches a plant, its carbon cost is worked out and booked by itself. These rows also act on plants that stand.

| To do this | State |
|---|---|
| Set a lowest price of a tonne | `carbon_floor`. The higher of market price and floor is paid |
| Collect the difference up to the floor as a charge | `carbon_floor_receiver` = who gets it. Without this row the allowance price itself does not fall below the floor |
| Raise the paid share over the years | a row of `carbon_paid_share` for each span of years (`from_year`, `to_year`) |
| Give free allowances per MWh, or a fixed amount a year | `carbon_free_benchmark` (t/MWh), `carbon_free_amount` (t/year or t/MW/year). A `carbon_paid_share` beside them cuts them by that share |
| Say who gets the money | `carbon_receiver`. Needed with any of the rows above |
| Let surplus allowances be sold | `carbon_surplus_buyer` = who buys them. Without it they lapse |

With a paid share alone, `carbon_in_offer` (`full`, `paid`, `share`) in `RAGNAROK_SimMarket` must say whether the value of free allowances counts in the offered cost. If it is missing, the run stops and names it. Free allowances per MWh come with every further MWh, so they lower the offer; a yearly amount does not change it. This rule changes dispatch and prices only: what is paid is always price x (emissions - free allowances).

The ledger's `reason` is `carbon` (allowances), `carbon_floor` (the charge up to the floor) or `carbon_surplus` (allowances sold). What is given back at the end of the year has the same `reason`; the receiver pays it and its `quantity` is below 0. A yearly amount is settled at the end of the year, and only for the part of the year that was simulated. These rows hold by year of operation for projects too. With a blank `to_year` the last value goes on; in a year without a row of `carbon_price` carbon costs nothing, and the finance names that year. Equations: [ALGORITHM.md](ALGORITHM.md#carbon-price-with-a-floor-and-free-allowances-market-simulation).

A row with `active` off (`no`) keeps its values and nobody uses it. This holds for finance, the daily market, long-term contracts, the baseline optimisation, the check before a run and the tables the pack gets. When a narrow row is switched off, the next narrowest takes its place. A contract named in a `long_contract` row that is off is still a contract that a policy opens, so it stays closed. If all rows of a policy set are off, the set changes nothing, and the check says so.

There is one list, `backend/market/policy/support/policy_instruments.json`. "Goes with" is for projects with `loan_terms` = `stated`.

<!-- policy-instruments:start -->

| Group | Name | Unit | Goes with | Effect |
|---|---|---|---|---|
| Cost of the project | `investment_subsidy` | `currency/MW` or `0-1` |  | Lowers the net investment. `0-1` is a share of investment and connection cost |
| Cost of the project | `public_connection` | `currency/MW` or `0-1` |  | Connection cost paid by the public. Taken off the net investment and booked as a cost of the one who pays. `0-1` is a share of the connection cost. A share in `investment_subsidy` is multiplied by the investment left after it |
| Terms of the loan | `interest_support` | `0-1` |  | Taken off the rate of the market loan (its domestic part) |
| Terms of the loan | `policy_loan_share` | `0-1` | `policy_loan_rate`, `policy_loan_tenor` | Share of the loan that is a policy loan |
| Terms of the loan | `policy_loan_rate` | `0-1` | `policy_loan_share`, `policy_loan_tenor` | Interest rate of the policy loan |
| Terms of the loan | `policy_loan_tenor` | `year` | `policy_loan_share`, `policy_loan_rate` | Tenor of the policy loan |
| Terms of the loan | `policy_loan_lender` | `actor` | `policy_loan_share`, `policy_loan_rate`, `policy_loan_tenor` | Actor that gives the policy loan. Without it `outside` |
| Terms of the loan | `guarantee` | `0-1` | `guarantee_spread`, `guarantee_dscr`, `guarantee_default`, `guarantee_loss`, `guarantee_risk_price` | Share of the market loan that is guaranteed |
| Terms of the loan | `guarantee_spread` | `0-1` | `guarantee`, `guarantee_dscr`, `guarantee_default`, `guarantee_loss`, `guarantee_risk_price` | Spread of the loan with the guarantee |
| Terms of the loan | `guarantee_dscr` | `-` | `guarantee`, `guarantee_spread`, `guarantee_default`, `guarantee_loss`, `guarantee_risk_price` | DSCR of the loan with the guarantee |
| Terms of the loan | `guarantee_default` | `0-1` | `guarantee`, `guarantee_spread`, `guarantee_dscr`, `guarantee_loss`, `guarantee_risk_price` | Chance of default in a year |
| Terms of the loan | `guarantee_loss` | `0-1` | `guarantee`, `guarantee_spread`, `guarantee_dscr`, `guarantee_default`, `guarantee_risk_price` | Loss given default |
| Terms of the loan | `guarantee_risk_price` | `0-1` | `guarantee`, `guarantee_spread`, `guarantee_dscr`, `guarantee_default`, `guarantee_loss` | Yearly price of risk on the guaranteed balance. Both costs are given: the mean loss, and the cost with the price of risk added |
| Terms of the loan | `guarantee_fee` | `0-1` | `guarantee`, `guarantee_spread`, `guarantee_dscr`, `guarantee_default`, `guarantee_loss`, `guarantee_risk_price` | Guarantee fee. A rate on the whole domestic market loan, not on the guaranteed part, and income of the guarantor. Without it there is no fee |
| Terms of the loan | `foreign_share` | `0-1` | `foreign_rate`, `hedging_cost` | Share h of the market loan that is foreign capital. Rate = (1-h) × domestic rate + h × (foreign rate + cost of currency hedging) |
| Terms of the loan | `foreign_rate` | `0-1` | `foreign_share`, `hedging_cost` | Foreign rate |
| Terms of the loan | `hedging_cost` | `0-1` | `foreign_share`, `foreign_rate` | Cost of currency hedging |
| Terms of the loan | `base_rate` | `0-1` |  | Replaces the base rate by this value |
| Return of equity | `equity_return` | `0-1` |  | Replaces the required return of equity by this value. Any value above -1 (-100 % a year); it may be above 1. Results show it beside the return without the policy |
| Return of equity | `equity_risk_price` | `0-1` |  | Makes the required return of equity follow from risk with this price λ of one unit of volatility, in place of what the finance row says: r_e = `risk_free_rate` + λ × volatility of the equity cash flow. The finance row gives `volatility` and `equity_risk_years`, and `risk_free_rate` where the policy has none. Not for a project that `equity_return` reaches too |
| Return of equity | `risk_free_rate` | `0-1` |  | Replaces the risk-free rate r_f of the required return of equity by this value. The base rate of the loan stays as it is. Not used where the return of equity is stated |
| Certainty and level of income | `long_contract` | `contract` |  | The value is the name of a contract in `RAGNAROK_SimContracts`. A contract named by this instrument is in force only under that policy. It stays closed if the row is switched off. Only the projects and standing plants for which this row holds sell under it |
| Certainty and level of income | `ppa` | `offer` |  | The value is the name of an offer in `RAGNAROK_SimPpaOffers`. Commas between several. Partners are found once for all projects that apply in the year, and the contracts found are put into `RAGNAROK_SimContracts`. It must be `automatic` or `chosen`, and holds only for projects that are not built yet |
| Certainty and level of income | `rec_price` | `currency/MWh` | `rec_weight`, `rec_payer` | REC price. Price of energy without a contract = SMP + weight × REC price. It counts when a project is judged, and is paid in the settlement of the day to built projects and standing plants (`certificates`). It changes no offer and no dispatch: whether to offer lower is a rule of the company. It is one way to treat an RPS; how to treat the quantity of the obligation is not decided here |
| Certainty and level of income | `rec_weight` | `-` | `rec_price`, `rec_payer` | REC weight |
| Certainty and level of income | `rec_payer` | `actor` | `rec_price`, `rec_weight` | Actor that pays for the certificates. The run stops if it is not stated. `outside` = outside the model |
| Running cost | `carbon_price` | `currency/t` |  | Multiplied by `co2` and added to the variable cost of a project. In the market of a day the value of the year of operation holds for standing generators too, and `applies_to` can also be the name of a generator |
| Running cost | `carbon_floor` | `currency/t` | `carbon_price` | Lowest price of a tonne of CO2. Each year the higher of `carbon_price` and this is paid |
| Running cost | `carbon_floor_receiver` | `actor` | `carbon_price` | Who gets the charge on top, from the market price up to the floor; `outside` = not in the model |
| Running cost | `carbon_paid_share` | `0-1` | `carbon_price` | Share of the allowances that must be bought; the rest is free. With `carbon_free_benchmark` or `carbon_free_amount`, those are multiplied by 1 less this share |
| Running cost | `carbon_free_benchmark` | `t/MWh` | `carbon_price` | Free allowances for each MWh of output. They grow with the output, so they lower the marginal cost. A plant without emissions gets them too if the row reaches it |
| Running cost | `carbon_free_amount` | `t/year` or `t/MW/year` | `carbon_price` | Free allowances of a year, for each plant or each MW. They do not depend on the output, so the marginal cost stays. Settled at the end of the year |
| Running cost | `carbon_receiver` | `actor` | `carbon_price` | Who is paid for allowances; `outside` = not in the model. Needed with any other carbon instrument |
| Running cost | `carbon_surplus_buyer` | `actor` | `carbon_price` | Who buys the allowances left at the end of the year, at the allowance price; `outside` = not in the model |
| Running cost | `carbon_ceiling` | `currency/t` | `carbon_price` | Highest price of a tonne of CO2. What is paid is the higher of `carbon_price` and `carbon_floor`, and this at most |
| Running cost | `carbon_surplus_price` | `currency/t` | `carbon_price` | What `carbon_surplus_buyer` pays for an allowance that is left. Without it the allowance price |
| Money for the grid | `grid_grant_share` | `0-1` | `grid_grant_payer` | Share of the investment cost of lines granted by the public, by the year in which the line is begun. `applies_to` is a line, an owner, a type or `all`; for a region it is enough that one end is in it |
| Money for the grid | `grid_grant_payer` | `actor` | `grid_grant_share` | Actor that pays the grant. `outside` = outside the model |
| Money for the grid | `grid_loan_share` | `0-1` | `grid_loan_rate`, `grid_loan_tenor`, `grid_loan_lender` | Share of the investment cost of lines lent by the public, by the year in which the line is begun |
| Money for the grid | `grid_loan_rate` | `0-1` | `grid_loan_share`, `grid_loan_tenor`, `grid_loan_lender` | Interest rate of that loan. Without inflation, like the other sources of the grid |
| Money for the grid | `grid_loan_tenor` | `year` | `grid_loan_share`, `grid_loan_rate`, `grid_loan_lender` | Tenor of that loan, counted from the start-up year |
| Money for the grid | `grid_loan_lender` | `actor` | `grid_loan_share`, `grid_loan_rate`, `grid_loan_tenor` | Actor that lends. `outside` = outside the model |
<!-- policy-instruments:end -->

Where `loan_terms` of the financing terms is `from_risk`, `guarantee` needs only `guarantee_risk_price` beside it. The spread, the chance of default and the loss given default are worked out from the volatility, so they are not used even when stated. `guarantee_dscr` is used if it is there when `dscr_rule` is `stated`. The formulas and sources are in "Finance of a candidate project" of [ALGORITHM.md](ALGORITHM.md).

Other names are not used in finance, and a note says that they are not used. `equity_return` sets the required return of equity of the projects it reaches; the others keep that of their finance row. The comparison of policies lists it with both values, because a part of the difference in needed price and WACC then comes from the stated return. `equity_risk_price` makes that return follow from risk instead; it is then a result of the comparison, with the volatility of equity behind it. One project cannot have both.

`r_e = risk_free_rate + equity_risk_price * v_E`, with r_e and both rates in 1/year and v_E, the volatility of the equity cash flow, without a unit. `risk_free_rate` is the rate the owners start from and `base_rate` that of the loan: two inputs, and neither is read for the other. A policy with `base_rate`, `interest_support` or a policy loan moves r_e only through v_E, because debt service changes. A policy with `risk_free_rate` moves r_e itself; where the return is stated it does nothing, and a note says so.

### How policies apply, go together and are limited

One "policy" is a group of instruments that are used together (`block` in the list above). Without the three tables below, or where all policies are `mandatory`, the result is the same as before these tables existed.

| `applies` | Meaning |
|---|---|
| `mandatory` | Everyone it is for gets it. This holds when nothing is stated. It is not in the pair table and does not count towards the most policies |
| `automatic` | Everyone it is for gets it without asking. Where policies may not go together or there are more than the most, they are taken in the order of the list (`order`) and the rest are left out. A project that a limit refuses can be built without it |
| `chosen` | A company gets it only by applying with `apply` |

- **Going together**: only the pairs in `RAGNAROK_SimPolicyPairs` may not go together. The most policies of one project is `max_policies` in the row of `RAGNAROK_SimPolicyRules` with `block` = `all`. Blank means no limit.
- **Limits**: an amount of money, MW and MWh can be stated together, and the first one reached binds. MW and MWh (energy of the first year of operation) count the projects newly selected in the year. With `budget_counts` = `commitment` all money that will be paid is counted in the year of the decision; with `spending` it is counted in each year in which the money goes out, against the limit of that year. Money promised before is taken off first.
- **When there is too much** (`allocation`): `bids` takes the lowest price first, `priority` the smallest number in `RAGNAROK_SimProjects.priority` first, and `pro_rata` cuts all by the same share. If two are equal, the earlier row of `decisions` goes first. The first two refuse a request that does not fit whole and look at the next one.
- **What a project selected by bids is paid** (`pays`): chosen for a policy with `allocation` = `bids`. See "Paid by the bid" below.
- **Carry-over** (`carry_over`): with `yes`, what is left is added to the limit of the next year. A year without a limit passes it on unchanged.
- If a policy has a limit and `allocation`, `carry_over` or, for a limit on money, `budget_counts` is blank, this is said before the run and it does not start. The same holds for a limit on a `mandatory` policy, since nobody could be refused. A policy whose cost is not known (`base_rate`, `equity_return`, `equity_risk_price`, `risk_free_rate`, `foreign_capital`, `carbon_price`, `ppa`) cannot have a limit on money.
- A project that was selected once keeps its terms. Even if building begins late, it is financed with the policies of the year of the decision (`state_awards`). The amounts are those expected at the decision and are not corrected later.
- A standing plant never applied for anything, so `automatic` policies hold for it and `chosen` ones do not.

**Paid by the bid.** These are two columns of `RAGNAROK_SimPolicyRules`. With both blank, all is as before.

| `pays` | What a selected project is paid |
|---|---|
| `stated` | The value stated in the policy. Bids only set the order. This holds when nothing is stated |
| `own_bid` | Its own bid |
| `last_bid` | The last bid selected. All are paid the same |

`highest_bid` is the highest bid allowed. A bid above it is refused, and the company goes on to its next choice. It can be used for a `stated` policy too.

- **Policies for which a bid has a meaning**: those whose value is money. `investment_subsidy` and `public_connection` (currency/MW), `long_contract` (contract price; currency/MWh, or currency/MW/year for a capacity contract), `rec_income` (REC price, currency/MWh; the weight is that of the policy). The others are rates, shares or loan terms, so `own_bid` and `last_bid` are refused. A grant stated as a share of the investment (`0-1`) is refused too, because the project with the lowest share does not always get the least money.
- **Where the same value is used**: the value is kept in `paid` of `state_awards` and takes the place of the value stated in the policy. The needed price, the loan, the profit of equity, the amount counted in a limit and the daily settlement (contracts and RECs) all use it. It holds to the end, even if a setting is changed later.
- **Limit on money**: the cost is counted at what is paid. With `own_bid`, projects are added from the lowest bid up, each at its own value. With `last_bid`, when the next bid is added all projects already selected are counted again at that bid; if the total is still within the limit, the bid is taken. If not, that bid is refused and the next one is looked at. So the limit is not exceeded even when all are paid the last value.
- Example: 100 MW each bid 60, 80 and 90 (thousand currency/MW), and the budget is 15 million. `own_bid` selects two at 6 + 8 = 14. With `last_bid` two would be 2 × 8 = 16, so only one is selected and is paid 60; with a budget of 16 million, two are paid 80.
- A grant bid above the investment (for a connection grant, above the connection cost) is refused. With `last_bid`, a bid is also refused if it would make everyone's value larger than the investment of another selected project.
- One row of a request has one bid. So where two policies take bids and at least one of them pays money, they must not be allowed to go together (forbid the pair, or set the most policies to 1). Otherwise both names are given before the run and it does not start. If both give a rate or a share, the bid is the needed price for both, so they can go together.
- The finance in `policy_options` is worked out at the value stated in the policy, because what will be paid is only known once the limits are allocated. Where `pays` is `own_bid` or `last_bid`, read the profit from `policy_bid_points` below.

**How much to bid.** The row of a combination that needs a bid has `break_even_bid`. It is the bid at which equity earns just its required return, with the rest of the combination at its stated values. A company's rule adds a profit to it and does not go above `highest_bid`.

| Policy | `bid_unit` | Break-even bid |
|---|---|---|
| `long_contract` | currency/MWh, or currency/MW/year for a capacity contract | Contract price. Energy and years without the contract are sold at the expected market price |
| `rec_income` | currency/MWh | REC price before it is multiplied by the weight |
| `investment_subsidy`, `public_connection` | currency/MW | The grant. 0 if the project can do without it. If paying the whole investment (connection cost) is still not enough, it is blank and `bid_why` has the reason |
| The other policies, and a grant stated as a share (`0-1`) | currency/MWh | The needed price of the combination. It only sets the order |

For every policy the lower bid wins. The unit and the value are the same with `pays` = `stated`.

**Profit when the bid is paid.** Where `pays` is `own_bid` or `last_bid`, `equity_profit` and `invested` of the row are worked out at the value stated in the policy, so they are not the profit at the bid that is really paid. Compared as they are, a combination that will be bid close to break-even could be placed before `none`. The profit at one's own bid `b` is found like this.

- If `bid_profit_linear` is `yes`, `break_even_profit + profit_per_bid_unit × (b - break_even_bid)` is the profit in the year of the decision. It can be compared directly with `equity_profit_at_decision`. It is right up to the last point.
- If it is `no`, this formula is right only just above break-even, because tax, the size of the loan and loan terms from risk change with what is paid. Join the two points of `policy_bid_points` on either side of `b` with a straight line. The points are chosen so that the line is right to within 0.01% of the investment at the break-even bid. A short bend hidden between the chosen points is not seen.
- `invested` and `equity_invested` are read from the same table. One more unit of a grant lowers the investment by as much; a price does not change the investment but can change the size of the loan.
- `last_bid` never pays less than one's own bid, so the profit at one's own bid is the lowest profit.
- The profit of a bid above the last point is not in the table. To see higher values, state `highest_bid`.

**Comparing projects.** `equity_profit` is a value of the start-up day. To see how well money is used, divide it by `invested` (all money) or `equity_invested` (equity), which are the same money on the same day. Projects with different building times are compared by `equity_profit_at_decision`, which is discounted to the year of the decision. `buildable_mw` is the MW that can be built with that combination, so a project that gets a loan only with a chosen policy is not closed either.

**What a company gets and what it answers.** If at least one policy that is not mandatory is switched on, or an actor has an `apply` rule that is switched on, LT also hands over `policy_options`, `policy_bid_points`, the three tables above, `state_awards`, `state_award_costs` and `state_policy_left`. One row of `policy_options` is one combination a project may have, with the needed price, the expected price, the profit of equity and the loan terms of that combination. A combination is the names of its policies joined by ` + `, or `none` if there are none. If all policies are mandatory or none is switched on, `none` is the only combination. A request for `none` is then the same as `build` and leaves nothing in the states. So the same sheets can be run for each policy set and compared.

In LT `buses` is handed over too, with all its columns, whatever the policies are. The `bus` of a project and the column that `pasa_region_column` names give its region.

The answer is rows with `kind` = `apply`. Several rows for one project state further choices with `rank` 1, 2, 3.

| Column | Meaning |
|---|---|
| `subject`, `quantity`, `unit` | Project, size applied for, `MW` |
| `combination` | One `policy_options.combination` |
| `rank` | Which choice it is. May be blank if there is only one row |
| `price` | Bid. Its unit is `bid_unit` of the combination. Required for a combination with a name in `needs_bid`. Where `pays` of that policy is `own_bid` or `last_bid`, it is the value asked for |
| `least_mw` | Smallest MW accepted after a cut by share. Blank accepts any |

If it is selected, it becomes a `build` with those MW. If the first choice is refused, the next row is looked at, and if there are no more rows the project is not built. It can apply again the next year. A combination with `if_refused` opens only after that policy has refused the project. `build` and `apply` cannot both be given for the same project. A `build` alone gets the mandatory and automatic policies. The results by policy are in `policy_years`, and those by request in `policy_requests`.

### PPAs of a policy

With the instrument `ppa` on, a company compares a PPA side by side with the market and certificates, long-term contracts and other support. Its value is the name of an offer in `RAGNAROK_SimPpaOffers`; several are separated by commas. Without a row nothing changes. It must be `automatic` or `chosen` in `RAGNAROK_SimPolicyRules`. It cannot be mandatory, since there may be no partner. `ppa_price_rule` is needed too. What is missing is named before the run.

1. **First look.** Before the actors decide, the combinations of `policy_options` that hold `ppa` have `buyer`, `lowest_price`, `highest_price`, `contract_price`, `contract_mw` and `contract_mwh`. These are found by matching this project alone, **as if no other new project of the year looked for the same buyer**. Use that is covered by contracts already signed is taken off. So several projects can see the same buyer.
2. **Request.** A company applies with `apply` as for any other combination, and states its next choices with `rank`.
3. **Matching all at once.** After the limits are allocated, all projects selected with `ppa` are taken together, and the pair with the largest gain signs first. The same use is not sold twice. A project without a partner, or with less energy than it would have had alone, loses that choice (`policy_requests.why`) and goes on to its next one. If `least_mw` is stated and the contract has at least that many MW, a smaller contract is accepted too. The part of a limit that a refused project used goes to other projects, so the allocation is repeated until nothing changes. Without a further choice the project is not built.
4. **Signed contracts.** A row with the price goes into `RAGNAROK_SimContracts`, and the loan, the profit of equity, the ledger and the cost of the buyer all read that row. It goes on for its term, and in the next year only use that is not covered is considered.

- The lowest price of the seller is the price at which the profit of equity equals that of the best combination the project may have without `ppa`. The comparison is at the values stated in the policy; combinations that are paid by a bid are left out, because they have no value yet. If no other way makes a profit, it is the needed price. A buyer does not sign above its highest price. So when the grid charge rises, pairs disappear and long-term contracts remain.
- A PPA that the user stated or signed directly stays as it is, and its use is already covered. A contract that the run signed is taken out if its project is not built, and the use of the buyer is free again.
- **Selling in parts.** Where `ppa` and `long_contract` may go together, the PPA takes its energy first and the rest gets the price of the long-term contract. Where the pair is forbidden, only one is chosen.
- **Certificates.** Whether energy under a PPA or a long-term contract gets certificates follows `under_ppa` and `under_long_contract`, in the choice and in the ledger alike. `rec_income` of a policy is paid only for energy without a contract. The certificate price of the obligation that was used in the decision is in `policy_options.certificate_price`: with `stated` the stated price, with `found` the price found last up to the year before, and `certificate_price` if there is none yet. That price is taken to hold to the end.
- A project of which a part stands already cannot choose `ppa`, because a contract cannot tell the two parts apart.
- `find_partners(wants, history, date)` does both matchings (`backend/market/policy/support/policy_choice/partners.py`). It can be replaced through `ppa` in `RAGNAROK_MARKET_PARTS`.

### Settings of the baseline optimisation (`RAGNAROK_SimBaseline.name`)

The two ways that put an optimisation in the place of the actors' decisions (`market_baseline`) use them. An optimised LT uses them too. `whole` solves all years at once; `yearly` solves again every year with only what is known then. There are no defaults. If a value that is needed is blank, the run stops.

| Name | Value |
|---|---|
| `time` | `all`: solves all snapshots. `periods`: solves only the representative periods of `RAGNAROK_SimBaselinePeriods` |
| `peak_days` | With `periods`: how many days of highest demand are added as periods of one day. An added day stands only for itself |
| `series_year` | Year of the series that all years use. Without it each year has its own. It must be the same as `seriesYear` of the run settings. An optimised LT takes the `seriesYear` of the run when this is blank |
| `demand` | `uses`: made from the yearly energy and the shape of each use. `run`: the `demand` table of another run is put into `RAGNAROK_Sim_demand`, so that all ways have the same hourly demand |
| `retirement` | `whole`: a generator can be retired as a whole. `none`: nothing is retired |
| `retire_years` | Years from the decision to retire to the closing |
| `project_cost` | `policy`: chooses by project costs as changed by the policies of the run. `no_policy`: chooses by project costs without policies |
| `discount_rate` | Rate at which `whole` reduces values of later years (0-1). The discounted sum of the comparison uses it too |
| `last_year` | Last year that is solved. Neither way decides anything that would come into service after it |
| `mip_gap` | Difference from the optimum allowed for decisions that are 0 or 1, such as retirement (0-1). 0 if not stated |
| `curtailed_carriers` | Carriers whose curtailment is counted, separated by commas. Not counted if not stated |
| `peak_dates` | Days (`MM-DD`, separated by commas) that are added as periods of one day, whatever their demand. `peak_days` may be left out then |
| `peak_less_carriers` | Carriers whose available output is taken off the demand when the `peak_days` are ranked, separated by commas (net load). Ranked by demand if not stated |
| `storage_cycle` | `all`: every storage ends a year or period at the level it began with. `as_stated`: that holds only for a storage that is cyclic in its sheet; another one begins at its stated level and carries its energy into the next year of the same solve (each year `yearly` solves by itself begins at the stated level). Only with `time` = `all`. `all` if not stated |
| `fuel_of_links` | Price and emissions of the fuel of a link plant in the comparison, where its bus has several supplies: `cheapest`, `dearest` or `mean` of them. `cheapest` if not stated |
| `foresight_years` | Years that `yearly` solves together each time, from the year of the decision, with what is known in it and with `discount_rate`. What takes that many years or more to be built is not chosen. If not stated, each year in which a decision of today comes into service is solved by itself |
| `system_cost_parts` | Figures of the comparison that `system_cost` adds up, separated by commas, such as `running_cost, new_plants_cost, consumer_payments`. If not stated: running, start and no-load, old plants, new plants, lines and shortage |

Where `RAGNAROK_SimMarket` has `shortage_value` (currency/MWh), demand can be left unserved at that value; without it all demand must be met. The money saved by a retirement is `fom_cost` of the generator table (the older `retirement_fixed_cost` where that is blank or 0); the ledger books the same cost, and has an entry `retirement_<rule>` when the plant closes (table `retirements`). A generator with `can_retire` false is not retired.

## 3. Tables

<!-- tables:start -->

### Tables the user fills in (saved in the project)

#### `RAGNAROK_SimActors`

One row: One actor that decides. Key: `actor`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `actor` | - | yes | Name. The same as the value in owner columns such as `generators.owner` |
| `type` | - | yes | Type: generation company, new entrant, company with demand, transmission, retail, market operator, government, bank, consumer. The user can add more |
| `parent` | - |  | Actor that is the parent company. Used to put ledgers together |
| `number` | - |  | Number of real companies this row stands for. Blank = 1 |

#### `RAGNAROK_SimRules`

One row: By which rule one actor (or type) takes one decision. Key: `applies_to`, `stage`, `decision`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `applies_to` | - | yes | Name or type of an actor. A name wins over a type |
| `stage` | - | yes | `LT`, `MT`, `ST` |
| `decision` | - | yes | Kind of decision: `kind` in the list of decisions below |
| `rule` | - | yes | Name of a rule of the pack |
| `order` | - |  | Order of deciding. A smaller number decides first. With the same number or blank, they do not know each other's decision of this step |
| `active` | - |  | Off = it does not decide. Blank = on |

#### `RAGNAROK_SimRuleValues`

One row: One value that a rule uses. Key: `applies_to`, `decision`, `name`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `applies_to` | - | yes | As in `RAGNAROK_SimRules` |
| `decision` | - | yes | Kind of decision |
| `name` | - | yes | Name of the value the rule asks for. Several values get numbers, one in each row, such as `markup/1`, `markup/2` |
| `value` | column unit | yes | Value |
| `unit` | - | yes | Unit |
| `source` | - |  | Official data, real case, assumption or calculation, and the source |

#### `RAGNAROK_SimSites`

One row: One site of one company. Key: `site`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `site` | - | yes | Name |
| `actor` | - | yes | Actor that owns it |
| `bus` | - | yes | Bus |
| `capacity_mw` | MW |  | Capacity of the equipment there. Blank = no limit |
| `connection_mw` | MW |  | Connection capacity. Blank = no limit |
| `customers` | customers |  | Number of customers. Needed when a refund is paid for each customer. 0 = none |
| `open_year` | year |  | Exists from this year on |
| `close_year` | year |  | No longer exists from this year on |

#### `RAGNAROK_SimDemands`

One row: One use at one site. Key: `demand`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `demand` | - | yes | Name |
| `site` | - | yes | Site where it is at first |
| `use` | - | yes | Use |
| `annual_mwh` | MWh/year | yes | Energy used in a year, in the first year |
| `shape` | - | yes | Name of a column of `RAGNAROK_SimShapes` |
| `move_share` | 0-1 |  | Share that can be moved. Blank = 0 |
| `shift_hours` | h |  | Hours by which it can be delayed or brought forward. Blank = 0 |
| `shift_cost` | currency/MWh |  | Cost of moving it in time. Blank = 0 |

#### `RAGNAROK_SimShapes`

One row: Shape of each use in one snapshot (time series: `snapshot` and one column for each shape). Key: `snapshot`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `snapshot` | - | yes | Snapshot |
| `<shape>` | - | yes | Relative value, divided so that the mean is 1. MW = energy used in a year / hours in a year x shape / mean of the shape over the year |

#### `RAGNAROK_SimMoves`

One row: Another site to which a demand can be moved. Key: `demand`, `to_site`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `demand` | - | yes | Demand |
| `to_site` | - | yes | Another site of the same actor |
| `max_mw` | MW | yes | Most that can be moved in one snapshot. Measured at the site it leaves, before `factor` is applied |
| `cost` | currency/MWh |  | Cost of moving. Blank = 0 |
| `factor` | MWh/MWh |  | Power it takes there. Blank = 1 |

#### `RAGNAROK_SimProjects`

One row: One candidate project that can be built. Key: `project`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `project` | - | yes | Name. It becomes the name of the generator once built |
| `actor` | - |  | Actor or type that can build it. Blank = all |
| `carrier` | - | yes | Carrier of PyPSA |
| `bus` | - | yes | Bus |
| `max_mw` | MW | yes | Largest capacity that can be built |
| `capex` | currency/MW | yes | Investment cost, without the connection cost |
| `connection_cost` | currency/MW |  | Connection equipment paid by the company. Blank = 0 |
| `fixed_cost` | currency/MW/year | yes | Fixed operating cost |
| `variable_cost` | currency/MWh | yes | Variable cost |
| `availability` | 0-1 |  | Fixed availability |
| `availability_like` | - |  | Uses the `p_max_pu` of this generator, snapshot by snapshot |
| `lead_years` | year | yes | Years from decision to operation |
| `life_years` | year | yes | Life of the project |
| `finance` | - | yes | Name in `RAGNAROK_SimFinance` |
| `building_years` | year |  | Number of years over which the investment cost is paid (a whole number, at most `lead_years`). The same share is paid in the middle of each year before the start-up day. Blank = all is paid on the start-up day and there is no interest during building |
| `debt_energy` | 0-1 |  | Energy sold in the case that sets the size of the loan (such as P90) ÷ expected energy sold. Needed when there is debt |
| `co2` | t/MWh |  | Emissions of 1 MWh of energy sold. Needed when a `carbon_price` holds for this project. `variable_cost` does not contain that carbon cost |
| `priority` | - |  | Order when the limit of a policy is shared out by `priority`. A smaller number comes first. Needed when there is such a policy |
| `technical_like` | - |  | Copies the technical values of this generator and their series: ramps, minimum output, on/off with its times and costs, efficiency, outage rate. Costs of a start and of being on are in proportion to the MW. `variable_cost`, `availability` and `availability_like` count before it. Blank = none of them |

#### `RAGNAROK_SimBuildLimits`

One row: One limit on capacity: how much can begin to be built in a year, or the total that can stand in one place. No row = no limit. Key: `kind`, `applies_to`, `bus`, `region`, `from_year`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `kind` | - | yes | `building`: limit on building of a carrier. `connection`: limit on connection at a bus. `total`: limit on the total |
| `applies_to` | - | yes | For `building` a carrier, for `connection` a bus, for `total` a carrier. `all` counts everything together. Every row that fits must be kept |
| `bus` | - |  | Only for `total`: this bus. Not together with `region`. Both blank = the whole system |
| `region` | - |  | Only for `total`: this region (several, with commas between, are counted together). The names are those of `region` in `RAGNAROK_SimPolicies` |
| `mw` | MW/year. MW for `total` | yes | Capacity that can begin to be built in that year. What is above it waits for the next year, in the order of the decisions. For `total`, the largest sum of what stands, what is being built and what is decided and waits. Room becomes free from the year of retirement on. If the sum is already above it, nothing is torn down and nothing new is built |
| `from_year` | year |  | Begin. Blank = from the start |
| `to_year` | year |  | Last year. Blank = to the end |
| `source` | - |  | Source |
| `queue` | - |  | Only for `building` and `connection`: who goes when the first that waits does not fit in what is left of the year. `in_order`: nobody behind it begins before it. `next_that_fits`: the next one that fits begins, and the first keeps its place. Needed when one waits and another behind it would fit |

#### `RAGNAROK_SimFinance`

One row: One set of finance terms. Key: `finance`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `finance` | - | yes | Name |
| `base_rate` | 0-1 | yes | Base rate |
| `spread` | 0-1 |  | Spread. Needed when `loan_terms` is `stated`. Not used with `from_risk` |
| `max_debt_share` | 0-1 | yes | Largest debt share |
| `dscr` | - |  | Debt service cover ratio. Needed when `loan_terms` or `dscr_rule` is `stated`. Not used with `from_shortfall` |
| `tenor_years` | year | yes | Tenor of the loan |
| `equity_return` | 0-1 |  | Required return of equity. Any value above -1. Needed when `equity_return_rule` is `stated`. A policy that has `equity_return` replaces it for the projects it reaches |
| `tax_rate` | 0-1 | yes | Tax rate |
| `terms` | - | yes | `real` or `nominal` |
| `contract_spread` | 0-1 |  | Spread of the share whose price is fixed by contract. Needed when `loan_terms` is `stated` and a project with debt has a contract |
| `contract_dscr` | - |  | DSCR of the share whose price is fixed by contract. Needed when `loan_terms` is `stated` and a project with debt has a contract. Blank with `from_risk` = the same as `dscr` |
| `return_basis` | - |  | Basis of `equity_return`: `after_tax` (after corporate tax) or `before_tax` (on the cash flow of the equity before it). Needed when the tax rate is above 0 |
| `depreciation_years` | year |  | Years of straight-line depreciation for tax. If the life is shorter, all that is left is written off in the last year. Needed when the tax rate is above 0 |
| `tax_losses` | - |  | Tax in a year with a loss. `carry`: taken off the profits of later years. `refund`: taken off other profit of that year, so the tax comes back. `none`: lost. Needed when the tax rate is above 0 |
| `inflation` | 0-1/year |  | Inflation rate. Needed with `nominal`, blank with `real` |
| `money_year` | year |  | The year at whose beginning the costs of the project are valued (money of that year). Needed with `nominal` |
| `lender` | - |  | Actor that lends. Blank = `outside` |
| `loan_terms` | - |  | How the spread and the DSCR are set. `stated`: as typed. `from_risk`: worked out from the volatility of the cash flow. Blank = `stated` |
| `volatility` | - |  | How the volatility of CFADS (standard deviation ÷ mean) is found. `stated`: the two `cv_` columns below are given. `from_market`: worked out from the volatility of price and energy sold. Needed with `from_risk` of the loan or of the equity |
| `cv_uncontracted` | - |  | Volatility of the CFADS of a year without any contract. It is that of CFADS, not of revenue. Needed when `volatility` is `stated` |
| `cv_contracted` | - |  | Volatility of the CFADS of a year when all energy is under contract. At most `cv_uncontracted`. Needed when `volatility` is `stated` |
| `price_cv` | - |  | Volatility of the mean market price of a year (with REC income, of the price with it added). Needed when `volatility` is `from_market` |
| `output_cv` | - |  | Volatility of the energy sold in a year. Needed when `volatility` is `from_market` |
| `price_output_correlation` | - |  | Correlation of the mean price and the energy sold in a year (-1 to 1). Needed with `from_market`; with `stated`, needed when a contract covers only a part of the energy |
| `default_calibration` | - |  | Calibration factor k. Chance of default = k × chance of a year in which the debt service cannot be paid. That chance is not a chance of default, so the user sets k to fit real default rates or spreads. Needed with `from_risk` |
| `loss_given_default` | 0-1 |  | Share lost in a default (LGD). Needed with `from_risk` |
| `lender_margin` | 0-1/year |  | Margin of the bank on top of the mean loss. Needed with `from_risk` |
| `dscr_rule` | - |  | How the required DSCR is set. `stated`: `dscr`. `from_shortfall`: worked out from the chance the bank accepts; `debt_energy` is not used. Needed with `from_risk` |
| `accepted_shortfall` | 0-1 |  | Chance the bank accepts that the CFADS of a year is less than the debt service. Between 0 and 0.5. Needed when `dscr_rule` is `from_shortfall` |
| `payer_discount_rate` | 0-1/year |  | Discount rate of those who bear the cost. Blank = who pays how much (`who_pays`) is not worked out |
| `equity_return_rule` | - |  | How the required return of equity is found. `stated`: `equity_return`. `from_risk`: r_e = `risk_free_rate` + `equity_risk_price` × volatility of the equity cash flow (standard deviation ÷ what is left after debt service). It is found together with the needed price and needs `volatility` and its columns. Blank = `stated` |
| `risk_free_rate` | 0-1/year |  | Risk-free rate r_f the owners start from, such as a long government bond yield in their currency. It is not the base rate of the loan (`base_rate`), and neither is read for the other. Needed when `equity_return_rule` is `from_risk`. A policy that has `risk_free_rate` replaces it for the projects it reaches |
| `equity_risk_price` | 0-1/year |  | Price λ of one unit of volatility of the equity cash flow. Needed when `equity_return_rule` is `from_risk` |
| `equity_risk_years` | - |  | The years over which the volatility of the equity cash flow is taken. `operating`: mean of all operating years. `first`: the first operating year. `loan`: mean of the years in which a loan is paid back. Needed when `equity_return_rule` is `from_risk` |
| `source` | - |  | Source. It can be given value by value |

#### `RAGNAROK_SimOutlooks`

One row: One way in which a company looks ahead to the price and the energy sold in the start-up year. Key: `applies_to`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `applies_to` | - | yes | Project, actor, type, carrier, `all`. An earlier one in this list wins over a later one |
| `price` | - | yes | `last_year`: mean price received last year. `mean_years`: mean of the past few years. `stated`: the value for the start-up year in `RAGNAROK_SimOutlookValues` |
| `years` | year |  | Number of years that `mean_years` takes the mean of |
| `sells` | - | yes | `available`: sells all the power it can give. `in_merit`: sells only in snapshots in which the price is at least the variable cost |
| `curtailment` | - | yes | Share that cannot be sold because of the grid. `ignored`: not looked at. `bus`: the share that plants at the bus had. `bus_carrier`: the share that plants of the same carrier at the bus had |
| `building` | - | yes | Plants that are being built. `ignored`: not looked at. `counted`: the price is lowered for the MW of the same carrier that come in by the start-up year. With one price for the whole market all buses are counted, with zonal prices the same bus |
| `building_effect` | currency/MWh/MW |  | Fall of the price for 1 MW that comes in. Needed with `counted` |
| `terms` | - |  | Whether prices in `RAGNAROK_SimOutlookValues` are `real` (money of `money_year`) or `nominal` (money of each year). Blank = taken to be as in the finance terms. If they differ, the run stops |
| `source` | - |  | Source |

#### `RAGNAROK_SimOutlookValues`

One row: Price and energy sold of one year, given by the user. Past years that were not simulated (last year, seen from the first year) are read here too. Key: `applies_to`, `year`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `applies_to` | - | yes | Project, bus, carrier, `all`. An earlier one in this list wins over a later one |
| `year` | year | yes | Year |
| `price` | currency/MWh | yes | Mean price received for the energy sold |
| `sold_share` | 0-1 |  | Of the energy it can give, the share for which the price is at least the variable cost. Needed with `in_merit` |
| `curtailed_share` | 0-1 |  | Of the energy it would sell, the share that is not let out because of the grid. Needed when `curtailment` is not `ignored` |
| `source` | - |  | Source |

#### `RAGNAROK_SimOutlookDays`

One row: One period that is dispatched to look ahead to the price from costs and market structure, where no day-ahead market is run. Key: `from`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `from` | - |  | First day `MM-DD`. One row with both `from` and `to` blank = every day in `snapshots` |
| `to` | - |  | Last day `MM-DD` |
| `weight` | day | yes | Number of days that a day of the period stands for. 1 when all days are solved |
| `source` | - |  | Source |

#### `RAGNAROK_SimContracts`

One row: One contract. Key: `contract`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `contract` | - | yes | Name |
| `kind` | - | yes | `tariff`, `ppa`, `cfd`, `capacity`, `reduction` |
| `seller` | - | yes | Actor that sells |
| `buyer` | - | yes | Actor or type that buys |
| `subject` | - |  | Generator, project or demand. Blank = all |
| `price` | column price_unit | yes | Price |
| `price_unit` | - | yes | `currency/MWh` or `currency/MW/year` |
| `quantity` | column quantity_unit |  | Quantity. Blank = the real quantity |
| `quantity_unit` | - |  | `MW`, `MWh/year` |
| `from_year` | year |  | Begin |
| `to_year` | year |  | Last year |
| `years` | year |  | Number of years from the start-up of the project. Together with `to_year`, the one that ends first counts |
| `terms` | - |  | `real` (a price that rises with inflation) or `nominal` (a fixed amount). Blank = taken to be as in the finance terms. If they differ, the run stops |
| `status` | - |  | `offered`: it begins only with a `sign` decision. Blank = already signed |
| `take_or_pay` | 0-1 |  | Take-or-pay share. In a settlement period the buyer pays for at least this share of the contract quantity, even if it uses less. It does not pay for energy the seller did not offer. Blank = only what is used |
| `min_supply` | 0-1 |  | Minimum supply share. In a settlement period the seller must supply at least this share of `quantity`. Blank = no obligation |
| `shortfall_rule` | - |  | What happens when the supply is below the minimum. `penalty` (a shortfall payment), `replace` (the seller buys in the market to fill it). Needed when there is a `min_supply` |
| `shortfall_price` | currency/MWh |  | Shortfall payment for each MWh that is missing. Needed with `penalty` |
| `settlement` | - |  | Settlement period: `hour`, `month`, `year`. Needed when there is a `take_or_pay` or a `min_supply` |
| `untaken` | - |  | Income from selling in the market the energy that was paid for but not used: `seller`, `buyer`, `carry_over` (the seller keeps it, and the buyer can use as much more without paying in the next period). Needed when there is a `take_or_pay` |
| `curtailment_counts` | - |  | Whether curtailed energy (kept back because of the grid) counts as supplied: `yes`, `no`. Needed when there is a `min_supply` |
| `quantity_form` | - |  | `as_produced` (as much as is produced, with the quantity as the upper limit), `fixed` (the fixed quantity is the basis of take-or-pay). Needed when there is a `take_or_pay` |
| `min_mw` | MW |  | Smallest size that can be signed. Blank = none |
| `grid_charge` | currency/MWh |  | Grid charge the buyer pays, only for energy that passed the grid. Blank = none |
| `grid_charge_to` | - |  | Actor that gets the grid charge, or `outside`. Needed when there is a `grid_charge` |
| `other_charge` | currency/MWh |  | Other charges the buyer pays, for all energy it receives. Blank = none |
| `other_charge_to` | - |  | Actor that gets these charges, or `outside`. Needed when there is an `other_charge` |
| `on_site` | - |  | For an on-site PPA, the site (`RAGNAROK_SimSites`) where the plant is. That site uses the energy first and pays no grid charge; only the rest goes to the grid. Blank = not on site |
| `escalation` | 0-1 |  | Yearly rise of the price as a share (0.02 = 2 % a year, below 0 = it falls). The price of year y is `price` x (1 + escalation)^(y - price_year). Not for a tariff with rows in `RAGNAROK_SimTariffs`. Blank = the same price every year |
| `price_year` | year |  | The year `price` is stated for. Needed with `escalation` when `from_year` is blank. Blank = `from_year` |
| `priority` | - |  | Turn in the settlement of a day, the smallest number first. What an earlier contract covers is not there for a later one. Blank = 2 for a ppa, 3 for a reduction, 4 for a tariff, 5 for a cfd, 6 for a capacity contract; equal numbers go in the order of the table. The part of an on-site ppa that its site uses always comes first |

#### `RAGNAROK_SimPolicies`

One row: One instrument of a policy set. Key: `policy`, `instrument`, `applies_to`, `region`, `from_year`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `policy` | - | yes | Name of the policy set. The settings of the run choose one |
| `instrument` | - | yes | Name of the instrument, from the list of policy instruments below |
| `applies_to` | - | yes | Standing plant, project, actor, type, carrier, `all`. An earlier one in this list wins over a later one |
| `value` | column unit | yes | Value. For `long_contract` the name of a contract, for `policy_loan_lender` and `rec_payer` the name of an actor |
| `unit` | - | yes | Unit |
| `from_year` | year |  | Begin |
| `to_year` | year |  | Last year |
| `source` | - |  | Source |
| `terms` | - |  | Basis of instruments that change a rate: `real` or `nominal`. Blank = taken to be as in the finance terms. If they differ, the run stops |
| `active` | - |  | Off = the value stays and does nothing, and a contract that the row opens is closed too. Blank = on |
| `region` | - |  | Region that must fit together with `applies_to`. Commas between several. Blank = anywhere. With the same `applies_to`, a row with a region wins |
| `leave_out` | - |  | Names of projects and standing plants for which this row does not hold. Commas between several. Blank = none |
| `priority` | - |  | Which row holds where several fit: the smallest number first, before how narrow the rows are. Blank = after every row with a number, and among those the narrowest holds |

#### `RAGNAROK_SimMarket`

One row: One rule of the market. Key: `name`, `from_date`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `name` | - | yes | Name, from the list of market rules below |
| `value` | column unit | yes | A value, or the name of a way |
| `unit` | - |  | Unit |
| `from_date` | - |  | From this day on. Blank = from the start |
| `source` | - |  | Source |

#### `RAGNAROK_SimMustRun`

One row: One dispatch rule that must be kept for a reason outside the market. Used only in the actual dispatch. Key: `rule`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `rule` | - | yes | Name |
| `reason` | - | yes | Reason: voltage, heat supply, seasonal limit and so on |
| `owner` | - | yes | Actor that owns the rule |
| `units` | - | yes | Condition that picks the generators: `column=value\|value&column2=value`. Columns of the generators are read first, and those of the bus where they are blank. Without `=` it is a carrier name |
| `kind` | - | yes | `min_units` (least number of units kept on), `min_mw` (least total output), `max_mw` (largest total output), `max_share` (largest total output as a share of the total capacity) |
| `value` | units, MW, 0-1 | yes | Value of `kind` |
| `miss_cost` | currency/unit/h or currency/MWh |  | Cost of what is not kept. Blank = it must be kept, and the run stops if it cannot be |
| `months` | - |  | Months, such as `12,1-3`. Blank = every month |
| `hours` | - |  | Hours (0-23), such as `22-23,0-5`. Blank = every hour |
| `from_date` | - |  | From this day on. Blank = from the start |
| `to_date` | - |  | To this day. Blank = to the end |
| `source` | - |  | Source |
| `weight` | - |  | Column of the generators that says how much each unit counts, such as an inertia constant: the rule is then about the sum of on or output times this value. Blank = 1 each |
| `include_links` | - |  | Yes = `units` also picks the links that turn a fuel into electricity; their MW are those at the electric bus. Blank = no |

#### `RAGNAROK_SimLines`

One row: One line of the grid that can be widened. Key: `line`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `line` | - | yes | Name in `lines` or `links` |
| `actor` | - | yes | Actor that decides to widen it and builds it |
| `max_mw` | MW | yes | Most that can be added to the capacity given in `lines` or `links`. The plan is within it too |
| `capex` | currency/MW | yes | Investment cost, without the connection cost that companies pay. Money of the same year as the costs of the projects |
| `fixed_cost` | currency/MW/year | yes | Fixed operating cost |
| `rate` | 0-1 | yes | Discount rate that turns the investment cost into a yearly cost. Without inflation |
| `life_years` | year | yes | Years over which the investment cost is spread |
| `lead_years` | year | yes | Years from decision to operation. 1 or more |
| `source` | - |  | Source |

#### `RAGNAROK_SimLinePlan`

One row: One year of a stated line plan. Begun in time by the owner of the line (`line_rule`), and the least that an optimisation widens. Key: `line`, `year`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `line` | - | yes | Line of `RAGNAROK_SimLines` |
| `year` | year | yes | Start-up year |
| `mw` | MW | yes | Capacity newly added in that year |
| `source` | - |  | Source |

#### `RAGNAROK_SimDemandPath`

One row: Energy that one demand uses in one year. A demand without any row stays at `annual_mwh`. A demand with rows needs one for every year that is solved. Key: `demand`, `year`, `known_from`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `demand` | - | yes | Demand of `RAGNAROK_SimDemands` |
| `year` | year | yes | Year of the use |
| `annual_mwh` | MWh/year | yes | Energy used in that year |
| `known_from` | year |  | Year in which this value becomes known. Decisions use the latest value known by the year of the decision, and the latest of all is what really happens. Blank = known from the start |
| `source` | - |  | Source |

#### `RAGNAROK_SimBaseline`

One row: One setting of the baseline optimisation. Key: `name`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `name` | - | yes | Name, from the list of settings of the baseline optimisation below |
| `value` | column unit | yes | Value |
| `unit` | - |  | Unit |
| `source` | - |  | Source |

#### `RAGNAROK_SimBaselinePeriods`

One row: One representative period that the investment optimisation solves. Key: `from`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `from` | - | yes | First day `MM-DD` |
| `to` | - | yes | Last day `MM-DD` |
| `weight` | day | yes | Number of days that a day of the period stands for. All together they must make the days of a year |
| `source` | - |  | Source |

#### `RAGNAROK_SimRuleDocuments`

One row: One rule made by the user. The sheet is optional. Key: `rule`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `rule` | - | yes | Name of the rule, used in `rule` of `RAGNAROK_SimRules`. It cannot be the name of a rule of the pack |
| `document` | - | yes | The rule document (JSON). How to write one: `docs/exchange.md` of mago-ragnarok |

#### `RAGNAROK_SimTariffs`

One row: Price of one time band of a supply tariff contract. In a contract with rows, every snapshot must be in exactly one row. A contract without rows uses `price` of `RAGNAROK_SimContracts`. Key: `contract`, `from_year`, `to_year`, `months`, `weekdays`, `hours`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `contract` | - | yes | Name of a `tariff` contract |
| `from_year` | year |  | From this year on. Blank = from the start |
| `to_year` | year |  | To this year. Blank = to the end |
| `months` | - |  | Months, such as `12,1-3`. Blank = every month |
| `weekdays` | - |  | Days of the week, 1 (Monday) to 7 (Sunday). Blank = every day |
| `hours` | - |  | Hours (0-23), such as `22-23,0-5`. Blank = every hour |
| `price` | currency/MWh | yes | Price for each MWh |
| `source` | - |  | Source |

#### `RAGNAROK_SimPpaOffers`

One row: Sellers and buyers that can sign a PPA, and its terms. Price and quantity are not here: the price range and the pairs are worked out from this table. Key: `offer`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `offer` | - | yes | Name |
| `seller` | - |  | Actor or type that can sell. Blank = every actor |
| `buyer` | - |  | Actor or type that can buy. Blank = every actor with demand |
| `subject` | - |  | Plants or projects. Commas between several. Blank = all projects and generators of the seller |
| `years` | year | yes | Length of the contract. For a project from the start-up year, for a standing plant from the year of signing |
| `from_year` | year |  | Can be signed from this year on |
| `to_year` | year |  | Can be signed up to this year |
| `renewable_value` | currency/MWh |  | Value the buyer puts on using renewable energy. Blank = 0 |
| `discount_rate` | 1/year |  | Discount rate of the buyer. Needed only when the values differ between the years of the contract |
| `take_or_pay` | 0-1 |  | Take-or-pay share. In a settlement period the buyer pays for at least this share of the contract quantity, even if it uses less. It does not pay for energy the seller did not offer. Blank = only what is used |
| `min_supply` | 0-1 |  | Minimum supply share. In a settlement period the seller must supply at least this share of the quantity signed. Blank = no obligation |
| `shortfall_rule` | - |  | What happens when the supply is below the minimum. `penalty` (a shortfall payment), `replace` (the seller buys in the market to fill it). Needed when there is a `min_supply` |
| `shortfall_price` | currency/MWh |  | Shortfall payment for each MWh that is missing. Needed with `penalty` |
| `settlement` | - |  | Settlement period: `hour`, `month`, `year`. Needed when there is a `take_or_pay` or a `min_supply` |
| `untaken` | - |  | Income from selling in the market the energy that was paid for but not used: `seller`, `buyer`, `carry_over` (the seller keeps it, and the buyer can use as much more without paying in the next period). Needed when there is a `take_or_pay` |
| `curtailment_counts` | - |  | Whether curtailed energy (kept back because of the grid) counts as supplied: `yes`, `no`. Needed when there is a `min_supply` |
| `min_mw` | MW |  | Smallest size that can be signed. Blank = none |
| `grid_charge` | currency/MWh |  | Grid charge the buyer pays, only for energy that passed the grid. Blank = none |
| `grid_charge_to` | - |  | Actor that gets the grid charge, or `outside`. Needed when there is a `grid_charge` |
| `other_charge` | currency/MWh |  | Other charges the buyer pays, for all energy it receives. Blank = none |
| `other_charge_to` | - |  | Actor that gets these charges, or `outside`. Needed when there is an `other_charge` |
| `on_site` | - |  | For an on-site PPA, the site (`RAGNAROK_SimSites`) where the plant is. That site uses the energy first and pays no grid charge; only the rest goes to the grid. Blank = not on site |
| `source` | - |  | Source |

#### `RAGNAROK_SimObligations`

One row: One renewable obligation (RPS). Key: `obligation`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `obligation` | - | yes | Name |
| `applies_to` | - | yes | Actor or type that has the obligation |
| `share` | 0-1 | yes | Share of the obligation |
| `base` | - | yes | What the share is multiplied by: `generation` (energy generated), `use` (energy used), `sales` (energy sold under supply tariff contracts) |
| `left_out` | - |  | Carriers left out of `generation`. Commas between several. Blank = all are counted |
| `from_year` | year |  | From this year on |
| `to_year` | year |  | To this year |
| `penalty_price` | currency/certificate | yes | Penalty for each certificate that is missing. It is the upper limit of the certificate price |
| `penalty_to` | - | yes | Actor that gets the penalty, or `outside` |
| `source` | - |  | Source |

#### `RAGNAROK_SimCertificates`

One row: Plants that get certificates. A narrower row wins. Key: `applies_to`, `from_year`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `applies_to` | - | yes | Plant, project, actor, type, carrier, `all` |
| `weight` | certificate/MWh | yes | Weight |
| `ask_price` | currency/certificate |  | Lowest price at which the owner sells. Needed when `certificate_price_rule` is `found` |
| `valid_years` | year |  | Number of years after the year of issue in which it can still be used. 0 or blank = only in the year of issue |
| `under_ppa` | - |  | Certificates of energy sold under a `ppa`: `none`, `seller`, `buyer`. Needed when there is such a contract |
| `under_long_contract` | - |  | Certificates of energy sold under a `cfd`: `none`, `seller`, `buyer`. Needed when there is such a contract |
| `from_year` | year |  | From this year on |
| `to_year` | year |  | To this year |
| `source` | - |  | Source |

#### `RAGNAROK_SimPolicyRules`

One row: How one policy of a policy set is applied. Without this table all are mandatory. Key: `policy`, `block`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `policy` | - | yes | Name of the policy set |
| `block` | - | yes | Policy: the name of the block that instruments of `RAGNAROK_SimPolicies` belong to (`investment_subsidy`, `policy_loan`, `guarantee` ...). `all` = a row for the whole set, which uses only `max_policies` |
| `applies` | - |  | `mandatory`: applied to every project it is for. `automatic`: received if allowed. `chosen`: the company applies for it. Blank = `mandatory` |
| `order` | - |  | Order when automatic policies clash. A smaller number comes first. Blank = after the policies with a number, in the order of the list of policies |
| `allocation` | - |  | How the limit is shared out when the requests are above it: `bids` (lowest bid first), `priority` (smallest `RAGNAROK_SimProjects.priority` first), `pro_rata` (all reduced by the same share). Needed when there is a limit |
| `budget_counts` | - |  | What the limit on cost counts: `spending` (money paid out in that year) or `commitment` (total promised to what was selected in that year). Needed when there is a limit on cost |
| `carry_over` | - |  | Whether what is left of the limit goes over to the next year (`yes`, `no`). Needed when there is a limit |
| `pays` | - |  | What a project selected by bids receives: `stated` (the value in the policy), `own_bid` (its own bid), `last_bid` (the last bid selected, the same for all). Blank = `stated`. `own_bid` and `last_bid` need a limit whose allocation is `bids`, and are only for policies whose value is money (`investment_subsidy`, `public_connection`, `long_contract`, `rec_income`) |
| `highest_bid` | unit of the bid |  | Highest bid allowed. A higher bid is refused. Blank = none |
| `max_policies` | - |  | Most policies one project can have. Only in the row where `block` is `all`. Mandatory policies are not counted. Blank = no limit |
| `fallback_worth` | currency/MW |  | What a seller who weighs a `ppa` expects from this policy where it is paid by a bid, as worth of the equity on the start-up day: the way out it gives up by signing. Blank = 0 |
| `cost_basis` | - |  | What a limit on cost counts of what the policy pays: `gross` (money that goes out; what comes back is not taken off) or `net` (less what a contract pays back, what a policy loan repays with interest, and the guarantee fee). Blank = `gross` |

#### `RAGNAROK_SimPolicyPairs`

One row: One pair of policies that cannot be used together. A pair without a row can be. Key: `policy`, `first`, `second`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `policy` | - | yes | Name of the policy set |
| `first` | - | yes | Policy |
| `second` | - | yes | Another policy |
| `relation` | - |  | `apart`: the two do not go together. `needs`: `first` is only had together with `second`. Blank = `apart` |

#### `RAGNAROK_SimPolicyLimits`

One row: Limit of one policy in one year. With several, it stops at the one reached first. Key: `policy`, `block`, `year`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `policy` | - | yes | Name of the policy set |
| `block` | - | yes | Policy |
| `year` | year |  | Year of the limit. Blank = every year without a row of its own |
| `cost` | currency |  | Cost. Blank = no limit on cost |
| `mw` | MW |  | Capacity newly selected in that year. Blank = none |
| `mwh` | MWh |  | Energy in a year that this policy covers, from the plants newly selected in that year (as in their first year of operation). Blank = none |
| `projects` | - |  | Number of projects newly selected in that year. Blank = none |

#### `RAGNAROK_SimTariffRules`

One row: Rule that makes the tariff of one seller follow its cost. In the first year it is the stated tariff; from the next year on it follows the cost of the year before. Key: `seller`, `policy`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `policy` | - |  | Only with this policy set. Blank = with any. A row that names a set wins |
| `seller` | - | yes | Seller of the `tariff` contracts |
| `costs` | - | yes | Costs the tariff has to cover. Commas between them. `purchases` (market purchases and payments because of the grid), `capacity` (capacity and reductions), `contracts` (PPA and contracts for difference), `certificates` (certificates and penalties), `grid` (cost of the grid), `charges` (charges), or a reason in the ledger. Money paid less money received |
| `line_owners` | - |  | Actors whose lines the tariff covers, with commas between. Needed when `costs` names `grid`. Each one that is not the seller gets a `grid_fee` every year; sellers that name the same owner share its cost by their sales |
| `margin` | - | yes | Share added to the cost. 0 = none |
| `energy_share` | 0-1 | yes | Share of the cost that is collected by energy (MWh). The rest is collected by the highest MW of the year |
| `follow` | 0-1 | yes | Share of the difference from cost that is followed each year. 0: the stated tariff stays. 1: all of it |
| `recover_years` | year |  | Number of following years over which the deficit or surplus of a year is made good. Blank = it is not made good and stays with the seller |
| `most_change` | 1/year |  | Largest share by which it can change in a year. Blank = none |
| `source` | - |  | Source |

#### `RAGNAROK_SimTariffGroups`

One row: One group of users that shares the cost. If a seller has no row, all are one group. Key: `seller`, `group`, `by`, `value`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `seller` | - | yes | Seller |
| `group` | - | yes | Name of the group |
| `by` | - | yes | `use`, `voltage`, `site`, `actor`, `type`, `all` |
| `value` | - |  | The names. For voltage, `v_nom` of the bus (kV). Commas between several. Blank with `all` |
| `weight` | - | yes | Relative cost that 1 MWh or 1 MW of this group bears. If all are equal, all pay the same price |
| `source` | - |  | Source |

#### `RAGNAROK_SimRefunds`

One row: One refund: paid back to one group of consumers in one way. Key: `refund`, `policy`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `policy` | - |  | Only with this policy set. Blank = with any. A row that names a set wins |
| `refund` | - | yes | Name |
| `payer` | - | yes | Actor that pays it back. It is the one that received the income below |
| `incomes` | - |  | Income to be shared out: reasons in the ledger. Commas between several. It can be blank only with `amount` and `rest_payer` |
| `share` | 0-1 |  | Share of that income that is paid back. Either this or `amount` |
| `amount` | currency/year |  | Amount paid back. If it is more than what came in, only what came in |
| `rest_payer` | - |  | Actor that pays what is missing, or `outside`. Blank = nobody pays it |
| `by` | - | yes | Group that receives it: `use`, `voltage`, `site`, `actor`, `type`, `all` |
| `value` | - |  | The names. For voltage, kV. Commas between several. Blank with `all` |
| `way` | - | yes | `customer` (the same amount for each customer, `customers` of `RAGNAROK_SimSites`), `site` (the same amount for each site), `mwh` (by the energy bought), `bill` (by the bill, and at most the bill) |
| `pay` | - | yes | `year_end` (at the end of that year), `next_year` (in the next year; by energy, at a fixed price for each MWh until the money is used up) |
| `from_year` | year |  | First year of the income. Blank = from the start |
| `to_year` | year |  | Last year of the income. Blank = to the end |
| `source` | - |  | Source |

#### `RAGNAROK_SimGridFinance`

One row: One source of money for the investment cost of lines. Without a row the finance and the cost of the grid are not worked out. The shares of one line add up to 1. Key: `line`, `from_year`, `source`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `line` | - | yes | A name in `RAGNAROK_SimLines` or `RAGNAROK_SimGridAssets`, or `all`. A row with a name wins |
| `from_year` | year |  | For investments begun in this year or later. With several years, the latest that has passed. Blank = from the start |
| `source` | - | yes | Name of the source |
| `kind` | - | yes | `loan` (a loan of the grid owner), `own` (its own money). Public grants and loans are `grid_grant_*` and `grid_loan_*` in the policy set |
| `share` | 0-1 | yes | Share of the investment cost that is left after the public part |
| `rate` | 1/year | yes | Interest rate of the loan, or the return its own money must earn. Without inflation, as costs are used as stated |
| `years` | year |  | Tenor of the loan. It is repaid in equal amounts from the start-up year on. Needed with `loan` |
| `provider` | - |  | Actor that lends, or `outside`. Needed with `loan` |
| `note` | - |  | Source |

#### `RAGNAROK_SimGridAssets`

One row: One part of the grid that already stands. It can be a line, or a distribution grid that is not in the model. Key: `asset`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `asset` | - | yes | Name in `lines` or `links`, or a new name |
| `actor` | - | yes | Actor that owns it |
| `value` | currency | yes | Value not yet recovered on the first day of `value_year` |
| `value_year` | year | yes | Year of that value. Not later than the first year of the run |
| `life_years` | year | yes | Number of years of recovery left from that year on |
| `fixed_cost` | currency/year |  | Operating cost. Blank = `fom_cost` × capacity of the line. Needed for a name that is not in `lines` or `links` |
| `source` | - |  | Source |

#### `RAGNAROK_SimDebtLimits`

One row: Limit on the debt that one actor can have. Key: `actor`, `from_year`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `actor` | - | yes | Any actor |
| `from_year` | year |  | From this year on. Blank = from the start |
| `debt_limit` | currency | yes | Most of the `debt` account, the principal of the loans and what is still to be drawn on them. A plant or line that would exceed it is not begun, with the reason in a note |
| `source` | - |  | Source |

### State (kept by Ragnarok and passed on at each step)

#### `state_assets`

One row: State of one asset now. Key: `asset`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `asset` | - | yes | Generator, storage, line, or project being built |
| `component` | - | yes | Name of the PyPSA sheet |
| `actor` | - | yes | Owner |
| `status` | - | yes | `waiting` (for a connection), `building`, `running`, `mothballed`, `retired`. One that was decided but ended unbuilt for lack of room is `retired` too; then `online_year` is blank and `note` holds the reason |
| `mw` | MW | yes | Capacity |
| `decided_year` | year |  | Year of the decision |
| `online_year` | year |  | Start-up year |
| `retire_year` | year |  | Year of retirement. For a decision that was not built, the year in which it ended |
| `retire_rule` | - |  | Why `retire_year` is set: `economics` (decided by its owner or by the least-cost plan), `age` or `stated`. Blank = read from its row: `age` where `build_year` + `lifetime` is that year, else `stated` |
| `project` | - |  | Project of `RAGNAROK_SimProjects` that built this asset. When one project is built in parts, the asset names differ. For a line being widened, the name of the line in `lines` or `links`; when it is finished, it is added to the `mw` of that line and this row is removed |
| `note` | - |  | Year and reason of waiting because of a limit on the total, or the reason why it ended unbuilt. `debt limit: ...`: its owner would owe more than it may, so it has not begun this year |

#### `state_accounts`

One row: One balance of one actor. Key: `actor`, `account`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `actor` | - | yes | Actor |
| `account` | - | yes | `cash`, `debt`, `guarantee` and so on |
| `value` | currency | yes | Balance |
| `rate` | 0-1 |  | Interest rate of the `debt` account. If there is debt and this is blank, the run stops |

#### `state_loans`

One row: One loan. Key: `loan`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `loan` | - | yes | Name |
| `borrower` | - | yes | Actor that borrowed |
| `lender` | - | yes | Actor that lent |
| `asset` | - |  | Project |
| `balance` | currency | yes | Principal left on the first day of this year, with what was borrowed on that day |
| `rate` | 0-1 | yes | Interest rate |
| `end_year` | year | yes | Last year of repayment |

#### `state_loan_payments`

One row: One year of one loan. All years to the end of the tenor are set when it is borrowed, and do not change. Key: `loan`, `year`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `loan` | - | yes | Loan |
| `year` | year | yes | Year |
| `drawn` | currency | yes | Newly borrowed in that year, with the interest added to the principal during building |
| `interest` | currency | yes | Interest of that year |
| `repaid` | currency | yes | Principal repaid in that year |
| `balance` | currency | yes | Principal at the end of the year |

#### `state_balances`

One row: What is left of an obligation or limit of this year. Key: `contract`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `contract` | - | yes | Name of a contract, a budget or an allowance |
| `actor` | - | yes | Actor that has the obligation |
| `left` | column unit | yes | Amount left |
| `unit` | - | yes | Unit |
| `until` | - | yes | Deadline |

#### `state_memory`

One row: One value that one rule of one actor remembers. Key: `actor`, `decision`, `name`, `item`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `actor` | - | yes | Actor |
| `decision` | - | yes | Kind of decision |
| `name` | - | yes | Name of the memory |
| `item` | - |  | Plant, site and so on. Blank if there is only one |
| `value` | - | yes | Value. Ragnarok does not know its meaning; it keeps it as it is and gives it back |

#### `state_operation`

One row: One operating state at the end of a day. Key: `asset`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `asset` | - | yes | Generator or storage. `limit: <name>` is a limit over a longer period that follows a plan |
| `on` | 0/1 |  | Whether it is on |
| `hours` | h |  | Hours it has been in that state |
| `mw` | MW |  | Last output |
| `mwh` | MWh |  | Energy in store |
| `used` | unit of the limit |  | Amount used so far under that limit |
| `until` | - |  | Time at which the period of the limit ends. After it, the amount used is counted from 0 again |

#### `state_contract_periods`

One row: One settlement period of a ppa in the year that goes on, open or charged, and the energy carried over. Key: `contract`, `period`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `contract` | - | yes | Contract |
| `period` | - | yes | Settlement period: `2030-01` or `2030` |
| `stated` | MWh | yes | Contract quantity for the hours simulated |
| `offered` | MWh | yes | Energy offered under the contract |
| `curtailed` | MWh | yes | Energy kept back because of the grid that counts as supplied |
| `taken` | MWh | yes | Energy the buyer used |
| `untaken_value` | currency | yes | Income from selling in the market the energy that was not used |
| `short` | MWh | yes | Energy below the contract quantity, snapshot by snapshot |
| `short_value` | currency | yes | Market price of that energy |
| `credit` | MWh | yes | Energy paid for in an earlier period but not used |
| `charged` | - |  | `yes`: the period is over and its payments are booked; the row stays until the year is closed. Blank: it is still open |

#### `state_obligations`

One row: What one actor has gathered so far this year for one obligation. Key: `obligation`, `actor`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `obligation` | - | yes | Obligation |
| `actor` | - | yes | Actor |
| `year` | year | yes | Year |
| `mwh` | MWh | yes | Quantity the share is multiplied by |

#### `state_certificates`

One row: Certificates that one actor has. Key: `actor`, `plant`, `issued`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `actor` | - | yes | Actor that has them |
| `plant` | - | yes | Plant they were issued to |
| `issued` | year | yes | Year of issue |
| `number` | certificate | yes | Number |
| `ask_price` | currency/certificate |  | Lowest price at which it sells |
| `until` | year | yes | Last year in which they can be used |

#### `state_certificate_years`

One row: Trade in certificates in one year. Key: `year`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `year` | year | yes | Year |
| `price` | currency/certificate | yes | Price. 0 when no actor wants to buy |
| `rule` | - | yes | `stated` (the price given), `found` (the price where the obligation meets the supply) |
| `obliged` | certificate | yes | Certificates needed for the obligations |
| `own` | certificate | yes | Met with certificates of one's own |
| `traded` | certificate | yes | Bought and sold |
| `short` | certificate | yes | Missing, with a penalty paid |
| `left` | certificate | yes | Carried over to the next year |

#### `state_awards`

One row: Policies that one built project received, where it is stated how policies apply. These terms hold to the end. Key: `project`, `actor`, `year`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `project` | - | yes | Project |
| `actor` | - | yes | Actor |
| `year` | year | yes | Year of selection. The same as `state_assets.decided_year` |
| `policy` | - | yes | Name of the policy set |
| `combination` | - | yes | Policies received, joined by ` + `. Mandatory policies are not in it. `none` if there is none |
| `mw` | MW | yes | Capacity selected |
| `paid_policy` | - |  | Policy that pays by the bid. Blank = all pay the value in the policy |
| `paid` | `paid_unit` |  | What it receives from that policy: a contract price, a REC price or a grant for each MW. It holds to the end |
| `paid_unit` | - |  | Its unit: `currency/MWh`, `currency/MW`, `currency/MW/year` |

#### `state_award_costs`

One row: What one policy spends on a selected project in one year. Estimated at the selection and not corrected later. Key: `project`, `actor`, `decided_year`, `block`, `year`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `project` | - | yes | Project |
| `actor` | - | yes | Actor |
| `decided_year` | year | yes | Year of selection |
| `block` | - | yes | Policy |
| `year` | year | yes | Year in which the money is paid |
| `cost` | currency | yes | Money of that year |

#### `state_policy_left`

One row: What is left of a limit at the end of a year. Only for policies whose `carry_over` is `yes`. Key: `policy`, `block`, `limit`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `policy` | - | yes | Name of the policy set |
| `block` | - | yes | Policy |
| `limit` | - | yes | `cost`, `mw`, `mwh` |
| `year` | year | yes | At the end of this year |
| `left` | unit of limit | yes | Amount that goes over to the next year |

#### `state_carbon`

One row: what a plant emitted and bought this year so far. Key: `asset`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `asset` | - | yes | plant |
| `actor` | - | yes | its owner |
| `year` | year | yes | year of the sums |
| `emissions_t` | t | yes | emissions |
| `free_t` | t | yes | free allowances that follow output or emissions; a yearly amount is counted at the end of the year |
| `bought_t` | t | yes | allowances bought |
| `hours` | h | yes | simulated hours, times the days that a day stands for |

#### `state_grid`

One row: One investment in the grid. Only when there is a `RAGNAROK_SimGridFinance`. Key: `investment`, `begun`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `investment` | - | yes | Name. For a widened line, the line and the year it was begun |
| `line` | - | yes | Line |
| `actor` | - | yes | Actor that owns it |
| `status` | - | yes | `standing` (was there), `added` (widened), `held` (not begun because of the debt limit) |
| `mw` | MW |  | Capacity added |
| `begun` | year | yes | Year it was begun. For what was there, the year of its value |
| `online` | year |  | Start-up year |
| `life_years` | year |  | Number of years over which it is recovered |
| `cost` | currency | yes | Investment cost, or the value left |
| `grant` | currency |  | Amount granted by the public |
| `granter` | - |  | Actor that granted it |
| `recovery` | currency/year |  | Amount of each year of recovery |
| `fixed_cost` | currency/year |  | Operating cost once it runs |
| `note` | - |  | Reason why it was not begun |

#### `state_grid_years`

One row: One year of one grid owner. Key: `year`, `actor`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `year` | year | yes | Year |
| `actor` | - | yes | Grid owner |
| `recovery` | currency | yes | Recovery of the investment cost |
| `operation` | currency | yes | Operating cost |
| `cost` | currency | yes | Cost of the grid: the sum of the two. It is the value that enters the cost of the tariff |
| `invested` | currency | yes | Money spent on building in that year |
| `granted` | currency | yes | The public grant in it |
| `drawn` | currency | yes | Money received from loans for the grid |
| `interest` | currency | yes | Interest on them |
| `repaid` | currency | yes | Principal repaid |
| `debt` | currency | yes | Loans for the grid at the end of the year |

#### `state_tariff_years`

One row: One year of a seller with a tariff rule. Key: `year`, `seller`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `year` | year | yes | Year |
| `seller` | - | yes | Seller |
| `cost` | currency |  | Cost and margin |
| `grid` | currency |  | The cost of the grid in it |
| `due` | currency |  | Earlier deficit that is due to be made good in that year |
| `income` | currency |  | Money received by the tariff |
| `deficit` | currency | yes | Cost + deficit due − money received. A surplus is negative. A deficit from before the run is stated as an opening state |
| `next_due` | currency |  | Deficit to be made good in the next year |

#### `state_tariff_prices`

One row: Tariff of one group in one year. Key: `year`, `seller`, `group`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `year` | year | yes | Year in which this tariff is used |
| `seller` | - | yes | Seller |
| `group` | - | yes | Group |
| `stated` | currency/MWh | yes | Mean of the stated tariff |
| `adder` | currency/MWh | yes | Amount added to the stated tariff. Negative = taken off |
| `capacity_price` | currency/MW/year | yes | Charge on the highest MW of the year |
| `level` | currency/MWh | yes | Mean of both together for 1 MWh |
| `cost_level` | currency/MWh | yes | Tariff that would cover the whole cost |

#### `state_refunds`

One row: One refund from the income of one year. Key: `year`, `refund`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `year` | year | yes | Year of the income |
| `refund` | - | yes | Refund |
| `payer` | - | yes | Actor that pays it back |
| `income` | currency | yes | Income of that year |
| `fund` | currency | yes | The money in it that is paid back |
| `rest_payer` | - |  | Actor that pays what is missing |
| `rest` | currency | yes | Money that it pays |
| `way` | - | yes | Way of sharing it out |
| `pay` | - | yes | When it is paid |
| `by` | - | yes | What the group is chosen by |
| `value` | - |  | The names |
| `to_year` | year |  | Last year of the income |
| `base` | - | yes | Number it is divided by: customers, sites, MWh or bills |
| `rate` | - | yes | Amount for each one of them. For `mwh` currency/MWh, for `bill` a share of the bill |
| `paid` | currency | yes | Money paid so far |
| `note` | - |  | Reason why less was paid |

#### `state_refund_shares`

One row: Refund of one site. Key: `year`, `refund`, `site`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `year` | year | yes | Year of the income |
| `refund` | - | yes | Refund |
| `site` | - | yes | Site |
| `actor` | - | yes | Actor that receives it |
| `base` | - | yes | The part of this site in the number it is divided by |
| `amount` | currency | yes | Amount |
| `paid` | - | yes | Whether it was paid |

#### `state_year_money`

One row: Money that moved for one reason so far this year. Only when there is a tariff rule or a refund. Key: `year`, `payer`, `receiver`, `reason`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `year` | year | yes | Year |
| `payer` | - | yes | Actor that paid |
| `receiver` | - | yes | Actor that received |
| `reason` | - | yes | Reason in the ledger |
| `amount` | currency | yes | Amount |

#### `state_year_use`

One row: Energy that one use took under a tariff or from the market so far this year. Only when there is a tariff rule or a refund. Key: `year`, `seller`, `contract`, `demand`, `site`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `year` | year | yes | Year |
| `seller` | - | yes | Seller |
| `contract` | - |  | Tariff contract. Blank = bought directly in the market |
| `demand` | - | yes | Demand |
| `site` | - | yes | Site |
| `mwh` | MWh | yes | Energy used |
| `bill` | currency | yes | Energy part of the bill |
| `next_bill` | currency | yes | The same energy at the stated tariff of the next year |
| `peak_mw` | MW | yes | Highest MW |

### Tables Ragnarok asks with

#### `step`

One row: What is to be decided now (one row). Key: `step`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `step` | - | yes | Number of the step. The answer repeats it as it is |
| `stage` | - | yes | `LT`, `MT`, `ST` |
| `start` | - | yes | First snapshot |
| `end` | - | yes | Last snapshot |
| `run` | - | yes | Name of the run |
| `policy` | - |  | Policy set |
| `seed` | - |  | Seed of random numbers. It follows from the value of the run and the step number. It can be blank in a run in which nobody decides |
| `weight` | day |  | Number of days that each day of this step stands for. Amounts and quantities in the ledger are multiplied by it. Blank = 1 |
| `stages` | - |  | Stages this run has (such as `LT, ST`). Blank when all four run. Nobody works out the values of a stage that is missing |
| `optimised` | - |  | Those of them that are optimised (such as `LT, PASA`). No company decides in them. Blank when there is none |
| `look_to` | - |  | Last snapshot looked at beyond `end` (for LT a day). Results after `end` are not kept. Blank when it does not look further |
| `like` | - |  | At the end of a year whose days are not run, the year that stood for it. The payments of those days are already booked |

#### `seen`

One row: One value that one actor can see. Key: `actor`, `name`, `item`, `time`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `actor` | - | yes | Actor that sees it. `all` = public |
| `name` | - | yes | Name of the value, from the list below |
| `item` | - |  | Plant, project, bus or demand |
| `time` | - |  | Year, month or snapshot |
| `value` | column unit | yes | Value |
| `unit` | - | yes | Unit |

### Tables the pack answers with

#### `decisions`

One row: One decision. Key: `step`, `actor`, `kind`, `subject`, `place`, `time`, `rank`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `step` | - | yes | Number of the step that asked |
| `actor` | - | yes | Actor that decided |
| `kind` | - | yes | Kind of decision, from the list below |
| `subject` | - | yes | Plant, project, demand or contract |
| `place` | - |  | Site or bus |
| `time` | - |  | Snapshot, month or year |
| `quantity` | column unit | yes | Quantity |
| `unit` | - | yes | Unit |
| `price` | currency/MWh |  | Offer price. For `apply`, the bid for the policy in `needs_bid` (a lower one comes first), in the unit `policy_options.bid_unit`. If `pays` of that policy is `own_bid` or `last_bid`, it is the value it wants to receive |
| `reason` | - |  | Reason written by the rule |
| `combination` | - |  | `apply`: policy combination it applies for, a value of `policy_options.combination` |
| `rank` | - |  | `apply`: which choice this is for the same project. A smaller number comes first. Blank if there is only one |
| `least_mw` | MW |  | `apply`: smallest capacity it accepts. Blank = it takes any reduced amount |

### Results Ragnarok keeps

#### `dispatch`

One row: One plant in one snapshot. Key: `asset`, `snapshot`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `asset` | - | yes | Plant |
| `snapshot` | - | yes | Snapshot |
| `market_mw` | MW |  | Output set without the limits of the grid. Missing in results where that dispatch is not solved separately (an optimised ST) |
| `mw` | MW | yes | Real output, with the limits of the grid |
| `available_mw` | MW | yes | Output it could have given |
| `cost` | currency/MWh |  | Evaluated variable cost, with carbon and pollution cost and without start-up and no-load cost |
| `commitment_cost` | currency |  | Start-up and no-load cost of the actual dispatch, spent in that snapshot |
| `offer_price` | currency/MWh |  | Price at which this plant was dispatched. With `offer_rule` = `offer` the price it offered, with `cost` the evaluated variable cost |
| `offer_mw` | MW |  | Quantity offered. Without an `offer` decision, the output it could have given |
| `refused_price_mw` | MW |  | Output it could have given but did not sell, as its price was too high in the order |
| `refused_grid_mw` | MW |  | Output whose price was accepted but that was not let out because of the limits of the grid |
| `rule` | - |  | Rule that kept this plant on or limited it in the actual dispatch: a name in `RAGNAROK_SimMustRun` |
| `carbon_cost` | currency/MWh |  | the part of `cost` that is carbon. Only for plants with a carbon instrument beside `carbon_price`; the ledger books that money by itself |
| `co2` | t/MWh |  | emissions of a MWh of output. Comes with `carbon_cost` |

#### `prices`

One row: One price in one snapshot. Key: `name`, `place`, `snapshot`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `name` | - | yes | `smp`, `zone`, `reserve`, `capacity` |
| `place` | - |  | Bus or region. Blank for one price for the whole market |
| `snapshot` | - | yes | Snapshot |
| `value` | currency/MWh | yes | Price |
| `set_by` | - |  | Plant that set `smp`. `shortage` if a shortage set it |

#### `shortage`

One row: One thing that could not be met, in one snapshot. Only snapshots with a shortage have a row. Key: `what`, `name`, `snapshot`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `what` | - | yes | `load` (demand not served), `reserve` (reserve not held), `rule` (rule not kept) |
| `name` | - | yes | Bus, reserve product or rule |
| `snapshot` | - | yes | Snapshot |
| `market` | column unit |  | Shortage when dispatched without the limits of the grid. Missing in results where that dispatch is not solved separately |
| `actual` | column unit | yes | Shortage with the limits of the grid |
| `unit` | - | yes | `MW` or `units` |
| `value` | currency/MWh |  | Value of one unit that is missing |

#### `pasa`

One row: One month of one region. Months PASA looked at have a row even without a shortage. Key: `asked`, `time`, `item`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `asked` | - | yes | 1: after the decisions of all. 2: after the market operator was asked again because of a shortage |
| `time` | - | yes | Month (`2031-01`) |
| `item` | - |  | Region. A bus when there is neither `pasa_region_column` nor `pasa_regions` |
| `value` | MW | yes | Shortage in the worst snapshot of the month. 0 = no shortage |
| `mwh` | MWh |  | Shortage added over the snapshots of the month. Only the length of a snapshot is multiplied in, not the number of days that a day stands for |
| `snapshot` | - |  | Snapshot with the largest shortage |
| `limits` | - |  | Lines and links used up to their limit in that snapshot. Blank = the whole system is short |

#### `ledger`

One row: One movement of money. Key: `time`, `payer`, `receiver`, `reason`, `subject`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `time` | - | yes | Date or year. The first date when one ST step has several days; the month for payments of a year whose days are not run |
| `payer` | - | yes | Actor that paid |
| `receiver` | - | yes | Actor that received |
| `reason` | - | yes | Reason |
| `subject` | - |  | Plant, demand, contract or loan |
| `amount` | currency | yes | 0 or more |
| `quantity` | column unit |  | Quantity it is based on |
| `unit` | - |  | Unit |

#### `retirements`

One row: One plant that closed in a year. One that never came into service is not here. Key: `time`, `asset`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `time` | year | yes | Year of closing. The plant is gone from its first day |
| `asset` | - | yes | Plant |
| `component` | - | yes | Name of the PyPSA sheet |
| `actor` | - | yes | Owner |
| `mw` | MW | yes | Capacity that closed |
| `rule` | - | yes | `economics` (decided by its owner or by the least-cost plan), `age` (`build_year` + `lifetime` is reached) or `stated` (its `retire_year` was given with the fleet) |
| `fixed_cost` | currency/MW/yr | yes | Its fixed cost: `fom_cost`, or `fixed_cost` of its project |
| `fixed_cost_ends` | currency/yr | yes | Fixed cost that ends: `fixed_cost` * `mw`. The same figure is the `quantity` of the entry `retirement_<rule>` in `ledger`, whose `amount` is 0 |

#### `demand`

One row: Power that one demand is set to use at one site in one snapshot. Demands without a decision are here too. Key: `demand`, `site`, `snapshot`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `demand` | - | yes | Demand |
| `site` | - | yes | Site where it is used |
| `snapshot` | - | yes | Snapshot |
| `mw` | MW | yes | Power used there. The load of a bus is the sum over the sites at that bus |
| `base_mw` | MW | yes | Power used there before anything was moved |

#### `project_finance`

One row: Finance of one project as one actor saw it before deciding in a year. Only when LT runs. Key: `time`, `project`, `actor`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `time` | year | yes | Year of the decision |
| `project` | - | yes | Project of `RAGNAROK_SimProjects` |
| `actor` | - | yes | Actor that can build it |
| `start_year` | year | yes | Start-up year if decided this year |
| `mw` | MW | yes | Capacity that can still be built |
| `needed_price` | currency/MWh |  | Needed price. Blank = it cannot be built at any price (`note`) |
| `expected_price` | currency/MWh |  | Expected price. Blank = no price can be known |
| `wacc_after_tax` | 0-1 |  | WACC after tax |
| `wacc_before_tax` | 0-1 |  | WACC before tax |
| `debt_share` | 0-1 |  | Debt share |
| `loan_rate` | 0-1 |  | Interest rate of the loan |
| `dscr` | - |  | Lowest DSCR over the tenor of the loan |
| `note` | - |  | Reason why it could not be worked out |

#### `fleet`

One row: One plant after the LT decisions of a year were carried out. Only when LT runs. Key: `time`, `asset`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `time` | year | yes | Year |
| `asset` | - | yes | Plant |
| `component` | - | yes | Name of the PyPSA sheet |
| `actor` | - | yes | Owner |
| `status` | - | yes | Status as in `state_assets` |
| `mw` | MW | yes | Capacity |
| `project` | - |  | Project that built it |
| `decided_year` | year |  | Year of the decision |
| `online_year` | year |  | Start-up year |
| `retire_year` | year |  | Year of retirement |

#### `loans`

One row: One loan after the LT decisions of a year were carried out, with its repayment in that year. Only when LT runs. Key: `time`, `loan`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `time` | year | yes | Year |
| `loan` | - | yes | Loan |
| `borrower` | - | yes | Actor that borrowed |
| `lender` | - | yes | Actor that lent |
| `asset` | - |  | Project |
| `rate` | 0-1 | yes | Interest rate |
| `end_year` | year | yes | Last year of repayment |
| `balance` | currency | yes | Principal left on the first day of this year |
| `drawn` | currency |  | Newly borrowed this year |
| `interest` | currency |  | Interest of this year |
| `repaid` | currency |  | Principal repaid this year |

#### `policy_options`

One row: One policy combination that an actor can choose for a project, and its finance. The actor sees it. Key: `year`, `actor`, `project`, `combination`, `if_refused`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `year` | year | yes | Year of the decision |
| `actor` | - | yes | Actor that can build it |
| `project` | - | yes | Project |
| `combination` | - | yes | Policies joined by ` + `. Mandatory policies are always included and not named. `none` if there is none |
| `if_refused` | - |  | Can be chosen only after this automatic policy was refused because of a limit |
| `available` | - | yes | `yes`, `no` |
| `why` | - |  | Reason why it cannot be chosen |
| `mw` | MW | yes | Capacity evaluated: the MW that can still be built |
| `buildable_mw` | MW | yes | MW that can be built with this combination. 0 if the finance terms cannot be met. `buildable_mw` in `seen` is counted without the policies that are chosen |
| `needed_price` | currency/MWh |  | Needed price, in money of the start-up day |
| `expected_price` | currency/MWh |  | Expected price, in money of the start-up day |
| `equity_profit` | currency/MW |  | Net present value of equity at the expected price, valued on the start-up day |
| `equity_profit_at_decision` | currency/MW |  | `equity_profit` discounted at the required return of equity to the first day of the year of the decision. Projects with different building times are compared by this |
| `invested` | currency/MW |  | Investment and connection cost less grants. Moved to the start-up day at the required return of equity, so it is the same money of the same day as `equity_profit` |
| `equity_invested` | currency/MW |  | The equity in it: `invested` × (1 - `debt_share`) |
| `debt_share` | 0-1 |  | Debt share |
| `loan_rate` | 0-1 |  | Interest rate of the loan |
| `tenor` | year |  | Tenor of the market loan |
| `dscr` | - |  | Lowest DSCR |
| `energy` | MWh/MW/year |  | Energy to be sold |
| `needs_bid` | - |  | Policies that need a bid price. Commas between several |
| `break_even_bid` | `bid_unit` |  | Break-even bid: the value at which equity earns just its required return, with the rest of the combination as stated. For every policy a lower bid wins |
| `bid_unit` | - |  | Unit of the bid. For a policy that gives money, the unit of its value; for one that gives a rate or a share, `currency/MWh`. The latter only sets the order, by the needed price |
| `highest_bid` | `bid_unit` |  | Highest bid allowed. Blank = none |
| `bid_why` | - |  | Reason why there is no break-even bid |
| `pays` | - |  | What the policy that takes bids pays to a selected project: `stated` (the value in the policy), `own_bid` (its own bid), `last_bid` (the last bid selected, never less than its own bid). Blank when there is no bid, or when two or more policies take bids |
| `break_even_profit` | currency/MW |  | Profit of equity in the year of the decision when it receives `break_even_bid`. It is 0, or, if there is a profit even at the lowest value it can receive, that profit. Only with `own_bid` and `last_bid` |
| `profit_per_bid_unit` | currency/MW per `bid_unit` |  | Increase of the profit of equity in the year of the decision when the value received rises by 1, just above `break_even_bid`. Only with `own_bid` and `last_bid` |
| `bid_profit_linear` | - |  | `yes`: this one slope is right up to the last value in `policy_bid_points`. `no`: tax or the loan changes the slope, so join the points of `policy_bid_points` by straight lines |
| `lowest_price` | currency/MWh |  | For a policy that finds and signs a contract (`ppa`), the lowest price of the seller |
| `highest_price` | currency/MWh |  | Highest price of the buyer |
| `buyer` | - |  | `ppa`: consumers it signs with. Commas between several |
| `contract_price` | currency/MWh |  | `ppa`: contract price. With several contracts, the mean by energy |
| `contract_mw` | MW |  | `ppa`: largest output the contracts take |
| `contract_mwh` | MWh |  | `ppa`: energy the contracts take in the first year |
| `certificate_price` | currency/certificate |  | Price of a certificate of the obligation (RPS) used for the decision: the stated price, or the last one found in past years. If none was found yet, `certificate_price`. Blank when there is no income from certificates |

#### `policy_bid_points`

One row: Profit of one combination when it receives a certain value. Only for combinations whose `pays` is `own_bid` or `last_bid`; the actor sees it. Join two points by a straight line. Key: `year`, `actor`, `project`, `combination`, `bid`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `year` | year | yes | Year of the decision |
| `actor` | - | yes | Actor that can build it |
| `project` | - | yes | Project |
| `combination` | - | yes | Policies joined by ` + `. Mandatory policies are always included and not named. `none` if there is none |
| `bid` | `bid_unit` | yes | Value received. The first row is `break_even_bid`. The last row is `highest_bid`; without it the largest value the policy can give; without that too, the larger of the value in the policy and twice the break-even bid |
| `equity_profit_at_decision` | currency/MW |  | Profit of equity in the year of the decision when it receives that value. Blank = it cannot be financed at that value |
| `invested` | currency/MW |  | `policy_options.invested` when it receives that value. A larger grant makes it smaller |
| `equity_invested` | currency/MW |  | `policy_options.equity_invested` when it receives that value |

#### `policy_requests`

One row: One request of one project and its result. Key: `year`, `actor`, `project`, `rank`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `year` | year | yes | Year of the request |
| `actor` | - | yes | Actor |
| `project` | - | yes | Project |
| `rank` | - | yes | Which choice it is. 1 = wanted most |
| `combination` | - | yes | Combination it applied for |
| `mw` | MW | yes | Capacity it applied for |
| `price` | currency/MWh. For a policy that pays by the bid, the unit of its value |  | Bid price |
| `paid` | `paid_unit` |  | What the selected project receives from the policy that pays by the bid. Blank = the value in the policy |
| `paid_unit` | - |  | Its unit |
| `outcome` | - | yes | `selected`, `refused`, `not_used` (an earlier choice was selected) |
| `given_mw` | MW | yes | Capacity selected |
| `why` | - |  | Reason why it was refused or reduced |
| `buyer` | - |  | `ppa`: consumers it signs with. Commas between several |
| `contract_price` | currency/MWh |  | `ppa`: contract price. With several contracts, the mean by energy |
| `contract_mw` | MW |  | `ppa`: largest output the contracts take |
| `contract_mwh` | MWh |  | `ppa`: energy the contracts take in the first year |

#### `policy_years`

One row: Result of one policy in one year. Key: `year`, `block`

| Column | Unit | Needed | Meaning |
|---|---|---|---|
| `year` | year | yes | Year |
| `block` | - | yes | Policy |
| `applies` | - | yes | How it applies |
| `requests` | - | yes | Number of projects that applied. For a mandatory policy, the projects it was for |
| `requested_mw` | MW | yes | Capacity it applied for |
| `selected` | - | yes | Number of projects selected |
| `selected_mw` | MW | yes | Capacity selected |
| `cost` | currency |  | Cost counted in that year. Blank for a policy whose cost cannot be known |
| `counts` | - |  | `spending`, `commitment`. `spending` where it is not stated |
| `mwh` | MWh | yes | Energy in a year from the plants newly selected |
| `paid` | `paid_unit` |  | Mean of what the projects selected in that year receive by their bids (weighted by MW). Blank = the value in the policy |
| `paid_unit` | - |  | Its unit |
| `cost_limit` | currency |  | Limit, with what was carried over |
| `mw_limit` | MW |  | Limit, with what was carried over |
| `mwh_limit` | MWh |  | Limit, with what was carried over |
| `limited_by` | - |  | Limit that stopped or reduced requests. For cost, its year too. Blank = nothing was stopped |
| `projects_limit` | - |  | Limit on the number of projects of the year, with what was carried over |

<!-- tables:end -->

## 3a. Where to choose rules

The cards of the market screen (Actor market) and the MCP tools do the same things. Both only edit the sheets above, and nothing is kept anywhere else. A value that is not stated is shown as not stated and is not filled in. Rows and columns that are not known stay as they are.

| What it does | Screen | MCP |
|---|---|---|
| Names of the market rules, the values that can be chosen, the present values (by date) | Market rules | `list_market_rules` |
| State or remove one market rule | Market rules | `set_market_rule` |
| Rules of the connected pack and the values each asks for, what holds for whom, what is missing | Company rules | `list_company_rules` |
| Rule of an actor or a type, on or off, order | Company rules | `set_company_rule` |
| Values that the rule asks for (a list such as `markup/1`, `markup/2` as a whole) | Company rules | `set_company_rule_values` |
| List of policy sets and instruments, the rows that hold for each project and standing plant and why, whom each row reaches, what is missing | Policies | `list_policy_sets` |
| State or remove values of an instrument (the first row makes a new set) | Policies | `set_policy_values` |
| Switch an instrument, or all instruments used together, on or off | Policies | `switch_policy_instrument` |
| Change the target, region, years or names left out, or put the same value on another target too | Policies | `move_policy_instrument` |
| Copy, rename or delete a set | Policies | `change_policy_set` |
| Capacity limits with the room used and left in each year, and rows that are wrong | Limits on new capacity (Expansion of Generation, Renewables or Storage) | `get_capacity_limits` |
| State or remove a total limit or a yearly building limit of a bus, region or carrier | Limits on new capacity (same place) | `set_capacity_limit` |
| How a policy applies (mandatory, automatic, chosen), how it is allocated when there is too much, the most policies | Policies | `set_policy_rules` |
| Order of the automatic policies | Policies | `order_policies` |
| Whether two policies may go together | Policies | `set_policy_pair` |
| Limit of each year | Policies | `set_policy_limit` |
| Combinations a project may choose, with their finance | Policies | `list_policy_options` |
| Results of a run by policy and year, and the requests | Policies by year | `get_policy_results` |
| Compare a set with no policy or with other sets (WACC, needed price) | Policies, Finance of projects | `compare_project_policies` |
| Rows of contracts, tariffs by time of day, PPAs that can be signed, obligations and certificates, and what is wrong or missing in each row | Contracts, PPAs and RPS | `list_market_contracts` |
| State or clear cells of those rows, and add rows | Contracts, PPAs and RPS | `set_market_contract` |
| Remove a row | Contracts, PPAs and RPS | `remove_market_contract` |
| See who signs a PPA with whom in a year and at what price (price range, gain, why none was signed) | Contracts, PPAs and RPS | `find_ppa_partners` |
| Put the PPAs that were found into the contracts | Contracts, PPAs and RPS | `add_ppa_contracts` |
| Rows of the tariffs that follow cost and of the refunds, and what is wrong or missing in each row | Tariffs that follow cost, and refunds | `list_market_tariffs` |
| State or clear cells of one of those rows, or add a row | Tariffs that follow cost, and refunds | `set_market_tariff` |
| Remove one of those rows | Tariffs that follow cost, and refunds | `remove_market_tariff` |

A row for an actor goes before a row for its type. Values are looked at one by one; for a list, if the actor has even one value of its own, only the actor's list is used. If the row of an actor is switched off (`active` = `no`), it does not decide by the rule of its type either. If the pack is not connected, what is missing is said, and the rows that are there are still shown.

The screen and MCP both get the edits of a policy set from `/api/market/policies/plan` of the server. An edit that would give two rows for the same target, region and year is refused. When a set is renamed, `policy` in the run settings (`policies` when several are compared) changes with it. Rows of an instrument that nothing reads are shown and stay.

## 3b. PPAs and the RPS

The equations and symbols are in [ALGORITHM.md](ALGORITHM.md#ppas-and-the-rps-market-simulation). Where these sheets are empty, nothing changes.

**Terms of a contract.** The columns with terms in `RAGNAROK_SimContracts` are used for `ppa` only, and all may be blank. If they are blank, only energy used in the same hour is paid for. If a term needs another cell (`take_or_pay` needs `settlement` and `untaken`, for example), the run stops and names that cell.

- **Settlement period.** Energy that is used is paid day by day. What was used too little and supply that is missing are charged once, when the period ends. A month is settled on the first simulated day after it, a year at the end of the year.
- **A run that ends inside a period.** A period that is open at the end of the year is settled for only the hours that were simulated until then. The agreed quantity is also counted for those hours only. A run that is stopped before the end of a year keeps it in `state_contract_periods`, and goes on from there when it is continued.
- **Representative days.** When a day stands for several days, energy, quantity and money are all multiplied by that number of days. Days that are not simulated are in neither the commitment nor what was delivered.
- **Energy that was not offered.** A buyer does not pay for energy that the seller did not offer. Solar output that is low because of the weather is a matter of `min_supply`, not of take-or-pay.
- **On site.** The site in `on_site` uses the energy first; that energy is produced in the dispatch whatever the price is, and has no grid charge. The rest, and the energy of all other PPAs, stays in the grid.
- **Nothing counted twice.** The ledger and finance settle with the same functions (`exchange/contract_terms.py`). An MWh taken by an earlier contract is not left for a later one or for the market.

**Finding partners.** `RAGNAROK_SimPpaOffers` states only who can sign with whom and on what terms. The lowest price of the seller is the price at which the profit of equity is the same as when it sells another way; if the other way makes a loss, it is the price needed under this contract. The highest price of the buyer is the supply tariff it no longer pays in the hours in which the plant delivers and the site uses, less the grid charge and other charges, plus the value of using renewable energy. If the lowest price is not above the highest, they sign, and `ppa_price_rule` sets the price. The pair with the largest gain signs first, and the others are worked out again on the quantity that is left. A signed contract goes on for its term, so in the next year only the quantity that is left is considered.

They can be found on the screen or with MCP and put into the contracts directly. With the policy instrument `ppa` on, the clock finds the PPAs of new projects every year ([PPAs of a policy](#ppas-of-a-policy)). The clock does not look for PPAs of plants that already stand.

Limits to know: the use is the present one. The supply tariff of later years is the rows by year in `RAGNAROK_SimTariffs`; if an hour is missing, it is named. If a new plant makes a loss in the market, the contract of one pair must cover all the money it needs.

**Obligation (RPS).** Each day the energy on which the obligation is based and the certificates issued are added up, and they are settled at the end of the year. An actor uses its own certificates first, buys if it is short, and pays a penalty for what is still missing. With `certificate_price_rule` = `stated` they are traded at the stated price, with `found` at the price where obligation and supply meet. When certificates are short the price is the penalty; when some are left it is the `ask_price` of the last one sold. Nobody buys a certificate that is dearer than the penalty. The results of each year are in `state_certificate_years`.

- An MWh gives certificates only once. For energy sold under a PPA or a CfD, `under_ppa` and `under_long_contract` say who has them. Certificates of energy that `rec_price` of a policy already pays for belong to the actor that paid, and if that is `outside` they are not in the model.
- A project takes the stated price, or the price found last year, to go on. If no price has been found yet, `certificate_price` is needed. The baseline optimisation does not count this income.

## 4. What Ragnarok checks in an answer

If any of these is broken, nothing is corrected: the run stops and says which decision of which actor it is.

- `step` is the number that was asked, and the actor that decided owns the plant or the demand. The one exception is the market operator when it is asked again: it may decide `retire` and `outage` for others.
- Moved demand stays in the same company, is a pair in `RAGNAROK_SimMoves` and does not exceed `max_mw`.
- After moving, every use still has the energy it needs. What is reduced is left out only where it is stated as a reduction.
- The sum of demand at a site is within its connection capacity and its equipment capacity.
- No more than `max_mw` of a project is built. What is under construction counts too.
- `apply` names only combinations that are allowed, and a combination that needs a bid has a `price`. Only one of several choices for a project is built, so only the largest counts towards `max_mw`.
- Every row of `ledger` has an actor that pays and an actor that receives. So the sum is always 0. What is outside the model (fuel suppliers, builders) is written as `outside`.

## 5. What each table becomes in mago

| This table | Format in mago |
|---|---|
| `RAGNAROK_SimActors`, plants, demands, sites | Tables that `dimensions` reads |
| `RAGNAROK_SimRules` | Rows of `agents`. `order` is `level` |
| What a rule says | `rules` in the pack: `inputs`, `params`, `let`, `outputs`, `reasons` |
| `RAGNAROK_SimRuleValues` | `params` |
| `seen` | Data of the variables that give the `inputs` of the rules |
| `state_memory` | First value of `memory`. The changed value is also given out through `outputs` and put into the answer |
| `step.start`, `step.end` | `time` |
| `decisions` | Values of the decision variables (`"type": "decision"`) and `reasons` |

**Checked (2026-12-23, with the mago installed in Ragnarok).** The first value of a memory was given as a table, and the decision and the changed memory came back as tables. A seller that remembered 5 offered and remembered 7 if it had sold yesterday; one that remembered 1 offered and remembered 0 if it had not. The engine needs no change. One rule for 30 actors took 0.04 seconds per run, and for 300 actors 0.14 seconds. Many rules with 24 hours were not measured.

The mago side (Mago Central) decides in which files, and under which function names, the pack takes these tables.

## 6. Invented example: two regions, two days

N has coal (300 MW, 40); S has gas (200 MW, 80) and gas (100 MW, 100). The second number in brackets is in currency/MWh. The line between the regions has 100 MW. Demand is 100 MW in N, and in S 160 MW at night and 210 MW by day. Of the demand in S, 40 MW are training jobs of a data centre company, which can be moved to the site of the same company in N for 5 currency/MWh. Night and day have 12 hours each.

It is solved twice, and only the market rule differs.

| | One price for the whole market | Prices by region |
|---|---|---|
| Dispatch of day 1 (night / day) | Coal 200 / 200, gas 60 / 110 | The same |
| Prices of day 1 | 40 / 80 | N 40, S 80 |
| Training jobs on day 2 | Stay in S. There is no price difference | Go to N. It is 40 cheaper and costs 5 |
| Dispatch of day 2 | The same | Coal 240 / 240, gas 20 / 70 |
| Location of new wind | N. The wind is good (needed price 45.8, price received 60) | S. Needed price 51.5, price received 80. N gets 40, which is not enough |

**Money of day 1 (one price for the whole market).** The market set coal at 260 MW at night and 300 MW by day, but because of the line it delivered only 200.

| Actor | Received | Paid | Left |
|---|---|---|---|
| GenA | 336,000 (energy 288,000, for output kept below the market plan because of the grid 48,000) | Fuel 192,000 | 144,000 |
| GenB | 163,200 (energy 9,600, for output given above the market plan because of the grid 153,600) | Fuel 163,200 | 0 |
| Kepco | Tariff 378,000, data centre 86,400 | 499,200 | −34,800. Its debt goes from 100,000 to 134,800 |
| Data centre company | 0 | 86,400 | −86,400 |
| Homes | 0 | 378,000 | −378,000 |
| Outside the model | 355,200 | 0 | 355,200 |
| Sum | | | 0 |

Even this small example shows what a location signal does. With one price for the whole market, new wind goes to the side that is held back (N) and demand does not move. With prices by region, both do the opposite.

`backend/tests/app/test_market_exchange_example.py` checks that every row of the example follows the tables of section 3, solves the dispatch and the prices with PyPSA and compares them with these answers. All five strands are tested with this example.

Not in the example: storage, unit commitment, fuel contracts, loans, policies, sold reductions, new sites. Each strand adds its own. `backend/tests/market/structure/test_market_together.py` has policies, a PPA, an RPS, a carbon floor, grid finance, a tariff that follows cost and a refund in one run.

## 7. Tables of each strand

| Strand | Reads | Writes |
|---|---|---|
| b. Daily dispatch | `decisions`, `RAGNAROK_SimMarket`, `RAGNAROK_SimMustRun`, states, tables of PyPSA | `dispatch`, `prices`, `shortage`, `state_operation` |
| c. Finance and completion | Projects, financing terms, policies, contracts, outlooks, building limits, grid finance, debt limits, `decisions`, `prices` and `dispatch` of past years | `needed_price`, `expected_price`, `buildable_mw`, `under_construction`, `room_mw`, `not_begun_mw` of `seen`, `project_finance`, `state_assets`, `state_loans`, `state_loan_payments`, `state_grid` |
| Price outlook (before c, where past prices are missing) | All sheets of the year, `RAGNAROK_SimOutlookDays`, states | `prices`, `dispatch`, `step` of the start-up year. c reads them, and they are not stored |
| a. Clock and state | All | `step`, `seen`, `demand`, `fleet`, `loans`; it stores the states |
| Choice and allocation of policies (called by the clock) | The tables that c reads, the three policy tables, `decisions`, awards of earlier years | `policy_options`, `policy_bid_points`, `policy_requests`, `policy_years`, `state_awards`, `state_award_costs`, `state_policy_left` |
| PASA (called by the clock) | All sheets of the year, states, `decisions` | `pasa` |
| d. Settlement and ledger | `dispatch`, `prices`, `demand`, contracts, tariffs, tariff rules, refunds, obligations, certificates, policies, loans, `state_grid` | `ledger`, `state_accounts`, `state_balances`, `state_contract_periods`, `state_obligations`, `state_certificates`, `state_certificate_years`, `state_carbon`, `state_grid_years`, `state_tariff_years`, `state_tariff_prices`, `state_year_money`, `state_year_use`, `state_refunds`, `state_refund_shares` |
| e. Decisions of the actors (mago side) | `step`, `seen`, states, rules | `decisions`, `state_memory` |
| f. Comparison optimisation (in the place of e) | All sheets of the project, `step`, states | `decisions`, `state_memory` |

**Connecting the pack.** If `actors` in the settings is `mago`, the clock calls `mago_ragnarok.step.decide(tables, step)` (`backend/market/structure/stages/market_clock/pack.py`). It is loaded when a step first needs it; if the pack or mago is missing or too old, this is said and the run stops. For ST only the `snapshots` of the day and the `generators` with name, bus and carrier (where it is stated) are handed over in addition; a running generator built from a project has a row too, with the bus and carrier of its project. The check before a run uses `market_rules` of the pack to show the missing values of each rule by table, row and column. It hands over `RAGNAROK_SimMarket` and `RAGNAROK_ForecastLoad` as well, so that the pack can say what a chosen value needs of them and does not find. The list of rules on the screen is read without the hourly sheets, so a missing forecast is named only by the check. On a day without prices of an earlier day the demand rules are not asked. To have the first day asked too, state the `price` of an earlier day by snapshot in `RAGNAROK_Sim_seen`. Actors that may build the same project need a different `order` in `RAGNAROK_SimRules`. Otherwise the run stops at the step in which they exceed `max_mw` together.

**The offers of a day as a game.** `backend/market/structure/stages/market_game` calls `mago_ragnarok.game.offers_game` of the pack. The pack gives a set of markups, one for each company, in `to_value` and the decisions of that set in `decisions`; Ragnarok dispatches and settles the day, writes what each company earned in the day (money received less money paid) in `payoff`, and calls again. This is repeated until the answer is `done`. The tables handed over are those that `decide` gets for that day. The state before the day comes from a stored run or from the opening state of the project. The run and the project are not changed. The result holds only for the markups in the lists and for that day. Equations, number of dispatches, equal offers: [ALGORITHM.md](ALGORITHM.md#the-offers-of-a-day-as-a-game-market-simulation).

Every strand is one function of the form `run(tables, step) -> tables`. It returns only its own tables (`WRITES` in `backend/app/exchange/__init__.py`). Two parts that the clock calls differ: PASA returns the rows of `pasa`, and the price outlook is also given the years it is asked for.
`seen` is put together by a, and c adds the rows about projects and limits. No other table is written by two strands. In a year with LT, c is called before the decisions to get `seen`, after them to carry out `build` and `retire`, and once more to begin the lines when their owners have answered (`expand_line`). The second call is repeated when the limits of policies are allocated again or the market operator is asked again; a decision that is given twice is built once. Interest and repayment of loans are in `state_loan_payments` for each year, so d copies them as they are. First values of a state that the user states go into the sheet `RAGNAROK_Sim_<state table>`, such as `RAGNAROK_Sim_state_accounts`. If the opening state of the plants is not stated, it is made from the owner columns of the PyPSA tables. To run with decisions written by hand, put them in `RAGNAROK_Sim_decisions` and set `actors` in the settings to `table`. `state_assets` is written by c; a stores it and hands it on, and only adds back the row of a plant that ended because no total limit left it room.
