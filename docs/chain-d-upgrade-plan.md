# Upgrade plan for d (multi-year)

Written: 2026-12-17. Kept by: the Ragnarok Central session. Status: U1–U8 all done.
Design: block d in section 5.2 of [optimisation-chain.md](optimisation-chain.md). Current state: [STATUS.md](STATUS.md).

## 1. d today

- LT solves the whole horizon at once with a coarse time step.
- For each period, a single-year model with only the assets of that period is made, and PASA, MT and ST run on it in turn.
- Splitting limits: a limit attached to a period is divided by `years`. A whole-horizon `<=` limit gives each period what LT used, and the rest is split in proportion to the years. `>=` and `==` are split only in proportion to what LT used.
- Total = Σ period weight × (investment cost + yearly cost).
- Code: `backend/market/structure/stages/chain/periods.py`, `backend/market/structure/stages/chain/pathway.py`, `runner.py`, `report.py`. Test: `test_chain_periods.py`.

## 2. Upgrade items

The order is: measure first, then unblock what is blocked, and new features last. One item is one sub-session.

| # | Item | Now | What to change | How to check | Needed first |
|---|---|---|---|---|---|
| U1 (done) | Check on model S with 2 periods | Done (results below) | Make model S with 2 periods and compare the chain with the answer of the whole pathway solved hourly in one go. Take the gap and the limit use by period as the baseline | Add a 2-period check to `test_chain_model_s.py` | None |
| U2 (done) | Check the result screens by period | Done ([STATUS.md](STATUS.md) section 3) | Run the chain on a small 2-period model and check on screen the table by period, the capacity columns by period, the period buttons and the History group | Screens and MCP `get_chain_run` | The model of U1 |
| U3 (done) | Accept the inputs that are refused | The run is refused if there is a `RAGNAROK_PeriodBudgets` sheet, a carrier output upper or lower limit sheet, or a custom constraint | What fits inside one period is passed unchanged to that period's single-year model. What spans several periods is split by the same rule as whole-horizon limits (LT use). Only custom constraints that cannot be split are still refused, with the reason shown | A 2-period test for each kind: the parts add up to the whole | U1 |
| U4 (done) | Multi-year reliability target | `adequacyLoop` is refused | PASA measures the LOLE of each period, and LT is solved again with a firm capacity requirement by period. It ends when every period is within the target | 2-period model S: LOLE by period within the target after the loop | U1. **Done**: each period that misses the target has its own firm capacity requirement and credits. LOLE of the 2-period model S 162.8 / 81.0 → 2.71 / 2.83 h/year |
| U5 (done) | Periods side by side in the Queue | Solved in turn inside one job | One job per period after LT. Follows the Queue's parallel run setting. The chain result is joined when all period jobs have finished | Same result as solving in turn. Progress by period shown in the Queue | None |
| U6 (done) | Handover between periods | Periods are independent. Storage starts each period at a set level. What is left of a limit does not carry over to the next period | Switched on by a setting: what an earlier period did not use of a whole-horizon limit is added to later periods. The end storage level is passed on as the start level of the next period (meaningful only when the periods are consecutive years) | 2-period test: the amount passed on is right. When off, same result as now | U1. If switched on with U5, the periods must be solved in turn |
| U7 (done) | The project's own plans | Left out in a pathway run | A plan can state its period, and is passed to that period's single-year model | Test of plans by period | None. **Done**: the `period` column of `RAGNAROK_ChainPaths`, and `period` on the screen and in MCP `set_chain_path`. Plans without a period are left out and noted in the run notes |
| U8 (done) | Pathway without LT | The LT stage is required | Without LT, whole-horizon limits are split only in proportion to the years. Capacities are the values written in the model | 2-period test with fixed capacities | None |

U6 works: chain settings `carryLimits` and `carryStorage` (both off at first). What is left of a limit is added to the later periods, split by years, and the end storage level becomes the start level of the next period.
If either is on, the periods are solved in turn whatever the parallel setting, and it stops at a period that fails. The MT and ST of one year do not know the next year, so storage can end the year empty.

U8 works: `pathway.by_years` splits the limits by period in proportion to the years without LT, and capacities are the values written in the model. The test is `test_chain_periods.py`.
If there are extendable assets, the run is refused with advice to use a chain that has LT.

U3 works: LT and every year keep to the period budgets, the carrier output upper and lower limits and the sum-type custom constraints, and what spans several periods is split by LT use (`market/policy/limits/investment_periods.py`).
Only ratio-type custom constraints (CO2 intensity, share, utilisation) are refused, by name, when there are two or more periods. The test is `test_chain_periods.py`.

**U1 results (2026-12-17).** The 2-period model S (30 days per period, `pathway_s`) was compared with the hourly solve of the whole. The real gap is 0.019 % with an LT step of 1 hour, 0.316 % with 4 hours and 0.501 % with 6 hours, and does not exceed the reported gap (0.019, 0.967, 1.397 %).
The share of the CO2 limit by period equals the use in the whole solve within 0.5 %, and the sum equals the whole limit. Every period is within its share, and load shedding is 0.
The longer the LT step, the fewer batteries are built (128 MW falls to 88 MW at 4 hours, and to 64 MW at 6 hours including the 2040 part). No defect of d was found. The table is in the d note of [optimisation-chain.md](optimisation-chain.md).

## 3. Recommended order

1. U1, U2: first confirm in numbers how right today's d is. The order below may change with the results.
2. U3: if a real model uses these sheets, d cannot run at all, so this is the first thing blocked.
3. U4: makes the chain's reliability target usable for multi-year too. The largest job.
4. U5: solve time. **Done (2026-12-17)**: the Queue keeps one job, and after LT one process is started per period. The number that run at once follows the Queue's parallel run setting and the free slots.
   The result is the same as solving in turn, and the Queue shows progress by period. A period that fails is named, and the rest are solved to the end.
5. U6, U7, U8: when needed.

## 4. Decided and left open

- U3: ratio-type custom constraints are still refused.
- U4: every period uses the same `loleTarget`. Values by period were left out because chain settings accept only numbers and choices. A separate job if needed.
- U6: off by default. When on, it takes priority over U5 and the periods are solved in turn. Shares of period budgets and custom constraints that span several periods are not passed on.

## 5. Out of scope

- Solving each year inside a period separately (one period = one representative year stays).
- Faster ST (heuristics), solver upgrades: taken out of the plan (2026-12-17).
