# 키움증권 REST API 자동매매

키움증권 REST API로 국내주식 모의 자동매매를 실험하는 개인 프로젝트. 2026-06-18 이후 개발 중단 상태이며 실거래 전환은 지원하지 않음

- 현재 상태와 재개 순서: [docs/status.md](docs/status.md)
- 결정, 폐기한 전략, 사고 교훈: [docs/decisions.md](docs/decisions.md)
- 거래 안전 규칙: [.claude/rules/safety.md](.claude/rules/safety.md)

## 구성

| 영역 | 기술 |
|---|---|
| 백엔드 | Python 3.12, FastAPI, SQLAlchemy async, PostgreSQL 17 |
| 화면 | Next.js 16, React 19, TypeScript, Tailwind CSS 4 |
| 데이터 수집 | Airflow 3.1.8 |
| CI | GitHub Actions: 테스트, Ruff, 비밀값·의존성·코드 보안 검사 |

## 설치

Python 3.12, uv, PostgreSQL 17, Node.js가 필요

```bash
uv sync
cp .env.example .env
uv run alembic upgrade head
uv run uvicorn src.main:app --port 8000 --reload
```

```bash
cd frontend
npm install
npm run dev
```

`.env`를 채운 뒤 실행. DB 마이그레이션은 적용 대상을 확인한 뒤 실행

## 테스트

```bash
uv run pytest --cov
cd airflow && uv run pytest tests/
cd frontend && npx vitest run
```

## 전략

| 전략 | 상태 |
|---|---|
| `cross_momentum` | 모의 관찰 전. 운영 설정은 백테스트 미검증 |
| `short_swing` | 구현됨. 모의 주문·체결 미검증 |
| `multi_regime` | 폐기. 활성화 금지 |

`live_trader` 실행 전 [모의 실행 전 확인](docs/status.md#모의-실행-전-확인)을 먼저 수행

## 라이선스

MIT
