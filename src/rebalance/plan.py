"""목표 비중 → 주문 수량 계산. 네트워크·DB를 쓰지 않는 순수 함수."""

from __future__ import annotations

from dataclasses import dataclass, field

_TICKS = (
    (2_000, 1),
    (5_000, 5),
    (20_000, 10),
    (50_000, 50),
    (200_000, 100),
    (500_000, 500),
)


class PlanError(ValueError):
    """입력이 불완전해 주문을 만들면 안 되는 상태."""


@dataclass(frozen=True)
class Position:
    """보유 종목. sellable은 매매가능수량."""

    quantity: int
    sellable: int
    price: int


@dataclass(frozen=True)
class Snapshot:
    """한 시점의 계좌 상태."""

    cash: int
    positions: dict[str, Position]

    @property
    def equity(self) -> int:
        """주문가능현금 + 보유 평가액."""
        return self.cash + sum(p.quantity * p.price for p in self.positions.values())


@dataclass(frozen=True)
class Limits:
    """주문 한도."""

    capital: int  # 이 전략이 쓸 수 있는 최대 금액
    max_buy_amount: int  # 매수 1건 최대 금액
    max_orders: int = 100
    cash_buffer: float = 0.02
    min_trade_amount: int = 100_000  # 비중 조정 최소 금액. 전량 매도에는 미적용


@dataclass(frozen=True)
class Order:
    """주문 의도."""

    symbol: str
    side: str  # "buy" | "sell"
    quantity: int
    price: int  # 판단에 쓴 현재가


@dataclass(frozen=True)
class Plan:
    """매도 먼저, 매수 나중."""

    equity: int
    sells: list[Order] = field(default_factory=list)
    buys: list[Order] = field(default_factory=list)


def tick_size(price: int) -> int:
    """KRX 호가 단위."""
    for upper, tick in _TICKS:
        if price < upper:
            return tick
    return 1_000


def buy_limit_price(price: int, upper_limit: int | None, slip: float = 0.01) -> int:
    """현재가보다 slip만큼 높은 지정가. 상한가를 넘지 않음.

    시장가 매수는 상한가 기준으로 증거금이 잡혀 현금이 남아도 거부될 수 있어 지정가를 사용.
    """
    if upper_limit is None:
        raise PlanError("상한가 없음")
    raw = min(int(price * (1 + slip)), upper_limit)
    return raw - raw % tick_size(raw)


def make_plan(
    snapshot: Snapshot, weights: dict[str, float], prices: dict[str, int], limits: Limits
) -> Plan:
    """현재 계좌와 목표 비중의 차이를 주문으로 변환.

    Raises:
        PlanError: 비중·가격 누락, 한도 초과. 일부만 주문하지 않고 전체 중단.
    """
    if limits.capital <= 0 or limits.max_buy_amount <= 0:
        raise PlanError("투자 한도와 매수 1건 한도는 0보다 커야 함")
    if not weights:
        raise PlanError("목표 비중이 비어 있음")
    if any(w <= 0 for w in weights.values()) or sum(weights.values()) > 1.0 + 1e-9:
        raise PlanError("목표 비중은 0보다 크고 합이 1 이하여야 함")
    missing = [s for s in weights if prices.get(s, 0) <= 0]
    if missing:
        raise PlanError(f"현재가 없음: {missing}")
    if any(p.price <= 0 for p in snapshot.positions.values()):
        raise PlanError("보유 종목의 현재가 없음")

    investable = int(min(snapshot.equity, limits.capital) * (1 - limits.cash_buffer))
    sells: list[Order] = []
    buys: list[Order] = []

    for symbol, pos in snapshot.positions.items():
        if symbol not in weights and pos.sellable > 0:
            sells.append(Order(symbol, "sell", pos.sellable, pos.price))

    for symbol, weight in weights.items():
        price = prices[symbol]
        held = snapshot.positions.get(symbol)
        diff = int(investable * weight) // price - (held.quantity if held else 0)
        if diff == 0 or abs(diff) * price < limits.min_trade_amount:
            continue
        if diff > 0:
            if diff * price > limits.max_buy_amount:
                raise PlanError(f"{symbol} 매수 {diff * price:,}원이 1건 한도 초과")
            buys.append(Order(symbol, "buy", diff, price))
        elif held and held.sellable > 0:
            sells.append(Order(symbol, "sell", min(-diff, held.sellable), price))

    if len(sells) + len(buys) > limits.max_orders:
        raise PlanError(f"주문 {len(sells) + len(buys)}건이 한도 {limits.max_orders}건 초과")
    return Plan(snapshot.equity, sells, buys)
