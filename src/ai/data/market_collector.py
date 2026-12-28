"""키움 시세 데이터 수집."""

from dataclasses import dataclass

import structlog

from src.ai.data.cache import TTLCache
from src.broker.kiwoom import KiwoomClient
from src.broker.schemas import Quote

logger = structlog.get_logger(__name__)

# 시세 캐시: 30초 TTL
_quote_cache = TTLCache(default_ttl=30)


@dataclass
class DailyPrice:
    """일봉 데이터."""

    date: str
    open: int
    high: int
    low: int
    close: int
    volume: int
    change_pct: float


async def get_cached_quote(client: KiwoomClient, symbol: str) -> Quote:
    """캐시된 현재가 조회."""
    cached = _quote_cache.get(f"quote:{symbol}")
    if cached is not None:
        return cached  # type: ignore[no-any-return]

    quote = await client.get_quote(symbol)
    _quote_cache.set(f"quote:{symbol}", quote)
    return quote


async def get_daily_prices(
    client: KiwoomClient,
    symbol: str,
    days: int = 5,
) -> list[DailyPrice]:
    """최근 일봉 데이터 조회."""
    cache_key = f"daily:{symbol}:{days}"
    cached = _quote_cache.get(cache_key)
    if cached is not None:
        return cached  # type: ignore[no-any-return]

    try:
        # 최신순. 등락률 계산에 하루 더 필요
        bars = (await client.get_daily_chart(symbol))[: days + 1]
        if any(bar.close <= 0 for bar in bars):
            raise ValueError("종가가 없는 일봉")
        prices = [
            DailyPrice(
                date=bar.date,
                open=bar.open,
                high=bar.high,
                low=bar.low,
                close=bar.close,
                volume=bar.volume,
                change_pct=round((bar.close / prev.close - 1) * 100, 2),
            )
            for bar, prev in zip(bars, bars[1:], strict=False)
        ]
        _quote_cache.set(cache_key, prices, ttl=300)
        return prices
    except Exception:
        await logger.aexception("일봉 데이터 조회 실패", symbol=symbol)
        return []
