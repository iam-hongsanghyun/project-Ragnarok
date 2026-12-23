# Ragnarok과 전력 팩이 주고받는 표

[시장 시뮬레이션 구상](market-simulation-concept.md)의 0가 단계. 표의 정의는 [tables.json](../backend/app/market/exchange/tables.json)이 원본이고, 아래 표는 `scripts/gen_market_exchange_doc.py`가 거기서 만든다. 표를 직접 고치지 않고 고르는 방법은 [3가](#3가-규칙을-고르는-곳)에 있다. 예시는 [two_regions.json](market-exchange/two_regions.json)이다. 시계(`market_clock`)와 장부(`market_ledger`)가 이 표로 움직인다. 식은 [ALGORITHM.md](ALGORITHM.md#market-clock)에 있다.

## 1. 원칙

- **숫자는 Ragnarok에만 있다.** 팩은 표를 mago의 형식으로 옮기고 답을 표로 되돌린다. mago는 전력도 이 표도 모른다.
- **한 번 부르는 것이 한 차례다.** 팩은 아무것도 기억하지 않는다. 같은 표를 넣으면 같은 답이 나온다.
- **주체는 자기가 볼 수 있는 것만 본다.** `seen`에 없는 값은 규칙에 쓸 수 없다. 남의 비용이나 내일의 실제 수요가 새지 않게 하는 곳이다.
- **비어 있으면 지어내지 않는다.** 규칙에 필요한 값이 없으면 멈추고 어느 표의 어느 줄인지 말한다.
- **주체의 유형, 규칙, 정책 수단은 표의 값이다.** 새 유형을 더할 때 표의 모양은 바뀌지 않는다.
- PyPSA의 표(`generators`, `buses`, `lines` 등)와 이미 있는 표(`RAGNAROK_FuelContracts` 등)는 그대로 쓴다. 같은 값을 두 곳에 적지 않는다.

## 2. 오가는 순서

> LT(매년) → PASA → MT(매월) → PASA → ST(매일: 하루 전 시장, 필요하면 당일 조정, 정산)

| 차례 | 묻는 때 | `decisions`의 `kind` | Ragnarok이 답을 받아 하는 일 |
|---|---|---|---|
| LT | 해마다 한 번 | `build`, `apply`, `retire`, `annual_demand`, `open_site`, `close_site`, `sign`, `expand_line` | `state_assets`를 고치고, 준공을 처리하고, PASA로 확인 |
| MT | 달마다 한 번 | `outage`, `monthly_demand`, `monthly_fuel` | 정비를 넣고 PASA로 다시 확인 |
| ST | 날마다 한 번 | `demand`, `offer`, `sell_reduction` | 모선별로 합쳐 PyPSA로 급전, 가격과 정산 계산, 상태 저장 |

PASA가 부족하다고 하면 어떻게 할지(폐지 연기, 정비 이동, 용량 확보)는 시장운영자의 결정이다. 같은 차례를 시장운영자에게만 한 번 더 묻는다. 이때 `decisions`에는 그달의 정비가 설비의 PASA 지역(`place`)과 함께 들어가고, 앞에서 이달로 미룬 정비도 다시 보인다. 파워팩의 `postpone_largest_outages`는 부족한 지역의 큰 정비부터 부족분을 덮을 만큼 다음 달로 미룬다. 반복해서 균형을 찾지는 않는다. 시장운영자는 `RAGNAROK_SimMarket`의 `operator`가 정하고, 두 번째 물음에는 모두의 이번 `decisions`도 함께 받는다. 이때는 다른 주체의 설비에 대해서도 `retire`와 `outage`를 정할 수 있다.

PASA(`backend/app/market/market_pasa`)는 그해나 그달의 모든 시각에 지역마다 수요를 채울 수 있는지 본다. 도는 설비의 크기와 이용 가능한 몫, 그달까지 정해진 정비, 저장된 전력량, 지역 사이의 송전 한계를 센다. 아직 준공하지 않았거나 폐지한 설비는 세지 않는다. 무작위 고장, 출력 변화 속도, 최소 출력, `RAGNAROK_SimMustRun`, 연료의 양, 옮기거나 줄일 수 있는 수요도 세지 않는다. 결과는 지역과 달마다 `pasa` 표에 남고, 부족은 그 차례의 알림에 지역, MW, 달, 가장 모자란 시각으로 적힌다. 시장운영자가 없거나 아무것도 바꾸지 않으면 실행은 계속된다. 그달의 하루는 `shortage_value`로 부족을 풀고, 그 값이 없으면 PASA가 찾은 부족을 함께 적고 멈춘다. 식은 [ALGORITHM.md](ALGORITHM.md#market-pasa)에 있다.

연료 모선에서 전력 모선으로 가는 `links`는 설비로 정산한다. `bus1`의 가격으로 받고, 비용은 연료까지 든 `dispatch.cost`를 쓴다. `owner`가 있어야 한다. 그 크기와 정비의 MW는 PyPSA처럼 들어가는 쪽(`bus0`)이다. 이런 설비의 `cost`는 `seen`에 없다. 연료만 공급하는 발전기는 `owner`가 없어도 된다.

시계가 부르는 순서는 이렇다.

1. **LT**: 금융(`decisions` 없이: 그해로 넘어온 대출, 준공, 필요단가) → 정책 조합 계산(`policy_options`, `policy_bid_points`) → 주체 → 신청 배정 → 금융(`decisions`와 함께: 건설과 폐지) → PASA
2. **MT**: 주체 → PASA
3. **ST**: 주체 → 급전 → 장부
4. **한 해의 끝**: 장부를 그해의 LT `step`으로 한 번 더 부른다. 고정비, 건설비, 대출, 차입 이자를 적는다.

지난해에 ST가 없었으면 LT의 첫 금융 앞에 **가격 전망**(`backend/app/market/market_price_outlook`)이 그 자리를 채운다. `outlook(tables, step)`은 `RAGNAROK_SimOutlookDays`의 날들을 준공할 해의 설비와 비용으로 급전해, 지난해의 날들과 같은 모양의 `prices`, `dispatch`, `step`을 준다. 모든 설비가 변동비로 입찰하고, 가격은 `RAGNAROK_SimMarket`의 규칙이 정한다. 날을 적지 않으면 무엇이 빠졌는지 말하고 멈춘다. 식과 한계: [ALGORITHM.md](ALGORITHM.md#price-outlook-without-a-daily-market).

금융은 지난해들의 `prices`와 `dispatch`를 받고, 그 날들의 `weight`는 `step`의 지난 ST 줄에 있다. 급전은 그해의 정비(`outage`)와 월간 연료 결정도 `decisions`로 받는데, 이 줄의 `step`은 결정한 때의 번호다. 결정이 없는 것과 수량 0은 다르다: 줄이 없으면 하던 대로이고, `demand` 0은 쓰지 않는다는 결정이다.

**단계 켜고 끄기.** 프로젝트 설정 `stages`가 LT, PASA, MT, ST마다 `off`(끔), `optimise`(최적화), `simulate`(시뮬레이션) 가운데 하나를 정한다. 어떤 조합이든 되고, 적지 않은 단계는 시뮬레이션한다. No company decides in an optimised stage: it takes the answer of least cost for the whole system, so `seed`, `actors` and company rules are not asked for. An optimised LT is solved with the settings of `RAGNAROK_SimBaseline`, and `ltPlan` says whether every year is solved anew (`yearly`) or all years at once (`whole`). An optimised PASA places the maintenance of units with `maintainable` on, every year. The days follow the plan of an optimised MT. An optimised ST is solved with the grid and without offers, and settled at its prices. 꺼진 단계는 결과를 남기지 않고, 뒤 단계는 모델에 적힌 것을 쓴다.

- **LT가 꺼지면** 해마다 금융만 `decisions` 없이 부른다. 짓고 있던 설비의 준공, 적어 둔 폐지, 대출 상환이 제 날짜에 처리된다. 주체에게는 묻지 않는다.
- **MT가 꺼지면** 정비는 `RAGNAROK_MaintenanceSchedule`의 날짜대로다.
- **PASA만 켜지거나 ST와만 켜지면** 해마다 한 번, 그해의 모든 시각을 모델에 적힌 설비와 정비로 본다. 부족해도 아무에게도 묻지 않는다.
- **ST가 꺼지면** 가격, 급전, 회사의 수입이 없다. LT가 켜져 있으면 한 해의 끝에 고정비, 건설비, 대출만 적는다. 계좌 잔액은 적어 둔 그대로다.

넷 다 돌지 않는 실행의 `step`에는 `stages` 열(예: `LT, ST`)이 있다. 꺼진 단계의 규칙은 `RAGNAROK_SimRules`에서 `active`가 꺼진 채로 넘어가서 줄 번호가 바뀌지 않는다.

**도는 순서와 간격.** 설정 `order`가 `loop`면 LT, PASA, MT, ST를 한 바퀴 돌고 다음 LT가 그 결과를 본다. 적지 않아도 이것이다. `once`면 LT가 모든 해를 먼저 정하고, 그다음 해마다 MT와 ST가 그 결정으로 돈다. 이때 LT는 ST의 결과를 보지 못하고 적어 둔 값과 `outlook`을 쓴다.

설정 `timing`은 단계마다 세 가지를 정한다. 적지 않으면 LT 1년, MT 1개월, ST 1일이다.

- `every`: 얼마나 자주 정하나. LT는 년, MT는 월, ST는 일. PASA는 LT나 MT를 따르고, 둘 다 꺼져 있을 때만 제 간격(월)을 쓴다. `step`의 `start`와 `end`가 그만큼 길다. MT 한 차례가 여러 달이면 월 결정마다 `time`에 달을 적는다.
- `ahead`: 그 뒤로 얼마나 더 보나. `step`의 `look_to`로 넘긴다. ST는 급전이 그 날들까지 함께 풀고 제 날만 남긴다. MT는 PASA가 그 달들까지 본다. LT는 금융, `outlook`, 주체에게 넘기기만 하고, 아직 읽는 규칙이 없다.
- `hours`: 시간 간격. 모든 시계열을 시간으로 가중한 평균으로 바꿔 넘긴다. 에너지는 그대로이고 최대값은 낮아진다. 모델의 시각보다 잘게는 안 된다.

LT가 몇 해마다 정할 때 설정 `years`로 그 사이에 돌릴 해를 고를 수 있다. 돌리지 않는 해에도 `step`은 LT 한 줄과 한 해의 끝이 있고, 끝의 줄에 `like`(대신한 해)가 적힌다. 준공, 폐지, 대출, 고정비, 건설비는 그 해의 날짜대로 적고, 날의 지급은 대신한 해의 것을 달마다 한 줄로 적는다. What goes on from year to year is worked out for the year itself, from the quantities of the year that stands for it: the settlement periods of a ppa with the credit it begins with, and the obligations and certificates with its own share, penalty and certificates left over. 자세한 셈은 [ALGORITHM.md](ALGORITHM.md#market-clock)에 있다.

**LT가 보는 지난 가격.** ST가 계산한 해는 그 결과를, 없으면 `RAGNAROK_SimOutlookValues`를 본다. 프로젝트가 돌아볼 해 가운데 하나라도 둘 다 없으면, 그 프로젝트는 지난 해 대신 준공할 해의 가격 전망을 쓴다. 전망은 `RAGNAROK_SimOutlookDays`의 날을 비용으로 급전한 값이고, 그 해의 `prices`, `dispatch`, `step`으로 넘어간다. 그래서 `loop`이면 첫해는 전망, 다음 해부터는 계산한 날을 쓴다. 날도 적혀 있지 않으면, ST가 도는 실행은 시작 전에 두 표를 함께 알려 주고 멈춘다. ST가 꺼져 있으면 WACC와 필요단가만 나오고 `expected_price`는 `seen`에 없다. 그 가격을 읽는 `build` 규칙은 그 프로젝트를 선택지에서 뺀다(`buildable_mw` 0으로 넘긴다).

**하루(ST) 한 차례**

1. Ragnarok이 `step`, 상태, `seen`을 넘긴다. `seen`에는 어제까지의 가격, 자기 손익, 내일 예측이 들어 있다.
2. 팩이 `decisions`와 바뀐 `state_memory`를 돌려준다.
3. Ragnarok이 답을 검사한다(4절). 수요를 모선별로 더한다. 회사와 용도는 PyPSA로 넘어가지 않는다.
4. PyPSA가 급전을 푼다. 제도가 `uniform`이면 송전 한계를 뺀 것과 넣은 것을 각각 푼다.
5. Ragnarok이 `RAGNAROK_SimMarket`의 규칙으로 가격을 정하고 `ledger`를 쓴다.
6. 상태를 저장하고 다음 날로 간다.

**망의 돈, 원가를 따르는 요금, 환급** (넣은 표가 있을 때만)

한 해의 끝에 하는 일의 차례는 이렇다: 그해의 장부를 모두 적는다 → 망의 한 해 비용과 `grid_fee` → 가장 높은 MW에 매기는 요금(`tariff_capacity`) → 환급 → 다음 해의 요금.

- **Lines.** Each year, after every company has decided, the owners of the lines answer (`line_rule`): `plan` begins the lines of `RAGNAROK_SimLinePlan` in time for their year, `optimise` widens the lines that lower the cost of wider lines and dispatch together, with the plan as the least. An optimised LT decides the lines itself. What somebody decided by `expand_line` is part of the plan. Cost, loans, yearly cost and tariff follow from the lines that are begun.
- **Money for the grid.** On when `RAGNAROK_SimGridFinance` has rows. The public part comes from the policy set (`grid_grant_*`, `grid_loan_*`) and goes first; the sources of the owner share the rest. The cost of a connection belongs to the project and is not in it.
- **Debt limit** (`RAGNAROK_SimDebtLimits`). The same for every actor. A plant or line with which its owner would owe more is not begun, a note says why, and it is due again the next year.
- **요금.** 첫해는 넣은 요금 그대로이다. y년의 비용이 y+1년의 요금을 정하고, 소비자는 y+1년이 시작할 때 그 요금을 보고 결정하며, 그해에 쓴 양이 다시 y+2년의 요금을 정한다. 한 해 안에서 되풀이해 풀지 않는다. 요금이 올라 소비자가 떠나면 같은 비용을 더 적은 MWh가 나누므로 한 해 뒤에 요금이 더 오를 수 있다. `follow`를 작게 하거나 `most_change`를 정하면 이 움직임이 느려지고, 그동안의 적자는 판매자의 현금이나 빚으로 남는다.
- **환급.** MWh마다 주는 환급과, 같은 해 연말에 요금에 견주어 주는 환급은 한 MWh를 더 살 때의 값을 낮춘다(`refund_per_mwh`). 고객이나 사업장마다 주는 것과 다음 해에 요금에 견주어 주는 것은 낮추지 않는다(`refund_lump`). PPA로 받은 MWh는 MWh마다 주는 환급을 받지 않는다. 같은 수입을 두 환급이 두 번 나누지 않는다.

식은 [ALGORITHM.md](ALGORITHM.md#grid-finance-tariffs-that-follow-cost-and-refunds-market-simulation)에 있다.

매일 넘기는 것은 그 차례에 필요한 표뿐이다. 시간별 자료 전체는 실행을 시작할 때 한 번만 넘긴다.

### `seen`의 이름

| 이름 | `item` | 볼 수 있는 주체 |
|---|---|---|
| `price` | 모선. 전국 하나면 비운다 | `all` |
| `load_forecast`, `availability_forecast` | 모선, 발전기 | `all` |
| `margin` | 설비 | 소유자. 단위 통화/MWh 또는 통화/MW/년 |
| `output`, `constrained_mwh` | 설비 | 소유자 |
| `needed_price` | 프로젝트. `time`은 준공할 해 | 그 프로젝트를 지을 수 있는 주체 |
| `expected_price` | 프로젝트. 준공할 해의 값. 계약이 있으면 계약 가격과 시장 가격을 합친 하나의 단가 | 그 프로젝트를 지을 수 있는 주체 |
| `buildable_mw` | 프로젝트. 아직 지을 수 있는 MW. `max_mw`에서 남은 것과, 준공할 해부터 합계 한도가 남기는 것 가운데 작은 쪽. 팔 전력이 없거나 어떤 가격으로도 자금 조건을 맞출 수 없으면 0 | 그 프로젝트를 지을 수 있는 주체 |
| `room_mw` | 합계 한도(`RAGNAROK_SimBuildLimits`의 `total`). `solar@bus:N`, `all@region:north`, `wind@everywhere`처럼 carrier와 곳. `time`인 해부터 그곳에 더 서 있을 수 있는 MW. 넘었으면 0. 한도가 있는 곳만 | `all` |
| `not_begun_mw` | 설비. 올해나 지난해에 합계 한도 때문에 짓지 못하고 끝난 결정의 MW. 까닭은 `state_assets`의 `note` | 소유자 |
| `tariff`, `tariff_capacity` | 수요. 요금 규칙(`RAGNAROK_SimTariffRules`)이 있을 때 `time`의 해에 낼 요금. 전력량 요금의 평균(통화/MWh)과 가장 높은 MW에 매기는 요금(통화/MW/년). 첫해에는 없다 | 소유자 |
| `refund_per_mwh` | 수요. 한 MWh를 더 살 때 돌려받는 금액(통화/MWh). 한계 가격을 낮춘다. 연말에 주는 환급이면 지난해의 단가 | 소유자 |
| `refund_lump` | 비운다. 쓰는 양과 상관없이 받는 금액(통화). `time`은 받는 해. 연말에 주는 환급이면 지난해 | 받는 주체 |
| `under_construction` | carrier. 결정했지만 아직 돌지 않는 MW (`waiting`과 `building`) | `all` |
| `accepted_mwh` | 설비. 송전 한계 없이 정한 급전에서 받아들여진 전력량 | 소유자 |
| `income`, `variable_cost` | 설비. 그 설비로 받은 돈(통화)과 연료비, 기동비, 무부하비(통화) | 소유자 |
| `output_mw` | 설비. 어제의 시각별 실제 출력(MW). 막 준공한 설비는 0 | 소유자 |
| `offer_price`, `offer_mw` | 설비나 수요. 자기가 어제 낸 `offer`와 `sell_reduction`. 하루 전체의 입찰이면 `time`이 날짜 | 소유자 |
| `offered_price`, `offered_mw` | 설비. 모든 발전기가 낸 `offer`를 시각별로. 공개된 것 가운데 가장 최근 날 | `all`. `offers_published`가 `yes`인 날에만 있다 |
| `sold_mw` | 비운다. 어제 시각별로 발전기들이 송전 한계 없이 판 전력의 합(MW). 저장설비와 감축은 뺀다 | `all` |
| `refused_price_mw`, `refused_grid_mw` | 설비나 수요. 어제 시각별로 가격이 비싸서 못 판 양과 송전 한계로 못 낸 양(MW) | 소유자 |
| `capacity_short` | 지역. PASA의 부족 MW. `time`은 모자란 달이고, LT에서는 달마다 한 줄이다 | 시장운영자. 공개로 바꿀 수 있다 |
| `base_demand` | 수요. 움직이기 전의 시간별 MW | 소유자 |

**합계 한도와 규칙.** 규칙은 프로젝트마다 `buildable_mw`를, 곳과 기술을 고를 때 `room_mw`를 읽는다. 결정이 `buildable_mw`보다 크면 줄여서 짓지 않는다. 이미 정해진 폐지나 한도의 끝이 자리를 내면 그해까지 기다리고(`note`에 해와 까닭), 아니면 그 결정은 끝난다. 기다리는 동안에도 뒤의 결정은 남은 자리만큼 짓는다. 끝난 결정은 다음 해에 다시 할 수 있다.

다 지은 프로젝트와 `buildable_mw`가 0인 프로젝트는 가격 줄이 없고, 파워팩은 이 둘을 선택지에서 뺀다. `buildable_mw`는 고르는 정책 없이 센 것이다. LT를 `apply` 규칙으로만 정하고 `build` 규칙은 없는 주체에게는 `policy_options`의 조합 가운데 가장 큰 `buildable_mw`를 준다. 이름은 더할 수 있다. 규칙이 묻는 이름이 `seen`에 없으면 멈춘다.

### 시장 제도(`RAGNAROK_SimMarket`)의 이름

원본은 [market_names.json](../backend/app/market/exchange/market_names.json)이고, 시장 화면, MCP, 급전, 시계, 장부, PASA가 모두 이 목록을 읽는다. `필요`가 `예`인 이름이 없으면 실행하지 않는다. 예비력 상품을 더하면 `reserve.<상품>.<항목>`으로 적는다.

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

계약이 없는 주체는 시장 가격으로 산다. `tariff` 계약이 있으면 그 가격으로 산다.

### 정책 수단(`RAGNAROK_SimPolicies.instrument`)의 이름

실행의 `policy`에 있는 줄만 쓴다. 한 줄은 대상(`applies_to`)과 지역(`region`, 비우면 어디나)이 함께 맞고 `leave_out`에 이름이 없는 곳에 걸린다. "한 지역의 태양광만"은 `applies_to` = `solar`, `region` = 그 지역이다. 지역이 여럿이면 쉼표로 나누고, carrier가 여럿이면 줄을 하나씩 둔다.

한 수단에 줄이 여럿 맞으면 가장 좁은 줄 하나만 쓴다. 먼저 대상을 본다: 있는 설비, 프로젝트, 주체, 유형, carrier, `all` 순서. 대상이 같으면 지역이 있는 줄이 지역이 없는 줄보다 앞선다. 그래서 `solar`가 "한 지역의 `all`"보다 앞서고, 프로젝트 이름은 언제나 "한 지역의 `solar`"보다 앞선다. 지역이 하나인 줄과 둘인 줄은 똑같이 좁다. 똑같이 좁은 줄이 둘이면 고르지 않고 멈추며 두 줄의 번호를 말한다. 이 규칙은 `backend/app/market/exchange/policy_reach.py` 하나에 있고 금융 계산, 하루의 시장, 계약의 정산, 비교용 최적화가 모두 이것을 쓴다.

지역은 `buses`의 열의 값이다. `RAGNAROK_SimMarket`의 `pasa_region_column`과 `reserve.regionColumn`이 적은 열을 쓴다. 적은 열이 없으면 PASA처럼 모선 하나가 한 지역이다. 프로젝트와 설비의 지역은 그 `bus`의 지역이다. 없는 지역이나 없는 이름을 적으면 멈춘다.

대부분의 수단은 결정하거나 자금을 구할 때만 작용하므로 이미 있는 설비에는 걸리지 않고, 있는 설비를 대상으로 고르면 그렇다고 말한다. 있는 설비에도 작용하는 것은 `carbon_price`, `long_contract`, REC 수입(`rec_price`, `rec_weight`, `rec_payer`)이다. 연도는 프로젝트면 결정한 해, 있는 설비면 운영하는 해로 본다. `long_contract`와 REC 수입은 `state_assets.decided_year`가 있는 설비면 결정한 해로 본다. 정책이 여는 계약은 그 줄이 걸리는 설비의 전력에만 정산된다. REC 값은 계약 없이 시장에 판 전력에만, `rec_payer`가 날마다 낸다(`ledger.reason` = `certificates`). 내는 주체가 없으면 실행 전 검사가 말하고 멈춘다. 소유자가 보는 `income`과 `margin`에는 들어가고 `price`에는 들어가지 않는다. 입찰가와 급전은 바뀌지 않는다.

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

`active`가 꺼진 줄(`no`)은 값만 남고 아무도 쓰지 않는다. 금융 계산, 하루의 시장, 장기계약, 비교용 최적화, 실행 전 검사, 팩이 받는 표가 모두 그렇다. 좁은 줄을 끄면 다음으로 좁은 줄이 그 자리를 갖는다. 꺼진 `long_contract` 줄에 적힌 계약은 정책이 여는 계약으로 남으므로 계속 닫혀 있다. 한 묶음의 줄이 모두 꺼져 있으면 그 묶음은 아무것도 바꾸지 않고, 검사가 그렇게 알린다.

목록은 `backend/app/market/exchange/policy_instruments.json` 하나다. "함께 있어야 하는 것"은 `loan_terms`가 `stated`인 프로젝트의 것이다.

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

자금 조건의 `loan_terms`가 `from_risk`면 `guarantee`에는 `guarantee_risk_price`만 함께 있으면 된다. 가산금리, 부도 확률, 손실률은 변동성에서 계산하므로 적어도 쓰지 않는다. `guarantee_dscr`는 `dscr_rule`이 `stated`일 때 있으면 쓴다. 계산식과 출처는 [ALGORITHM.md](ALGORITHM.md)의 "Finance of a candidate project"에 있다.

다른 이름은 금융 계산에 쓰지 않고, 쓰지 않았다고 알린다. 자기자본 요구수익률을 바꾸는 정책은 받지 않는다.

### 정책의 적용 방식, 함께 쓰기, 한도

"정책" 하나는 함께 쓰는 수단의 묶음이다(위 목록의 `block`). 아래 세 표가 없거나 모두 `mandatory`면 결과는 이 표가 생기기 전과 같다.

| `applies` | 뜻 |
|---|---|
| `mandatory` | 대상이면 모두 받는다. 적지 않으면 이것이다. 짝 표에 없고 최대 개수에 세지 않는다 |
| `automatic` | 대상이면 저절로 받는다. 서로 함께 쓸 수 없거나 최대 개수를 넘으면 목록의 순서(`order`)대로 넣고, 나머지는 뺀다. 한도 때문에 거절되면 없이 지을 수 있다 |
| `chosen` | 회사가 `apply`로 신청해야 받는다 |

- **함께 쓰기**: `RAGNAROK_SimPolicyPairs`에 있는 짝만 함께 쓸 수 없다. 한 사업의 최대 개수는 `RAGNAROK_SimPolicyRules`의 `block` = `all`인 줄의 `max_policies`다. 비우면 제한이 없다.
- **한도**: 금액, MW, MWh를 함께 둘 수 있고, 먼저 닿은 것이 막는다. MW와 MWh(운전 첫해의 전력량)는 그해에 새로 선정된 사업으로 센다. 금액은 `budget_counts`가 `commitment`면 앞으로 줄 돈 전부를 결정한 해에 세고, `spending`이면 돈이 나가는 해마다 그해의 한도로 센다. 이때 앞서 약속한 돈을 먼저 뺀다.
- **넘칠 때**(`allocation`): `bids` 낮은 가격부터, `priority` `RAGNAROK_SimProjects.priority`의 작은 수부터, `pro_rata` 같은 비율로 줄인다. 같으면 `decisions`의 앞줄이 먼저다. 앞의 둘은 다 들어가지 않는 신청을 거절하고 다음 신청을 본다.
- **입찰로 선정된 사업이 받는 값**(`pays`): `allocation`이 `bids`인 정책에서 고른다. 아래 "입찰가로 주는 값"에 있다.
- **이월**(`carry_over`): `yes`면 남은 것이 다음 해 한도에 더해진다. 한도가 없는 해는 그대로 지나간다.
- 한도가 있는데 `allocation`, `carry_over`, `budget_counts`가 비면 실행 전에 말하고 시작하지 않는다. 무엇이 드는지 모르는 정책(`base_rate`, `foreign_capital`, `carbon_price`)에는 금액 한도를 두지 못한다.
- 한 번 선정된 사업은 조건을 지킨다. 착공이 늦어도 결정한 해의 정책으로 금융을 짠다(`state_awards`). 금액은 결정할 때 예상한 값이고 나중에 고치지 않는다.
- 있는 설비에는 신청한 일이 없으므로 `automatic`인 정책은 걸리고 `chosen`인 정책은 걸리지 않는다.

**입찰가로 주는 값.** `RAGNAROK_SimPolicyRules`의 두 열이다. 둘 다 비우면 전과 같다.

| `pays` | 선정된 사업이 받는 값 |
|---|---|
| `stated` | 정책에 적은 값. 입찰은 순서만 정한다. 적지 않으면 이것이다 |
| `own_bid` | 자기 입찰가 |
| `last_bid` | 마지막으로 선정된 입찰가. 모두 같은 값을 받는다 |

`highest_bid`는 허용하는 가장 높은 입찰가다. 이보다 높은 입찰은 떨어지고, 회사는 다음 선택으로 넘어간다. `stated`인 정책에도 쓸 수 있다.

- **입찰이 뜻을 갖는 정책**: 값이 돈인 것이다. `investment_subsidy`와 `public_connection`(통화/MW), `long_contract`(계약 가격. 통화/MWh이고, 용량 계약이면 통화/MW/년), `rec_income`(REC 가격, 통화/MWh. 가중치는 정책의 값). 나머지는 금리, 비율, 대출 조건이라 `own_bid`와 `last_bid`를 거절한다. 투자비의 몫(`0-1`)으로 적은 지원금도 거절한다. 몫이 가장 낮은 사업이 돈을 가장 적게 받는 것은 아니기 때문이다.
- **같은 값이 쓰이는 곳**: 그 값은 `state_awards`의 `paid`에 남고 정책에 적은 값의 자리를 대신한다. 필요단가, 대출, 자기자본의 이익, 한도에 세는 금액, 하루의 정산(계약과 REC)이 모두 이 값을 쓴다. 뒤에 설정을 바꿔도 끝까지 간다.
- **금액 한도**: 드는 돈은 받는 값으로 센다. `own_bid`면 입찰가가 낮은 것부터 자기 값으로 더한다. `last_bid`면 다음 입찰을 넣을 때 앞서 뽑힌 사업까지 모두 그 입찰가로 다시 세고, 그래도 한도 안이면 뽑는다. 넘으면 그 입찰을 떨어뜨리고 다음 입찰을 본다. 그래서 마지막 값으로 모두에게 주어도 한도를 넘지 않는다.
- 예: 100 MW씩 60, 80, 90(천 통화/MW)에 입찰하고 예산이 15백만이면, `own_bid`는 6 + 8 = 14로 둘을 뽑는다. `last_bid`는 둘이면 2 × 8 = 16이라 하나만 뽑아 60을 주고, 예산이 16백만이면 둘에게 80을 준다.
- 지원금 입찰이 투자비(접속비 지원이면 접속비)보다 크면 떨어진다. `last_bid`에서는 다른 선정 사업의 투자비보다 큰 값이 모두의 값이 되게 하는 입찰도 떨어진다.
- 신청 한 줄의 입찰가는 하나다. 그래서 입찰을 받는 정책 둘 가운데 하나라도 돈을 주는 것이면 함께 쓸 수 없게 해야 한다(짝을 막거나 최대 개수를 1로). 아니면 실행 전에 두 이름을 말하고 시작하지 않는다. 둘 다 금리나 몫을 주는 정책이면 입찰가가 똑같이 필요단가이므로 함께 쓸 수 있다.
- `policy_options`의 금융은 정책에 적은 값으로 계산한다. 얼마를 받을지는 배분이 끝나야 정해지기 때문이다. `pays`가 `own_bid`나 `last_bid`면 이익은 아래의 `policy_bid_points`에서 읽는다.

**얼마에 입찰할까.** 입찰이 필요한 조합의 줄에는 `break_even_bid`가 있다. 조합의 나머지는 적은 값 그대로일 때 자기자본이 요구수익률만 얻는 입찰가다. 회사의 규칙은 여기에 이윤을 더하고, `highest_bid`를 넘기지 않는다.

| 정책 | `bid_unit` | 손익분기 입찰가 |
|---|---|---|
| `long_contract` | 통화/MWh. 용량 계약이면 통화/MW/년 | 계약 가격. 계약이 없는 전력과 해는 예상 시장 가격으로 판다 |
| `rec_income` | 통화/MWh | 가중치를 곱하기 전의 REC 가격 |
| `investment_subsidy`, `public_connection` | 통화/MW | 지원금. 지원금 없이도 되면 0이다. 투자비(접속비)를 다 주어도 모자라면 비우고 `bid_why`에 까닭을 적는다 |
| 나머지 정책, 몫(`0-1`)으로 적은 지원금 | 통화/MWh | 그 조합의 필요단가. 순서만 정한다 |

어느 정책이든 낮은 입찰이 이긴다. `pays`가 `stated`여도 단위와 값은 같다.

**입찰가를 받을 때의 이익.** `pays`가 `own_bid`나 `last_bid`면 그 줄의 `equity_profit`와 `invested`는 정책에 적은 값에서 계산한 것이라, 실제로 받는 입찰가의 이익이 아니다. 그대로 견주면 손익분기에 가깝게 입찰할 조합이 `none`보다 앞에 설 수 있다. 자기 입찰가 `b`의 이익은 이렇게 구한다.

- `bid_profit_linear`가 `yes`면 `break_even_profit + profit_per_bid_unit × (b - break_even_bid)`가 결정하는 해의 이익이다. `equity_profit_at_decision`과 바로 견줄 수 있다. 마지막 점까지 맞다.
- `no`면 이 식은 손익분기 바로 위에서만 맞다. 세금과 대출의 크기, 위험에 따른 대출 조건이 받는 값에 따라 바뀌기 때문이다. `policy_bid_points`에서 `b`의 양옆 점을 직선으로 잇는다. 손익분기 입찰가의 투자비의 0.01% 안에서 직선이 되도록 점을 고른다. 고르는 점들 사이에 숨은 짧은 꺾임은 보지 못한다.
- `invested`와 `equity_invested`도 같은 표에서 읽는다. 지원금은 1을 더 받으면 그만큼 투자비가 줄고, 가격은 투자비를 바꾸지 않지만 대출의 크기를 바꿀 수 있다.
- `last_bid`는 자기 입찰가보다 적게 주지 않으므로 자기 입찰가의 이익이 가장 적은 이익이다.
- 마지막 점보다 높은 입찰의 이익은 표에 없다. 더 높은 값까지 보려면 `highest_bid`를 적는다.

**사업끼리 견주기.** `equity_profit`는 준공일의 값이다. 돈을 얼마나 잘 쓰는지는 같은 날의 같은 돈인 `invested`(모든 돈)나 `equity_invested`(자기자본)로 나누어 본다. 건설 기간이 다른 사업은 결정하는 해로 할인한 `equity_profit_at_decision`으로 견준다. `buildable_mw`는 그 조합으로 지을 수 있는 MW라, 고르는 정책이 있어야만 대출을 받는 사업도 닫히지 않는다.

**회사가 받는 것과 답하는 것.** 의무가 아닌 정책이 하나라도 켜져 있거나, 켜 둔 `apply` 규칙을 가진 주체가 있으면 LT에 `policy_options`, `policy_bid_points`와 위의 세 표, `state_awards`, `state_award_costs`, `state_policy_left`를 더 받는다. `policy_options`의 한 줄은 한 사업이 가질 수 있는 조합 하나이고, 그 조합의 필요단가, 예상 가격, 자기자본의 이익, 대출 조건이 있다. 조합은 정책 이름을 ` + `로 잇고, 하나도 없으면 `none`이다. 모든 정책이 의무이거나 켜진 정책이 없으면 조합은 `none` 하나다. 이때 `none`을 신청하면 `build`와 똑같이 되고 상태에는 아무것도 남지 않는다. 그래서 같은 시트를 정책 묶음마다 돌려 비교할 수 있다.

LT에는 정책과 상관없이 `buses`도 모든 열과 함께 간다. 사업의 `bus`와 `pasa_region_column`이 이름 붙인 열로 지역을 알 수 있다.

답은 `kind` = `apply`인 줄이다. 한 사업에 줄을 여럿 두어 `rank` 1, 2, 3으로 다음 선택을 적는다.

| 열 | 뜻 |
|---|---|
| `subject`, `quantity`, `unit` | 사업, 신청하는 크기, `MW` |
| `combination` | `policy_options.combination` 하나 |
| `rank` | 몇 번째 선택인지. 한 줄이면 비워도 된다 |
| `price` | 입찰 가격. 단위는 그 조합의 `bid_unit`이다. `needs_bid`에 이름이 있는 조합이면 꼭 적는다. 그 정책의 `pays`가 `own_bid`나 `last_bid`면 받으려는 값이다 |
| `least_mw` | 비율로 줄일 때 받아들이는 가장 작은 MW. 비우면 얼마든 받아들인다 |

선정되면 그 MW로 `build`가 된다. 첫 선택이 거절되면 다음 줄을 보고, 줄이 더 없으면 짓지 않는다. 다음 해에 다시 신청할 수 있다. `if_refused`가 있는 조합은 그 정책이 거절된 뒤에만 열린다. 같은 사업에 `build`와 `apply`를 함께 낼 수 없다. `build`만 내면 의무와 자동 정책을 받는다. 정책마다의 결과는 `policy_years`, 신청마다의 결과는 `policy_requests`에 남는다.

### 정책의 PPA

수단 `ppa`를 켜면 회사는 PPA를 시장과 인증서, 장기 계약, 다른 지원과 나란히 견준다. 값은 `RAGNAROK_SimPpaOffers`의 제안 이름이고, 여럿이면 쉼표로 나눈다. 줄이 없으면 아무것도 달라지지 않는다. `RAGNAROK_SimPolicyRules`에서 `automatic`이나 `chosen`이어야 한다. 상대가 없을 수 있으므로 의무로 둘 수 없다. `ppa_price_rule`도 필요하다. 빠진 것은 실행 전에 이름을 말한다.

1. **첫 판단.** 주체가 결정하기 전에 `policy_options`에 `ppa`가 든 조합의 `buyer`, `lowest_price`, `highest_price`, `contract_price`, `contract_mw`, `contract_mwh`가 있다. **그해의 다른 새 사업은 아무도 같은 구매자를 찾지 않는다고 보고** 그 사업만 짝지은 값이다. 이미 맺은 계약이 덮은 사용량은 뺀다. 그래서 여럿이 같은 구매자를 볼 수 있다.
2. **신청.** 회사는 다른 조합처럼 `apply`로 신청하고 다음 선택을 `rank`로 적는다.
3. **한꺼번에 짝 찾기.** 한도를 나눈 뒤, `ppa`로 뽑힌 사업을 모두 모아 이익이 큰 짝부터 맺는다. 같은 사용량은 두 번 팔리지 않는다. 짝이 없거나 혼자일 때보다 적은 전력량만 남은 사업은 그 선택에서 떨어지고(`policy_requests.why`) 다음 선택으로 간다. `least_mw`를 적었고 계약의 MW가 그 이상이면 적은 계약도 받는다. 떨어진 사업이 쓰던 한도는 다른 사업에게 가므로, 달라지는 것이 없을 때까지 다시 나눈다. 다음 선택도 없으면 짓지 않는다.
4. **맺은 계약.** 가격이 든 줄이 `RAGNAROK_SimContracts`에 들어가고, 대출, 자기자본의 이익, 장부, 구매자의 비용이 모두 그 줄을 읽는다. 기간 동안 이어지며 다음 해에는 덮이지 않은 사용량만 판단한다.

- 판매자의 최저 가격은 `ppa` 없이 그 사업이 가질 수 있는 조합 가운데 가장 나은 것과 자기자본의 이익이 같아지는 가격이다. 정책에 적은 값으로 견주고, 입찰가로 값을 받는 조합은 아직 값이 없으므로 뺀다. 이익이 나는 다른 길이 없으면 필요한 가격이다. 구매자는 자기 최고 가격보다 비싸면 맺지 않는다. 그래서 망 이용료가 오르면 짝이 사라지고 장기 계약이 남는다.
- 사용자가 적거나 직접 맺은 PPA는 그대로 있고, 그 사용량은 이미 덮인 것이다. 실행이 맺은 계약은 그 사업이 지어지지 않으면 빠지고, 구매자의 사용량은 다시 빈다.
- **나누어 팔기.** `ppa`와 `long_contract`를 함께 쓸 수 있게 두면 PPA가 먼저 가져가고 나머지에 장기 계약의 가격이 붙는다. 짝을 막으면 한쪽만 고른다.
- **인증서.** PPA와 장기 계약의 전기가 인증서를 받는지는 `under_ppa`와 `under_long_contract`를 따르고, 선택과 장부가 같다. 정책의 `rec_income`은 계약에 없는 전기에만 준다. 결정에 쓴 의무의 인증서 가격은 `policy_options.certificate_price`에 있다: `stated`면 적은 가격, `found`면 그 전해까지 마지막으로 찾은 가격, 아직 없으면 `certificate_price`다. 그 가격이 끝까지 이어진다고 본다.
- 일부가 이미 서 있는 프로젝트는 `ppa`를 고를 수 없다. 계약이 두 부분을 가르지 못하기 때문이다.
- `find_partners(wants, history, date)`가 두 짝 찾기를 모두 한다(`backend/app/market/policy_choice/partners.py`). `RAGNAROK_MARKET_PARTS`의 `ppa`로 갈아 끼울 수 있다.

### 비교용 최적화의 설정(`RAGNAROK_SimBaseline.name`)

주체의 결정 자리에 최적화를 넣는 두 방식(`market_baseline`)이 쓴다. An optimised LT uses them too. `whole`은 전 기간을 한 번에, `yearly`는 해마다 그때 아는 것만으로 다시 푼다. 정해 둔 기본값은 없다. 필요한 값이 비면 멈춘다.

| 이름 | 값 |
|---|---|
| `time` | `all`: 스냅숏을 모두 푼다. `periods`: `RAGNAROK_SimBaselinePeriods`의 대표 기간만 푼다 |
| `peak_days` | `periods`일 때 수요가 가장 높은 며칠을 하루짜리 기간으로 더하는가. 더한 날은 자기 하루만 대신한다 |
| `series_year` | 모든 해가 쓰는 시계열의 해. 없으면 해마다 자기 시계열. 실행 설정의 `seriesYear`와 같아야 한다. An optimised LT takes the `seriesYear` of the run when this is blank |
| `demand` | `uses`: 용도별 사용량과 모양에서 만든다. `run`: 다른 실행의 `demand` 표를 `RAGNAROK_Sim_demand`에 넣어 모든 방식이 같은 시간별 수요를 쓴다 |
| `retirement` | `whole`: 발전기를 통째로 폐지할 수 있다. `none`: 폐지하지 않는다 |
| `retire_years` | 폐지를 정하고 닫기까지의 햇수 |
| `project_cost` | `policy`: 실행의 정책이 바꾼 사업비로 고른다. `no_policy`: 정책 없는 사업비로 고른다 |
| `discount_rate` | `whole`에서 나중 해의 값을 줄이는 비율(0-1). 비교의 할인한 합계도 쓴다 |
| `last_year` | 푸는 마지막 해. 두 방식 모두 그 뒤에 가동할 것은 정하지 않는다 |
| `mip_gap` | 폐지처럼 0이나 1인 결정에서 허용하는 최적값과의 차이(0-1). 없으면 0 |
| `curtailed_carriers` | 출력제한을 셀 carrier. 쉼표로 나눈다. 없으면 세지 않는다 |

`RAGNAROK_SimMarket`에 `shortage_value`(통화/MWh)가 있으면 그 값으로 수요를 남길 수 있고, 없으면 모든 수요를 채워야 한다. 폐지로 아끼는 돈은 발전기 표의 `retirement_fixed_cost`, 없으면 `fom_cost`다. `can_retire`가 거짓인 발전기는 폐지하지 않는다.

## 3. 표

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

## 3가. 규칙을 고르는 곳

시장 화면(Actor market)의 카드와 MCP 도구가 같은 일을 한다. 둘 다 위의 시트를 고칠 뿐이고, 따로 보관하는 것은 없다. 적지 않은 값은 적지 않은 것으로 보이고, 채워 넣지 않는다. 모르는 줄과 열은 그대로 둔다.

| 하는 일 | 화면 | MCP |
|---|---|---|
| 시장 제도의 이름, 고를 수 있는 값, 지금 값(날짜별) | Market rules | `list_market_rules` |
| 시장 제도 하나를 정하거나 지운다 | Market rules | `set_market_rule` |
| 연결된 팩의 규칙과 그 규칙이 묻는 값, 누구에게 무엇이 적용되는지, 빠진 것 | Company rules | `list_company_rules` |
| 주체나 유형의 규칙, 켬과 끔, 순서 | Company rules | `set_company_rule` |
| 그 규칙이 묻는 값(`markup/1`, `markup/2` 같은 목록은 통째로) | Company rules | `set_company_rule_values` |
| 정책 묶음과 수단의 목록, 프로젝트와 있는 설비마다 적용되는 줄과 그 까닭, 줄마다 걸리는 곳, 빠진 것 | Policies | `list_policy_sets` |
| 수단의 값을 적거나 지운다(첫 줄이 새 묶음을 만든다) | Policies | `set_policy_values` |
| 수단이나 함께 쓰는 수단 전체를 켜고 끈다 | Policies | `switch_policy_instrument` |
| 적용 대상, 지역, 기간, 제외할 이름을 바꾸거나 같은 값을 다른 대상에도 둔다 | Policies | `move_policy_instrument` |
| 묶음을 복사하고, 이름을 바꾸고, 지운다 | Policies | `change_policy_set` |
| 용량 한도와 해마다 쓴 자리, 남은 자리, 잘못된 줄 | Limits on new capacity | `get_capacity_limits` |
| 모선, 지역, carrier의 합계 한도나 한 해 건설 한도를 적고 지운다 | Limits on new capacity | `set_capacity_limit` |
| 정책이 적용되는 방식(의무, 자동, 선택), 넘칠 때 나누는 방법, 최대 개수 | Policies | `set_policy_rules` |
| 자동 정책의 순서 | Policies | `order_policies` |
| 두 정책을 함께 쓸 수 있는지 | Policies | `set_policy_pair` |
| 해마다의 한도 | Policies | `set_policy_limit` |
| 한 사업이 고를 수 있는 조합과 그 금융 | Policies | `list_policy_options` |
| 실행의 정책별, 연도별 결과와 신청 | Policies by year | `get_policy_results` |
| 묶음을 정책이 없을 때나 다른 묶음과 견준다(WACC, 필요한 가격) | Policies, Finance of projects | `compare_project_policies` |
| 계약, 시간대 요금, 맺을 수 있는 PPA, 의무, 인증서의 줄과 줄마다 틀리거나 빠진 것 | Contracts, PPAs and RPS | `list_market_contracts` |
| 그 줄의 칸을 적거나 지우고, 줄을 더한다 | Contracts, PPAs and RPS | `set_market_contract` |
| 줄을 뺀다 | Contracts, PPAs and RPS | `remove_market_contract` |
| 한 해에 누가 누구와 얼마에 PPA를 맺는지 본다(가격 범위, 이익, 맺지 못한 까닭) | Contracts, PPAs and RPS | `find_ppa_partners` |
| 찾은 PPA를 계약에 넣는다 | Contracts, PPAs and RPS | `add_ppa_contracts` |

주체의 줄은 유형의 줄보다 앞선다. 값은 하나씩 따로 보고, 목록은 주체의 것이 하나라도 있으면 주체의 목록만 쓴다. 주체의 줄을 끄면(`active` = `no`) 유형의 규칙으로도 결정하지 않는다. 팩이 연결되지 않으면 무엇이 없는지 말하고, 있는 줄은 보인다.

정책 묶음의 수정은 화면과 MCP가 모두 서버의 `/api/market/policies/plan`에서 받는다. 같은 대상과 지역에 같은 해의 줄이 둘 생기는 수정은 받지 않는다. 묶음의 이름을 바꾸면 실행 설정의 `policy`(여럿을 비교하면 `policies`)도 따라 바뀐다. 읽는 곳이 없는 수단의 줄은 보이고 남는다.

## 3나. PPA와 RPS

식과 기호는 [ALGORITHM.md](ALGORITHM.md#ppas-and-the-rps-market-simulation)에 있다. 여기의 시트가 비어 있으면 아무것도 달라지지 않는다.

**계약의 조건.** `RAGNAROK_SimContracts`의 조건 열은 `ppa`에만 쓰고 모두 비울 수 있다. 비우면 같은 시각에 쓴 전기만 값을 낸다. 한 조건이 다른 칸을 필요로 하면(예: `take_or_pay`에는 `settlement`와 `untaken`) 그 칸의 이름을 말하고 멈춘다.

- **정산 기간.** 쓴 전기는 날마다 낸다. 덜 쓴 만큼과 모자란 공급은 기간이 끝날 때 한 번 낸다. 달은 그 달이 지난 뒤 처음 계산하는 날에, 해는 해의 끝에 정산한다.
- **기간 중간에 끝나는 실행.** 그해의 끝에 열려 있는 기간은 거기까지 계산한 시간만으로 정산한다. 약속한 물량도 그 시간만큼만 센다. 해의 끝 전에 멈춘 실행은 `state_contract_periods`에 두고, 이어서 하면 그대로 이어진다.
- **대표일.** 하루가 여러 날을 대신하면 전기, 물량, 돈에 그 날수를 똑같이 곱한다. 계산하지 않은 날은 의무에도 실적에도 들어가지 않는다.
- **내놓지 않은 전기.** 구매자는 판매자가 내놓지 않은 전기의 값을 내지 않는다. 날씨 때문에 적게 나온 태양광은 take-or-pay가 아니라 `min_supply`의 일이다.
- **온사이트.** `on_site`의 사업장이 먼저 쓰고, 그 전기는 급전에서 가격과 상관없이 나오고 망 이용료가 없다. 나머지와 다른 모든 PPA의 전기는 계통에 그대로 있다.
- **두 번 세지 않기.** 장부와 금융은 같은 함수(`exchange/contract_terms.py`)로 정산한다. 한 MWh는 앞선 계약이 가져가면 뒤의 계약과 시장에 남지 않는다.

**짝 찾기.** `RAGNAROK_SimPpaOffers`는 누가 누구와 어떤 조건으로 맺을 수 있는지만 적는다. 판매자의 최저 가격은 다른 방법으로 팔 때와 자기자본의 이익이 같아지는 가격이고, 다른 방법이 손해면 그 계약으로 필요한 가격이다. 구매자의 최고 가격은 설비가 내고 사업장이 쓰는 시각에 안 내게 된 공급 요금에서 망 이용료와 부과금을 빼고 재생에너지 사용의 값을 더한 것이다. 최저가 최고보다 높지 않으면 맺고, 가격은 `ppa_price_rule`로 정한다. 이익이 큰 짝부터 맺고, 남은 물량으로 나머지를 다시 판단한다. 맺은 계약은 기간 동안 이어지므로 다음 해에는 남은 물량만 판단한다.

화면과 MCP에서 찾아 계약에 직접 넣을 수 있다. 정책 `ppa`를 켜면 새 사업의 PPA는 시계가 해마다 찾는다([정책의 PPA](#정책의-ppa)). 이미 서 있는 설비의 PPA는 시계가 찾지 않는다.

알고 있을 한계: 쓰는 양은 지금의 것이다. 공급 요금의 앞날은 `RAGNAROK_SimTariffs`의 해마다의 줄이고, 없는 시각이 있으면 이름을 말한다. 새 설비가 시장에서 손해라면 한 짝의 계약이 필요한 돈을 모두 채워야 한다.

**의무(RPS).** 날마다 의무의 바탕이 되는 전기와 발급한 인증서를 더하고, 해의 끝에 맞춘다. 자기 인증서를 먼저 쓰고, 모자라면 사고, 그래도 모자라면 과징금을 낸다. `certificate_price_rule`이 `stated`면 적은 가격에서, `found`면 의무와 공급이 만나는 가격에서 거래한다. 모자라면 과징금 단가가 가격이고, 남으면 마지막에 팔린 것의 `ask_price`다. 과징금보다 비싼 인증서는 아무도 사지 않는다. 해마다의 결과는 `state_certificate_years`에 있다.

- 한 MWh의 인증서는 한 번만 나온다. PPA와 CfD로 판 전기는 `under_ppa`와 `under_long_contract`가 정한 쪽이 갖는다. 정책의 `rec_price`가 이미 값을 내는 전기의 인증서는 낸 주체의 것이고, 그 주체가 `outside`면 모형 안에는 없다.
- 프로젝트는 적은 가격이나 지난해에 찾은 가격이 이어진다고 본다. 찾은 가격이 아직 없으면 `certificate_price`가 필요하다. 비교용 최적화는 이 수입을 세지 않는다.

## 4. Ragnarok이 답을 검사하는 것

하나라도 어기면 고쳐 쓰지 않고 멈추며, 어느 주체의 어느 결정인지 말한다.

- `step`이 물은 번호와 같고, 결정한 주체가 그 설비나 수요의 소유자다.
- 옮긴 수요는 같은 회사 안에 있고 `RAGNAROK_SimMoves`에 있는 짝이며 `max_mw`를 넘지 않는다.
- 옮긴 뒤에도 용도마다 필요한 전력량이 채워진다. 줄인 것은 줄였다고 적힌 경우만 빠진다.
- 사업장의 수요 합이 접속 용량과 설비 용량 안에 있다.
- 같은 프로젝트를 `max_mw`보다 많이 짓지 않는다. 짓고 있는 것까지 센다.
- `apply`는 허용된 조합만 말하고, 입찰이 필요한 조합에는 `price`가 있다. 한 사업의 여러 선택은 하나만 지어지므로 `max_mw`에는 가장 큰 것만 센다.
- `ledger`의 모든 줄에 낸 주체와 받은 주체가 있다. 그래서 합은 저절로 0이다. 모델 밖(연료 공급자, 건설사)은 `outside`로 적는다.

## 5. mago의 무엇이 되나

| 이 표 | mago의 형식 |
|---|---|
| `RAGNAROK_SimActors`, 설비, 수요, 사업장 | `dimensions`가 읽는 표 |
| `RAGNAROK_SimRules` | `agents`의 줄. `order`는 `level` |
| 규칙의 내용 | 팩에 있는 `rules`: `inputs`, `params`, `let`, `outputs`, `reasons` |
| `RAGNAROK_SimRuleValues` | `params` |
| `seen` | 규칙의 `inputs`를 주는 변수의 자료 |
| `state_memory` | `memory`의 첫 값. 바뀐 값은 `outputs`로도 내보내 답에 넣는다 |
| `step.start`, `step.end` | `time` |
| `decisions` | 결정 변수(`"type": "decision"`)의 값과 `reasons` |

**확인한 것 (2026-12-23, Ragnarok에 설치된 mago).** 기억의 첫 값을 표로 넣고, 결정과 바뀐 기억을 표로 돌려받았다. 5를 기억하던 판매자가 어제 팔렸으면 7, 1을 기억하던 판매자가 못 팔았으면 0을 내고 기억했다. 엔진을 고칠 필요가 없다. 규칙 하나를 주체 30개로 돌리면 한 번에 0.04초, 300개로 돌리면 0.14초였다. 규칙이 많고 시각이 24개일 때는 재지 않았다.

팩이 이 표를 어떤 파일과 이름의 기능으로 받을지는 mago 쪽(Mago Central)이 정한다.

## 6. 가상 예시: 두 지역, 이틀

N에 석탄(300 MW, 40), S에 가스(200 MW, 80)와 가스(100 MW, 100)가 있다. 괄호 안은 통화/MWh다. 두 지역 사이는 100 MW다. 수요는 N 100, S 밤 160과 낮 210 MW다. S의 수요 가운데 40 MW는 데이터센터 회사의 학습 작업이고, 같은 회사의 N 사업장으로 5 통화/MWh에 옮길 수 있다. 밤과 낮은 12시간씩이다.

제도만 바꿔 두 번 푼다.

| | 전국 하나의 가격 | 지역별 가격 |
|---|---|---|
| 첫날 급전 (밤 / 낮) | 석탄 200 / 200, 가스 60 / 110 | 같음 |
| 첫날 가격 | 40 / 80 | N 40, S 80 |
| 둘째 날 학습 작업 | S에 남는다. 가격 차이가 없다 | N으로 간다. 40 싸고 5가 든다 |
| 둘째 날 급전 | 같음 | 석탄 240 / 240, 가스 20 / 70 |
| 신규 풍력의 입지 | N. 바람이 좋다 (필요단가 45.8, 받는 값 60) | S. 필요단가 51.5, 받는 값 80. N은 40이라 안 맞는다 |

**첫날의 돈 (전국 하나의 가격).** 석탄은 시장에서 밤 260, 낮 300 MW로 정해졌지만 송전 때문에 200만 냈다.

| 주체 | 받은 돈 | 낸 돈 | 남은 돈 |
|---|---|---|---|
| GenA | 336,000 (전력 288,000, 못 낸 몫 48,000) | 연료 192,000 | 144,000 |
| GenB | 163,200 (전력 9,600, 제약으로 더 낸 몫 153,600) | 연료 163,200 | 0 |
| Kepco | 요금 378,000, 데이터센터 86,400 | 499,200 | −34,800. 차입이 100,000에서 134,800이 된다 |
| 데이터센터 회사 | 0 | 86,400 | −86,400 |
| 가정 | 0 | 378,000 | −378,000 |
| 모델 밖 | 355,200 | 0 | 355,200 |
| 합 | | | 0 |

이 작은 예시에서도 입지 신호가 무엇을 하는지 보인다. 가격이 전국 하나면 새 풍력은 막힌 쪽(N)으로 가고 수요는 움직이지 않는다. 지역별 가격이면 둘 다 반대로 한다.

`backend/tests/test_market_exchange_example.py`가 예시의 모든 줄이 3절의 표를 따르는지 보고, 급전과 가격을 PyPSA로 풀어 이 답과 맞춰 본다. 다섯 갈래는 모두 이 예시로 시험한다.

예시에 없는 것: 저장설비, 기동정지, 연료 계약, 대출, 정책, 감축 판매, 사업장의 신설. 갈래마다 자기 것을 더한다.

## 7. 갈래마다 쓰는 표

| 갈래 | 읽는 표 | 쓰는 표 |
|---|---|---|
| 나. 하루 급전 | `decisions`, `RAGNAROK_SimMarket`, `RAGNAROK_SimMustRun`, 상태, PyPSA의 표 | `dispatch`, `prices`, `shortage`, `state_operation` |
| 다. 금융과 준공 | 프로젝트, 자금 조건, 정책, 계약, 전망, 건설 한도, `decisions`, 지난해의 `prices`와 `dispatch` | `seen`의 `needed_price`, `expected_price`, `buildable_mw`, `under_construction`, `state_assets`, `state_loans`, `state_loan_payments` |
| 가격 전망 (ST가 없을 때 다의 앞) | 그해의 모든 시트, `RAGNAROK_SimOutlookDays`, 상태 | 준공할 해의 `prices`, `dispatch`, `step`. 다만 읽고, 저장하지 않는다 |
| 가. 시계와 상태 | 모두 | `step`, `seen`, `demand`, 상태 |
| 정책의 선택과 배정 (시계가 부른다) | 다가 읽는 표, 정책의 세 표, `decisions`, 앞선 해의 배정 | `policy_options`, `policy_requests`, `policy_years`, `state_awards`, `state_award_costs`, `state_policy_left` |
| PASA (시계가 부른다) | 그해의 모든 시트, 상태, `decisions` | `pasa` |
| 라. 정산과 장부 | `dispatch`, `prices`, `demand`, 계약, 요금, 의무, 인증서, 대출 | `ledger`, `state_accounts`, `state_balances`, `state_contract_periods`, `state_obligations`, `state_certificates`, `state_certificate_years` |
| 마. 주체의 결정 (mago 쪽) | `step`, `seen`, 상태, 규칙 | `decisions`, `state_memory` |
| 바. 비교용 최적화 (마의 자리에 넣는다) | 프로젝트의 모든 시트, `step`, 상태 | `decisions`, `state_memory` |

**팩의 연결.** 설정의 `actors`가 `mago`면 시계는 `mago_ragnarok.step.decide(tables, step)`를 부른다(`backend/app/market/market_clock/pack.py`). 그 차례에 필요할 때 처음 불러오고, 팩이나 mago가 없거나 오래됐으면 그렇게 말하고 멈춘다. ST에는 그날의 `snapshots`와 `generators`의 이름과 모선만 더 넘긴다. 실행 전 검사는 팩의 `market_rules`로 규칙마다 빠진 값을 표, 줄, 열로 보인다. 앞선 날의 가격이 없는 날에는 수요를 묻지 않는다. 첫날도 묻게 하려면 `RAGNAROK_Sim_seen`에 앞선 날의 `price`를 시각별로 적는다. 같은 프로젝트를 지을 수 있는 주체들은 `RAGNAROK_SimRules`의 `order`를 다르게 둔다. 그러지 않으면 합쳐서 `max_mw`를 넘는 차례에 멈춘다.

**하루 입찰을 게임으로.** `backend/app/market/market_game`은 팩의 `mago_ragnarok.game.offers_game`을 부른다. 팩이 `to_value`에 회사마다의 마크업 조합을, `decisions`에 그 조합의 결정을 주면, Ragnarok은 그날을 급전하고 정산해서 회사마다 하루에 번 돈(받은 돈에서 낸 돈을 뺀 값)을 `payoff`에 적어 다시 부른다. 답이 `done`일 때까지 되풀이한다. 넘기는 표는 그날 `decide`에 넘기는 표와 같다. 그날 앞의 상태는 저장된 실행이나 프로젝트의 첫 상태에서 온다. 실행과 프로젝트는 바뀌지 않는다. 결과는 목록에 있는 마크업과 그날에만 맞는다. 식, 급전 횟수, 같은 값의 입찰: [ALGORITHM.md](ALGORITHM.md#the-offers-of-a-day-as-a-game-market-simulation).

모든 갈래는 `run(tables, step) -> tables` 모양의 함수 하나다. 자기 표만 돌려준다(`backend/app/market/exchange/__init__.py`의 `WRITES`).
`seen`은 가가 모으고, 다가 필요단가 줄을 보탠다. 다른 표는 두 갈래가 쓰지 않는다. 해마다 다를 두 번 부른다: 결정 앞에 `seen`을 얻으려고, 결정 뒤에 `build`, `retire`, `expand_line`을 적용하려고. 같은 결정을 두 번 넣어도 한 번만 짓는다. 대출의 이자와 상환은 `state_loan_payments`에 해마다 적혀 있으므로 라는 그대로 옮겨 적는다. 사용자가 상태의 첫 값을 넣을 때는 `RAGNAROK_Sim_<상태 표>` 시트에 적는다. 예: `RAGNAROK_Sim_state_accounts`. 설비의 첫 상태를 적지 않으면 PyPSA 표의 소유자 열에서 만든다. 결정을 손으로 적어 돌릴 때는 `RAGNAROK_Sim_decisions`에 적고 설정의 `actors`를 `table`로 둔다. `state_assets`는 다가 쓰고, 가는 저장하고 넘기기만 한다.

