# 키움 REST API 자동매매

- 경로: `~/personal/stock/kiwoom-autotrade`
- 스택: Python 3.12 · FastAPI · PostgreSQL · Next.js 16 · Airflow 3.1.8 · uv · Ruff
- 공개 저장소. 계좌 금액·보유 수량·계정·비밀번호를 코드·문서·커밋에 적지 않음

## 현재 상태

- 2026-06-18에 멈춤. 모의투자만 검증, 실거래 전환 이력 없음
- 재개 전 `docs/status.md`를 먼저 읽음
- 활성 전략 설정의 기준은 DB `strategy_runtime`. 시드 기준 `cross_momentum`만 켜짐. 백테스트 부진으로 교체 필요
- AI 제안 소비(PR E2)는 미착수이며 금지

## 구조

| 경로 | 역할 |
|---|---|
| `src/api/` | FastAPI 엔드포인트 |
| `src/broker/` | 키움 API 클라이언트 |
| `src/trading/` | 주문, 리스크 게이트, 전략 실행 (`orchestrator.py`) |
| `src/strategy/`, `src/screening/`, `src/backtest/` | 신호, 종목 선별, 백테스트 |
| `src/ai/` | LLM 분석. 자동 주문 경로는 연결하지 않음 |
| `scripts/live_trader.py` | 모의 자동매매 실행기 |
| `airflow/` | 데이터 수집·분석 DAG |
| `frontend/` | Next.js 화면 |

## 규칙

- 항상 적용: `.claude/rules/safety.md` (거래 안전), `.claude/rules/workflow.md` (브랜치·테스트·재빌드)
- 파일별 적용: `python.md`, `frontend.md`, `airflow.md`

## 문서

| 문서 | 내용 |
|---|---|
| `docs/status.md` | 멈춘 지점, 알려진 결함, 재개 순서, 실거래 전환 조건 |
| `docs/decisions.md` | 유효한 결정, 폐기한 전략과 수치, 사고 교훈 |
| `docs/ai-hedge/PR_E_DESIGN.md` | AI 제안 소비 설계. 착수 전 필독 |
| `docs/kiwoom-rest-api/` | 키움 공식 명세 보는 법, 호출 한도, 주의할 점 |

## 문서 관리

- 문서와 코드가 다르면 코드 기준. 같은 PR에서 문서 수정
- 새 문서보다 위 파일을 고침. 세션 로그·날짜별 결과 문서는 만들지 않음
- 끝난 내용은 지움. 이전 문서는 git 이력에서 확인
