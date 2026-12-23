# Tables that Ragnarok and the power pack exchange

Stage 0a of the [concept of the market simulation](market-simulation-concept.md). [tables.json](../backend/app/market/exchange/tables.json) is the source of the table definitions, and `scripts/gen_market_exchange_doc.py` makes the tables below from it. How to choose rules without editing the tables by hand is in [3a](#3a-where-to-choose-rules). The example is [two_regions.json](market-exchange/two_regions.json). The clock (`market_clock`) and the ledger (`market_ledger`) work with these tables. The equations are in [ALGORITHM.md](ALGORITHM.md#market-clock).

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

PASA (`backend/app/market/market_pasa`) looks at whether each region can meet its demand in every snapshot of the year or month. It counts the size and the available share of running plants, the outages decided up to that month, stored energy, and the transmission limits between regions. Plants that are not in service yet or are retired are not counted. Random forced outages, ramps, minimum output, `RAGNAROK_SimMustRun`, the amount of fuel, and demand that could be moved or reduced are not counted either. The results are kept in the table `pasa` by region and month, and a shortage is written in the notes of the step with its region, MW, month and worst snapshot. If there is no market operator, or it changes nothing, the run goes on. A day of that month is then solved with the shortage at `shortage_value`; without that value it stops and also names the shortage PASA found. The equations are in [ALGORITHM.md](ALGORITHM.md#market-pasa).

`links` from a fuel bus to an electric bus are settled as plants. They are paid the price at `bus1`, and their cost is `dispatch.cost`, with the fuel in it. They need an `owner`. Their size and the MW of an outage are on the side that goes in (`bus0`), as in PyPSA. The `cost` of such a plant is not in `seen`. A generator that only supplies fuel may have no `owner`.

The clock calls the parts in this order.

1. **LT**: finance (without `decisions`: loans that go on into the year, plants that come into service, needed prices) → combinations of policies (`policy_options`, `policy_bid_points`) → actors → allocating the requests → finance (with `decisions`: building and retirement) → PASA → the owners of the lines answer, and finance begins their lines
2. **MT**: actors → PASA
3. **ST**: actors → dispatch → ledger
4. **End of the year**: the ledger is called once more with the LT `step` of the year. It books fixed costs, building costs, the money of the grid, loans and interest on debt, and settles what goes by the year: contract periods that are open, obligations and certificates, free allowances for carbon, tariffs that follow cost, and refunds.

Where neither days of ST nor stated values give a project the past prices it needs, the **price outlook** (`backend/app/market/market_price_outlook`) takes their place before the first finance of LT. `outlook(tables, step, years)` dispatches the days of `RAGNAROK_SimOutlookDays` with the plants and costs of the start-up year, and gives `prices`, `dispatch` and `step` in the same shape as the days of a past year, with remarks. Every plant offers its variable cost, and the rules of `RAGNAROK_SimMarket` set the price. What happens when no days are stated is under "Past prices that LT sees" below. Equations and limits: [ALGORITHM.md](ALGORITHM.md#price-outlook-without-a-daily-market).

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
| `cost` | Plant (generator or storage). Running cost of the day, currency/MWh | Owner |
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

The source is [market_names.json](../backend/app/market/exchange/market_names.json); the market screen, MCP, the dispatch, the clock, the ledger and PASA all read this list. Without a name that has `yes` under `Needed` nothing is run. A further reserve product is written as `reserve.<product>.<item>`.

<!-- market-names:start -->

| 묶음 | 이름 | 단위 | 필요 | 값 |
|---|---|---|---|---|
| 급전 | `offer_rule` | - |  | 급전의 기준. `cost`: 평가된 비용으로 급전. `offer`: `offer` 결정의 가격으로 급전. 비우면 `cost`. |
| 급전 | `lookahead_hours` | h |  | 하루 뒤로 더 푸는 시간. 결과로는 그날만 쓴다. 비우면 0. |
| 급전 | `mip_gap` | 0-1 |  | 기동정지 문제의 허용 오차. 비우면 HiGHS의 기본값. |
| 급전 | `outage_sample` | - |  | 고장 표본(`RAGNAROK_OutageSamples`)의 번호. 비우면 고장 없음. |
| 급전 | `carbon_in_offer` | - |  | Whether the value of free allowances counts in the dispatch cost. Free allowances per MWh lower the cost whatever is chosen here, a yearly amount never does. Needed where `carbon_paid_share` is below 1 and no such free allowances are stated. `full`: yes, every tonne counts at the full price. `paid`: no, only what is paid counts. `share`: the share `carbon_offer_share` of it. |
| 급전 | `carbon_offer_share` | 0-1 |  | Share of the value of free allowances that counts in the cost: 0 = only what is paid, 1 = the full price. Needed when `carbon_in_offer` is `share`. |
| 가격 | `price_rule` | - | 예 | 가격을 정하는 방식. `uniform`: 송전 한계를 빼고 정한 전국 하나의 가격. `zonal`: 모선별 가격. |
| 가격 | `price_cap` | currency/MWh |  | 입찰과 감축 판매 가격의 상한. 벗어난 가격은 고치지 않고, 그 행을 밝히고 멈춘다. 비우면 없음. |
| 가격 | `price_floor` | currency/MWh |  | 입찰과 감축 판매 가격의 하한. 벗어나면 상한과 같다. 비우면 없음. |
| 가격 | `offer_above_cap` | - |  | 자기 비용이 상한보다 높은 설비의 입찰. 그런 입찰이 있으면 꼭 정한다. `at_cost`: 자기 비용까지 받는다. `refuse`: 멈춘다. |
| 가격 | `commitment_in_price` | - |  | `uniform` 가격에 기동비와 무부하비를 넣는 방식. 그런 비용이 있는 설비가 있으면 꼭 정한다. `none`: 넣지 않는다. `no_load`: 무부하비. `no_load_and_start`: 무부하비와 기동비. |
| 가격 | `price_setters` | - |  | `uniform` 가격을 정할 수 있는 carrier. 쉼표로 나눈다. 비우면 모든 발전기와 판 감축. |
| 가격 | `shortage_value` | currency/MWh |  | 전력 부족의 값. 비우면 부족을 허용하지 않고, 모자라면 멈춘다. |
| 가격 | `shortage_sets_price` | - |  | 부족한 시각의 가격을 그 값으로 할지. `yes`, `no`. 비우면 `yes`. |
| 정산 | `constrained_on` | - | 예 | 제약 때문에 더 낸 전력의 정산. `cost`: 그 설비의 비용. `price`: 시장 가격. `none`: 주지 않는다. |
| 정산 | `constrained_off` | - | 예 | 제약 때문에 못 낸 전력의 정산. `lost_margin`: 가격에서 비용을 뺀 이익. `none`: 주지 않는다. |
| 정산 | `buyer` | - | 예 | 전력을 사서 파는 주체. |
| 정산 | `payment_rule` | - |  | 받아들여진 전력의 정산. 급전은 둘이 같다. `market_price`: 모두 시장 가격으로 정산. `as_offered`: 저마다 제시한 가격(`dispatch.offer_price`)으로 정산하고, 쓰는 쪽은 그 합을 사용량대로 나누어 낸다. `offer_rule`이 `offer`일 때만 쓴다. 비우면 `market_price`. |
| 입찰 공개 | `offers_published` | - |  | 발전기들의 지난 입찰을 모두에게 보이는지. 그 차례의 날에 유효한 값을 쓴다. `yes`, `no`. 비우면 `no`. |
| 입찰 공개 | `offers_published_after_days` | day |  | 입찰한 날부터 공개까지의 날수. 비우면 1(다음 날). |
| PPA 맺기 | `ppa_price_rule` | - |  | 새 PPA의 가격을 판매자의 최저와 구매자의 최고 사이 어디에 둘지. `seller_lowest`: 판매자의 최저 가격. `buyer_highest`: 구매자의 최고 가격. `middle`: 둘의 가운데. `share`: 차이의 `ppa_seller_share`만큼 판매자에게. 없으면 짝을 맺지 않고 그렇게 적는다. |
| PPA 맺기 | `ppa_seller_share` | 0-1 |  | 새 PPA의 이익 가운데 판매자의 몫. `ppa_price_rule`이 `share`면 꼭 정한다. |
| 인증서 | `certificate_price_rule` | - |  | 인증서 가격을 정하는 방법. `RAGNAROK_SimObligations`나 `RAGNAROK_SimCertificates`에 행이 있으면 꼭 정한다. `stated`: `certificate_price`. `found`: 의무와 공급이 만나는 가격. 과징금 단가가 상한. 두 시트가 비어 있으면 쓰지 않는다. |
| 인증서 | `certificate_price` | currency/certificate |  | 인증서 가격. `certificate_price_rule`이 `stated`면 꼭 정한다. `found`면 아직 찾은 가격이 없을 때 프로젝트가 예상하는 값. |
| 예비력 | `reserve_in_market` | - |  | 제약 없는 계획에도 예비력을 넣을지. `yes`, `no`. 비우면 `no`. |
| 예비력 | `reserve.requirementType` | - |  | 필요한 예비력을 정하는 방식. 다른 `reserve.<항목>`이 있으면 꼭 정한다. `fraction`: 수요의 몫. `largestUnit`: 가장 큰 발전기. `both`: 둘의 합. `fixed`: 정한 MW. |
| 예비력 | `reserve.fraction` | 0-1 |  | 예비력으로 둘 수요의 몫. `requirementType`이 `fraction`이나 `both`면 꼭 정한다. |
| 예비력 | `reserve.requirementMw` | MW |  | 더하는 MW. `fixed`면 이것이 전부다. 비우면 0. |
| 예비력 | `reserve.windError` | 0-1 |  | 더하는 풍력 가능 출력의 몫. 비우면 0. |
| 예비력 | `reserve.solarError` | 0-1 |  | 더하는 태양광 가능 출력의 몫. 비우면 0. |
| 예비력 | `reserve.direction` | - |  | 이름이 있는 상품의 방향. 첫 예비력은 상향이다. 상품마다 꼭 정한다. `up`: 상향. `down`: 하향. |
| 예비력 | `reserve.name` | - |  | 결과에 보일 첫 예비력의 이름. 비우면 `Reserve`. |
| 예비력 | `reserve.providers` | - |  | 예비력을 맡을 수 있는 발전기. `all`: 모든 발전기. `thermal`: 변동성 재생에너지를 뺀 발전기. 비우면 `all`. |
| 예비력 | `reserve.providerSelector` | - |  | 조건에 맞는 발전기만. `열=값\|값&열2=값`. 비우면 모두. |
| 예비력 | `reserve.spinning` | - |  | 돌고 있는 발전기만 맡는지. `reserve.minStableLoad`가 필요하다. `yes`, `no`. 비우면 `no`. |
| 예비력 | `reserve.minStableLoad` | 0-1 |  | 돌고 있는 발전기의 최소 출력(낼 수 있는 출력의 몫). 모든 상품에 쓴다. `spinning`이 `yes`면 꼭 정한다. |
| 예비력 | `reserve.responseMinutes` | min |  | 이 시간 안에 올리거나 내릴 수 있는 만큼만 맡는다. 비우면 제한 없음. |
| 예비력 | `reserve.includeStorageUnits` | - |  | 저장장치도 맡는지. `yes`, `no`. 비우면 `no`. |
| 예비력 | `reserve.reserveDurationHours` | h |  | 저장장치와 유연 수요가 이어 낼 수 있어야 하는 시간. 비우면 1. |
| 예비력 | `reserve.includeFlexDemand` | - |  | 유연 수요도 맡는지. `yes`, `no`. 비우면 `no`. |
| 예비력 | `reserve.flexDemandNames` | - |  | 맡을 유연 수요의 이름. 쉼표로 나눈다. 비우면 모두. |
| 예비력 | `reserve.reserveCost` | currency/MW/h |  | 1 MW를 1시간 맡는 비용. 비우면 0. |
| 예비력 | `reserve.shortfallPrice` | currency/MW/h |  | 1 MW가 1시간 모자랄 때의 값. 비우면 예비력을 꼭 채운다. |
| 예비력 | `reserve.regionColumn` | - |  | 지역마다 예비력을 따로 둘 때, 지역을 적은 `buses`의 열. 비우면 전체에 하나. |
| 적정성 | `pasa_margin` | 0-1 |  | PASA가 수요에 더해 요구하는 여유(수요의 몫, 0.1은 10 %). 비우면 0: 수요를 채울 수 있는지만 본다. |
| 적정성 | `pasa_region_column` | - |  | PASA의 지역을 적은 `buses`의 열. 비우면 모선 하나가 한 지역이다. |
| 적정성 | `pasa_regions` | - |  | 송전망에서 만들 지역의 수. `pasa_region_column`과 함께 쓰지 않는다. 지역이 하나 늘면 계산이 두 배가 된다. |
| 적정성 | `pasa_reserve` | - |  | PASA가 시장의 예비력(`reserve.<항목>`)도 비워 둘지. `yes`, `no`. 비우면 `no`. |
| 시장운영자 | `operator` | - |  | PASA가 부족하다고 할 때 한 번 더 묻는 주체. 없으면 묻지 않고 그렇게 적는다. |
| Lines of the grid | `line_rule` | - |  | How the owners of the lines decide each year, after the companies. An optimised LT decides the lines itself and does not read this. `plan`: the stated plan is begun in time for its year. `optimise`: least yearly cost of wider lines and dispatch, with plants, demand and the decisions of the year given and the plan as the least; settings of `RAGNAROK_SimBaseline`. Blank: `plan` where a line plan is stated, otherwise no line is widened. |
<!-- market-names:end -->

An actor without a contract buys at the market price. With a `tariff` contract it buys at that price.

### Names of the policy instruments (`RAGNAROK_SimPolicies.instrument`)

Only the rows of the run's `policy` are used. A row holds where both its target (`applies_to`) and its region (`region`, blank = everywhere) fit and `leave_out` does not have the name. "Only the solar of one region" is `applies_to` = `solar` and `region` = that region. Several regions are separated by commas; for several carriers there is one row each.

When several rows of one instrument fit, only the narrowest is used. The target comes first, in this order: standing plant, project, actor, type, carrier, `all`. With the same target, a row with a region goes before one without. So `solar` goes before "`all` of one region", and the name of a project always goes before "`solar` of one region". A row with one region and a row with two are equally narrow. If two rows are equally narrow, nothing is chosen: the calculation stops and names the numbers of both. This rule is in one place, `backend/app/market/exchange/policy_reach.py`, and finance, the daily market, the settlement of contracts and the baseline optimisation all use it.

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

There is one list, `backend/app/market/exchange/policy_instruments.json`. "Goes with" is for projects with `loan_terms` = `stated`.

<!-- policy-instruments:start -->

| 묶음 | 이름 | 단위 | 함께 있어야 하는 것 | 바꾸는 것 |
|---|---|---|---|---|
| 사업의 비용 | `investment_subsidy` | `통화/MW` 또는 `0-1` |  | 순투자비를 줄인다. `0-1`은 투자비와 접속비의 몫 |
| 사업의 비용 | `public_connection` | `통화/MW` 또는 `0-1` |  | 공공이 내는 접속비. 순투자비에서 빼고, 내는 쪽의 비용으로 적는다. `0-1`은 접속비의 몫. `investment_subsidy`의 몫은 그 뒤에 남은 투자비에 곱한다 |
| 대출 조건 | `interest_support` | `0-1` |  | 시장 대출(국내 몫)의 금리에서 뺀다 |
| 대출 조건 | `policy_loan_share` | `0-1` | `policy_loan_rate`, `policy_loan_tenor` | 대출 가운데 정책대출의 몫 |
| 대출 조건 | `policy_loan_rate` | `0-1` | `policy_loan_share`, `policy_loan_tenor` | 정책대출의 금리 |
| 대출 조건 | `policy_loan_tenor` | `년` | `policy_loan_share`, `policy_loan_rate` | 정책대출의 만기 |
| 대출 조건 | `policy_loan_lender` | `주체` | `policy_loan_share`, `policy_loan_rate`, `policy_loan_tenor` | 정책대출을 해 주는 주체. 없으면 `outside` |
| 대출 조건 | `guarantee` | `0-1` | `guarantee_spread`, `guarantee_dscr`, `guarantee_default`, `guarantee_loss`, `guarantee_risk_price` | 시장 대출 가운데 보증하는 몫 |
| 대출 조건 | `guarantee_spread` | `0-1` | `guarantee`, `guarantee_dscr`, `guarantee_default`, `guarantee_loss`, `guarantee_risk_price` | 보증을 받은 대출의 가산금리 |
| 대출 조건 | `guarantee_dscr` | `-` | `guarantee`, `guarantee_spread`, `guarantee_default`, `guarantee_loss`, `guarantee_risk_price` | 보증을 받은 대출의 DSCR |
| 대출 조건 | `guarantee_default` | `0-1` | `guarantee`, `guarantee_spread`, `guarantee_dscr`, `guarantee_loss`, `guarantee_risk_price` | 한 해의 부도 확률 |
| 대출 조건 | `guarantee_loss` | `0-1` | `guarantee`, `guarantee_spread`, `guarantee_dscr`, `guarantee_default`, `guarantee_risk_price` | 손실률 |
| 대출 조건 | `guarantee_risk_price` | `0-1` | `guarantee`, `guarantee_spread`, `guarantee_dscr`, `guarantee_default`, `guarantee_loss` | 보증 잔액에 붙는 한 해의 위험 가격. 평균 손실과 위험 가격을 더한 비용을 둘 다 낸다 |
| 대출 조건 | `guarantee_fee` | `0-1` | `guarantee`, `guarantee_spread`, `guarantee_dscr`, `guarantee_default`, `guarantee_loss`, `guarantee_risk_price` | 보증료. 보증한 몫이 아니라 국내 시장 대출 전체에 붙는 금리이고, 보증하는 쪽의 수입이다. 없으면 보증료가 없다 |
| 대출 조건 | `foreign_share` | `0-1` | `foreign_rate`, `hedging_cost` | 시장 대출 가운데 해외 자본의 몫 h. 금리 = (1-h) × 국내 금리 + h × (해외 금리 + 환헤지 비용) |
| 대출 조건 | `foreign_rate` | `0-1` | `foreign_share`, `hedging_cost` | 해외 금리 |
| 대출 조건 | `hedging_cost` | `0-1` | `foreign_share`, `foreign_rate` | 환헤지 비용 |
| 대출 조건 | `base_rate` | `0-1` |  | 기준금리를 이 값으로 바꾼다 |
| 수입의 확실성과 수준 | `long_contract` | `계약` |  | 값은 `RAGNAROK_SimContracts`의 계약 이름. 이 수단에 이름이 적힌 계약은 그 정책에서만 살아 있다. 줄을 꺼도 그 계약은 닫혀 있다. 이 줄이 걸리는 프로젝트와 있는 설비만 그 계약으로 판다 |
| 수입의 확실성과 수준 | `ppa` | `offer` |  | 값은 `RAGNAROK_SimPpaOffers`의 제안 이름. 여럿이면 쉼표로 나눈다. 그해 신청한 사업을 모두 모아 한 번에 상대를 찾고, 찾은 계약을 `RAGNAROK_SimContracts`에 넣는다. `automatic`이나 `chosen`이어야 하고, 아직 짓지 않은 프로젝트에만 걸린다 |
| 수입의 확실성과 수준 | `rec_price` | `통화/MWh` | `rec_weight`, `rec_payer` | REC 가격. 계약이 없는 전력의 가격 = SMP + 가중치 × REC 가격. 사업을 판단할 때 세고, 하루의 정산에서 지은 사업과 있는 설비에 준다(`certificates`). 입찰가와 급전은 바꾸지 않는다. 더 싸게 입찰할지는 회사의 규칙이다. RPS를 다루는 한 가지 방법이고, 의무량을 어떻게 다룰지는 아직 정하지 않았다 |
| 수입의 확실성과 수준 | `rec_weight` | `-` | `rec_price`, `rec_payer` | REC 가중치 |
| 수입의 확실성과 수준 | `rec_payer` | `주체` | `rec_price`, `rec_weight` | REC 값을 내는 주체. 정하지 않으면 멈춘다. 모형 밖이면 `outside` |
| 운영 비용 | `carbon_price` | `통화/t` |  | 프로젝트의 변동비에 `co2`를 곱해 더한다. 하루의 시장에서는 있는 발전기에도 그 운영 연도의 값이 붙고, 발전기 이름도 `applies_to`가 될 수 있다 |
| 운영 비용 | `carbon_floor` | `통화/t` | `carbon_price` | Lowest price of a tonne of CO2. Each year the higher of `carbon_price` and this is paid |
| 운영 비용 | `carbon_floor_receiver` | `주체` | `carbon_price` | Who gets the charge on top, from the market price up to the floor; `outside` = not in the model |
| 운영 비용 | `carbon_paid_share` | `0-1` | `carbon_price` | Share of the allowances that must be bought; the rest is free. With `carbon_free_benchmark` or `carbon_free_amount`, those are multiplied by 1 less this share |
| 운영 비용 | `carbon_free_benchmark` | `t/MWh` | `carbon_price` | Free allowances for each MWh of output. They grow with the output, so they lower the marginal cost. A plant without emissions gets them too if the row reaches it |
| 운영 비용 | `carbon_free_amount` | `t/년` 또는 `t/MW/년` | `carbon_price` | Free allowances of a year, for each plant or each MW. They do not depend on the output, so the marginal cost stays. Settled at the end of the year |
| 운영 비용 | `carbon_receiver` | `주체` | `carbon_price` | Who is paid for allowances; `outside` = not in the model. Needed with any other carbon instrument |
| 운영 비용 | `carbon_surplus_buyer` | `주체` | `carbon_price` | Who buys the allowances left at the end of the year, at the allowance price; `outside` = not in the model |
| 망의 자금 | `grid_grant_share` | `0-1` | `grid_grant_payer` | 공공이 보조하는 송전 투자비의 몫. 시작한 해로 정한다. `applies_to`는 선로, 소유자, 유형, `all`이고, 지역에는 한쪽 끝이라도 있으면 된다 |
| 망의 자금 | `grid_grant_payer` | `주체` | `grid_grant_share` | 그 보조를 내는 주체. 모형 밖이면 `outside` |
| 망의 자금 | `grid_loan_share` | `0-1` | `grid_loan_rate`, `grid_loan_tenor`, `grid_loan_lender` | 공공이 빌려주는 송전 투자비의 몫. 시작한 해로 정한다 |
| 망의 자금 | `grid_loan_rate` | `0-1` | `grid_loan_share`, `grid_loan_tenor`, `grid_loan_lender` | 그 대출의 금리. 망의 다른 출처처럼 물가를 뺀 값 |
| 망의 자금 | `grid_loan_tenor` | `년` | `grid_loan_share`, `grid_loan_rate`, `grid_loan_lender` | 그 대출의 만기. 가동한 해부터 센다 |
| 망의 자금 | `grid_loan_lender` | `주체` | `grid_loan_share`, `grid_loan_rate`, `grid_loan_tenor` | 빌려주는 주체. 모형 밖이면 `outside` |
<!-- policy-instruments:end -->

Where `loan_terms` of the financing terms is `from_risk`, `guarantee` needs only `guarantee_risk_price` beside it. The spread, the chance of default and the loss given default are worked out from the volatility, so they are not used even when stated. `guarantee_dscr` is used if it is there when `dscr_rule` is `stated`. The formulas and sources are in "Finance of a candidate project" of [ALGORITHM.md](ALGORITHM.md).

Other names are not used in finance, and a note says that they are not used. A policy that changes the required return of equity is not accepted.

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
- If a policy has a limit and `allocation`, `carry_over` or, for a limit on money, `budget_counts` is blank, this is said before the run and it does not start. The same holds for a limit on a `mandatory` policy, since nobody could be refused. A policy whose cost is not known (`base_rate`, `foreign_capital`, `carbon_price`, `ppa`) cannot have a limit on money.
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
- `find_partners(wants, history, date)` does both matchings (`backend/app/market/policy_choice/partners.py`). It can be replaced through `ppa` in `RAGNAROK_MARKET_PARTS`.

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

Where `RAGNAROK_SimMarket` has `shortage_value` (currency/MWh), demand can be left unserved at that value; without it all demand must be met. The money saved by a retirement is `retirement_fixed_cost` of the generator table, or `fom_cost` where that is not there. A generator with `can_retire` false is not retired.

## 3. Tables

<!-- tables:start -->

### 사용자가 넣는 표 (프로젝트에 저장)

#### `RAGNAROK_SimActors`

한 줄: 결정하는 주체 하나. 키: `actor`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `actor` | - | 예 | 이름. `generators.owner` 같은 소유자 열의 값과 같다 |
| `type` | - | 예 | 유형: 발전사, 신규 사업자, 수요 기업, 송전, 판매, 시장운영자, 정부, 금융기관, 소비자. 사용자가 더할 수 있다 |
| `parent` | - |  | 모회사인 주체. 장부를 합칠 때 쓴다 |
| `number` | - |  | 이 줄이 대신하는 실제 회사 수. 비우면 1 |

#### `RAGNAROK_SimRules`

한 줄: 한 주체(유형)의 한 결정을 어떤 규칙으로 하는지. 키: `applies_to`, `stage`, `decision`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `applies_to` | - | 예 | 주체 이름이나 유형. 이름이 유형보다 앞선다 |
| `stage` | - | 예 | `LT`, `MT`, `ST` |
| `decision` | - | 예 | 결정의 종류. 아래 결정 목록의 `kind` |
| `rule` | - | 예 | 팩의 규칙 이름 |
| `order` | - |  | 먼저 결정하는 순서. 작은 수가 먼저. 같거나 비면 서로의 이번 결정을 모른다 |
| `active` | - |  | 끄면 결정하지 않는다. 비우면 켬 |

#### `RAGNAROK_SimRuleValues`

한 줄: 규칙이 쓰는 값 하나. 키: `applies_to`, `decision`, `name`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `applies_to` | - | 예 | `RAGNAROK_SimRules`와 같다 |
| `decision` | - | 예 | 결정의 종류 |
| `name` | - | 예 | 규칙이 묻는 값의 이름. 값이 여럿이면 `markup/1`, `markup/2`처럼 번호를 붙여 한 줄에 하나씩 |
| `value` | unit 열 | 예 | 값 |
| `unit` | - | 예 | 단위 |
| `source` | - |  | 공식자료, 실제사례, 가정, 계산과 출처 |

#### `RAGNAROK_SimSites`

한 줄: 한 회사의 한 장소. 키: `site`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `site` | - | 예 | 이름 |
| `actor` | - | 예 | 소유한 주체 |
| `bus` | - | 예 | 모선 |
| `capacity_mw` | MW |  | 설비 용량. 비우면 한도 없음 |
| `connection_mw` | MW |  | 접속 용량. 비우면 한도 없음 |
| `customers` | 호 |  | 고객의 수. 고객마다 주는 환급이 있으면 필요. 0이면 없음 |
| `open_year` | 년 |  | 이해부터 있다 |
| `close_year` | 년 |  | 이해부터 없다 |

#### `RAGNAROK_SimDemands`

한 줄: 한 사업장의 한 용도. 키: `demand`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `demand` | - | 예 | 이름 |
| `site` | - | 예 | 원래 있는 사업장 |
| `use` | - | 예 | 용도 |
| `annual_mwh` | MWh/년 | 예 | 첫해의 연간 사용량 |
| `shape` | - | 예 | `RAGNAROK_SimShapes`의 열 이름 |
| `move_share` | 0-1 |  | 옮길 수 있는 몫. 비우면 0 |
| `shift_hours` | h |  | 늦추거나 당길 수 있는 시간. 비우면 0 |
| `shift_cost` | 통화/MWh |  | 시간을 옮기는 비용. 비우면 0 |

#### `RAGNAROK_SimShapes`

한 줄: 한 시각의 용도별 모양 (시계열: `snapshot`과 모양마다 한 열). 키: `snapshot`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `snapshot` | - | 예 | 시각 |
| `<shape>` | - | 예 | 평균이 1이 되도록 나눠 쓰는 상대값. MW = 연간 사용량 / 연간 시간 x 모양 / 연평균 모양 |

#### `RAGNAROK_SimMoves`

한 줄: 한 수요를 옮길 수 있는 다른 사업장. 키: `demand`, `to_site`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `demand` | - | 예 | 수요 |
| `to_site` | - | 예 | 같은 주체의 다른 사업장 |
| `max_mw` | MW | 예 | 한 시각에 옮길 수 있는 최대. 떠나는 사업장에서 잰 값으로, `factor`를 곱하기 전이다 |
| `cost` | 통화/MWh |  | 옮기는 비용. 비우면 0 |
| `factor` | MWh/MWh |  | 그곳에서 드는 전력. 비우면 1 |

#### `RAGNAROK_SimProjects`

한 줄: 지을 수 있는 후보 프로젝트 하나. 키: `project`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `project` | - | 예 | 이름. 지으면 발전기 이름이 된다 |
| `actor` | - |  | 지을 수 있는 주체나 유형. 비우면 모두 |
| `carrier` | - | 예 | PyPSA의 carrier |
| `bus` | - | 예 | 모선 |
| `max_mw` | MW | 예 | 가장 크게 지을 수 있는 용량 |
| `capex` | 통화/MW | 예 | 투자비. 접속비는 넣지 않는다 |
| `connection_cost` | 통화/MW |  | 사업자가 내는 접속설비. 비우면 0 |
| `fixed_cost` | 통화/MW/년 | 예 | 고정 운영비 |
| `variable_cost` | 통화/MWh | 예 | 변동비 |
| `availability` | 0-1 |  | 고정 이용 가능률 |
| `availability_like` | - |  | 이 발전기의 시간별 `p_max_pu`를 쓴다 |
| `lead_years` | 년 | 예 | 결정에서 가동까지 |
| `life_years` | 년 | 예 | 사업 수명 |
| `finance` | - | 예 | `RAGNAROK_SimFinance`의 이름 |
| `building_years` | 년 |  | 투자비를 나눠 내는 햇수(정수, `lead_years` 이하). 가동일 앞의 해마다 같은 몫을 해의 가운데에 낸다. 비우면 가동일에 한꺼번에 내고 건설 중 이자가 없다 |
| `debt_energy` | 0-1 |  | 대출 한도를 정하는 경우(P90 등)의 판매량 ÷ 기대 판매량. 부채를 쓰면 필요 |
| `co2` | t/MWh |  | 판매한 전력 1 MWh의 배출. 이 프로젝트에 `carbon_price`가 걸리면 필요. `variable_cost`에는 그 탄소 비용을 넣지 않는다 |
| `priority` | - |  | 정책의 한도를 `priority`로 나눌 때의 순서. 작은 수가 먼저다. 그런 정책이 있으면 필요하다 |

#### `RAGNAROK_SimBuildLimits`

한 줄: 용량 한도 하나: 한 해에 새로 짓기 시작할 수 있는 양, 또는 한곳에 서 있을 수 있는 합계. 줄이 없으면 한도가 없다. 키: `kind`, `applies_to`, `bus`, `region`, `from_year`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `kind` | - | 예 | `building`: carrier의 건설 한도. `connection`: 모선의 접속 한도. `total`: 합계 한도 |
| `applies_to` | - | 예 | `building`이면 carrier, `connection`이면 모선, `total`이면 carrier. `all`이면 전부를 합쳐 센다. 맞는 줄은 모두 지킨다 |
| `bus` | - |  | `total`만: 이 모선. `region`과 함께 쓰지 않는다. 둘 다 비면 전국 |
| `region` | - |  | `total`만: 이 지역(쉼표로 여럿이면 합쳐 센다). 이름은 `RAGNAROK_SimPolicies`의 `region`과 같다 |
| `mw` | MW/년. `total`이면 MW | 예 | 그해에 짓기 시작할 수 있는 용량. 넘는 것은 결정한 순서대로 다음 해를 기다린다. `total`이면 서 있는 것, 짓는 것, 결정하고 기다리는 것을 더한 가장 큰 용량. 폐지하는 해부터 자리가 빈다. 이미 넘으면 아무것도 헐지 않고 새로 짓지 않는다 |
| `from_year` | 년 |  | 시작. 비면 처음부터 |
| `to_year` | 년 |  | 마지막 해. 비면 끝까지 |
| `source` | - |  | 출처 |

#### `RAGNAROK_SimFinance`

한 줄: 자금 조건 하나. 키: `finance`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `finance` | - | 예 | 이름 |
| `base_rate` | 0-1 | 예 | 기준금리 |
| `spread` | 0-1 |  | 가산금리. `loan_terms`가 `stated`면 필요. `from_risk`면 쓰지 않는다 |
| `max_debt_share` | 0-1 | 예 | 최대 부채비율 |
| `dscr` | - |  | 원리금 상환 능력 비율. `loan_terms`나 `dscr_rule`이 `stated`면 필요. `from_shortfall`이면 쓰지 않는다 |
| `tenor_years` | 년 | 예 | 대출 만기 |
| `equity_return` | 0-1 | 예 | 자기자본 요구수익률 |
| `tax_rate` | 0-1 | 예 | 세율 |
| `terms` | - | 예 | `real` 또는 `nominal` |
| `contract_spread` | 0-1 |  | 계약으로 가격이 정해진 몫의 가산금리. `loan_terms`가 `stated`이고 부채를 쓰는 프로젝트에 계약이 있으면 필요 |
| `contract_dscr` | - |  | 계약으로 가격이 정해진 몫의 DSCR. `loan_terms`가 `stated`이고 부채를 쓰는 프로젝트에 계약이 있으면 필요. `from_risk`에서 비우면 `dscr`와 같다 |
| `return_basis` | - |  | `equity_return`의 기준. `after_tax`(법인세 뒤)만 받는다. 세율이 0보다 크면 필요 |
| `depreciation_years` | 년 |  | 세금 계산의 정액 상각 햇수. 수명이 더 짧으면 마지막 해에 남은 것을 모두 턴다. 세율이 0보다 크면 필요 |
| `tax_losses` | - |  | 손실이 난 해의 세금. `carry`: 다음 해들의 이익에서 뺀다. `refund`: 그해 다른 이익에서 빼 세금을 돌려받는다. `none`: 버린다. 세율이 0보다 크면 필요 |
| `inflation` | 0-1/년 |  | 물가상승률. `nominal`이면 필요, `real`이면 비운다 |
| `money_year` | 년 |  | 프로젝트의 비용이 어느 해 초의 돈인가. `nominal`이면 필요 |
| `lender` | - |  | 빌려주는 주체. 비우면 `outside` |
| `loan_terms` | - |  | 가산금리와 DSCR을 정하는 방법. `stated`: 적은 값 그대로. `from_risk`: 현금흐름의 변동성에서 계산한다. 비우면 `stated` |
| `volatility` | - |  | CFADS의 변동성(표준편차 ÷ 평균)을 얻는 방법. `stated`: 아래 두 `cv_`를 적는다. `from_market`: 가격과 판매량의 변동성에서 계산한다. `from_risk`면 필요 |
| `cv_uncontracted` | - |  | 계약이 없을 때 한 해 CFADS의 변동성. 매출이 아니라 CFADS의 값이다. `volatility`가 `stated`면 필요 |
| `cv_contracted` | - |  | 모든 전력에 계약이 있을 때 한 해 CFADS의 변동성. `cv_uncontracted` 이하. `volatility`가 `stated`면 필요 |
| `price_cv` | - |  | 한 해 평균 시장 가격의 변동성(REC 수입이 있으면 더한 가격). `volatility`가 `from_market`이면 필요 |
| `output_cv` | - |  | 한 해 판매량의 변동성. `volatility`가 `from_market`이면 필요 |
| `price_output_correlation` | - |  | 한 해 평균 가격과 판매량의 상관계수(-1에서 1). `from_market`이면 필요하고, `stated`면 계약이 전력의 일부만 덮을 때 필요 |
| `default_calibration` | - |  | 보정 계수 k. 부도 확률 = k × 원리금을 못 내는 해의 확률. 그 확률은 부도 확률이 아니므로 사용자가 실제 부도율이나 가산금리에 맞춰 정한다. `from_risk`면 필요 |
| `loss_given_default` | 0-1 |  | 부도 때 잃는 몫(LGD). `from_risk`면 필요 |
| `lender_margin` | 0-1/년 |  | 평균 손실에 더하는 은행의 마진. `from_risk`면 필요 |
| `dscr_rule` | - |  | 요구 DSCR을 정하는 방법. `stated`: `dscr`. `from_shortfall`: 은행이 받아들이는 확률에서 계산하고 `debt_energy`는 쓰지 않는다. `from_risk`면 필요 |
| `accepted_shortfall` | 0-1 |  | 은행이 받아들이는, 한 해 CFADS가 원리금보다 적을 확률. 0과 0.5 사이. `dscr_rule`이 `from_shortfall`이면 필요 |
| `payer_discount_rate` | 0-1/년 |  | 비용을 대는 쪽의 할인율. 비우면 누가 얼마를 내는지(`who_pays`)를 계산하지 않는다 |
| `source` | - |  | 출처. 값마다 적을 수 있다 |

#### `RAGNAROK_SimOutlooks`

한 줄: 사업자가 준공할 해의 가격과 판매량을 내다보는 방법 하나. 키: `applies_to`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `applies_to` | - | 예 | 프로젝트, 주체, 유형, carrier, `all`. 앞의 것이 뒤의 것보다 앞선다 |
| `price` | - | 예 | `last_year`: 작년에 받은 평균 가격. `mean_years`: 지난 몇 해의 평균. `stated`: `RAGNAROK_SimOutlookValues`의 준공할 해 값 |
| `years` | 년 |  | `mean_years`가 평균하는 햇수 |
| `sells` | - | 예 | `available`: 낼 수 있는 전력을 모두 판다. `in_merit`: 가격이 변동비 이상인 시각에만 판다 |
| `curtailment` | - | 예 | 망 때문에 못 파는 몫. `ignored`: 보지 않는다. `bus`: 그 모선의 설비가 겪은 몫. `bus_carrier`: 그 모선의 같은 carrier가 겪은 몫 |
| `building` | - | 예 | 짓고 있는 설비. `ignored`: 보지 않는다. `counted`: 준공할 해까지 들어올 같은 carrier의 MW만큼 가격을 낮춘다. 가격이 전국 하나면 모든 모선, 지역별이면 같은 모선을 센다 |
| `building_effect` | 통화/MWh/MW |  | 들어오는 1 MW가 낮추는 가격. `counted`면 필요 |
| `terms` | - |  | `RAGNAROK_SimOutlookValues`의 가격이 `real`(`money_year`의 돈)인지 `nominal`(그해의 돈)인지. 비우면 자금 조건과 같다고 본다. 다르면 멈춘다 |
| `source` | - |  | 출처 |

#### `RAGNAROK_SimOutlookValues`

한 줄: 사용자가 적은 한 해의 가격과 판매량. 시뮬레이션하지 않은 지난해(첫해의 작년)도 여기서 읽는다. 키: `applies_to`, `year`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `applies_to` | - | 예 | 프로젝트, 모선, carrier, `all`. 앞의 것이 뒤의 것보다 앞선다 |
| `year` | 년 | 예 | 해 |
| `price` | 통화/MWh | 예 | 판 전력이 받은 평균 가격 |
| `sold_share` | 0-1 |  | 낼 수 있는 전력 가운데 가격이 변동비 이상인 몫. `in_merit`면 필요 |
| `curtailed_share` | 0-1 |  | 팔 전력 가운데 망 때문에 못 낸 몫. `curtailment`가 `ignored`가 아니면 필요 |
| `source` | - |  | 출처 |

#### `RAGNAROK_SimOutlookDays`

한 줄: 하루 전 시장을 돌리지 않을 때 비용과 시장 구조로 가격을 내다보려고 급전하는 기간 하나. 키: `from`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `from` | - |  | 첫날 `MM-DD`. `from`과 `to`를 모두 비운 한 줄은 `snapshots`에 있는 모든 날이다 |
| `to` | - |  | 마지막 날 `MM-DD` |
| `weight` | 일 | 예 | 기간의 하루가 대신하는 날 수. 모든 날을 풀면 1 |
| `source` | - |  | 출처 |

#### `RAGNAROK_SimContracts`

한 줄: 계약 하나. 키: `contract`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `contract` | - | 예 | 이름 |
| `kind` | - | 예 | `tariff`, `ppa`, `cfd`, `capacity`, `reduction` |
| `seller` | - | 예 | 파는 주체 |
| `buyer` | - | 예 | 사는 주체나 유형 |
| `subject` | - |  | 발전기, 프로젝트, 수요. 비우면 전부 |
| `price` | price_unit 열 | 예 | 가격 |
| `price_unit` | - | 예 | `통화/MWh` 또는 `통화/MW/년` |
| `quantity` | quantity_unit 열 |  | 물량. 비우면 실제 양 |
| `quantity_unit` | - |  | `MW`, `MWh/년` |
| `from_year` | 년 |  | 시작 |
| `to_year` | 년 |  | 마지막 해 |
| `years` | 년 |  | 프로젝트의 가동부터 이어지는 햇수. `to_year`와 함께 있으면 먼저 끝나는 쪽 |
| `terms` | - |  | `real`(물가를 따라 오르는 가격) 또는 `nominal`(고정 금액). 비우면 자금 조건과 같다고 본다. 다르면 멈춘다 |
| `status` | - |  | `offered`면 `sign` 결정이 있어야 시작한다. 비우면 이미 맺은 계약 |
| `take_or_pay` | 0-1 |  | take-or-pay 비율. 정산 기간에 구매자는 덜 써도 계약 물량의 이 비율만큼은 낸다. 판매자가 내놓지 않은 전기는 내지 않는다. 비우면 쓴 만큼만 |
| `min_supply` | 0-1 |  | 최소 공급 비율. 판매자가 정산 기간에 `quantity`의 이 비율만큼 공급해야 한다. 비우면 의무 없음 |
| `shortfall_rule` | - |  | 최소 공급에 모자랄 때. `penalty`(위약금), `replace`(판매자가 시장에서 사서 채움). `min_supply`가 있으면 필요 |
| `shortfall_price` | 통화/MWh |  | 모자란 전기의 위약금 단가. `penalty`면 필요 |
| `settlement` | - |  | 정산 기간: `hour`, `month`, `year`. `take_or_pay`나 `min_supply`가 있으면 필요 |
| `untaken` | - |  | 돈을 냈지만 쓰지 않은 전기의 시장 판매 수입: `seller`(판매자), `buyer`(구매자), `carry_over`(판매자가 갖고, 구매자는 다음 기간에 그만큼 값 없이 더 씀). `take_or_pay`가 있으면 필요 |
| `curtailment_counts` | - |  | 계통 때문에 못 낸 전기를 공급한 것으로 보는지 `yes`, `no`. `min_supply`가 있으면 필요 |
| `quantity_form` | - |  | `as_produced`(나온 만큼, 물량은 상한), `fixed`(정한 물량이 take-or-pay의 기준). 비우면 `as_produced` |
| `min_mw` | MW |  | 맺을 수 있는 가장 작은 크기. 비우면 없음 |
| `grid_charge` | 통화/MWh |  | 구매자가 내는 망 이용료. 계통을 지난 전기에만. 비우면 없음 |
| `grid_charge_to` | - |  | 망 이용료를 받는 주체 또는 `outside`. `grid_charge`가 있으면 필요 |
| `other_charge` | 통화/MWh |  | 구매자가 내는 그 밖의 부과금. 받은 전기 전부에. 비우면 없음 |
| `other_charge_to` | - |  | 부과금을 받는 주체 또는 `outside`. `other_charge`가 있으면 필요 |
| `on_site` | - |  | 온사이트 PPA면 설비가 있는 사업장(`RAGNAROK_SimSites`). 그 사업장이 먼저 쓰고 망 이용료가 없다. 나머지만 계통으로 간다. 비우면 온사이트가 아님 |

#### `RAGNAROK_SimPolicies`

한 줄: 정책 묶음 하나의 한 수단. 키: `policy`, `instrument`, `applies_to`, `region`, `from_year`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `policy` | - | 예 | 정책 묶음 이름. 실행 설정에서 하나를 고른다 |
| `instrument` | - | 예 | 수단의 이름. 아래 정책 수단 목록 |
| `applies_to` | - | 예 | 있는 설비, 프로젝트, 주체, 유형, carrier, `all`. 앞의 것이 뒤의 것보다 앞선다 |
| `value` | unit 열 | 예 | 값. `long_contract`면 계약 이름, `policy_loan_lender`와 `rec_payer`면 주체 이름 |
| `unit` | - | 예 | 단위 |
| `from_year` | 년 |  | 시작 |
| `to_year` | 년 |  | 마지막 해 |
| `source` | - |  | 출처 |
| `terms` | - |  | 금리를 바꾸는 수단의 기준: `real` 또는 `nominal`. 비우면 자금 조건과 같다고 본다. 다르면 멈춘다 |
| `active` | - |  | 끄면 값은 남고 작용하지 않는다. 그 줄이 여는 계약도 닫힌다. 비우면 켬 |
| `region` | - |  | `applies_to`와 함께 맞아야 하는 지역. 여럿이면 쉼표로 나눈다. 비우면 어디나. 같은 `applies_to`에서는 지역이 있는 줄이 앞선다 |
| `leave_out` | - |  | 이 줄이 걸리지 않는 프로젝트와 있는 설비의 이름. 여럿이면 쉼표로 나눈다. 비우면 없음 |

#### `RAGNAROK_SimMarket`

한 줄: 시장 제도의 한 항목. 키: `name`, `from_date`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `name` | - | 예 | 항목. 아래 제도 목록 |
| `value` | unit 열 | 예 | 값이나 방식의 이름 |
| `unit` | - |  | 단위 |
| `from_date` | - |  | 이날부터. 비우면 처음부터 |
| `source` | - |  | 출처 |

#### `RAGNAROK_SimMustRun`

한 줄: 시장 밖의 이유로 지켜야 하는 급전 규칙 하나. 실제 급전에만 쓴다. 키: `rule`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `rule` | - | 예 | 이름 |
| `reason` | - | 예 | 이유: 전압, 열 공급, 계절 제한 등 |
| `owner` | - | 예 | 규칙의 주인인 주체 |
| `units` | - | 예 | 발전기를 고르는 조건. `열=값\|값&열2=값`. 발전기 표의 열을 보고, 비어 있으면 모선의 열을 본다. `=`가 없으면 carrier 이름 |
| `kind` | - | 예 | `min_units`(켜 둘 최소 대수), `min_mw`(합계 최소 출력), `max_mw`(합계 최대 출력), `max_share`(합계 최대 출력을 설비 용량 합의 비율로) |
| `value` | 대, MW, 0-1 | 예 | `kind`의 값 |
| `miss_cost` | 통화/대/h 또는 통화/MWh |  | 못 지킨 만큼의 비용. 비우면 반드시 지키고, 못 지키면 멈춘다 |
| `months` | - |  | 달. `12,1-3`처럼 쓴다. 비우면 모든 달 |
| `hours` | - |  | 시각(0-23). `22-23,0-5`처럼 쓴다. 비우면 모든 시각 |
| `from_date` | - |  | 이날부터. 비우면 처음부터 |
| `to_date` | - |  | 이날까지. 비우면 끝까지 |
| `source` | - |  | 출처 |

#### `RAGNAROK_SimLines`

한 줄: 늘릴 수 있는 송전선 하나. 키: `line`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `line` | - | 예 | `lines`나 `links`의 이름 |
| `actor` | - | 예 | 늘리기로 정하고 짓는 주체 |
| `max_mw` | MW | 예 | `lines`나 `links`에 적힌 용량에 더할 수 있는 최대. 계획도 이 안에 있다 |
| `capex` | 통화/MW | 예 | 투자비. 사업자가 내는 접속비는 넣지 않는다. 프로젝트의 비용과 같은 해의 돈 |
| `fixed_cost` | 통화/MW/년 | 예 | 고정 운영비 |
| `rate` | 0-1 | 예 | 투자비를 해마다의 비용으로 나누는 할인율. 물가를 뺀 값 |
| `life_years` | 년 | 예 | 투자비를 나누는 햇수 |
| `lead_years` | 년 | 예 | 결정에서 가동까지. 1 이상 |
| `source` | - |  | 출처 |

#### `RAGNAROK_SimLinePlan`

한 줄: One year of a stated line plan. Begun in time by the owner of the line (`line_rule`), and the least that an optimisation widens. 키: `line`, `year`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `line` | - | 예 | `RAGNAROK_SimLines`의 선로 |
| `year` | 년 | 예 | 가동하는 해 |
| `mw` | MW | 예 | 그해에 새로 더하는 용량 |
| `source` | - |  | 출처 |

#### `RAGNAROK_SimDemandPath`

한 줄: 한 수요의 한 해 사용량. 줄이 하나도 없는 수요는 `annual_mwh`가 이어진다. 줄이 있는 수요는 푸는 해마다 줄이 있어야 한다. 키: `demand`, `year`, `known_from`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `demand` | - | 예 | `RAGNAROK_SimDemands`의 수요 |
| `year` | 년 | 예 | 쓰는 해 |
| `annual_mwh` | MWh/년 | 예 | 그해의 사용량 |
| `known_from` | 년 |  | 이 값을 알게 되는 해. 결정하는 해까지 알려진 가장 나중의 값으로 결정하고, 가장 나중의 값이 실제가 된다. 비우면 처음부터 안다 |
| `source` | - |  | 출처 |

#### `RAGNAROK_SimBaseline`

한 줄: 비교용 최적화의 한 설정. 키: `name`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `name` | - | 예 | 항목. 아래 비교용 최적화의 설정 목록 |
| `value` | unit 열 | 예 | 값 |
| `unit` | - |  | 단위 |
| `source` | - |  | 출처 |

#### `RAGNAROK_SimBaselinePeriods`

한 줄: 투자 최적화가 푸는 대표 기간 하나. 키: `from`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `from` | - | 예 | 첫날 `MM-DD` |
| `to` | - | 예 | 마지막 날 `MM-DD` |
| `weight` | 일 | 예 | 기간의 하루가 대신하는 날 수. 모두 더하면 한 해의 날 수여야 한다 |
| `source` | - |  | 출처 |

#### `RAGNAROK_SimRuleDocuments`

한 줄: 사용자가 만든 규칙 하나. 없어도 된다. 키: `rule`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `rule` | - | 예 | 규칙의 이름. `RAGNAROK_SimRules`의 `rule`에 적는다. 팩의 규칙과 같은 이름은 쓸 수 없다 |
| `document` | - | 예 | 규칙 문서(JSON). 쓰는 법은 mago-ragnarok의 `docs/exchange.md` |

#### `RAGNAROK_SimTariffs`

한 줄: 공급 요금 계약 하나의 한 시간대 단가. 행이 있는 계약은 모든 시각이 꼭 한 행에 들어야 한다. 행이 없는 계약은 `RAGNAROK_SimContracts`의 `price`. 키: `contract`, `from_year`, `to_year`, `months`, `weekdays`, `hours`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `contract` | - | 예 | `tariff` 계약의 이름 |
| `from_year` | 년 |  | 이 해부터. 비우면 처음부터 |
| `to_year` | 년 |  | 이 해까지. 비우면 끝까지 |
| `months` | - |  | 달. `12,1-3`처럼 쓴다. 비우면 모든 달 |
| `weekdays` | - |  | 요일. 1(월)-7(일). 비우면 모든 요일 |
| `hours` | - |  | 시각(0-23). `22-23,0-5`처럼 쓴다. 비우면 모든 시각 |
| `price` | 통화/MWh | 예 | 단가 |
| `source` | - |  | 출처 |

#### `RAGNAROK_SimPpaOffers`

한 줄: PPA를 맺을 수 있는 판매자와 구매자, 그 조건. 가격과 물량은 여기에 없다: 가격 범위와 짝은 이 표에서 계산한다. 키: `offer`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `offer` | - | 예 | 이름 |
| `seller` | - |  | 판매할 수 있는 주체나 유형. 비우면 모든 주체 |
| `buyer` | - |  | 구매할 수 있는 주체나 유형. 비우면 수요가 있는 모든 주체 |
| `subject` | - |  | 설비나 프로젝트. 쉼표로 여럿. 비우면 판매자의 프로젝트와 발전기 전부 |
| `years` | 년 | 예 | 계약 기간. 프로젝트는 가동한 해부터, 있는 설비는 맺은 해부터 |
| `from_year` | 년 |  | 이 해부터 맺을 수 있다 |
| `to_year` | 년 |  | 이 해까지 맺을 수 있다 |
| `renewable_value` | 통화/MWh |  | 구매자가 재생에너지 사용에 두는 값. 비우면 0 |
| `discount_rate` | 1/년 |  | 구매자의 할인율. 계약 기간의 해마다 값이 다를 때만 필요 |
| `take_or_pay` | 0-1 |  | take-or-pay 비율. 정산 기간에 구매자는 덜 써도 계약 물량의 이 비율만큼은 낸다. 판매자가 내놓지 않은 전기는 내지 않는다. 비우면 쓴 만큼만 |
| `min_supply` | 0-1 |  | 최소 공급 비율. 판매자가 정산 기간에 맺은 물량의 이 비율만큼 공급해야 한다. 비우면 의무 없음 |
| `shortfall_rule` | - |  | 최소 공급에 모자랄 때. `penalty`(위약금), `replace`(판매자가 시장에서 사서 채움). `min_supply`가 있으면 필요 |
| `shortfall_price` | 통화/MWh |  | 모자란 전기의 위약금 단가. `penalty`면 필요 |
| `settlement` | - |  | 정산 기간: `hour`, `month`, `year`. `take_or_pay`나 `min_supply`가 있으면 필요 |
| `untaken` | - |  | 돈을 냈지만 쓰지 않은 전기의 시장 판매 수입: `seller`(판매자), `buyer`(구매자), `carry_over`(판매자가 갖고, 구매자는 다음 기간에 그만큼 값 없이 더 씀). `take_or_pay`가 있으면 필요 |
| `curtailment_counts` | - |  | 계통 때문에 못 낸 전기를 공급한 것으로 보는지 `yes`, `no`. `min_supply`가 있으면 필요 |
| `min_mw` | MW |  | 맺을 수 있는 가장 작은 크기. 비우면 없음 |
| `grid_charge` | 통화/MWh |  | 구매자가 내는 망 이용료. 계통을 지난 전기에만. 비우면 없음 |
| `grid_charge_to` | - |  | 망 이용료를 받는 주체 또는 `outside`. `grid_charge`가 있으면 필요 |
| `other_charge` | 통화/MWh |  | 구매자가 내는 그 밖의 부과금. 받은 전기 전부에. 비우면 없음 |
| `other_charge_to` | - |  | 부과금을 받는 주체 또는 `outside`. `other_charge`가 있으면 필요 |
| `on_site` | - |  | 온사이트 PPA면 설비가 있는 사업장(`RAGNAROK_SimSites`). 그 사업장이 먼저 쓰고 망 이용료가 없다. 나머지만 계통으로 간다. 비우면 온사이트가 아님 |
| `source` | - |  | 출처 |

#### `RAGNAROK_SimObligations`

한 줄: 재생에너지 의무(RPS) 하나. 키: `obligation`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `obligation` | - | 예 | 이름 |
| `applies_to` | - | 예 | 의무가 있는 주체나 유형 |
| `share` | 0-1 | 예 | 의무 비율 |
| `base` | - | 예 | 비율을 곱하는 양: `generation`(발전량), `use`(사용량), `sales`(공급 요금 계약으로 판 양) |
| `left_out` | - |  | `generation`에서 뺄 carrier. 쉼표로 여럿. 비우면 모두 센다 |
| `from_year` | 년 |  | 이 해부터 |
| `to_year` | 년 |  | 이 해까지 |
| `penalty_price` | 통화/인증서 | 예 | 인증서가 모자란 만큼의 과징금 단가. 인증서 가격의 상한이다 |
| `penalty_to` | - | 예 | 과징금을 받는 주체 또는 `outside` |
| `source` | - |  | 출처 |

#### `RAGNAROK_SimCertificates`

한 줄: 인증서를 받는 설비. 좁은 행이 앞선다. 키: `applies_to`, `from_year`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `applies_to` | - | 예 | 설비, 프로젝트, 주체, 유형, carrier, `all` |
| `weight` | 인증서/MWh | 예 | 가중치 |
| `ask_price` | 통화/인증서 |  | 주인이 팔려는 가장 낮은 가격. `certificate_price_rule`이 `found`면 필요 |
| `valid_years` | 년 |  | 발급한 해 다음에도 쓸 수 있는 햇수. 0이나 빈칸이면 발급한 해에만 |
| `under_ppa` | - |  | `ppa`로 판 전기의 인증서: `none`(없음), `seller`, `buyer`. 그런 계약이 있으면 필요 |
| `under_long_contract` | - |  | `cfd`로 판 전기의 인증서: `none`(없음), `seller`, `buyer`. 그런 계약이 있으면 필요 |
| `from_year` | 년 |  | 이 해부터 |
| `to_year` | 년 |  | 이 해까지 |
| `source` | - |  | 출처 |

#### `RAGNAROK_SimPolicyRules`

한 줄: 정책 묶음의 한 정책을 어떻게 적용하는가. 표가 없으면 모두 강제다. 키: `policy`, `block`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `policy` | - | 예 | 정책 묶음 이름 |
| `block` | - | 예 | 정책. `RAGNAROK_SimPolicies`의 수단이 속한 묶음 이름(`investment_subsidy`, `policy_loan`, `guarantee` ...). `all`이면 묶음 전체의 줄이고 `max_policies`만 쓴다 |
| `applies` | - |  | `mandatory`: 대상이면 적용. `automatic`: 허용되면 받는다. `chosen`: 회사가 신청한다. 비우면 `mandatory` |
| `order` | - |  | 자동 정책이 부딪힐 때의 순서. 작은 수가 먼저다. 비우면 수가 있는 정책 뒤에, 정책 목록의 순서로 온다 |
| `allocation` | - |  | 신청이 한도를 넘을 때의 배분: `bids`(낮은 입찰부터), `priority`(`RAGNAROK_SimProjects.priority`가 작은 것부터), `pro_rata`(같은 비율로 줄인다). 한도가 있으면 필요하다 |
| `budget_counts` | - |  | 비용 한도가 세는 것: `spending`(그해에 나가는 돈) 또는 `commitment`(그해에 선정한 것의 약정 총액). 비용 한도가 있으면 필요하다 |
| `carry_over` | - |  | 남은 한도를 다음 해로 넘기는가(`yes`, `no`). 한도가 있으면 필요하다 |
| `pays` | - |  | 입찰로 선정된 프로젝트가 받는 값: `stated`(정책에 적은 값), `own_bid`(자기 입찰가), `last_bid`(마지막으로 선정된 입찰가, 모두 같은 값). 비우면 `stated`. `own_bid`와 `last_bid`는 배분이 `bids`인 한도가 있어야 하고, 값이 돈인 정책(`investment_subsidy`, `public_connection`, `long_contract`, `rec_income`)에만 쓴다 |
| `highest_bid` | 입찰의 단위 |  | 허용하는 가장 높은 입찰가. 이보다 높은 입찰은 떨어진다. 비우면 없다 |
| `max_policies` | - |  | 한 프로젝트가 받을 수 있는 최대 개수. `block`이 `all`인 줄에만 쓴다. 강제 정책은 세지 않는다. 비우면 제한이 없다 |

#### `RAGNAROK_SimPolicyPairs`

한 줄: 함께 쓸 수 없는 정책 한 짝. 줄이 없는 짝은 함께 쓸 수 있다. 키: `policy`, `first`, `second`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `policy` | - | 예 | 정책 묶음 이름 |
| `first` | - | 예 | 정책 |
| `second` | - | 예 | 다른 정책 |

#### `RAGNAROK_SimPolicyLimits`

한 줄: 한 정책의 한 해 한도. 여럿이면 먼저 닿는 것에서 멈춘다. 키: `policy`, `block`, `year`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `policy` | - | 예 | 정책 묶음 이름 |
| `block` | - | 예 | 정책 |
| `year` | 년 |  | 한도의 해. 비우면 자기 줄이 없는 모든 해 |
| `cost` | 통화 |  | 비용. 비우면 비용 한도가 없다 |
| `mw` | MW |  | 그해에 새로 선정하는 용량. 비우면 없다 |
| `mwh` | MWh |  | 그해에 새로 선정하는 설비에서 이 정책이 미치는 한 해 발전량(운전 첫해 기준). 비우면 없다 |

#### `RAGNAROK_SimTariffRules`

한 줄: 한 판매자의 요금을 원가에 맞추는 규칙. 첫해는 적은 요금이고, 다음 해부터 지난해의 원가를 따른다. 키: `seller`, `policy`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `policy` | - |  | 이 정책 묶음일 때만. 비우면 어느 묶음이든. 묶음이 적힌 줄이 앞선다 |
| `seller` | - | 예 | `tariff` 계약의 판매자 |
| `costs` | - | 예 | 요금으로 메울 원가. 쉼표로 나눈다. `purchases`(시장 구매와 제약 정산), `capacity`(용량과 감축), `contracts`(PPA와 차액계약), `certificates`(인증서와 과징금), `grid`(망의 비용), `charges`(부과금), 또는 장부의 이유. 낸 돈에서 받은 돈을 뺀다 |
| `line_owners` | - |  | Actors whose lines the tariff covers, with commas between. Needed when `costs` names `grid`. Each one that is not the seller gets a `grid_fee` every year; sellers that name the same owner share its cost by their sales |
| `margin` | - | 예 | 원가에 더하는 몫. 0이면 없음 |
| `energy_share` | 0-1 | 예 | 원가 가운데 전력량(MWh)으로 받는 몫. 나머지는 해의 가장 높은 MW로 받는다 |
| `follow` | 0-1 | 예 | 원가와의 차이를 해마다 따라가는 몫. 0: 적은 요금 그대로. 1: 모두 |
| `recover_years` | 년 |  | 한 해의 적자나 흑자를 다음 몇 해에 나누어 되돌리는지. 비우면 되돌리지 않고 판매자에게 남는다 |
| `most_change` | 1/년 |  | 한 해에 바뀔 수 있는 가장 큰 몫. 비우면 없음 |
| `source` | - |  | 출처 |

#### `RAGNAROK_SimTariffGroups`

한 줄: 원가를 나누어 낼 한 무리의 사용자. 판매자에게 줄이 없으면 모두 한 무리. 키: `seller`, `group`, `by`, `value`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `seller` | - | 예 | 판매자 |
| `group` | - | 예 | 무리의 이름 |
| `by` | - | 예 | `use`, `voltage`, `site`, `actor`, `type`, `all` |
| `value` | - |  | 그 이름들. 전압은 모선의 `v_nom`(kV). 쉼표로 나눈다. `all`이면 비운다 |
| `weight` | - | 예 | 이 무리의 1 MWh나 1 MW가 지는 원가의 비율. 모두 같으면 같은 단가 |
| `source` | - |  | 출처 |

#### `RAGNAROK_SimRefunds`

한 줄: 한 환급. 한 무리의 소비자에게 한 방식으로 돌려준다. 키: `refund`, `policy`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `policy` | - |  | 이 정책 묶음일 때만. 비우면 어느 묶음이든. 묶음이 적힌 줄이 앞선다 |
| `refund` | - | 예 | 이름 |
| `payer` | - | 예 | 돌려주는 주체. 아래 수입을 받은 주체이다 |
| `incomes` | - |  | 나누어 줄 수입: 장부의 이유. 쉼표로 나눈다. 비우려면 `amount`와 `rest_payer`가 있어야 한다 |
| `share` | 0-1 |  | 그 수입 가운데 돌려줄 몫. `amount`와 둘 가운데 하나 |
| `amount` | 통화/년 |  | 돌려줄 금액. 들어온 돈보다 많으면 들어온 만큼만 |
| `rest_payer` | - |  | 모자란 돈을 내는 주체 또는 `outside`. 비우면 아무도 내지 않는다 |
| `by` | - | 예 | 받는 무리: `use`, `voltage`, `site`, `actor`, `type`, `all` |
| `value` | - |  | 그 이름들. 전압은 kV. 쉼표로 나눈다. `all`이면 비운다 |
| `way` | - | 예 | `customer`(고객마다 같은 금액, `RAGNAROK_SimSites`의 `customers`), `site`(사업장마다 같은 금액), `mwh`(산 전기에 비례), `bill`(요금에 비례, 요금까지만) |
| `pay` | - | 예 | `year_end`(그해 말), `next_year`(다음 해. 전기에 비례하면 정해진 단가로 돈이 다할 때까지) |
| `from_year` | 년 |  | 수입의 첫해. 비우면 처음부터 |
| `to_year` | 년 |  | 수입의 마지막 해. 비우면 끝까지 |
| `source` | - |  | 출처 |

#### `RAGNAROK_SimGridFinance`

한 줄: 송전선 투자비의 한 출처. 줄이 있어야 망의 자금과 비용을 계산한다. 한 선로의 몫을 더하면 1이다. 키: `line`, `from_year`, `source`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `line` | - | 예 | `RAGNAROK_SimLines`나 `RAGNAROK_SimGridAssets`의 이름, 또는 `all`. 이름이 적힌 줄이 앞선다 |
| `from_year` | 년 |  | 이해에 시작하는 투자부터. 여러 해가 있으면 지난 것 가운데 가장 나중. 비우면 처음부터 |
| `source` | - | 예 | 출처의 이름 |
| `kind` | - | 예 | `loan`(망 소유자의 대출), `own`(자기 돈). 공공의 보조와 대출은 정책 묶음의 `grid_grant_*`, `grid_loan_*` |
| `share` | 0-1 | 예 | 공공의 몫을 뺀 투자비에서 차지하는 몫 |
| `rate` | 1/년 | 예 | 대출의 금리, 또는 자기 돈이 벌어야 하는 수익률. 비용을 적힌 대로 쓰므로 물가를 뺀 값 |
| `years` | 년 |  | 대출의 만기. 가동한 해부터 같은 금액으로 갚는다. `loan`이면 필요 |
| `provider` | - |  | 빌려주는 주체, 또는 `outside`. `loan`이면 필요 |
| `note` | - |  | 출처 |

#### `RAGNAROK_SimGridAssets`

한 줄: 이미 있는 망의 한 덩어리. 선로 하나일 수도, 모형에 없는 배전망일 수도 있다. 키: `asset`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `asset` | - | 예 | `lines`나 `links`의 이름, 또는 새 이름 |
| `actor` | - | 예 | 소유한 주체 |
| `value` | 통화 | 예 | `value_year` 첫날에 아직 회수하지 않은 가치 |
| `value_year` | 년 | 예 | 그 가치의 해. 실행의 첫해보다 늦을 수 없다 |
| `life_years` | 년 | 예 | 그해부터 남은 회수 햇수 |
| `fixed_cost` | 통화/년 |  | 운영비. 비우면 선로의 `fom_cost` × 용량. `lines`나 `links`에 없는 이름이면 필요 |
| `source` | - |  | 출처 |

#### `RAGNAROK_SimDebtLimits`

한 줄: 한 주체가 질 수 있는 빚의 한도. 키: `actor`, `from_year`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `actor` | - | 예 | Any actor |
| `from_year` | 년 |  | 이해부터. 비우면 처음부터 |
| `debt_limit` | 통화 | 예 | Most of the `debt` account, the principal of the loans and what is still to be drawn on them. A plant or line that would exceed it is not begun, with the reason in a note |
| `source` | - |  | 출처 |

### 상태 (Ragnarok이 보관하고 차례마다 넘김)

#### `state_assets`

한 줄: 설비 하나의 지금 상태. 키: `asset`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `asset` | - | 예 | 발전기, 저장, 선로, 짓는 프로젝트 |
| `component` | - | 예 | PyPSA 표 이름 |
| `actor` | - | 예 | 소유자 |
| `status` | - | 예 | `waiting`(접속 대기), `building`, `running`, `mothballed`, `retired`. 결정했지만 자리가 없어 짓지 못하고 끝난 것도 `retired`이고, 그때는 `online_year`가 비고 `note`에 까닭이 있다 |
| `mw` | MW | 예 | 용량 |
| `decided_year` | 년 |  | 결정한 해 |
| `online_year` | 년 |  | 가동하는 해 |
| `retire_year` | 년 |  | 폐지하는 해. 짓지 못한 결정이면 끝난 해 |
| `project` | - |  | 이 설비를 지은 `RAGNAROK_SimProjects`의 프로젝트. 같은 프로젝트를 나눠 지으면 설비 이름이 다르다. 늘리고 있는 선로는 늘어나는 `lines`나 `links`의 이름. 준공하면 그 선로의 `mw`에 더하고 이 줄은 없앤다 |
| `note` | - |  | 합계 한도 때문에 기다리는 해와 까닭, 또는 짓지 못하고 끝난 까닭. `debt limit: ...`: its owner would owe more than it may, so it has not begun this year |

#### `state_accounts`

한 줄: 한 주체의 한 잔고. 키: `actor`, `account`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `actor` | - | 예 | 주체 |
| `account` | - | 예 | `cash`, `debt`, `guarantee` 등 |
| `value` | 통화 | 예 | 잔고 |
| `rate` | 0-1 |  | `debt` 계정의 금리. 빚이 있는데 비어 있으면 멈춘다 |

#### `state_loans`

한 줄: 대출 하나. 키: `loan`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `loan` | - | 예 | 이름 |
| `borrower` | - | 예 | 빌린 주체 |
| `lender` | - | 예 | 빌려준 주체 |
| `asset` | - |  | 사업 |
| `balance` | 통화 | 예 | 올해 첫날의 남은 원금. 그날 빌린 돈을 포함한다 |
| `rate` | 0-1 | 예 | 금리 |
| `end_year` | 년 | 예 | 마지막으로 갚는 해 |

#### `state_loan_payments`

한 줄: 한 대출의 한 해. 빌릴 때 만기까지 모두 정해지고 바뀌지 않는다. 키: `loan`, `year`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `loan` | - | 예 | 대출 |
| `year` | 년 | 예 | 해 |
| `drawn` | 통화 | 예 | 그해에 새로 빌린 돈. 건설 중에 원금에 더한 이자를 포함한다 |
| `interest` | 통화 | 예 | 그해의 이자 |
| `repaid` | 통화 | 예 | 그해에 갚은 원금 |
| `balance` | 통화 | 예 | 해가 끝난 때의 원금 |

#### `state_balances`

한 줄: 올해 의무나 한도의 남은 양. 키: `contract`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `contract` | - | 예 | 계약, 예산, 배출권의 이름 |
| `actor` | - | 예 | 의무가 있는 주체 |
| `left` | unit 열 | 예 | 남은 양 |
| `unit` | - | 예 | 단위 |
| `until` | - | 예 | 마감 |

#### `state_memory`

한 줄: 한 주체의 한 규칙이 기억하는 값 하나. 키: `actor`, `decision`, `name`, `item`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `actor` | - | 예 | 주체 |
| `decision` | - | 예 | 결정의 종류 |
| `name` | - | 예 | 기억의 이름 |
| `item` | - |  | 설비, 사업장 등. 하나뿐이면 비운다 |
| `value` | - | 예 | 값. Ragnarok은 뜻을 모르고 그대로 보관했다가 돌려준다 |

#### `state_operation`

한 줄: 하루가 끝난 때의 운전 상태 하나. 키: `asset`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `asset` | - | 예 | 발전기나 저장. `limit: <이름>`은 계획을 따르는 긴 기간 제한 |
| `on` | 0/1 |  | 켜져 있나 |
| `hours` | h |  | 그 상태로 있은 시간 |
| `mw` | MW |  | 마지막 출력 |
| `mwh` | MWh |  | 저장량 |
| `used` | 제한의 단위 |  | 그 제한에서 지금까지 쓴 양 |
| `until` | - |  | 제한의 기간이 끝나는 시각. 지나면 쓴 양은 0부터 다시 센다 |

#### `state_contract_periods`

한 줄: One settlement period of a ppa in the year that goes on, open or charged, and the energy carried over. 키: `contract`, `period`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `contract` | - | 예 | 계약 |
| `period` | - | 예 | 정산 기간: `2030-01` 또는 `2030` |
| `stated` | MWh | 예 | 모사한 시간만큼의 계약 물량 |
| `offered` | MWh | 예 | 계약으로 내놓은 전기 |
| `curtailed` | MWh | 예 | 공급한 것으로 보는, 계통 때문에 못 낸 전기 |
| `taken` | MWh | 예 | 구매자가 쓴 전기 |
| `untaken_value` | 통화 | 예 | 쓰지 않은 전기의 시장 판매 수입 |
| `short` | MWh | 예 | 시간마다 계약 물량에 모자란 전기 |
| `short_value` | 통화 | 예 | 그 전기의 시장 가격 |
| `credit` | MWh | 예 | 앞 기간에 돈을 냈지만 쓰지 않은 전기 |
| `charged` | - |  | `yes`: the period is over and its payments are booked; the row stays until the year is closed. Blank: it is still open |

#### `state_obligations`

한 줄: 올해 의무 하나의 한 주체가 지금까지 쌓은 양. 키: `obligation`, `actor`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `obligation` | - | 예 | 의무 |
| `actor` | - | 예 | 주체 |
| `year` | 년 | 예 | 해 |
| `mwh` | MWh | 예 | 비율을 곱할 양 |

#### `state_certificates`

한 줄: 한 주체가 가진 인증서. 키: `actor`, `plant`, `issued`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `actor` | - | 예 | 가진 주체 |
| `plant` | - | 예 | 발급받은 설비 |
| `issued` | 년 | 예 | 발급한 해 |
| `number` | 인증서 | 예 | 수량 |
| `ask_price` | 통화/인증서 |  | 팔려는 가장 낮은 가격 |
| `until` | 년 | 예 | 쓸 수 있는 마지막 해 |

#### `state_certificate_years`

한 줄: 한 해의 인증서 거래. 키: `year`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `year` | 년 | 예 | 해 |
| `price` | 통화/인증서 | 예 | 가격. 사려는 주체가 없으면 0 |
| `rule` | - | 예 | `stated`(적은 가격), `found`(의무와 공급이 만난 가격) |
| `obliged` | 인증서 | 예 | 의무량 |
| `own` | 인증서 | 예 | 가진 인증서로 채운 양 |
| `traded` | 인증서 | 예 | 사고판 양 |
| `short` | 인증서 | 예 | 모자라 과징금을 낸 양 |
| `left` | 인증서 | 예 | 다음 해로 넘긴 양 |

#### `state_awards`

한 줄: 정책의 적용 방식을 정했을 때, 지은 프로젝트 하나가 받은 정책. 이 조건은 끝까지 간다. 키: `project`, `actor`, `year`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `project` | - | 예 | 프로젝트 |
| `actor` | - | 예 | 주체 |
| `year` | 년 | 예 | 선정한 해. `state_assets.decided_year`와 같다 |
| `policy` | - | 예 | 정책 묶음 이름 |
| `combination` | - | 예 | 받은 정책을 ` + `로 이은 것. 강제 정책은 넣지 않는다. 없으면 `none` |
| `mw` | MW | 예 | 선정한 용량 |
| `paid_policy` | - |  | 입찰가로 값을 받는 정책. 비우면 모두 정책에 적은 값을 받는다 |
| `paid` | `paid_unit` |  | 그 정책에서 받는 값. 계약 가격, REC 가격 또는 MW당 지원금이고, 끝까지 간다 |
| `paid_unit` | - |  | 그 단위: `currency/MWh`, `currency/MW`, `currency/MW/year` |

#### `state_award_costs`

한 줄: 선정한 프로젝트에 한 정책이 한 해에 쓰는 돈. 선정할 때 어림한 값이고 뒤에 고치지 않는다. 키: `project`, `actor`, `decided_year`, `block`, `year`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `project` | - | 예 | 프로젝트 |
| `actor` | - | 예 | 주체 |
| `decided_year` | 년 | 예 | 선정한 해 |
| `block` | - | 예 | 정책 |
| `year` | 년 | 예 | 돈이 나가는 해 |
| `cost` | 통화 | 예 | 그해의 돈 |

#### `state_policy_left`

한 줄: 한 해를 마친 뒤 남은 한도. `carry_over`가 `yes`인 정책만. 키: `policy`, `block`, `limit`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `policy` | - | 예 | 정책 묶음 이름 |
| `block` | - | 예 | 정책 |
| `limit` | - | 예 | `cost`, `mw`, `mwh` |
| `year` | 년 | 예 | 이 해를 마쳤을 때 |
| `left` | limit의 단위 | 예 | 다음 해로 넘어가는 양 |

#### `state_carbon`

한 줄: what a plant emitted and bought this year so far. 키: `asset`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `asset` | - | 예 | plant |
| `actor` | - | 예 | its owner |
| `year` | year | 예 | year of the sums |
| `emissions_t` | t | 예 | emissions |
| `free_t` | t | 예 | free allowances that follow output or emissions; a yearly amount is counted at the end of the year |
| `bought_t` | t | 예 | allowances bought |
| `hours` | h | 예 | simulated hours, times the days that a day stands for |

#### `state_grid`

한 줄: 망에 넣은 투자 하나. `RAGNAROK_SimGridFinance`가 있을 때만 있다. 키: `investment`, `begun`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `investment` | - | 예 | 이름. 늘린 선로는 선로와 시작한 해 |
| `line` | - | 예 | 선로 |
| `actor` | - | 예 | 소유한 주체 |
| `status` | - | 예 | `standing`(있던 것), `added`(늘린 것), `held`(빚의 한도 때문에 시작하지 못한 것) |
| `mw` | MW |  | 더한 용량 |
| `begun` | 년 | 예 | 시작한 해. 있던 것은 가치의 해 |
| `online` | 년 |  | 가동하는 해 |
| `life_years` | 년 |  | 회수하는 햇수 |
| `cost` | 통화 | 예 | 투자비, 또는 남은 가치 |
| `grant` | 통화 |  | 공공이 보조한 금액 |
| `granter` | - |  | 보조한 주체 |
| `recovery` | 통화/년 |  | 회수하는 해마다의 금액 |
| `fixed_cost` | 통화/년 |  | 가동한 뒤의 운영비 |
| `note` | - |  | 시작하지 못한 까닭 |

#### `state_grid_years`

한 줄: 한 망 소유자의 한 해. 키: `year`, `actor`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `year` | 년 | 예 | 해 |
| `actor` | - | 예 | 망 소유자 |
| `recovery` | 통화 | 예 | 투자비의 회수 |
| `operation` | 통화 | 예 | 운영비 |
| `cost` | 통화 | 예 | 망의 비용. 둘의 합. 요금의 원가에 들어가는 값이다 |
| `invested` | 통화 | 예 | 그해에 짓는 데 쓴 돈 |
| `granted` | 통화 | 예 | 그 가운데 공공의 보조 |
| `drawn` | 통화 | 예 | 망의 대출로 받은 돈 |
| `interest` | 통화 | 예 | 그 이자 |
| `repaid` | 통화 | 예 | 갚은 원금 |
| `debt` | 통화 | 예 | 해가 끝난 때의 망 대출 |

#### `state_tariff_years`

한 줄: 요금 규칙이 있는 판매자의 한 해. 키: `year`, `seller`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `year` | 년 | 예 | 해 |
| `seller` | - | 예 | 판매자 |
| `cost` | 통화 |  | 원가와 이윤 |
| `grid` | 통화 |  | 그 가운데 망의 비용 |
| `due` | 통화 |  | 그해에 되돌릴 차례인 앞선 적자 |
| `income` | 통화 |  | 요금으로 받은 돈 |
| `deficit` | 통화 | 예 | 원가 + 되돌릴 적자 − 받은 돈. 흑자는 음수. 실행 전의 적자는 여는 상태로 적는다 |
| `next_due` | 통화 |  | 다음 해에 되돌릴 적자 |

#### `state_tariff_prices`

한 줄: 한 무리의 한 해 요금. 키: `year`, `seller`, `group`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `year` | 년 | 예 | 이 요금을 쓰는 해 |
| `seller` | - | 예 | 판매자 |
| `group` | - | 예 | 무리 |
| `stated` | 통화/MWh | 예 | 적은 요금의 평균 |
| `adder` | 통화/MWh | 예 | 적은 요금에 더하는 금액. 음수면 뺀다 |
| `capacity_price` | 통화/MW/년 | 예 | 해의 가장 높은 MW에 매기는 요금 |
| `level` | 통화/MWh | 예 | 둘을 합친 1 MWh의 평균 |
| `cost_level` | 통화/MWh | 예 | 원가를 모두 메울 요금 |

#### `state_refunds`

한 줄: 한 해의 수입에서 나온 환급 하나. 키: `year`, `refund`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `year` | 년 | 예 | 수입의 해 |
| `refund` | - | 예 | 환급 |
| `payer` | - | 예 | 돌려주는 주체 |
| `income` | 통화 | 예 | 그해의 수입 |
| `fund` | 통화 | 예 | 그 가운데 돌려줄 돈 |
| `rest_payer` | - |  | 모자란 돈을 내는 주체 |
| `rest` | 통화 | 예 | 그가 내는 돈 |
| `way` | - | 예 | 방식 |
| `pay` | - | 예 | 주는 때 |
| `by` | - | 예 | 무리를 가르는 기준 |
| `value` | - |  | 그 이름들 |
| `to_year` | 년 |  | 수입의 마지막 해 |
| `base` | - | 예 | 나누는 수: 고객, 사업장, MWh, 요금 |
| `rate` | - | 예 | 그 하나에 주는 금액. `mwh`면 통화/MWh, `bill`이면 요금에 대한 몫 |
| `paid` | 통화 | 예 | 지금까지 준 돈 |
| `note` | - |  | 덜 준 까닭 |

#### `state_refund_shares`

한 줄: 한 사업장의 환급. 키: `year`, `refund`, `site`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `year` | 년 | 예 | 수입의 해 |
| `refund` | - | 예 | 환급 |
| `site` | - | 예 | 사업장 |
| `actor` | - | 예 | 받는 주체 |
| `base` | - | 예 | 나누는 수 가운데 이 사업장의 것 |
| `amount` | 통화 | 예 | 금액 |
| `paid` | - | 예 | 주었는지 |

#### `state_year_money`

한 줄: 올해 지금까지 한 이유로 오간 돈. 요금 규칙이나 환급이 있을 때만. 키: `year`, `payer`, `receiver`, `reason`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `year` | 년 | 예 | 해 |
| `payer` | - | 예 | 낸 주체 |
| `receiver` | - | 예 | 받은 주체 |
| `reason` | - | 예 | 장부의 이유 |
| `amount` | 통화 | 예 | 금액 |

#### `state_year_use`

한 줄: 올해 지금까지 한 용도가 요금이나 시장에서 쓴 전기. 요금 규칙이나 환급이 있을 때만. 키: `year`, `seller`, `contract`, `demand`, `site`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `year` | 년 | 예 | 해 |
| `seller` | - | 예 | 판매자 |
| `contract` | - |  | 요금 계약. 비면 시장에서 바로 샀다 |
| `demand` | - | 예 | 수요 |
| `site` | - | 예 | 사업장 |
| `mwh` | MWh | 예 | 쓴 전기 |
| `bill` | 통화 | 예 | 전력량 요금 |
| `next_bill` | 통화 | 예 | 같은 전기를 다음 해의 적은 요금으로 샀을 때 |
| `peak_mw` | MW | 예 | 가장 높은 MW |

### Ragnarok이 묻는 표

#### `step`

한 줄: 이번에 정할 것 (한 줄). 키: `step`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `step` | - | 예 | 차례 번호. 답에 그대로 적는다 |
| `stage` | - | 예 | `LT`, `MT`, `ST` |
| `start` | - | 예 | 첫 시각 |
| `end` | - | 예 | 마지막 시각 |
| `run` | - | 예 | 실행 이름 |
| `policy` | - |  | 정책 묶음 |
| `seed` | - |  | 난수 시작값. 실행의 값과 차례 번호로 정해진다. 아무도 결정하지 않는 실행에서는 비어 있을 수 있다 |
| `weight` | 일 |  | 이 차례의 하루하루가 대신하는 날 수. 장부의 금액과 양에 곱한다. 비우면 1 |
| `stages` | - |  | 이 실행이 돌리는 단계(`LT, ST` 등). 네 단계를 모두 돌리면 비운다. 없는 단계의 값은 아무도 계산하지 않는다 |
| `optimised` | - |  | Those of them that are optimised (such as `LT, PASA`). No company decides in them. Blank when there is none |
| `look_to` | - |  | `end` 뒤로 더 내다보는 마지막 시각(LT는 날). 그 뒤의 결과는 남기지 않는다. 더 보지 않으면 비운다 |
| `like` | - |  | 날을 돌리지 않는 해의 끝에서, 그 해를 대신한 해. 그 날들의 지급은 이미 적혀 있다 |

#### `seen`

한 줄: 한 주체가 볼 수 있는 값 하나. 키: `actor`, `name`, `item`, `time`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `actor` | - | 예 | 보는 주체. `all`이면 공개 정보 |
| `name` | - | 예 | 값의 이름. 아래 목록 |
| `item` | - |  | 설비, 프로젝트, 모선, 수요 |
| `time` | - |  | 해, 달, 시각 |
| `value` | unit 열 | 예 | 값 |
| `unit` | - | 예 | 단위 |

### 팩이 답하는 표

#### `decisions`

한 줄: 결정 하나. 키: `step`, `actor`, `kind`, `subject`, `place`, `time`, `rank`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `step` | - | 예 | 물은 차례 번호 |
| `actor` | - | 예 | 결정한 주체 |
| `kind` | - | 예 | 결정의 종류. 아래 목록 |
| `subject` | - | 예 | 설비, 프로젝트, 수요, 계약 |
| `place` | - |  | 사업장이나 모선 |
| `time` | - |  | 시각, 달, 해 |
| `quantity` | unit 열 | 예 | 양 |
| `unit` | - | 예 | 단위 |
| `price` | 통화/MWh |  | 입찰 가격. `apply`에서는 `needs_bid`의 정책에 낸 입찰(낮은 것이 먼저)이고, 단위는 `policy_options.bid_unit`이다. 그 정책의 `pays`가 `own_bid`나 `last_bid`면 받으려는 값이다 |
| `reason` | - |  | 규칙에 적힌 이유 |
| `combination` | - |  | `apply`: 신청하는 정책 조합. `policy_options.combination`의 값 |
| `rank` | - |  | `apply`: 같은 프로젝트의 몇 번째 선택인가. 작은 수가 먼저다. 하나뿐이면 비운다 |
| `least_mw` | MW |  | `apply`: 받아들이는 가장 작은 용량. 비우면 줄어든 만큼도 받는다 |

### Ragnarok이 남기는 결과

#### `dispatch`

한 줄: 한 설비의 한 시각. 키: `asset`, `snapshot`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `asset` | - | 예 | 설비 |
| `snapshot` | - | 예 | 시각 |
| `market_mw` | MW |  | 제약 없이 정한 양. 제약 없는 급전을 따로 풀지 않은 결과(최적화한 ST)에는 없다 |
| `mw` | MW | 예 | 제약을 넣고 실제로 낸 양 |
| `available_mw` | MW | 예 | 낼 수 있던 양 |
| `cost` | 통화/MWh |  | 평가된 변동비. 탄소와 오염 비용을 넣고, 기동비와 무부하비는 뺀다 |
| `commitment_cost` | 통화 |  | 실제 급전의 기동비와 무부하비. 그 시각에 쓴 돈 |
| `offer_price` | 통화/MWh |  | 이 설비를 급전한 가격. `offer_rule`이 `offer`면 제시한 가격, `cost`면 평가된 변동비 |
| `offer_mw` | MW |  | 제시한 양. `offer` 결정이 없으면 낼 수 있던 양 |
| `refused_price_mw` | MW |  | 낼 수 있었지만 가격 순서에 밀려 못 판 양 |
| `refused_grid_mw` | MW |  | 가격은 맞았지만 송전 한계 때문에 못 낸 양 |
| `rule` | - |  | 실제 급전에서 이 설비를 켜 두거나 묶은 규칙. `RAGNAROK_SimMustRun`의 이름 |
| `carbon_cost` | currency/MWh |  | the part of `cost` that is carbon. Only for plants with a carbon instrument beside `carbon_price`; the ledger books that money by itself |
| `co2` | t/MWh |  | emissions of a MWh of output. Comes with `carbon_cost` |

#### `prices`

한 줄: 한 가격의 한 시각. 키: `name`, `place`, `snapshot`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `name` | - | 예 | `smp`, `zone`, `reserve`, `capacity` |
| `place` | - |  | 모선이나 지역. 전국 하나면 비운다 |
| `snapshot` | - | 예 | 시각 |
| `value` | 통화/MWh | 예 | 가격 |
| `set_by` | - |  | `smp`를 정한 설비. 부족으로 정해졌으면 `shortage` |

#### `shortage`

한 줄: 채우지 못한 것 하나의 한 시각. 모자란 시각만 적는다. 키: `what`, `name`, `snapshot`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `what` | - | 예 | `load`(공급하지 못한 수요), `reserve`(못 채운 예비력), `rule`(못 지킨 규칙) |
| `name` | - | 예 | 모선, 예비력 상품, 규칙 |
| `snapshot` | - | 예 | 시각 |
| `market` | unit 열 |  | 제약 없이 정할 때 모자란 양. 제약 없는 급전을 따로 풀지 않은 결과에는 없다 |
| `actual` | unit 열 | 예 | 제약을 넣고 모자란 양 |
| `unit` | - | 예 | `MW` 또는 `units` |
| `value` | 통화/MWh |  | 한 단위가 모자랄 때의 값 |

#### `pasa`

한 줄: 한 지역의 한 달. PASA가 본 달은 부족이 없어도 적는다. 키: `asked`, `time`, `item`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `asked` | - | 예 | 1: 모두의 결정 뒤. 2: 부족해서 시장운영자에게 다시 물은 뒤 |
| `time` | - | 예 | 달 (`2031-01`) |
| `item` | - |  | 지역. `pasa_region_column`이나 `pasa_regions`가 없으면 모선 |
| `value` | MW | 예 | 그 달에 가장 모자란 시각의 부족. 0이면 모자라지 않는다 |
| `mwh` | MWh |  | 그 달의 시각들을 더한 부족. 시각의 길이만 곱하고, 하루가 며칠을 대신하는지는 곱하지 않는다 |
| `snapshot` | - |  | 가장 모자란 시각 |
| `limits` | - |  | 그 시각에 한계까지 쓴 선로와 링크. 비어 있으면 전국이 모자란다 |

#### `ledger`

한 줄: 돈이 한 번 옮겨 간 것. 키: `time`, `payer`, `receiver`, `reason`, `subject`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `time` | - | 예 | 날짜나 해. ST 한 차례가 여러 날이면 첫 날짜, 날을 돌리지 않은 해의 지급은 달 |
| `payer` | - | 예 | 낸 주체 |
| `receiver` | - | 예 | 받은 주체 |
| `reason` | - | 예 | 이유 |
| `subject` | - |  | 설비, 수요, 계약, 대출 |
| `amount` | 통화 | 예 | 0 이상 |
| `quantity` | unit 열 |  | 근거가 된 양 |
| `unit` | - |  | 단위 |

#### `demand`

한 줄: 한 수요가 한 사업장에서 한 시각에 쓰기로 정해진 전력. 결정하지 않은 수요도 있다. 키: `demand`, `site`, `snapshot`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `demand` | - | 예 | 수요 |
| `site` | - | 예 | 쓰는 사업장 |
| `snapshot` | - | 예 | 시각 |
| `mw` | MW | 예 | 그곳에서 쓰는 전력. 모선의 부하는 그 모선 사업장의 합 |
| `base_mw` | MW | 예 | 움직이기 전에 그곳에서 쓰던 전력 |

#### `project_finance`

한 줄: 한 주체가 한 해에 결정하기 전에 본 한 프로젝트의 자금 계산. LT가 돌 때만 있다. 키: `time`, `project`, `actor`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `time` | 년 | 예 | 결정하는 해 |
| `project` | - | 예 | `RAGNAROK_SimProjects`의 프로젝트 |
| `actor` | - | 예 | 지을 수 있는 주체 |
| `start_year` | 년 | 예 | 올해 결정하면 가동하는 해 |
| `mw` | MW | 예 | 아직 지을 수 있는 용량 |
| `needed_price` | 통화/MWh |  | 필요한 가격. 비어 있으면 어떤 가격으로도 지을 수 없다(`note`) |
| `expected_price` | 통화/MWh |  | 기대하는 가격. 비어 있으면 알 수 있는 가격이 없다 |
| `wacc_after_tax` | 0-1 |  | 세후 WACC |
| `wacc_before_tax` | 0-1 |  | 세전 WACC |
| `debt_share` | 0-1 |  | 부채 비율 |
| `loan_rate` | 0-1 |  | 대출 금리 |
| `dscr` | - |  | 대출 기간에 가장 낮은 DSCR |
| `note` | - |  | 계산하지 못한 까닭 |

#### `fleet`

한 줄: 한 해의 LT 결정을 실행한 뒤의 설비 하나. LT가 돌 때만 있다. 키: `time`, `asset`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `time` | 년 | 예 | 해 |
| `asset` | - | 예 | 설비 |
| `component` | - | 예 | PyPSA 표 이름 |
| `actor` | - | 예 | 소유자 |
| `status` | - | 예 | `state_assets`의 상태 |
| `mw` | MW | 예 | 용량 |
| `project` | - |  | 지은 프로젝트 |
| `decided_year` | 년 |  | 결정한 해 |
| `online_year` | 년 |  | 가동하는 해 |
| `retire_year` | 년 |  | 폐지하는 해 |

#### `loans`

한 줄: 한 해의 LT 결정을 실행한 뒤의 대출 하나와 그해의 상환. LT가 돌 때만 있다. 키: `time`, `loan`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `time` | 년 | 예 | 해 |
| `loan` | - | 예 | 대출 |
| `borrower` | - | 예 | 빌린 주체 |
| `lender` | - | 예 | 빌려준 주체 |
| `asset` | - |  | 사업 |
| `rate` | 0-1 | 예 | 금리 |
| `end_year` | 년 | 예 | 마지막으로 갚는 해 |
| `balance` | 통화 | 예 | 올해 첫날의 남은 원금 |
| `drawn` | 통화 |  | 올해 새로 빌린 돈 |
| `interest` | 통화 |  | 올해 이자 |
| `repaid` | 통화 |  | 올해 갚은 원금 |

#### `policy_options`

한 줄: 한 주체가 한 프로젝트에서 고를 수 있는 정책 조합 하나와 그 금융. 주체에게 보인다. 키: `year`, `actor`, `project`, `combination`, `if_refused`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `year` | 년 | 예 | 결정하는 해 |
| `actor` | - | 예 | 지을 수 있는 주체 |
| `project` | - | 예 | 프로젝트 |
| `combination` | - | 예 | 정책을 ` + `로 이은 것. 강제 정책은 늘 함께 들어 있고 이름에는 없다. 없으면 `none` |
| `if_refused` | - |  | 이 자동 정책이 한도 때문에 떨어진 다음에만 고를 수 있다 |
| `available` | - | 예 | `yes`, `no` |
| `why` | - |  | 고를 수 없는 이유 |
| `mw` | MW | 예 | 평가한 용량. 아직 지을 수 있는 MW |
| `buildable_mw` | MW | 예 | 이 조합으로 지을 수 있는 MW. 자금 조건을 맞출 수 없으면 0. `seen`의 `buildable_mw`는 고르는 정책 없이 센 것이다 |
| `needed_price` | 통화/MWh |  | 필요단가. 준공일의 돈 |
| `expected_price` | 통화/MWh |  | 예상단가. 준공일의 돈 |
| `equity_profit` | 통화/MW |  | 예상단가에서 자기자본의 순현재가치. 준공일의 값 |
| `equity_profit_at_decision` | 통화/MW |  | `equity_profit`를 자기자본 요구수익률로 결정하는 해의 첫날까지 할인한 값. 건설 기간이 다른 사업을 이것으로 비교한다 |
| `invested` | 통화/MW |  | 지원금을 뺀 투자비와 접속비. 자기자본 요구수익률로 준공일까지 옮긴 값이라 `equity_profit`와 같은 날의 같은 돈이다 |
| `equity_invested` | 통화/MW |  | 그 가운데 자기자본. `invested` × (1 - `debt_share`) |
| `debt_share` | 0-1 |  | 부채 비율 |
| `loan_rate` | 0-1 |  | 대출 금리 |
| `tenor` | 년 |  | 시장 대출의 만기 |
| `dscr` | - |  | 가장 낮은 DSCR |
| `energy` | MWh/MW/년 |  | 팔 전력 |
| `needs_bid` | - |  | 입찰 가격이 필요한 정책. 여럿이면 쉼표로 나눈다 |
| `break_even_bid` | `bid_unit` |  | 손익분기 입찰가. 조합의 나머지는 적은 값 그대로일 때 자기자본이 요구수익률만 얻는 값. 어느 정책이든 낮은 입찰이 이긴다 |
| `bid_unit` | - |  | 입찰가의 단위. 돈을 주는 정책이면 그 값의 단위이고, 금리나 몫을 주는 정책이면 `통화/MWh`이다. 뒤의 것은 필요단가로 순서만 정한다 |
| `highest_bid` | `bid_unit` |  | 허용하는 가장 높은 입찰가. 비우면 없다 |
| `bid_why` | - |  | 손익분기 입찰가가 없는 이유 |
| `pays` | - |  | 입찰을 받는 정책이 선정된 사업에게 주는 값: `stated`(정책에 적은 값), `own_bid`(자기 입찰가), `last_bid`(마지막으로 선정된 입찰가. 자기 입찰가보다 적지 않다). 입찰이 없거나 입찰을 받는 정책이 둘 이상이면 비운다 |
| `break_even_profit` | 통화/MW |  | `break_even_bid`를 받을 때 결정하는 해의 자기자본의 이익. 0이고, 받을 수 있는 가장 낮은 값에서도 이익이 나면 그 이익이다. `own_bid`와 `last_bid`에만 있다 |
| `profit_per_bid_unit` | 통화/MW per `bid_unit` |  | `break_even_bid` 바로 위에서, 받는 값이 1 오를 때 늘어나는 결정하는 해의 자기자본의 이익. `own_bid`와 `last_bid`에만 있다 |
| `bid_profit_linear` | - |  | `yes`: `policy_bid_points`의 마지막 값까지 이 기울기 하나로 맞다. `no`: 세금이나 대출 때문에 기울기가 바뀌므로 `policy_bid_points`의 점 사이를 잇는다 |
| `lowest_price` | 통화/MWh |  | 계약을 찾아 맺는 정책(`ppa`)에서 파는 쪽의 최저 가격 |
| `highest_price` | 통화/MWh |  | 사는 쪽의 최고 가격 |
| `buyer` | - |  | `ppa`: 계약하는 소비 주체. 여럿이면 쉼표로 나눈다 |
| `contract_price` | 통화/MWh |  | `ppa`: 계약 가격. 계약이 여럿이면 전력량으로 평균한다 |
| `contract_mw` | MW |  | `ppa`: 계약이 가져가는 가장 큰 출력 |
| `contract_mwh` | MWh |  | `ppa`: 계약이 첫해에 가져가는 전력량 |
| `certificate_price` | 통화/인증서 |  | 결정에 쓴 의무(RPS) 인증서 가격: 정한 가격, 또는 지난 해에 찾은 마지막 가격. 아직 찾은 가격이 없으면 `certificate_price`. 인증서 수입이 없으면 비운다 |

#### `policy_bid_points`

한 줄: 한 조합이 어떤 값을 받을 때의 이익. `pays`가 `own_bid`나 `last_bid`인 조합에만 있고, 주체에게 보인다. 두 점 사이는 직선으로 잇는다. 키: `year`, `actor`, `project`, `combination`, `bid`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `year` | 년 | 예 | 결정하는 해 |
| `actor` | - | 예 | 지을 수 있는 주체 |
| `project` | - | 예 | 프로젝트 |
| `combination` | - | 예 | 정책을 ` + `로 이은 것. 강제 정책은 늘 함께 들어 있고 이름에는 없다. 없으면 `none` |
| `bid` | `bid_unit` | 예 | 받는 값. 첫 줄은 `break_even_bid`다. 마지막 줄은 `highest_bid`, 없으면 정책이 줄 수 있는 가장 큰 값, 그것도 없으면 정책에 적은 값과 손익분기 입찰가의 두 배 가운데 큰 것이다 |
| `equity_profit_at_decision` | 통화/MW |  | 그 값을 받을 때 결정하는 해의 자기자본의 이익. 비면 그 값으로는 금융이 되지 않는다 |
| `invested` | 통화/MW |  | 그 값을 받을 때의 `policy_options.invested`. 지원금이 크면 작아진다 |
| `equity_invested` | 통화/MW |  | 그 값을 받을 때의 `policy_options.equity_invested` |

#### `policy_requests`

한 줄: 한 프로젝트의 한 신청과 그 결과. 키: `year`, `actor`, `project`, `rank`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `year` | 년 | 예 | 신청한 해 |
| `actor` | - | 예 | 주체 |
| `project` | - | 예 | 프로젝트 |
| `rank` | - | 예 | 몇 번째 선택인가. 1이 가장 바란 것 |
| `combination` | - | 예 | 신청한 조합 |
| `mw` | MW | 예 | 신청한 용량 |
| `price` | 통화/MWh. 입찰가로 값을 주는 정책이면 그 값의 단위 |  | 입찰 가격 |
| `paid` | `paid_unit` |  | 입찰가로 값을 받는 정책에서 선정된 프로젝트가 받는 값. 비우면 정책에 적은 값이다 |
| `paid_unit` | - |  | 그 단위 |
| `outcome` | - | 예 | `selected`, `refused`, `not_used`(앞의 선택이 선정됨) |
| `given_mw` | MW | 예 | 선정된 용량 |
| `why` | - |  | 떨어지거나 줄어든 이유 |
| `buyer` | - |  | `ppa`: 계약하는 소비 주체. 여럿이면 쉼표로 나눈다 |
| `contract_price` | 통화/MWh |  | `ppa`: 계약 가격. 계약이 여럿이면 전력량으로 평균한다 |
| `contract_mw` | MW |  | `ppa`: 계약이 가져가는 가장 큰 출력 |
| `contract_mwh` | MWh |  | `ppa`: 계약이 첫해에 가져가는 전력량 |

#### `policy_years`

한 줄: 한 정책의 한 해 결과. 키: `year`, `block`

| 열 | 단위 | 필요 | 뜻 |
|---|---|---|---|
| `year` | 년 | 예 | 해 |
| `block` | - | 예 | 정책 |
| `applies` | - | 예 | 적용 방식 |
| `requests` | - | 예 | 신청한 프로젝트 수. 강제 정책이면 대상이 된 프로젝트 |
| `requested_mw` | MW | 예 | 신청한 용량 |
| `selected` | - | 예 | 선정한 프로젝트 수 |
| `selected_mw` | MW | 예 | 선정한 용량 |
| `cost` | 통화 |  | 그해에 센 비용. 비용을 알 수 없는 정책이면 비운다 |
| `counts` | - |  | `spending`, `commitment`. 정하지 않았으면 `spending`으로 적는다 |
| `mwh` | MWh | 예 | 새로 선정한 설비의 한 해 발전량 |
| `paid` | `paid_unit` |  | 그해 선정한 프로젝트가 입찰가로 받는 값의 평균(MW로 가중). 비우면 정책에 적은 값이다 |
| `paid_unit` | - |  | 그 단위 |
| `cost_limit` | 통화 |  | 넘어온 몫을 더한 한도 |
| `mw_limit` | MW |  | 넘어온 몫을 더한 한도 |
| `mwh_limit` | MWh |  | 넘어온 몫을 더한 한도 |
| `limited_by` | - |  | 신청을 막거나 줄인 한도. 비용이면 그 해도 적는다. 비우면 막은 것이 없다 |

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
| Capacity limits with the room used and left in each year, and rows that are wrong | Limits on new capacity | `get_capacity_limits` |
| State or remove a total limit or a yearly building limit of a bus, region or carrier | Limits on new capacity | `set_capacity_limit` |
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

`backend/tests/test_market_exchange_example.py` checks that every row of the example follows the tables of section 3, solves the dispatch and the prices with PyPSA and compares them with these answers. All five strands are tested with this example.

Not in the example: storage, unit commitment, fuel contracts, loans, policies, sold reductions, new sites. Each strand adds its own. `backend/tests/test_market_together.py` has policies, a PPA, an RPS, a carbon floor, grid finance, a tariff that follows cost and a refund in one run.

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

**Connecting the pack.** If `actors` in the settings is `mago`, the clock calls `mago_ragnarok.step.decide(tables, step)` (`backend/app/market/market_clock/pack.py`). It is loaded when a step first needs it; if the pack or mago is missing or too old, this is said and the run stops. For ST only the `snapshots` of the day and the name and bus of the `generators` are handed over in addition. The check before a run uses `market_rules` of the pack to show the missing values of each rule by table, row and column. On a day without prices of an earlier day the demand rules are not asked. To have the first day asked too, state the `price` of an earlier day by snapshot in `RAGNAROK_Sim_seen`. Actors that may build the same project need a different `order` in `RAGNAROK_SimRules`. Otherwise the run stops at the step in which they exceed `max_mw` together.

**The offers of a day as a game.** `backend/app/market/market_game` calls `mago_ragnarok.game.offers_game` of the pack. The pack gives a set of markups, one for each company, in `to_value` and the decisions of that set in `decisions`; Ragnarok dispatches and settles the day, writes what each company earned in the day (money received less money paid) in `payoff`, and calls again. This is repeated until the answer is `done`. The tables handed over are those that `decide` gets for that day. The state before the day comes from a stored run or from the opening state of the project. The run and the project are not changed. The result holds only for the markups in the lists and for that day. Equations, number of dispatches, equal offers: [ALGORITHM.md](ALGORITHM.md#the-offers-of-a-day-as-a-game-market-simulation).

Every strand is one function of the form `run(tables, step) -> tables`. It returns only its own tables (`WRITES` in `backend/app/market/exchange/__init__.py`). Two parts that the clock calls differ: PASA returns the rows of `pasa`, and the price outlook is also given the years it is asked for.
`seen` is put together by a, and c adds the rows about projects and limits. No other table is written by two strands. In a year with LT, c is called before the decisions to get `seen`, after them to carry out `build` and `retire`, and once more to begin the lines when their owners have answered (`expand_line`). The second call is repeated when the limits of policies are allocated again or the market operator is asked again; a decision that is given twice is built once. Interest and repayment of loans are in `state_loan_payments` for each year, so d copies them as they are. First values of a state that the user states go into the sheet `RAGNAROK_Sim_<state table>`, such as `RAGNAROK_Sim_state_accounts`. If the opening state of the plants is not stated, it is made from the owner columns of the PyPSA tables. To run with decisions written by hand, put them in `RAGNAROK_Sim_decisions` and set `actors` in the settings to `table`. `state_assets` is written by c; a stores it and hands it on, and only adds back the row of a plant that ended because no total limit left it room.

