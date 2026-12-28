"""키움 모의투자 전용 동기 클라이언트.

- 접속 주소는 모의투자 서버로 고정. 실거래 주소를 받는 인자 없음
- 숫자가 비어 있거나 깨지면 0으로 바꾸지 않고 예외 발생
- 조회만 재시도. 주문은 재전송하지 않음
- 호출 간격은 키움 홈페이지 API 가이드의 API별 한도 기준 (2026-12-28 확인)
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx

from src.rebalance.plan import Position, Snapshot

MOCK_HOST = "https://mockapi.kiwoom.com"
_ACCOUNT = "/api/dostk/acnt"
_ORDER = "/api/dostk/ordr"
_MARKET = "/api/dostk/mrkcond"
_CHART = "/api/dostk/chart"
_INTERVAL = {"kt00001": 1.1, "kt00018": 1.1}
_DEFAULT_INTERVAL = 0.4
_RATE_LIMIT_CODES = ("1700", "1701", "1702")
_SERVER_TIMEOUT = "Timeover"  # HTTP 200, 오류코드 2000으로 옴 (2026-12-28 확인)
# 접수되지 않았음이 확실한 응답: 원장 거절(RC4007 등), 입력·한도 오류(1xxx), 인증 오류(8xxx)
_REJECTED = re.compile(r"RC\d{4}|\[[18]\d{3}[:\]]")
_MAX_PAGES = 20


class KiwoomError(RuntimeError):
    """응답이 잘못됐거나 조회에 실패."""


class OrderRejectedError(KiwoomError):
    """서버가 주문을 받지 않았음이 확실한 상태."""


class OrderUnknownError(KiwoomError):
    """주문이 들어갔는지 알 수 없는 상태. 재전송 금지."""


@dataclass(frozen=True)
class Quote:
    """현재가와 상한가. 상한가가 없는 시장은 None."""

    price: int
    upper_limit: int | None


@dataclass(frozen=True)
class OpenOrder:
    """미체결 주문."""

    order_no: str
    symbol: str
    remaining: int


def _int(row: dict[str, Any], key: str) -> int:
    raw = str(row.get(key, "")).replace(",", "").strip()
    try:
        return int(raw)
    except ValueError:
        raise KiwoomError(f"{key} 값이 숫자가 아님") from None


def _symbol(raw: object) -> str:
    text = str(raw).strip().split("_")[0]
    if len(text) == 7 and text.startswith("A"):
        text = text[1:]
    if len(text) != 6:
        raise KiwoomError("종목코드 형식 오류")
    return text


class MockKiwoom:
    """모의투자 계좌 조회와 주문."""

    _order_url = _ORDER

    def __init__(
        self,
        app_key: str,
        app_secret: str,
        *,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._key = app_key
        self._secret = app_secret
        self._http = httpx.Client(base_url=MOCK_HOST, timeout=15.0, transport=transport)
        self._sleep = sleep
        self._last: dict[str, float] = {}
        self._token = ""

    def close(self) -> None:
        """연결 종료."""
        self._http.close()

    def login(self) -> None:
        """접근토큰 발급 (au10001)."""
        data = self._http.post(
            "/oauth2/token",
            json={
                "grant_type": "client_credentials",
                "appkey": self._key,
                "secretkey": self._secret,
            },
            headers={"api-id": "au10001"},
        ).json()
        token = data.get("token")
        if data.get("return_code") != 0 or not token:
            raise KiwoomError(f"로그인 실패: {data.get('return_msg')}")
        self._token = token

    def _throttle(self, api_id: str) -> None:
        wait = _INTERVAL.get(api_id, _DEFAULT_INTERVAL)
        passed = time.monotonic() - self._last.get(api_id, 0.0)
        if passed < wait:
            self._sleep(wait - passed)
        self._last[api_id] = time.monotonic()

    def _post(
        self, url: str, api_id: str, body: dict[str, str], cont_key: str = ""
    ) -> httpx.Response:
        self._throttle(api_id)
        headers = {"api-id": api_id, "authorization": f"Bearer {self._token}"}
        if cont_key:
            headers |= {"cont-yn": "Y", "next-key": cont_key}
        return self._http.post(url, json=body, headers=headers)

    def _read(
        self, url: str, api_id: str, body: dict[str, str], cont_key: str = ""
    ) -> tuple[dict[str, Any], str]:
        """조회. (본문, 다음 페이지 키) 반환. 호출 한도·연결 오류만 재시도."""
        error = ""
        for attempt in range(4):
            if attempt:
                self._sleep(2.0 * attempt)
            try:
                resp = self._post(url, api_id, body, cont_key)
                data: dict[str, Any] = resp.json()
            except (httpx.HTTPError, ValueError) as exc:
                error = type(exc).__name__
                continue
            message = str(data.get("return_msg", ""))
            if resp.status_code == 429 or any(c in message for c in _RATE_LIMIT_CODES):
                error = "호출 한도 초과"
                continue
            if _SERVER_TIMEOUT in message:
                error = "서버 응답 시간 초과"
                continue
            if resp.status_code != 200 or data.get("return_code") != 0:
                raise KiwoomError(f"{api_id} 실패: {message}")
            more = resp.headers.get("cont-yn") == "Y"
            return data, resp.headers.get("next-key", "") if more else ""
        raise KiwoomError(f"{api_id} 재시도 후 실패: {error}")

    def _read_list(
        self, url: str, api_id: str, body: dict[str, str], field: str
    ) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        key = ""
        for _ in range(_MAX_PAGES):
            data, key = self._read(url, api_id, body, key)
            page = data.get(field)
            if not isinstance(page, list):
                raise KiwoomError(f"{api_id} 응답에 {field} 없음")
            rows += page
            if not key:
                return rows
        raise KiwoomError(f"{api_id} 페이지가 너무 많음")

    def snapshot(self) -> Snapshot:
        """보유 종목(kt00018)과 주문가능금액(kt00001)."""
        rows = self._read_list(
            _ACCOUNT, "kt00018", {"qry_tp": "1", "dmst_stex_tp": "KRX"}, "acnt_evlt_remn_indv_tot"
        )
        positions: dict[str, Position] = {}
        for row in rows:
            quantity = _int(row, "rmnd_qty")
            if quantity <= 0:
                continue
            symbol = _symbol(row.get("stk_cd"))
            if symbol in positions:
                raise KiwoomError(f"{symbol} 잔고 중복")
            positions[symbol] = Position(
                quantity, _int(row, "trde_able_qty"), abs(_int(row, "cur_prc"))
            )
        deposit, _ = self._read(_ACCOUNT, "kt00001", {"qry_tp": "2"})
        return Snapshot(max(0, _int(deposit, "ord_alow_amt")), positions)

    def quote(self, symbol: str) -> Quote:
        """현재가와 상한가 (ka10007). 가격 부호는 등락 표시."""
        data, _ = self._read(_MARKET, "ka10007", {"stk_cd": symbol})
        price, upper = abs(_int(data, "cur_prc")), abs(_int(data, "upl_pric"))
        if price <= 0 or upper <= 0:
            raise KiwoomError(f"{symbol} 현재가 없음")
        return Quote(price, upper)

    def open_orders(self) -> list[OpenOrder]:
        """미체결 주문 (ka10075)."""
        rows = self._read_list(
            _ACCOUNT, "ka10075", {"all_stk_tp": "0", "trde_tp": "0", "stex_tp": "0"}, "oso"
        )
        orders: list[OpenOrder] = []
        for row in rows:
            remaining, order_no = _int(row, "oso_qty"), str(row.get("ord_no") or "").strip()
            if remaining <= 0:
                continue
            if not order_no:
                raise KiwoomError("미체결 주문번호 없음")
            orders.append(OpenOrder(order_no, _symbol(row.get("stk_cd")), remaining))
        return orders

    def trading_days(self, today: str) -> list[tuple[str, int]]:
        """KODEX200의 최근 거래일과 거래량 (ka10081). 최신순. 휴장일 달력 대신 사용."""
        data, _ = self._read(
            _CHART, "ka10081", {"stk_cd": "069500", "base_dt": today, "upd_stkpc_tp": "1"}
        )
        rows = data.get("stk_dt_pole_chart_qry")
        if not isinstance(rows, list) or len(rows) < 2:
            raise KiwoomError("거래일 조회 결과 없음")
        return [(str(r.get("dt")), _int(r, "trde_qty")) for r in rows[:5]]

    def _send(self, api_id: str, body: dict[str, str]) -> str:
        try:
            resp = self._post(self._order_url, api_id, body)
            data: dict[str, Any] = resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise OrderUnknownError(f"주문 응답 확인 불가: {type(exc).__name__}") from None
        code, order_no = data.get("return_code"), str(data.get("ord_no") or "")
        if resp.status_code == 200 and code == 0 and order_no:
            return order_no
        message = str(data.get("return_msg", ""))
        if resp.status_code < 500 and code not in (None, 0) and _REJECTED.search(message):
            raise OrderRejectedError(message)
        raise OrderUnknownError(f"주문 응답 이상 (HTTP {resp.status_code}): {message}")

    def buy_limit(self, symbol: str, quantity: int, price: int) -> str:
        """지정가 매수 (kt10000). 주문번호 반환."""
        return self._send("kt10000", self._order_body(symbol, quantity, str(price), "0"))

    def sell_market(self, symbol: str, quantity: int) -> str:
        """시장가 매도 (kt10001). 주문번호 반환."""
        return self._send("kt10001", self._order_body(symbol, quantity, "", "3"))

    def cancel(self, order: OpenOrder) -> str:
        """잔량 전부 취소 (kt10003)."""
        return self._send(
            "kt10003",
            {
                "dmst_stex_tp": "KRX",
                "orig_ord_no": order.order_no,
                "stk_cd": order.symbol,
                "cncl_qty": "0",
            },
        )

    @staticmethod
    def _order_body(symbol: str, quantity: int, price: str, kind: str) -> dict[str, str]:
        if quantity <= 0:
            raise OrderRejectedError("주문 수량이 0 이하")
        return {
            "dmst_stex_tp": "KRX",
            "stk_cd": symbol,
            "ord_qty": str(quantity),
            "ord_uv": price,
            "trde_tp": kind,
            "cond_uv": "",
        }
