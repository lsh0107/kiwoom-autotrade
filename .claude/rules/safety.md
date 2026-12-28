# 거래 안전 규칙

항상 적용. "코드 강제"가 아닌 항목은 작업자가 지켜야 하는 약속.

## 사용자 확인 필수

- 실거래 전환, 실거래 자격 증명 등록, `ALLOW_REAL_TRADING` 변경
- 주문·취소·정정·체결 정합성·리스크 게이트·`live_trader` 동작 변경
- `live_trader` 실행, 전략 활성화, `data/.kill_switch` 제거
- 새 브로커 API 호출, AI 제안 소비(PR E2) 착수
- `alembic upgrade`, 데이터 삭제·대량 수정
- 비밀값·`.env` 변경, force push, CI 우회 병합

## 모의투자 기본

- 기본값은 모의투자 (`src/config/settings.py`, 코드 강제)
- `live_trader`는 모의 서버 주소와 `is_mock=True`로 고정 (코드 강제). 사용자 확인 없이 바꾸지 않음
- 실거래 자격 증명 저장은 `allow_real_trading`과 확인 문구가 모두 필요 (`src/api/v1/settings.py`, 코드 강제). 통과하면 주문 API가 실서버를 사용
- `KIWOOM_IS_MOCK`은 안전 스위치가 아님. `live_trader`에서는 DB 표기만 바꾸고, `scripts/reconcile_*.py`에서는 실거래 자격 증명을 고르게 함

## AI 판단과 주문 분리

- AI·LLM은 주문 API를 직접 호출하지 않음
- `USE_LLM_DECISIONS`는 `false` 유지. 켜면 LLM 결정이 사람 확인 없이 자동 승인됨
- `ai_hedge` 출처는 자동 승인 제외 (`src/trading/llm_auto_approval.py`, 코드 강제)
- `boost_buy`·`review_sell`·`boost_sell`은 저장만 허용. 매매에 반영하지 않음
- `applied` 표시는 실제 종목 목록이나 주문에 반영된 결정에만 사용
- LLM이 주문을 만드는 `src/ai/engine.py`와 `src/config/scheduler.py`는 호출처가 없음. 다시 연결하지 않음

## 잔고와 주문

- 보유 종목과 주문 가능 금액은 키움 응답이 기준. DB 주문 합산만으로 계산하지 않음
- 잔고·주문 실패를 정상값으로 대체하지 않음. 오류로 반환하거나 중단
- 보유 조회 실패 시 매도 생략, 취소 실패 시 주문 상태 유지
- 주문 금액·일일 횟수·장 시간·가격제한폭 검사를 우회하지 않음. 현재 빈틈은 `docs/status.md` 참고
- 금액은 정수(원), 시각은 `Asia/Seoul`, 종목코드는 검증 후 사용
- 주문은 종목·수량·가격·모의 여부를 로그에 남김

## 보안

- 비밀값은 `.env` 또는 암호화된 DB에만 저장. 로그에는 마스킹
- 자격 증명을 명령줄 인자로 넘기지 않음
- 외부 호출은 timeout과 실패 처리 필수
- `outputs/regime/`은 계좌 정보를 포함하므로 커밋 금지

## 주문·권한·DB 변경 완료 전 확인

- 실제 주문·잔고·체결·권한 상태를 바꾸는가
- DB와 브로커 상태가 어긋나면 어떻게 되는가
- 실패가 성공처럼 보이는 경로가 있는가
- timeout·재시도·중복 실행에도 안전한가
- 다른 사용자나 다른 전략의 보유분에 영향을 주는가
- 모의 결과를 실거래 결과처럼 말하고 있지 않은가
