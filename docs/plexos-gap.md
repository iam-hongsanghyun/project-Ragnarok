# PLEXOS와의 기능 차이

작성: 2026-12-17. 관리: Ragnarok Central 세션. 목록만 있음, 작업으로 잡은 것은 아님.

비교 대상은 PyPSA 1.4.0, Ragnarok(PyPSA 위에 얹은 우리 코드), PLEXOS.

읽는 법:
- PyPSA와 Ragnarok 칸은 이 저장소의 코드와 문서로 확인함.
- PLEXOS 칸의 **[확인]** 은 Energy Exemplar 공개 문서에서 확인한 것(9절), **[일반]** 은 일반적으로 알려진 내용이고 문서로 확인하지 않은 것. PLEXOS를 직접 돌려 본 비교가 아님.
- 상태: **됨** / **일부** / **없음**.

## 1. 단계 연결 (LT-PASA-MT-ST)

| 기능 | PLEXOS | PyPSA | Ragnarok | 상태 | 남은 차이 |
|---|---|---|---|---|---|
| 네 단계를 이어서 실행 | 단계가 통합됨 [확인] | 없음 | 체인 | 됨 | 순서는 LT-PASA-MT-ST 안에서만 |
| MT가 연간 한도와 저장 수위를 나눠 ST에 넘김 | 있음 [일반] | 없음 | `target` / `hard` / `price` | 됨 | 강제정지가 있으면 손실이 큼 (모델 S에서 6.8 %). 실행 중 MT 계획을 고치지 않음 |
| MT·LT를 부하지속곡선(LDC)으로 풀기 | LT는 시간순과 LDC 중 선택 [확인] | 없음 | 시간 간격을 늘린 시간순만 | 없음 | 긴 기간을 빨리 풀 때 차이가 남 |
| 다년도 투자 | LT Plan [확인] | 경로(pathway) | LT가 전 기간을 풀고 기간마다 PASA-MT-ST | 됨 | 기간 예산 시트와 사용자 제약(U3), 신뢰도 목표(U4), 기간 사이 인계(U6)는 작업 중 |
| 하루 전 시장과 실시간을 번갈아 실행 | Interleaved 실행 [확인] | 없음 | 없음 | 없음 | 예측 오차와 재급전 비용을 볼 수 없음 |

## 2. 신뢰도와 정비 (PASA)

| 기능 | PLEXOS | PyPSA | Ragnarok | 상태 | 남은 차이 |
|---|---|---|---|---|---|
| 정비 일정 자동 배치 | PASA [확인] | 날짜 변수만 있음 | 규칙 / 최적 배치 | 됨 | |
| 송전 용량을 고려한 신뢰도와 정비 | PASA가 송전 용량을 반영 [확인] | 없음 | 한 모선으로 봄 | 일부 | 선로 뒤의 부족은 ST에서만 보임 |
| 강제정지 표본 | MT는 몬테카를로, LT는 용량 감소 [확인] | 없음 | ST는 표본 또는 평균, LT와 MT는 평균 | 됨 | MT에서는 표본을 쓰지 않음 |
| 일부만 고장 나는 상태 (부분 정지) | 있음 [일반] | 없음 | 완전 정지만 | 없음 | 큰 화력의 출력 제한을 표현 못 함 |
| LOLE, EENS, ELCC | LOLE 등 [일반] | 없음 | 있음 | 됨 | |
| 신뢰도 목표에 맞춘 투자 | 예비율·신뢰도 조건 [일반] | 없음 | LT-PASA 반복 | 됨 | 다년도는 U4 |
| 용량 시장 | 있음 [일반] | 없음 | 없음 | 없음 | |

## 3. 예비력과 보조서비스

| 기능 | PLEXOS | PyPSA | Ragnarok | 상태 | 남은 차이 |
|---|---|---|---|---|---|
| 에너지와 예비력 동시 최적화 | LT·MT에도 같은 모형 [확인] | 없음 | 예비력 모듈 | 일부 | 한 종류, 올리는 방향만. 체인 단계에서 함께 쓰는 것은 확인하지 않음 |
| 여러 상품 (올림/내림, 주파수 조정, 대체 예비력) | 상품별로 있음 [확인] | 없음 | 없음 | 없음 | 재생에너지가 많은 계통에서 내림 예비력이 중요 |
| 지역별 예비력과 지역 간 공유 | 있음 [일반] | 없음 | 계통 전체 하나 | 없음 | |
| 저장장치의 예비력 | 있음 [일반] | 없음 | 양수·배터리, 고정 용량만 | 일부 | LT에서 크기를 정하는 저장장치는 안 됨 |
| 관성·주파수 제약 | 있음 [일반] | 없음 | 없음 (사용자 제약으로 흉내는 가능) | 없음 | |

## 4. 발전기와 연료

| 기능 | PLEXOS | PyPSA | Ragnarok | 상태 | 남은 차이 |
|---|---|---|---|---|---|
| 기동정지, 최소 운전·정지 시간, 램프 | 있음 [확인] | 있음 | 있음 | 됨 | |
| 열소비율 곡선 | 단계별로 상세도 선택 [확인] | 구간별 선형 곡선 | 두 점 부분부하 효율 | 일부 | 단계(LT·MT·ST)별로 곡선 상세도를 따로 고르는 것은 없음 |
| 연료 가격, 효율, 배출계수로 변동비 결정 | 연료와 배출을 따로 두고 계산 [일반] | `marginal_cost`를 사람이 계산해 넣음. 배출계수는 CO2 한도에만 쓰임. 연료 버스와 링크로 조립하면 가능 | 연료비 모듈(연료 가격 시계열 / 효율 + 변동 운영비)과 탄소가격(배출계수 / 효율 × 가격)을 목적함수에 넣음. 연료비와 탄소비가 결과에서 나뉨 | 됨 | 연료비 모듈은 `RAGNAROK_FuelPrices`나 `RAGNAROK_VariableOM` 시트가 있을 때만 켜짐. 배출계수는 carrier 단위라 같은 석탄이라도 탄종이 다르면 carrier를 나눠야 함 |
| 한 발전기가 여러 연료 중 싼 것을 골라 씀 | 있음 [일반] | 연료 버스와 링크로 조립 | 가스-수소 혼소만 전용 모듈, 나머지는 조립 | 일부 | 탄종 혼합, 유류 대체 연료는 전용 입력이 없음 |
| 연료 운송비, 물량에 따라 달라지는 가격 | 운송비 [확인], 물량별 가격 [일반] | 조립 | 가격 시계열에 합쳐 넣어야 함 | 없음 | 아래 연료 계약과 함께 볼 것 |
| 고온·온·냉 기동 비용 | 있음 [일반] | 기동비 하나 | 있음 | 됨 | 한 풀이 구간 안에서의 이야기. 창 경계는 확인하지 않음 |
| 복합화력 운전 구성 전환 (1GT, 2GT+ST) | 있음 [일반] | 없음 | 플랜트 하나를 한 대로 봄 | 없음 | |
| 연료 계약과 의무 인수(take-or-pay) | 있음 [확인] | 없음 | 연료 가격과 carrier별 기간 한도만 | 없음 | LNG 장기계약을 쓰는 한국 계통에서 의미가 큼 |
| 배출 한도와 가격 | 여러 물질, 저감 포함 [확인] | CO2 한도 | CO2 한도, 탄소가격, 배출 집계 | 일부 | SOx·NOx·먼지와 저감 설비가 없음 |
| 경제성에 따른 폐지 | LT에서 [일반] | 없음 (고정비를 넣어 흉내) | 자산 교체 연구가 따로 있음 | 일부 | LT가 폐지 시점을 고르지 않음 |

## 5. 수력

| 기능 | PLEXOS | PyPSA | Ragnarok | 상태 | 남은 차이 |
|---|---|---|---|---|---|
| 댐 여러 개의 물 흐름 (캐스케이드) | Storage·Waterway [확인] | 직접 조립해야 함 | 캐스케이드 모듈, 흐름 지연 포함 | 됨 | 신뢰도 계산은 방류가 하류로 넘어가는 것을 못 봄 |
| 수위에 따른 효율 변화 (낙차) | 있음 [일반] | 없음 | 낙차 고정 | 없음 | |
| 불확실한 유입에서의 물 가치 (SDDP) | 있음 [확인] | 없음 | MT의 쌍대값 하나 (유입을 아는 상태) | 없음 | 가뭄 위험이 물 가치에 반영되지 않음 |

## 6. 불확실성, 시장, 다른 에너지

| 기능 | PLEXOS | PyPSA | Ragnarok | 상태 | 남은 차이 |
|---|---|---|---|---|---|
| 2단계 확률 최적화 | 있음 [확인] | 있음 | 있음, CVaR 포함 | 됨 | 체인과 함께 쓸 수 없음 |
| 여러 단계 확률 최적화 (시나리오 나무) | 있음 [확인] | 없음 | 없음 | 없음 | |
| 과점 경쟁 | Cournot 결과 항목이 있음 [확인] | 없음 | 가격 올리기·물량 줄이기의 최선 대응 탐색, 단일 구역 | 일부 | 송전망이 있는 시장에서는 안 됨 |
| 계약, 금융 (PPA 등) | 있음 [일반] | 없음 | PPA, 머천트, 조달, 회사별 손익 | 됨 | |
| 가스망과 배관 저장(linepack) | 가스 모델과 전력-가스 동시 최적화 [확인], linepack [일반] | 링크·저장으로 조립 | 같음 | 일부 | 배관 압력과 linepack 전용 모형 없음 |
| 열, 수소 | 열 저장 [확인], 수소 [일반] | 조립 가능 | P2X 모듈 (수소, 암모니아, 메탄올, e-fuel) | 됨 | |

## 7. 송전망

| 기능 | PLEXOS | PyPSA | Ragnarok | 상태 | 남은 차이 |
|---|---|---|---|---|---|
| 직류 조류, 손실, 노드 가격 | 있음 [일반] | 있음 | 있음, 가격 분해 포함 | 됨 | |
| N-1을 지키는 최적화 | 있음 [일반] | 있음 | 있음 | 됨 | 롤링 풀이와 함께 쓰는 것은 확인하지 않음 |
| 위반되는 선로 제약만 나중에 추가 | 있음 [일반] | 없음 | 없음 | 없음 | 속도 기능. 계획에서 뺀 휴리스틱에 속함 |
| 비선형 교류 조류 | 없음 (PyPSA 2018년 논문의 비교) | 있음 | 있음 | 됨 | Ragnarok 쪽이 앞섬 |

## 8. 먼저 볼 만한 것

효과와 크기로 추린 제안. 시작하려면 따로 정해야 함.

1. **예비력 확장**: 내림 방향과 여러 상품, 그리고 체인의 MT·ST에서 쓰기. 이미 있는 모듈을 넓히는 일이고 재생에너지가 많을수록 결과가 달라짐.
2. **연료 계약과 의무 인수**: 한도 시트와 비슷한 구조라 크지 않음. LNG 계약 물량이 가격과 급전을 바꿈.
3. **실행 중 MT 계획 갱신**: 강제정지가 있을 때의 손실(모델 S 6.8 %)을 줄임.
4. **PASA의 송전 제약**: 지역별로 나눈 신뢰도. 수도권처럼 선로 뒤에 수요가 몰린 계통에서 중요.
5. **하루 전 / 실시간 번갈아 실행**: 예측 오차를 다루는 새 실행 방식. 가장 큼.

우선순위를 낮게 본 것: SDDP, 여러 단계 확률 최적화, 낙차 효과, 복합화력 구성 전환. 크거나, 필요한 자료를 구하기 어려움.

## 9. 출처 (PLEXOS [확인] 항목)

- [LT Plan Class](https://portal.energyexemplar.com/help/plexos/Main.LTPLan.html), [LT Plan - Ancillary Services](https://portal.energyexemplar.com/help/plexos/Main.LTPlan11.html)
- [PASA Class](https://portal.energyexemplar.com/help/plexos/Main.PASA.html), [MT Schedule Class](https://portal.energyexemplar.com/help/plexos/Main.MTSchedule.html), [ST Schedule Class](https://portal.energyexemplar.com/help/plexos/Main.STSchedule.html)
- [Model Class](https://portal.energyexemplar.com/help/plexos/Main.Model.html), [6.206 Release Notes](https://portal.energyexemplar.com/help/robotest/Main.6206.html) (Interleaved)
- [Unit Commitment](https://portal.energyexemplar.com/help/plexos/Article.UnitCommitment.html), [6.202 Release Notes](https://portal.energyexemplar.com/help/robotest/Main.6202.html) (단계별 열소비율 상세도)
- [6.300 Release Notes](https://portal.energyexemplar.com/help/robotest/Main.6300.html) (가스, 여러 단계 확률 최적화, 열 저장), [8.300 Release Notes](https://portal.energyexemplar.com/help/robotest/Main.8300.html) (시나리오 나무)
- [Output List](https://portal.energyexemplar.com/unified-help/plexos-cloud/assets/docs/PLEXOS%20Output%20List%20for%20In%20AppReporting.pdf) (예비력 상품, 의무 인수, 배출, Cournot)
- [Power Core Certification Course Catalog](http://portal.energyexemplar.com/help/walkme//xPert/xPert/PLEXOS%20Power%20Core%20Certification%20Course%20Catalog%20(2).pdf) (연료 가격과 운송비)
- [Stochastic Hydro Optimization](https://portal.energyexemplar.com/unified-help/plexos-desktop/assets/docs/PLEXOS_Stochastic_Hydro_Optimization_V01.pdf) (SDDP, Storage와 Waterway)
- [PyPSA 논문, arXiv 1707.09913](https://arxiv.org/pdf/1707.09913) (비선형 조류 비교)

문서는 검색 결과의 요약으로 읽었고, 일부는 옛 버전의 릴리스 노트임. 계약이나 구매 판단에 쓰려면 현재 버전 문서로 다시 확인해야 함.
