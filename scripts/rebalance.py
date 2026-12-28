"""목표 비중 파일대로 모의투자 계좌를 맞춤.

사용법:
    uv run python scripts/rebalance.py targets.json --capital 10000000            # 계획만 출력
    uv run python scripts/rebalance.py targets.json --capital 10000000 --execute  # 모의 주문

targets.json: {"as_of": "2026-12-28", "strategy": "이름", "weights": {"005930": 0.05}}
정지: outputs/rebalance/STOP 파일 생성
"""

# ruff: noqa: T201
from __future__ import annotations

import argparse
import fcntl
import json
import os
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.rebalance.kiwoom_mock import KiwoomError, MockKiwoom  # noqa: E402
from src.rebalance.plan import Limits, PlanError  # noqa: E402
from src.rebalance.runner import Runner, StoppedError  # noqa: E402
from src.utils.time import now_kst  # noqa: E402

OUT = ROOT / "outputs" / "rebalance"
MAX_DIFF = 0.03  # 이보다 크면 실패로 보고


def load_env(path: Path) -> None:
    """.env의 값을 환경변수로 등록. 이미 있는 환경변수가 우선."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        key, sep, value = line.partition("=")
        if sep and not key.lstrip().startswith("#"):
            os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


def load_targets(path: Path, days: list[tuple[str, int]]) -> dict[str, float]:
    """목표 파일 검증. 실제 거래일 기준 최근 2일 안의 파일만 허용."""
    data = json.loads(path.read_text(encoding="utf-8"))
    as_of = str(data["as_of"]).replace("-", "")
    if as_of not in {day for day, _ in days[:2]}:
        raise PlanError(f"목표 파일 기준일이 오래됨: {data['as_of']}")
    return {str(s): float(w) for s, w in data["weights"].items()}


def market_is_open(days: list[tuple[str, int]], now: datetime) -> bool:
    """09:05~15:10이고 오늘 실제로 거래된 경우만 True. 휴장·지연 개장을 거래량으로 구분."""
    day, volume = days[0]
    return day == f"{now:%Y%m%d}" and volume > 0 and "0905" <= f"{now:%H%M}" <= "1510"


def main() -> int:
    """CLI 진입점."""
    ap = argparse.ArgumentParser(description="모의투자 리밸런싱")
    ap.add_argument("targets", type=Path)
    ap.add_argument("--capital", type=int, required=True, help="사용할 최대 금액(원)")
    ap.add_argument("--max-buy", type=int, help="매수 1건 한도(원). 기본: capital의 15%%")
    ap.add_argument("--execute", action="store_true", help="모의 주문 전송")
    args = ap.parse_args()

    load_env(ROOT / ".env")
    now = now_kst()
    OUT.mkdir(parents=True, exist_ok=True)
    with (OUT / "lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("이미 실행 중")
            return 2
        broker = MockKiwoom(os.environ["KIWOOM_MOCK_APP_KEY"], os.environ["KIWOOM_MOCK_APP_SECRET"])
        try:
            broker.login()
            days = broker.trading_days(f"{now:%Y%m%d}")
            if args.execute and not market_is_open(days, now):
                print("장이 열려 있지 않아 주문하지 않음 (거래일 09:05~15:10)")
                return 2
            weights = load_targets(args.targets, days)
            max_buy = int(args.capital * 0.15) if args.max_buy is None else args.max_buy
            limits = Limits(args.capital, max_buy)
            runner = Runner(
                broker, limits, OUT / f"{now:%Y-%m-%d}.jsonl", OUT / "STOP", now=now_kst
            )
            if not args.execute:
                plan, _ = runner.plan(weights)
                for o in [*plan.sells, *plan.buys]:
                    print(f"{o.side:4s} {o.symbol} {o.quantity:>7,}주 @ {o.price:,}")
                print(f"매도 {len(plan.sells)}건, 매수 {len(plan.buys)}건 (계획만, 주문 안 함)")
                return 0
            diff = runner.execute(weights)
            worst = max(abs(d) for d in diff.values())
            print(f"실행 끝. 목표와 최대 비중 차이 {worst:.2%}")
            if worst > MAX_DIFF:
                print("목표와 차이가 큼. outputs/rebalance 기록 확인 필요")
                return 1
            return 0
        except (KiwoomError, PlanError, StoppedError) as exc:
            print(f"중단: {exc}")
            return 1
        finally:
            broker.close()


if __name__ == "__main__":
    raise SystemExit(main())
