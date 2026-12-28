"""키움 미국주식 모의투자 전용 클라이언트.

로그인·재시도·주문 1회 전송 규칙은 국내용 MockKiwoom과 같음.
금액은 모두 센트 단위 정수. 국내와 계좌·키가 따로임.
종목코드의 클래스 구분은 소문자 (예: 버크셔 B = BRKb).
"""

from __future__ import annotations

from collections.abc import Callable
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

import httpx

from src.rebalance.kiwoom_mock import (
    KiwoomError,
    MockKiwoom,
    OpenOrder,
    OrderRejectedError,
    Quote,
    _int,
)
from src.rebalance.plan import Position, Snapshot

EXCHANGES = ("ND", "NY", "NA")
_ACCOUNT = "/api/us/acnt"
_CALENDAR = ("NY", "SPY")
_EXCHANGE_NAMES = {"나스닥": "ND", "뉴욕": "NY"}  # 모의 잔고 응답에서 확인한 이름


def _cents(row: dict[str, Any], key: str) -> int:
    raw = str(row.get(key, "")).replace(",", "").strip()
    try:
        value = Decimal(raw)
        return int((value * 100).to_integral_value(ROUND_HALF_UP))
    except (InvalidOperation, ValueError, OverflowError):
        raise KiwoomError(f"{key} 값이 숫자가 아님") from None


def _ticker(raw: object) -> str:
    text = str(raw or "").strip()
    if not text:
        raise KiwoomError("종목코드 없음")
    return text


def us_buy_limit_price(price: int, _upper_limit: int | None, slip: float = 0.01) -> int:
    """현재가보다 slip만큼 높은 지정가(센트). 미국은 상한가 없음."""
    return int(price * (1 + slip))


class MockKiwoomUS(MockKiwoom):
    """미국 모의투자 계좌 조회와 주문. exchanges는 종목별 거래소 코드(ND·NY·NA)."""

    _order_url = "/api/us/ordr"

    def __init__(
        self,
        app_key: str,
        app_secret: str,
        exchanges: dict[str, str],
        *,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        extra = {} if sleep is None else {"sleep": sleep}
        super().__init__(app_key, app_secret, transport=transport, **extra)
        self._exchanges = dict(exchanges)

    def _exchange(self, symbol: str) -> str:
        exchange = self._exchanges.get(symbol)
        if exchange not in EXCHANGES:
            raise OrderRejectedError(f"{symbol} 거래소를 알 수 없음")
        return exchange

    def snapshot(self) -> Snapshot:
        """보유 종목(ust21070)과 달러 주문가능금액(ust21110)."""
        positions: dict[str, Position] = {}
        # 명세와 달리 stex_tp만 넣으면 종목코드 누락으로 거절됨 (2026-12-28 확인). 전체 조회 후 구분
        for row in self._read_list(_ACCOUNT, "ust21070", {}, "result_list"):
            quantity = _int(row, "poss_qty")  # qty는 결제가 끝난 수량
            if quantity <= 0:
                continue
            symbol = _ticker(row.get("stk_cd"))
            if symbol in positions:
                raise KiwoomError(f"{symbol} 잔고 중복")
            exchange = _EXCHANGE_NAMES.get(str(row.get("stex_nm", "")).strip())
            if exchange:
                self._exchanges[symbol] = exchange
            elif symbol not in self._exchanges:
                raise KiwoomError(f"{symbol} 거래소 이름을 알 수 없음: {row.get('stex_nm')}")
            positions[symbol] = Position(
                quantity, _int(row, "sell_alowq"), abs(_cents(row, "now_pric"))
            )
        rows = self._read_list(_ACCOUNT, "ust21110", {}, "result_list")
        usd = [r for r in rows if r.get("crnc_code") == "USD"]
        if len(usd) != 1:
            raise KiwoomError("달러 예수금 없음")
        return Snapshot(max(0, _cents(usd[0], "fc_ord_alowa")), positions)

    def quote(self, symbol: str) -> Quote:
        """현재가 (usa20100). 가격 부호는 등락 표시."""
        body = {"stex_tp": self._exchange(symbol), "stk_cd": symbol}
        data, _ = self._read("/api/us/mrkcond", "usa20100", body)
        price = abs(_cents(data, "cur_prc"))
        if price <= 0:
            raise KiwoomError(f"{symbol} 현재가 없음")
        return Quote(price, None)

    def open_orders(self) -> list[OpenOrder]:
        """미체결 주문 (ust21050)."""
        orders: list[OpenOrder] = []
        for row in self._read_list(_ACCOUNT, "ust21050", {}, "result_list"):
            remaining, order_no = _int(row, "ord_remnq"), str(row.get("ord_no") or "").strip()
            if remaining <= 0:
                continue
            if not order_no:
                raise KiwoomError("미체결 주문번호 없음")
            orders.append(OpenOrder(order_no, _ticker(row.get("stk_cd")), remaining))
        return orders

    def trading_days(self, today: str) -> list[tuple[str, int]]:
        """SPY의 최근 거래일과 거래량 (usa06012). 최신순. today는 뉴욕 날짜."""
        exchange, symbol = _CALENDAR
        body = {
            "stex_tp": exchange,
            "stk_cd": symbol,
            "strt_dt": today,
            "upd_stkpc_tp": "1",
            "exrt_appl_tp": "0",
        }
        data, _ = self._read("/api/us/chart", "usa06012", body)
        rows = data.get("result_list")
        if not isinstance(rows, list) or len(rows) < 2:
            raise KiwoomError("거래일 조회 결과 없음")
        return [(str(r.get("dt")), _int(r, "acc_trde_qty")) for r in rows[:5]]

    def buy_limit(self, symbol: str, quantity: int, price: int) -> str:
        """지정가 매수 (ust20000). price는 센트."""
        return self._send(
            "ust20000", self._us_body(symbol, quantity, f"{price // 100}.{price % 100:02d}", "00")
        )

    def sell_market(self, symbol: str, quantity: int) -> str:
        """시장가 매도 (ust20001)."""
        return self._send("ust20001", self._us_body(symbol, quantity, "", "03"))

    def cancel(self, order: OpenOrder) -> str:
        """잔량 전부 취소 (ust20003)."""
        return self._send(
            "ust20003",
            {
                "orig_ord_no": order.order_no,
                "stex_tp": self._exchange(order.symbol),
                "stk_cd": order.symbol,
            },
        )

    def _us_body(self, symbol: str, quantity: int, price: str, kind: str) -> dict[str, str]:
        if quantity <= 0:
            raise OrderRejectedError("주문 수량이 0 이하")
        return {
            "stex_tp": self._exchange(symbol),
            "stk_cd": symbol,
            "ord_qty": str(quantity),
            "ord_uv": price,
            "trde_tp": kind,
        }
