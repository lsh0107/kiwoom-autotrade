# 현재 상태

기준: 2026-06-18에 멈춘 코드. 재개 시 실제 DB와 키움 모의계좌를 다시 확인

## 가장 먼저 정할 것

**전략 교체.** `cross_momentum` 운영 설정은 2026-12-28 백테스트에서 시장보다 크게 부진. 이 전략으로 모의 관찰과 실거래를 진행하지 않음. 수치는 `decisions.md` 참고

## 멈춘 지점

| 영역 | 상태 |
|---|---|
| `cross_momentum` 모의 관찰 | 2026-06-15 시작 예정이었으나 시작 기록 없음. 시작일 재결정 필요 |
| `short_swing` 모의 실행 | 2026-06-17 30분 실행. 후보 0건으로 주문·체결 미검증 |
| Airflow | 3.1.8 이미지에 2.x 명령을 쓰는 `docker-compose.yml`. 전환 시도 후 되돌림 |
| 여러 전략 동시 운영 | 예산 전달까지 완료. 전체 자산 기준 예산, 전략별 보유·매도 권한은 미착수 |
| AI 제안 소비 (PR E2) | 미착수. 금지. 제안을 만들던 저장소는 폐기, 설계 문서는 git 이력 참고 |
| 국면 점검 | 읽기 전용 스크립트는 있음. 입력 생성기는 커밋되지 않아 유실 |

## 모의투자 주문 경로

- `scripts/rebalance.py` + `src/rebalance/` 사용. 목표 비중 파일을 받아 매도 → 체결 확인 → 매수 → 결과 대조 순으로 1회 실행
- 모의투자 서버 고정, `--execute` 없으면 계획만 출력. DB·Airflow 불필요
- 미국: `--market us --capital <달러>`. 목표 파일에 `exchanges`(ND·NY·NA) 필요. 2026-12-28 모의계좌에서 매수·종목 교체 확인. 뉴욕 시각 09:35~12:45에만 주문(조기 폐장일 대비)
- 정지: `outputs/rebalance/STOP` 파일 생성. 주문 직전마다 확인
- 주문 접수 여부가 불확실하면 재전송 없이 중단. 미체결이 남아 있으면 시작하지 않음
- `scripts/live_trader.py`는 아래 결함이 남아 있어 사용하지 않음
- 국내·미국 모의 주문의 매수·매도·체결·취소 확인 (2026-12-29)
- 장 개장 여부와 목표 파일 날짜는 휴장일 파일이 아닌 실제 거래일 조회로 판단
- 목표에 없는 보유 종목은 전량 매도 대상. 다른 용도의 보유분이 있는 계좌에 사용 금지
- 전략 미정. 시험을 통과한 전략이 목표 비중 파일을 만드는 부분은 미구현

## `live_trader` 재개 순서

기존 프로그램을 다시 쓸 때만 해당

1. Airflow 3.x 전환: `docker-compose.yml`의 `airflow webserver`, `airflow users create`, 상태 확인 경로, 실행기의 API 주소
2. `daily_candle_collection`의 수집일을 현재 시각 대신 실행 기준일로 변경
3. `scripts/preflight_data_freshness.py`로 일봉 최신성 확인. 2026-06-17 이후 일봉 보충
4. 아래 알려진 결함 중 주문 안전 항목 수정
5. `short_swing` 후보 생성과 모의 주문 전 과정 확인
6. 백테스트를 통과한 전략으로 모의 관찰 시작일 결정

4번이 끝나기 전에는 `short_swing`과 `multi_regime`을 상시 활성화하지 않음

## 알려진 결함

### 주문 안전

| 결함 | 위치 |
|---|---|
| 종목당 목표 금액을 전체 자산이 아닌 남은 현금으로 계산. 보유 비중이 클수록 목표가 작아져 필요한 종목을 줄이거나 못 삼 | `src/trading/cross_momentum_rebalance.py`의 `compute_rebalance_orders` |
| DB 세션이나 사용자 확인에 실패하면 리스크 게이트 없이 주문 진행 | `src/trading/cross_momentum_rebalance.py` |
| `strategy_runtime`의 주문 한도를 쓰지 않고 5천만 원·200건으로 고정 | `src/trading/handlers/cross_momentum_handler.py`, `cross_momentum_rebalance.py` |
| 고점 대비 손실·쿨다운 검사가 현재 전략 실행 경로에 없음 | `scripts/live_trader.py`의 orchestrator 분기 |
| 정지 파일을 전략 실행 후 대기 중에만 확인 | `scripts/live_trader.py` |
| `ACTIVE_STRATEGY`가 `cross_momentum`이 아니면 기존 보유분이 `momentum`으로 분류되어 청산 대상이 됨 | `scripts/live_trader.py` |
| DB에서 전략을 모두 꺼도 `ACTIVE_STRATEGY` 값이 있으면 시작할 때 다시 켜짐 | `scripts/live_trader.py`의 `_ensure_orchestrator` |
| `short_swing`이 기본 한도 150만 원을 사용해 큰 주문이 막힘 | `src/trading/short_swing.py` |
| 매도도 1회 한도에 걸려 큰 보유분을 못 팔 수 있음 | `src/trading/cross_momentum_rebalance.py` |

### 주문 기록과 도구

- `cross_momentum` 주문이 접수 상태에 머묾. `persist_order_filled`·`persist_order_failed`를 호출하는 곳이 없어 수동 정합성 스크립트 필요
- 2026-06-05 모의 시험에서 매도는 확인, 매수 경로는 미검증
- `scripts/run_short_swing_mock.sh`: 사후 SQL의 `side='SELL'`과 `orders.strategy`가 실제 스키마와 다름. macOS에 기본으로 없는 `timeout` 명령을 쓰고 실패를 무시
- `short_swing` 선별의 시장지수 점수는 데이터가 없어 0점 처리. ETF·스팩·우선주·관리종목 제외 필터 없음
- 지정가 3분 미체결 시 시장가 전환 미구현
- `idle in transaction` 상시 알림 없음
- `data/krx_holidays.json`은 2027년까지만 포함. 2025~2026년은 실제 거래일로 확인, 2027년은 공휴일 계산값. 매년 12월 갱신

### 백테스트 한계

- 2026-12-28까지의 저장소 내 백테스트는 상장폐지 종목 미포함, 장중 손실폭·종목별 슬리피지 미반영

## 모의 실행 전 확인

- 모의투자 설정, `.env`의 `ACTIVE_STRATEGY=cross_momentum`과 DB `strategy_runtime` 일치
- `data/.kill_switch`, 오래된 `data/.trader.pid`, 중복 `live_trader` 프로세스 없음
- 일봉 최신성 확인 통과, 잔고 API 정상, `idle in transaction` 없음
- 당일 리밸런스 실행 기록 없음
- 사용자 실행 승인

## 정지

```bash
touch data/.kill_switch
cat data/.trader.pid
```

- 파일을 감지하면 `cross_momentum` 외 보유분을 청산하고 종료. 단순 일시정지가 아님
- `cross_momentum` 보존은 보유분이 올바르게 분류됐을 때만 유효
- `Ctrl+C`도 청산 경로를 탈 수 있음
- 정지 파일을 지우지 않으면 다음 실행 직후 다시 청산. 원인 확인과 사용자 승인 후 제거

## 즉시 중단 조건

- 실거래 주문, `ai_hedge` 결정의 매매 반영, 자격 증명 로그 노출
- `idle in transaction` 5분 이상, `broker_credentials` 잠금 30초 초과, 토큰 재발급 시간당 3회 초과
- 브로커 주문번호 누락 5% 초과, 체결 수량이 주문 수량 초과
- 일일 주문 200건 초과 시도, 예상하지 못한 컨테이너 재시작

## 모의 관찰 통과 기준

- 15영업일 동안 위 중단 조건 0건
- 매수·매도 각 5회 이상, 체결률 70% 이상. 표본이 부족하면 실패가 아니라 기간 연장
- 4주 누적 수익 양수, Sharpe 1.0 이상, IR 0.3 이상, API 오류 0회
- 최대 손실폭: 기존 문서의 기준이 -25%와 -10%로 서로 다름. 관찰 시작 전 확정 필요

## 실거래 전환 조건

현재는 전환 불가. `live_trader`가 모의 서버로 고정되어 있고 전환 절차가 완성되지 않음

- 모의 관찰 통과, 주문 안전 결함 해소, 사용자 명시 승인
- 실거래용 2단계 인증 구현
- 매도 대금 T+2 결제 반영. 현재 `t2_settlement` 기본값은 `False`
- 전체 자금의 10~20%로 시작, 1주 관찰 후 증액 판단

| 설정 | 모의 | 실거래 |
|---|---:|---:|
| 신규 매수 중단 | -5% | -3% |
| 전량 청산 | -7% | -5% |
| 주간 투자금 축소 | -6% | -4% |
| 연속 손절 중단 | 3회 | 2회 |
| 10분 손실 중단 | -1.5% | -1.0% |
| 일일 주문 중단 | 40건 | 20건 |

모의투자로 되돌리는 조건: 4주 수익이 기대치의 50% 미만, 손실폭이 백테스트의 1.5배 초과, 승률 25% 미만, API 장애 3회 이상
