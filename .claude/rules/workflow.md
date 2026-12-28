# 작업 규칙

## 브랜치와 PR

- `main`에서 작업 브랜치 생성 → PR → `main`. `main` 직접 push 금지
- 병합은 사용자 지시 후. CI 실패·진행 중에는 병합 금지
- 커밋: `feat(모듈): 한글 설명` (`feat`, `fix`, `refactor`, `test`, `docs`, `chore`, `ci`)
- 관련 파일만 스테이징
- 주문·권한·DB 변경 PR에는 위험 영향과 테스트 결과 기재

## 테스트

- 코드 변경에는 관련 테스트, 버그 수정에는 재발 방지 테스트 포함
- 외부 API는 mock 사용. 테스트에서 키움 서버 호출 금지
- 커버리지 85% 미만이면 CI 실패
- 주문·체결·취소·권한 변경은 상태 전이 테스트 포함
- AI 결정 관련 변경은 자동 승인 제외, `applied` 기준, `block_buy` 동작 회귀 확인

```bash
uv run pytest tests/<범위> -q
uv run pytest -q
uv run pre-commit run --all-files
cd frontend && npx vitest run
```

## 병합 후 재빌드

- 컨테이너를 운영 중일 때만 `bash scripts/post_merge_rebuild.sh REF_BEFORE REF_AFTER`
- 변경 경로에 따라 backend·frontend만 재빌드
- Airflow 재시작과 DB 마이그레이션은 자동 실행하지 않음
