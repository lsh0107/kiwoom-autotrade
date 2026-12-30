"""미국 모의투자 클라이언트와 실행 조건 검증. 응답 형식은 2026-12-28 모의 서버 기준."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest

from scripts.rebalance import load_exchanges, market_is_open
from src.rebalance.kiwoom_mock import KiwoomError, OpenOrder, OrderRejectedError, OrderUnknownError
from src.rebalance.kiwoom_us_mock import MockKiwoomUS, us_buy_limit_price
from src.rebalance.plan import Limits, PlanError, Position
from src.rebalance.runner import Runner

NY = ZoneInfo("America/New_York")
USD = {"crnc_code": "USD", "fc_ord_alowa": "99860.103"}
CNY = {"crnc_code": "CNY", "fc_ord_alowa": "600000.000"}
NVDA = {
    "stk_cd": "NVDA",
    "stex_nm": "나스닥",
    "qty": "000000000000",
    "poss_qty": "000000000003",
    "sell_alowq": "000000000002",
    "now_pric": "138.3700",
}


def client(
    handler: Callable[[httpx.Request], httpx.Response], exchanges: dict[str, str] | None = None
) -> MockKiwoomUS:
    return MockKiwoomUS(
        "k",
        "s",
        exchanges or {"KO": "NY"},
        transport=httpx.MockTransport(handler),
        sleep=lambda _: None,
    )


def account(rows: list[dict[str, str]], cash: list[dict[str, str]]) -> MockKiwoomUS:
    def handler(req: httpx.Request) -> httpx.Response:
        assert req.url.host == "mockapi.kiwoom.com"
        result = rows if req.headers["api-id"] == "ust21070" else cash
        return httpx.Response(200, json={"return_code": 0, "result_list": result})

    return client(handler)


def test_snapshot_uses_held_quantity_and_usd_cash_in_cents() -> None:
    snap = account([NVDA], [CNY, USD]).snapshot()
    assert snap.cash == 9_986_010
    assert snap.positions == {"NVDA": Position(3, 2, 13_837)}


@pytest.mark.parametrize(
    ("rows", "cash"),
    [
        ([], [CNY]),
        ([], [{"crnc_code": "USD", "fc_ord_alowa": ""}]),
        ([{**NVDA, "now_pric": "NaN"}], [USD]),
        ([{**NVDA, "stex_nm": "모르는 곳"}], [USD]),
        ([NVDA, NVDA], [USD]),
    ],
)
def test_bad_account_data_is_error(rows: list[dict[str, str]], cash: list[dict[str, str]]) -> None:
    with pytest.raises(KiwoomError):
        account(rows, cash).snapshot()


def test_orders_send_dollars_and_exchange_once() -> None:
    sent: list[dict[str, str]] = []

    def ok(req: httpx.Request) -> httpx.Response:
        assert req.url.path == "/api/us/ordr"
        sent.append(json.loads(req.content))
        return httpx.Response(200, json={"return_code": 0, "ord_no": "000000123"})

    c = client(ok)
    c.buy_limit("KO", 2, 9_405)
    c.sell_market("KO", 2)
    c.cancel(OpenOrder("000000123", "KO", 2))
    assert (sent[0]["stex_tp"], sent[0]["ord_uv"], sent[0]["trde_tp"]) == ("NY", "94.05", "00")
    assert (sent[1]["ord_uv"], sent[1]["trde_tp"]) == ("", "03")
    assert sent[2] == {"orig_ord_no": "000000123", "stex_tp": "NY", "stk_cd": "KO"}
    with pytest.raises(OrderRejectedError):
        c.buy_limit("UNKNOWN", 1, 100)
    assert len(sent) == 3


def test_order_timeout_is_not_resent() -> None:
    seen: list[int] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(1)
        raise httpx.ReadTimeout("t", request=req)

    with pytest.raises(OrderUnknownError):
        client(handler).buy_limit("KO", 1, 100)
    assert len(seen) == 1


def test_runner_rebalances_us_account(tmp_path: Path) -> None:
    """목표에 없는 보유를 팔고 센트 단위 지정가로 매수."""
    held, cash = {"NVDA": 10}, [100_000]
    price = {"NVDA": 10_000, "KO": 5_000}
    names = {"NVDA": "나스닥", "KO": "뉴욕"}

    def handler(req: httpx.Request) -> httpx.Response:
        api, body = req.headers["api-id"], json.loads(req.content)
        out: dict[str, Any] = {"return_code": 0}
        symbol = body.get("stk_cd", "")
        if api == "ust21070":
            out["result_list"] = [
                {
                    "stk_cd": s,
                    "stex_nm": names[s],
                    "poss_qty": str(q),
                    "sell_alowq": str(q),
                    "now_pric": f"{price[s] / 100:.4f}",
                }
                for s, q in held.items()
                if q
            ]
        elif api == "ust21110":
            out["result_list"] = [{"crnc_code": "USD", "fc_ord_alowa": f"{cash[0] / 100:.3f}"}]
        elif api == "ust21050":
            out["result_list"] = []
        elif api == "usa20100":
            out["cur_prc"] = f"-{price[symbol] / 100:.4f}"
        else:
            sign = 1 if api == "ust20000" else -1
            held[symbol] = held.get(symbol, 0) + sign * int(body["ord_qty"])
            cash[0] -= sign * int(body["ord_qty"]) * price[symbol]
            if sign == 1:
                assert body["ord_uv"] == "50.50"
            out["ord_no"] = "1"
        return httpx.Response(200, json=out)

    limits = Limits(200_000, 200_000, cash_buffer=0.0, min_trade_amount=10_000)
    runner = Runner(
        client(handler),
        limits,
        tmp_path / "j",
        tmp_path / "STOP",
        sleep=lambda _: None,
        limit_price=us_buy_limit_price,
    )
    assert runner.execute({"KO": 0.5}) == {"KO": 0.0}
    assert held == {"NVDA": 0, "KO": 20}


def test_us_hours_and_exchanges(tmp_path: Path) -> None:
    days = [("20261228", 100), ("20261224", 100)]
    assert market_is_open(days, datetime(2026, 12, 28, 9, 40, tzinfo=NY), "us")
    assert not market_is_open(days, datetime(2026, 12, 28, 13, 5, tzinfo=NY), "us")
    assert not market_is_open(days, datetime(2026, 12, 29, 9, 40, tzinfo=NY), "us")
    path = tmp_path / "t.json"
    path.write_text('{"weights": {"KO": 0.1}, "exchanges": {"KO": "NY"}}')
    assert load_exchanges(path) == {"KO": "NY"}
    path.write_text('{"weights": {"KO": 0.1}, "exchanges": {}}')
    with pytest.raises(PlanError):
        load_exchanges(path)
