"""Public interface for the Wealth Investor Data Agent."""

from .collect_market_data import (
    CollectionResult,
    DataAgent,
    MarketDataProvider,
    YahooFinanceProvider,
    add_daily_returns,
    clean_market_data,
)

__all__ = [
    "CollectionResult",
    "DataAgent",
    "MarketDataProvider",
    "YahooFinanceProvider",
    "add_daily_returns",
    "clean_market_data",
]
