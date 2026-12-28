"""일봉 수집: 키움 응답 항목을 올바르게 사용하는지 확인."""

from unittest.mock import AsyncMock, patch

from src.ai.data.cache import TTLCache
from src.ai.data.market_collector import get_daily_prices
from src.broker.schemas import DailyPrice as Bar


def _bar(day: str, close: int) -> Bar:
    return Bar(date=day, open=1, high=2, low=1, close=close, volume=10)


async def test_daily_prices_have_real_values() -> None:
    client = AsyncMock()
    client.get_daily_chart.return_value = [
        _bar("20261228", 110),
        _bar("20261224", 100),
        _bar("20261223", 80),
    ]
    with patch("src.ai.data.market_collector._quote_cache", TTLCache(default_ttl=30)):
        prices = await get_daily_prices(client, "005930", days=2)
    assert [(p.date, p.close, p.change_pct) for p in prices] == [
        ("20261228", 110, 10.0),
        ("20261224", 100, 25.0),
    ]


async def test_zero_close_returns_nothing() -> None:
    """가격이 0이면 정상 데이터처럼 넘기지 않음."""
    client = AsyncMock()
    client.get_daily_chart.return_value = [_bar("20261228", 0), _bar("20261224", 100)]
    with patch("src.ai.data.market_collector._quote_cache", TTLCache(default_ttl=30)):
        assert await get_daily_prices(client, "005930", days=1) == []
