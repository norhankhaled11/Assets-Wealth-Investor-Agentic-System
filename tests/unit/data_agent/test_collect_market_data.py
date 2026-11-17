import importlib.util
import json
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


def market_rows(symbol: str = "TEST") -> pd.DataFrame:
    """Return provider-shaped rows, including one invalid record."""
    return pd.DataFrame(
        {
            "date": ["2024-01-01", "2024-01-02", "bad-date"],
            "symbol": [symbol] * 3,
            "asset_name": ["Test Asset"] * 3,
            "asset_type": ["stock"] * 3,
            "currency": ["EGP"] * 3,
            "open": [100.0, 105.0, 1.0],
            "high": [106.0, 111.0, 2.0],
            "low": [99.0, 104.0, 0.5],
            "close": [105.0, 110.0, -1.0],
            "adjusted_close": [105.0, 110.0, -1.0],
            "volume": [1000, 1200, 10],
            "source": ["Fake"] * 3,
            "source_url": ["https://example.com"] * 3,
        }
    )


def test_clean_market_data_rejects_invalid_rows() -> None:
    cleaned, rejected = MODULE.clean_market_data(market_rows())

    assert rejected == 1
    assert list(cleaned["date"]) == ["2024-01-01", "2024-01-02"]
    assert (cleaned["close"] > 0).all()


def test_load_config_rejects_duplicate_symbols(tmp_path: Path) -> None:
    config_path = tmp_path / "config.json"
    asset = {
        "symbol": "abc",
        "name": "Asset",
        "asset_type": "stock",
        "currency": "egp",
    }
    config_path.write_text(
        json.dumps(
            {
                "start_date": "2024-01-01",
                "end_date": "2024-02-01",
                "raw_output": "raw.csv",
                "processed_output": "processed.csv",
                "assets": [asset, asset],
            }
        ),
        encoding="utf-8",
    )

    try:
        MODULE.load_config(config_path)
    except ValueError as error:
        assert "Duplicate asset symbol" in str(error)
    else:
        raise AssertionError("Expected duplicate symbols to be rejected")


def test_data_agent_writes_datasets_and_quality_report(tmp_path: Path) -> None:
    class FakeProvider:
        name = "Fake"

        def fetch(self, asset, start_date, end_date):
            return market_rows(asset["symbol"])

    config_path = tmp_path / "config.json"
    config_path.write_text(
        json.dumps(
            {
                "start_date": "2024-01-01",
                "end_date": "2024-02-01",
                "raw_output": "data/raw.csv",
                "processed_output": "data/processed.csv",
                "quality_report_output": "data/quality.json",
                "assets": [
                    {
                        "symbol": "test",
                        "name": "Test Asset",
                        "asset_type": "stock",
                        "currency": "egp",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    result = MODULE.DataAgent(FakeProvider(), repository_root=tmp_path).run(config_path)

    assert result.rows_collected == 2
    assert result.rows_rejected == 1
    assert result.successful_symbols == ("TEST",)
    assert result.raw_path.exists()
    assert result.processed_path.exists()
    report = json.loads(result.quality_report_path.read_text(encoding="utf-8"))
    assert report["successful_asset_count"] == 1
    assert report["assets"]["TEST"]["rows"] == 2


def test_data_agent_can_skip_one_failed_asset(tmp_path: Path) -> None:
    class PartialProvider:
        name = "Partial"

        def fetch(self, asset, start_date, end_date):
            if asset["symbol"] == "BAD":
                raise ConnectionError("provider unavailable")
            return market_rows(asset["symbol"]).iloc[:2]

    assets = [
        {"symbol": symbol, "name": symbol, "asset_type": "stock", "currency": "EGP"}
        for symbol in ("GOOD", "BAD")
    ]
    config_path = tmp_path / "config.json"
    config_path.write_text(
        json.dumps(
            {
                "start_date": "2024-01-01",
                "end_date": "2024-02-01",
                "raw_output": "raw.csv",
                "processed_output": "processed.csv",
                "quality_report_output": "quality.json",
                "fail_on_asset_error": False,
                "assets": assets,
            }
        ),
        encoding="utf-8",
    )

    result = MODULE.DataAgent(PartialProvider(), repository_root=tmp_path).run(
        config_path
    )

    assert result.successful_symbols == ("GOOD",)
    assert "provider unavailable" in result.failed_symbols["BAD"]
