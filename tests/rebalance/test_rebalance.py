"""모의투자 리밸런서: 계획·주문 안전·클라이언트 검증."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import pytest

from scripts.rebalance import load_targets, market_is_open
from src.rebalance.kiwoom_mock import (
    MOCK_HOST,
    KiwoomError,
    MockKiwoom,
    OpenOrder,
    OrderRejectedError,
    OrderUnknownError,
    Quote,
)
from src.rebalance.plan import (
    Limits,
    PlanError,
    Position,
    Snapshot,
    buy_limit_price,
    make_plan,
)
from src.rebalance.runner import Runner, StoppedError

KST = ZoneInfo("Asia/Seoul")
REJECTED = {"return_code": 20, "return_msg": "[2000](RC4007:매매불가 종목)"}
TIMEOVER = {"return_code": 20, "return_msg": "[2000](1:Timeover response)"}
LIMITS = Limits(capital=10_000_000, max_buy_amount=6_000_000, cash_buffer=0.0)


class FakeBroker:
    """시장가·지정가 주문이 바로 체결되는 계좌."""

    def __init__(self, cash: int, held: dict[str, int], prices: dict[str, int]) -> None:
        self.cash, self.held, self.prices = cash, dict(held), prices
        self.calls: list[tuple[str, str, int]] = []
        self.pending: list[OpenOrder] = []
        self.fail: Exception | None = None
        self.fill = True
        self.cancel_works = True

    def snapshot(self) -> Snapshot:
        return Snapshot(
            self.cash, {s: Position(q, q, self.prices[s]) for s, q in self.held.items() if q}
        )

    def quote(self, symbol: str) -> Quote:
        return Quote(self.prices[symbol], int(self.prices[symbol] * 1.3))

    def open_orders(self) -> list[OpenOrder]:
        return list(self.pending)

    def _order(self, side: str, symbol: str, quantity: int, sign: int) -> str:
        self.calls.append((side, symbol, quantity))
        if self.fail:
            raise self.fail
        if self.fill:
            self.held[symbol] = self.held.get(symbol, 0) + sign * quantity
            self.cash -= sign * quantity * self.prices[symbol]
        else:
            self.pending.append(OpenOrder(str(len(self.calls)), symbol, quantity))
        return str(len(self.calls))

    def buy_limit(self, symbol: str, quantity: int, price: int) -> str:
        assert quantity * price <= self.cash
        return self._order("buy", symbol, quantity, 1)

    def sell_market(self, symbol: str, quantity: int) -> str:
        return self._order("sell", symbol, quantity, -1)

    def cancel(self, order: OpenOrder) -> str:
        if self.cancel_works:
            self.pending.remove(order)
        return "9"


def make_runner(broker: FakeBroker, tmp_path: Path, limits: Limits = LIMITS) -> Runner:
    return Runner(
        broker, limits, tmp_path / "j.jsonl", tmp_path / "STOP", sleep=lambda _: None, fill_checks=2
    )


def events(tmp_path: Path) -> list[str]:
    return [json.loads(x)["event"] for x in (tmp_path / "j.jsonl").read_text().splitlines()]


# ── 계획 ──


def test_target_uses_total_equity_not_remaining_cash() -> None:
    """현금이 적어도 보유 평가액을 합친 전체 자산으로 목표를 계산."""
    snap = Snapshot(1_000_000, {"A": Position(90, 90, 100_000)})
    plan = make_plan(snap, {"A": 0.5, "B": 0.5}, {"A": 100_000, "B": 100_000}, LIMITS)
    assert [(o.symbol, o.quantity) for o in plan.sells] == [("A", 40)]
    assert [(o.symbol, o.quantity) for o in plan.buys] == [("B", 50)]


def test_capital_caps_investment() -> None:
    plan = make_plan(Snapshot(500_000_000, {}), {"A": 0.5}, {"A": 1_000}, LIMITS)
    assert plan.buys[0].quantity == 5_000


def test_sell_is_never_blocked_by_buy_limit() -> None:
    snap = Snapshot(0, {"X": Position(1_000, 1_000, 100_000)})
    plan = make_plan(snap, {"A": 0.1}, {"A": 1_000}, LIMITS)
    assert plan.sells[0].quantity == 1_000


@pytest.mark.parametrize(
    ("weights", "prices"),
    [
        ({}, {}),
        ({"A": 0.7, "B": 0.7}, {"A": 1, "B": 1}),
        ({"A": -0.1}, {"A": 1}),
        ({"A": 0.5}, {}),
        ({"A": 0.9}, {"A": 1_000}),  # 1건 한도 초과
    ],
)
def test_bad_input_makes_no_plan(weights: dict[str, float], prices: dict[str, int]) -> None:
    with pytest.raises(PlanError):
        make_plan(Snapshot(10_000_000, {}), weights, prices, LIMITS)


def test_missing_holding_price_and_order_count_abort() -> None:
    with pytest.raises(PlanError):
        make_plan(Snapshot(1, {"A": Position(1, 1, 0)}), {"B": 0.1}, {"B": 1}, LIMITS)
    with pytest.raises(PlanError):
        make_plan(
            Snapshot(10_000_000, {}),
            {"A": 0.5, "B": 0.5},
            {"A": 1_000, "B": 1_000},
            Limits(10_000_000, 9_000_000, max_orders=1),
        )


def test_buy_limit_price_tick_and_cap() -> None:
    assert buy_limit_price(100_000, 130_000) == 101_000
    assert buy_limit_price(1_999, 2_598) == 2_015
    assert buy_limit_price(100_000, 100_400) == 100_400
    assert buy_limit_price(600_000, 780_000) == 606_000


# ── 실행 ──


def test_execute_sells_first_then_buys(tmp_path: Path) -> None:
    broker = FakeBroker(1_000_000, {"OLD": 90}, {"OLD": 100_000, "A": 10_000})
    diff = make_runner(broker, tmp_path).execute({"A": 0.5})
    assert broker.calls == [("sell", "OLD", 90), ("buy", "A", 500)]
    assert diff["A"] == 0.0
    assert events(tmp_path)[-1] == "done"


def test_rerun_after_finish_sends_nothing(tmp_path: Path) -> None:
    broker = FakeBroker(10_000_000, {}, {"A": 10_000})
    make_runner(broker, tmp_path).execute({"A": 0.5})
    sent = len(broker.calls)
    make_runner(broker, tmp_path).execute({"A": 0.5})
    assert len(broker.calls) == sent


def test_stop_file_and_open_orders_block_start(tmp_path: Path) -> None:
    broker = FakeBroker(10_000_000, {}, {"A": 10_000})
    broker.pending = [OpenOrder("1", "A", 1)]
    with pytest.raises(StoppedError):
        make_runner(broker, tmp_path).execute({"A": 0.5})
    broker.pending = []
    (tmp_path / "STOP").touch()
    with pytest.raises(StoppedError):
        make_runner(broker, tmp_path).execute({"A": 0.5})
    assert broker.calls == []


def test_unknown_result_stops_without_resend(tmp_path: Path) -> None:
    broker = FakeBroker(10_000_000, {}, {"A": 10_000, "B": 10_000})
    broker.fail = OrderUnknownError("timeout")
    with pytest.raises(StoppedError):
        make_runner(broker, tmp_path).execute({"A": 0.4, "B": 0.4})
    assert len(broker.calls) == 1


def test_three_rejections_stop(tmp_path: Path) -> None:
    prices = dict.fromkeys("ABCDE", 10_000)
    broker = FakeBroker(10_000_000, {}, prices)
    broker.fail = OrderRejectedError("거부")
    with pytest.raises(StoppedError):
        make_runner(broker, tmp_path).execute(dict.fromkeys("ABCDE", 0.1))
    assert len(broker.calls) == 3


def test_unfilled_orders_are_cancelled(tmp_path: Path) -> None:
    broker = FakeBroker(10_000_000, {}, {"A": 10_000})
    broker.fill = False
    make_runner(broker, tmp_path).execute({"A": 0.5})
    assert broker.pending == []
    assert "cancelled" in events(tmp_path)


def test_uncancellable_order_stops(tmp_path: Path) -> None:
    broker = FakeBroker(10_000_000, {}, {"A": 10_000})
    broker.fill = broker.cancel_works = False
    with pytest.raises(StoppedError):
        make_runner(broker, tmp_path).execute({"A": 0.5})


def test_buys_never_exceed_cash(tmp_path: Path) -> None:
    """지정가 여유분 때문에 현금이 모자라면 수량을 줄임."""
    broker = FakeBroker(10_000_000, {}, {"A": 10_000, "B": 10_000})
    make_runner(broker, tmp_path).execute({"A": 0.5, "B": 0.5})
    assert broker.cash >= 0
    assert "buy_reduced" in events(tmp_path)


def test_late_balance_is_not_treated_as_filled(tmp_path: Path) -> None:
    """미체결 조회가 비어 있어도 잔고가 그대로면 다음 단계로 가지 않음."""
    broker = FakeBroker(1_000_000, {"OLD": 90}, {"OLD": 100_000, "A": 10_000})
    broker.fill = False
    broker.open_orders = list  # type: ignore[method-assign]
    with pytest.raises(StoppedError):
        make_runner(broker, tmp_path).execute({"A": 0.5})
    assert [c[0] for c in broker.calls] == ["sell"]


def test_read_failure_while_waiting_reports_possible_open_orders(tmp_path: Path) -> None:
    broker = FakeBroker(10_000_000, {}, {"A": 10_000})
    seen: list[int] = []

    def flaky() -> list[OpenOrder]:
        seen.append(1)
        if len(seen) > 1:
            raise KiwoomError("조회 실패")
        return []

    broker.open_orders = flaky  # type: ignore[method-assign]
    with pytest.raises(StoppedError, match="미체결"):
        make_runner(broker, tmp_path).execute({"A": 0.5})


@pytest.mark.parametrize("limits", [Limits(0, 1), Limits(-1, 1), Limits(1, 0)])
def test_zero_limits_never_liquidate(limits: Limits) -> None:
    snap = Snapshot(0, {"A": Position(100, 100, 1_000)})
    with pytest.raises(PlanError):
        make_plan(snap, {"A": 1.0}, {"A": 1_000}, limits)


# ── 실행 조건 ──


def test_market_open_uses_real_trading_days() -> None:
    days = [("20261230", 100), ("20261229", 100)]
    assert market_is_open(days, datetime(2026, 12, 30, 10, 0, tzinfo=KST))
    assert not market_is_open(days, datetime(2026, 12, 30, 15, 20, tzinfo=KST))
    assert not market_is_open(days, datetime(2026, 12, 31, 10, 0, tzinfo=KST))  # 연말 휴장
    assert not market_is_open(
        [("20270104", 0)], datetime(2027, 1, 4, 9, 10, tzinfo=KST)
    )  # 10시 개장


def test_targets_must_be_recent(tmp_path: Path) -> None:
    path = tmp_path / "t.json"
    path.write_text('{"as_of": "2026-12-30", "weights": {"005930": 0.1}}')
    assert load_targets(path, [("20270104", 1), ("20261230", 1)]) == {"005930": 0.1}
    with pytest.raises(PlanError):
        load_targets(path, [("20270105", 1), ("20270104", 1)])


# ── 키움 클라이언트 ──


def client(handler: Callable[[httpx.Request], httpx.Response]) -> MockKiwoom:
    return MockKiwoom("k", "s", transport=httpx.MockTransport(handler), sleep=lambda _: None)


def test_host_is_mock_only() -> None:
    assert MOCK_HOST == "https://mockapi.kiwoom.com"


def test_snapshot_reads_every_page() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        assert req.url.host == "mockapi.kiwoom.com"
        if req.headers["api-id"] == "kt00001":
            return httpx.Response(200, json={"return_code": 0, "ord_alow_amt": "000000001000"})
        second = req.headers.get("next-key") == "p2"
        row = {
            "stk_cd": "A000660" if second else "A005930",
            "rmnd_qty": "0003",
            "trde_able_qty": "0002",
            "cur_prc": "-00070000",
        }
        headers = {} if second else {"cont-yn": "Y", "next-key": "p2"}
        body = {"return_code": 0, "acnt_evlt_remn_indv_tot": [row]}
        return httpx.Response(200, json=body, headers=headers)

    snap = client(handler).snapshot()
    assert snap.cash == 1_000
    assert set(snap.positions) == {"005930", "000660"}
    assert snap.positions["005930"] == Position(3, 2, 70_000)


def test_blank_number_is_error_not_zero() -> None:
    c = client(lambda _: httpx.Response(200, json={"return_code": 0, "cur_prc": ""}))
    with pytest.raises(KiwoomError):
        c.quote("005930")


@pytest.mark.parametrize(
    "error", [{"return_code": 5, "return_msg": "[1700:한도]"}, TIMEOVER], ids=["limit", "timeover"]
)
def test_read_retries_temporary_error(error: dict[str, object]) -> None:
    seen: list[int] = []

    def handler(_: httpx.Request) -> httpx.Response:
        seen.append(1)
        if len(seen) == 1:
            return httpx.Response(200, json=error)
        return httpx.Response(200, json={"return_code": 0, "cur_prc": "+100", "upl_pric": "+130"})

    assert client(handler).quote("005930") == Quote(100, 130)


def test_order_is_sent_once_on_timeout() -> None:
    seen: list[int] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(1)
        raise httpx.ReadTimeout("t", request=req)

    with pytest.raises(OrderUnknownError):
        client(handler).buy_limit("005930", 1, 100)
    assert len(seen) == 1


def test_order_responses() -> None:
    bodies: list[dict[str, str]] = []

    def ok(req: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(req.content))
        return httpx.Response(200, json={"return_code": 0, "ord_no": "0000123"})

    c = client(ok)
    assert c.buy_limit("005930", 2, 100) == "0000123"
    assert c.sell_market("005930", 2) == "0000123"
    c.cancel(OpenOrder("0000123", "005930", 2))
    assert (bodies[0]["trde_tp"], bodies[0]["ord_uv"]) == ("0", "100")
    assert (bodies[1]["trde_tp"], bodies[1]["ord_uv"]) == ("3", "")
    assert bodies[2]["cncl_qty"] == "0"

    reject = client(lambda _: httpx.Response(200, json=REJECTED))
    with pytest.raises(OrderRejectedError):
        reject.sell_market("005930", 1)
    timeover = client(lambda _: httpx.Response(200, json=TIMEOVER))
    with pytest.raises(OrderUnknownError):
        timeover.sell_market("005930", 1)
    broken = client(lambda _: httpx.Response(200, json={"return_code": 0}))
    with pytest.raises(OrderUnknownError):
        broken.sell_market("005930", 1)


def test_consecutive_orders_wait_for_mock_rate_limit() -> None:
    """모의 서버는 API별 초당 1회만 허용."""
    waits: list[float] = []
    ok = httpx.MockTransport(lambda _: httpx.Response(200, json={"return_code": 0, "ord_no": "1"}))
    c = MockKiwoom("k", "s", transport=ok, sleep=waits.append)
    c.buy_limit("005930", 1, 100)
    c.buy_limit("000660", 1, 100)
    assert waits[-1] > 1.0
