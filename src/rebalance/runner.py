"""매도 → 체결 확인 → 매수 → 체결 확인 → 결과 대조.

계좌 상태는 항상 증권사 조회값을 기준으로 삼음. 중간에 멈춰도 다시 실행하면
실제 보유와 목표의 차이만 주문하고, 미체결이 남아 있으면 시작하지 않아 중복 주문을 막음.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Any, Protocol

from src.rebalance.kiwoom_mock import (
    KiwoomError,
    OpenOrder,
    OrderRejectedError,
    OrderUnknownError,
    Quote,
)
from src.rebalance.plan import Limits, Order, Plan, Snapshot, buy_limit_price, make_plan

_MAX_REJECTS = 3


class Broker(Protocol):
    """runner가 쓰는 증권사 기능."""

    def snapshot(self) -> Snapshot: ...
    def quote(self, symbol: str) -> Quote: ...
    def open_orders(self) -> list[OpenOrder]: ...
    def buy_limit(self, symbol: str, quantity: int, price: int) -> str: ...
    def sell_market(self, symbol: str, quantity: int) -> str: ...
    def cancel(self, order: OpenOrder) -> str: ...


class StoppedError(RuntimeError):
    """안전 조건에 걸려 중단."""


class Runner:
    """리밸런싱 1회 실행."""

    def __init__(
        self,
        broker: Broker,
        limits: Limits,
        journal: Path,
        stop_file: Path,
        *,
        sleep: Callable[[float], None] = time.sleep,
        now: Callable[[], datetime] = datetime.now,
        fill_checks: int = 30,
        limit_price: Callable[[int, int | None], int] = buy_limit_price,
    ) -> None:
        self._broker = broker
        self._limits = limits
        self._journal = journal
        self._stop_file = stop_file
        self._sleep = sleep
        self._now = now
        self._fill_checks = fill_checks
        self._limit_price = limit_price
        self._rejects = 0

    def _log(self, event: str, **data: Any) -> None:
        self._journal.parent.mkdir(parents=True, exist_ok=True)
        line = {"at": self._now().isoformat(timespec="seconds"), "event": event, **data}
        with self._journal.open("a", encoding="utf-8") as f:
            f.write(json.dumps(line, ensure_ascii=False) + "\n")

    def _check_stop(self) -> None:
        if self._stop_file.exists():
            self._log("stopped")
            raise StoppedError(f"정지 파일 있음: {self._stop_file}")

    def plan(self, weights: dict[str, float]) -> tuple[Plan, dict[str, Quote]]:
        """현재 계좌 기준 주문 계획. 주문은 보내지 않음."""
        snapshot = self._broker.snapshot()
        quotes = {s: self._broker.quote(s) for s in weights}
        prices = {s: q.price for s, q in quotes.items()}
        return make_plan(snapshot, weights, prices, self._limits), quotes

    def execute(self, weights: dict[str, float]) -> dict[str, float]:
        """실제 모의 주문. 종목별 (실제 비중 - 목표 비중) 반환."""
        self._check_stop()
        if self._broker.open_orders():
            raise StoppedError("미체결 주문이 남아 있어 시작하지 않음")
        first, _ = self.plan(weights)
        self._log("start", sells=len(first.sells), buys=len(first.buys))

        expected = self._quantities()
        for order in first.sells:
            if self._send(order, partial(self._broker.sell_market, order.symbol, order.quantity)):
                expected[order.symbol] -= order.quantity
        if first.sells:
            self._settle(expected)

        # 매도 체결 후 실제 현금으로 다시 계산. 두 번째 계획의 매도는 실행하지 않음
        second, quotes = self.plan(weights)
        cash = self._broker.snapshot().cash
        expected = self._quantities()
        for order in second.buys:
            quote = quotes[order.symbol]
            price = self._limit_price(quote.price, quote.upper_limit)
            quantity = min(order.quantity, cash // price)
            if quantity < order.quantity:
                self._log("buy_reduced", symbol=order.symbol, want=order.quantity, qty=quantity)
            if quantity <= 0:
                continue
            sized = Order(order.symbol, "buy", quantity, price)
            if self._send(sized, partial(self._broker.buy_limit, order.symbol, quantity, price)):
                cash -= quantity * price
                expected[order.symbol] = expected.get(order.symbol, 0) + quantity
        if second.buys:
            self._settle(expected)
        return self._reconcile(weights)

    def _quantities(self) -> dict[str, int]:
        return {s: p.quantity for s, p in self._broker.snapshot().positions.items()}

    def _send(self, order: Order, call: Callable[[], str]) -> bool:
        self._check_stop()
        info = {"symbol": order.symbol, "side": order.side, "qty": order.quantity}
        self._log("intent", **info, price=order.price)
        try:
            order_no = call()
        except OrderRejectedError as exc:
            self._rejects += 1
            self._log("rejected", **info, reason=str(exc))
            if self._rejects >= _MAX_REJECTS:
                raise StoppedError(f"주문 거부 {self._rejects}건으로 중단: {exc}") from exc
            return False
        except OrderUnknownError as exc:
            self._log("unknown", **info, reason=str(exc))
            raise StoppedError("주문 접수 여부를 알 수 없어 중단. 미체결·잔고 확인 필요") from exc
        self._log("accepted", **info, order_no=order_no)
        return True

    def _settle(self, expected: dict[str, int]) -> None:
        """체결 확인. 미체결이 없고 잔고 수량까지 맞아야 통과. 늦으면 잔량 취소."""
        try:
            self._wait_filled(expected)
        except KiwoomError as exc:
            self._log("settle_failed", reason=str(exc))
            raise StoppedError(f"체결 확인 실패, 미체결이 남아 있을 수 있음: {exc}") from exc

    def _wait_filled(self, expected: dict[str, int]) -> None:
        orders: list[OpenOrder] = []
        for _ in range(self._fill_checks):
            self._sleep(2.0)  # 접수 직후에는 미체결 조회에 아직 안 보일 수 있음
            orders = self._broker.open_orders()
            if not orders:
                actual = self._quantities()
                if all(actual.get(s, 0) == q for s, q in expected.items()):
                    return
        if not orders:
            raise StoppedError("미체결은 없으나 잔고가 주문 결과와 달라 중단")
        for order in orders:
            try:
                self._broker.cancel(order)
                self._log("cancelled", symbol=order.symbol, qty=order.remaining)
            except OrderRejectedError as exc:  # 취소 직전에 체결된 경우 포함
                self._log("cancel_rejected", symbol=order.symbol, reason=str(exc))
            except OrderUnknownError as exc:
                self._log("cancel_unknown", symbol=order.symbol, reason=str(exc))
        self._sleep(2.0)
        if self._broker.open_orders():
            raise StoppedError("취소 후에도 미체결이 남아 중단")

    def _reconcile(self, weights: dict[str, float]) -> dict[str, float]:
        snapshot = self._broker.snapshot()
        base = min(snapshot.equity, self._limits.capital)
        if base <= 0:
            raise StoppedError("평가 자산이 0")
        actual = {s: p.quantity * p.price / base for s, p in snapshot.positions.items()}
        diff = {s: round(actual.get(s, 0.0) - weights.get(s, 0.0), 4) for s in {*actual, *weights}}
        self._log("done", max_diff=max(abs(d) for d in diff.values()), positions=len(actual))
        return diff
