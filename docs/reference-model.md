# The reference model for bug tests

One model, made once, in [`backend/tests/_base_model.py`](../backend/tests/_base_model.py). A test for a bug is this model plus one change; its expected value is an
answer below plus a difference that can be stated in one line. That file is the only definition; this page explains it. The numbers are chosen to show bugs and say nothing
about a real system.

## What is in it

One bus `grid`, one load `town`, three generators, four snapshots.

| Generator | Size (MW) | Cost (currency/MWh) | Efficiency | CO2 of the fuel (t/MWh) | CO2 of the output (t/MWh) | Owner |
|---|---|---|---|---|---|---|
| `coal` | 100 | 10 | 0.4 | 0.3 | 0.3 / 0.4 = 0.75 | North |
| `gas` | 60 | 20 | 0.5 | 0.2 | 0.2 / 0.5 = 0.4 | South |
| `oil` | 40 | 50 | 0.25 | 0.15 | 0.15 / 0.25 = 0.6 | South |

| Snapshot (2030-06-01) | 00:00 | 02:00 | 04:00 | 06:00 |
|---|---|---|---|---|
| Load (MW) | 90 | 130 | 170 | 110 |
| Weight (h) | 2 | 2 | 2 | 2 |

## Which bug each number cannot hide

| Choice | A bug that would show |
|---|---|
| Weight of 2 h | energy or cost without the weight, or with the weight twice |
| 8 h, so 8 / 8760 of a year | a yearly cost or limit used as if the run were a year |
| Sizes 100, 60, 40 and costs 10, 20, 50 | two units mixed up, or a value of one unit used for all |
| Efficiencies 0.4, 0.5, 0.25 | a fuel price or an emission per MWh of fuel used per MWh of output |
| Order by CO2 is gas, oil, coal; order by cost is coal, gas, oil | a carbon price that is not in the order, or is there twice |
| Load 90 is below the size of coal, 130 and 110 need gas, 170 needs oil | a price that is not the cost of the last unit; each unit is the last one at some snapshot |
| Load is not in rising order | results sorted by load or by time in the wrong place |
| North owns one unit, South two | sums by owner that count units and not values |
| 200 MW for a peak of 170 MW | 30 MW are left, so losing gas or oil is short by a known amount (30 or 10 MW) and losing coal by 70 MW |

## Answers

The cheapest unit runs first at every snapshot.

| | 00:00 | 02:00 | 04:00 | 06:00 | Energy (MWh) | Hand formula |
|---|---|---|---|---|---|---|
| coal (MW) | 90 | 100 | 100 | 100 | 780 | 2 * (90 + 100 + 100 + 100) |
| gas (MW) | 0 | 30 | 60 | 10 | 200 | 2 * (0 + 30 + 60 + 10) |
| oil (MW) | 0 | 0 | 10 | 0 | 20 | 2 * 10 |
| price (currency/MWh) | 10 | 20 | 50 | 20 | | cost of the last unit that runs |

| Answer | Value | Hand formula |
|---|---|---|
| Energy | 1,000 MWh | 2 * (90 + 130 + 170 + 110) = 780 + 200 + 20 |
| Cost | 12,800 | 780 * 10 + 200 * 20 + 20 * 50 |
| CO2 | 677 t | 780 * 0.75 + 200 * 0.4 + 20 * 0.6 = 585 + 80 + 12 |
| Paid by the load | 28,400 | 2 * (90 * 10 + 130 * 20 + 170 * 50 + 110 * 20) |
| Received by North | 19,800 | 2 * (90 * 10 + 100 * 20 + 100 * 50 + 100 * 20) |
| Received by South | 8,600 | 2 * (30 * 20 + 60 * 50 + 10 * 20) + 2 * 10 * 50 |

## How a test uses it

| Name | Use |
|---|---|
| `SHEETS` | the workbook sheets of the model; `changed` gives a copy with one thing changed |
| `changed("generators", "gas", p_nom=70)` | the sheets with one row changed, or added when the name is new |
| `load_once(part)` | puts the model in the app under test: once in a test run |
| `copy(part, "base", "label")` | a new session with the stored project of another one; nothing is uploaded again |
| `dispatch(units(gas=(60, 27)))` | the hand answer after one change: MW of each unit at each snapshot, and the cost |
| `ENERGY`, `PRICE`, `TOTAL`, `TONNES` | the answers above |

The function check starts from this model too: `NEIGHBOUR` in `backend/tests/_function_inputs.py` adds a second bus with two lines, wind and a battery, and `market_sheets` the
companies of a market, each once and on a copy.

A second or third bus, a storage unit or a second year is a change of this model in the case that needs it, not another model.
