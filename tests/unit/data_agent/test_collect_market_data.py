import importlib.util
import math
from pathlib import Path

import pandas as pd


MODULE_PATH = (
    Path(__file__).resolve().parents[3]
    / "src"
    / "wealth_investor"
    / "agents"
    / "data_agent"
    / "collect_market_data.py"
)
SPEC = importlib.util.spec_from_file_location("collect_market_data", MODULE_PATH)
assert SPEC is not None and SPEC.loader is not None
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def test_add_daily_returns_keeps_assets_separate() -> None:
    raw = pd.DataFrame(
        {
            "date": ["2024-01-01", "2024-01-02", "2024-01-01", "2024-01-02"],
            "symbol": ["A", "A", "B", "B"],
            "asset_name": ["Asset A", "Asset A", "Asset B", "Asset B"],
            "asset_type": ["stock", "stock", "fx", "fx"],
            "currency": ["EGP", "EGP", "EGP", "EGP"],
            "close": [100.0, 110.0, 50.0, 45.0],
            "adjusted_close": [100.0, 110.0, 50.0, 45.0],
            "source": ["Yahoo Finance"] * 4,
            "source_url": ["https://example.com"] * 4,
        }
    )

    result = MODULE.add_daily_returns(raw)

    assert pd.isna(result.loc[result["symbol"] == "A", "daily_return"].iloc[0])
    assert math.isclose(
        result.loc[result["symbol"] == "A", "daily_return"].iloc[1], 0.1
    )
    assert math.isclose(
        result.loc[result["symbol"] == "B", "daily_return"].iloc[1], -0.1
    )
