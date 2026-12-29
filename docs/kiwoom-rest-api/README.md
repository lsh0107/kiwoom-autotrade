# 키움 REST API

- 기준: [키움 홈페이지 API 가이드](https://openapi.kiwoom.com/guide/apiguide). 응답 항목을 여기에 옮겨 적지 않음
- 이전 문서는 PDF 자동 추출본. 2026-12-28 대조에서 112개 중 86개가 응답 항목 누락 등으로 달라 삭제

## 명세 보는 법

```bash
uv run python scripts/kiwoom_spec.py update        # 홈페이지에서 최신 명세 저장 (커밋 안 함)
uv run python scripts/kiwoom_spec.py show kt00018  # API 하나의 요청·응답 항목
uv run python scripts/kiwoom_spec.py check         # 코드가 쓰는 항목이 명세와 맞는지 확인
```

키움 API 코드를 고치기 전에 `update`, 고친 뒤 `check` 실행. 새 API나 항목을 쓰면 스크립트의 `USED`에 추가

## 접속

| 항목 | 값 |
|---|---|
| 실거래 | `https://api.kiwoom.com` |
| 모의투자 | `https://mockapi.kiwoom.com`. 국내(KRX)와 미국은 모의 계좌·앱 키가 따로임 (`KIWOOM_MOCK_*`, `KIWOOM_MOCK_US_*`) |
| WebSocket | 같은 호스트의 `:10000/api/dostk/websocket` |
| 방식 | 모두 POST. 헤더 `api-id`, `authorization: Bearer <토큰>` |
| 다음 페이지 | 응답 헤더 `cont-yn: Y`이면 `cont-yn`과 `next-key`를 요청 헤더에 넣어 재요청 |

## 사용 중인 API

호출 한도는 API별로 따로 적용. 2026-12-28 홈페이지 기준

| API | 용도 | 한도 |
|---|---|---|
| `au10001` | 토큰 발급 | 초당 5회 |
| `kt10000` / `kt10001` / `kt10003` | 매수 / 매도 / 취소 | 초당 5회 |
| `ka10075` | 미체결 | 초당 5회 |
| `ka10085` | 계좌수익률 | 초당 5회 |
| `kt00001` | 예수금, 주문가능금액 | **초당 1회** |
| `kt00018` | 잔고, 매매가능수량 | **초당 1회** |
| `ka10004` / `ka10007` / `ka10086` | 호가 / 현재가 / 일별주가 | 초당 3회 |
| `ka10080` / `ka10081` | 분봉 / 일봉 | 초당 3회 |
| 실시간 시세 | 체결·잔고 등 | 200종목 (국내·미국 합산) |

## 주의할 점

- 가격의 `+`·`-`는 등락 표시. 가격으로 쓸 때 부호 제거
- 잔고의 종목코드는 `A005930`처럼 앞에 `A`가 붙을 수 있음
- 매매구분 명세값은 보통 `0`, 시장가 `3`. `src/broker`는 `00`·`03`을 보내며 2026-06-05 모의 매도는 접수 확인
- `src/broker`의 `get_balance`는 첫 페이지만 읽음. 보유 종목이 많으면 누락 가능. `src/rebalance`는 모든 페이지 조회
- 미국 잔고(`ust21070`): `stex_tp`만 넣으면 종목코드 누락 오류. 전체를 조회한 뒤 `stex_nm`(나스닥·뉴욕)으로 구분. 보유 수량은 `poss_qty`
- 미국 종목코드: 클래스 구분은 소문자(버크셔 B = `BRKb`), SPY 거래소는 NY. 모의에서 매매가 안 되는 종목 있음(`BRKb`, RC4007)
- 모의 서버 호출 한도는 명세(초당 3~5회)와 달리 API별 초당 1회. 넘으면 `[1700: ... 유량=1]`로 거절 (`kt10000`에서 확인)
- 모의 서버는 가끔 HTTP 200에 `[2000](1:Timeover response)`를 반환. 주문에서 받으면 접수 여부를 알 수 없으므로 재전송 금지
- 상장폐지 종목의 과거 일봉은 `ka10081`로 받을 수 없음

`live-test-results.json`: 2026-03-09 모의 서버 시험 결과. `scripts/test_kiwoom_live.py`가 덮어씀
