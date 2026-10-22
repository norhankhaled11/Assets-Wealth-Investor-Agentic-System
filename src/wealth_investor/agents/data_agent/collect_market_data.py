"""Download and prepare the first WealthGuard market-data proof of concept."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any
from urllib.parse import quote

import pandas as pd
import yfinance as yf


REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
DEFAULT_CONFIG = REPOSITORY_ROOT / "configs" / "data_poc.json"


def load_config(path: Path) -> dict[str, Any]:
    """Load and minimally validate the data-collection configuration."""
    with path.open(encoding="utf-8") as stream:
        config: dict[str, Any] = json.load(stream)

    required = {"start_date", "end_date", "raw_output", "processed_output", "assets"}
    missing = required - config.keys()
    if missing:
        raise ValueError(f"Missing configuration fields: {sorted(missing)}")
    if not config["assets"]:
        raise ValueError("The asset list cannot be empty")
    return config


def _column(frame: pd.DataFrame, name: str) -> pd.Series:
    """Return one yfinance column across single- and multi-index versions."""
    values = frame[name]
    if isinstance(values, pd.DataFrame):
        if values.shape[1] != 1:
            raise ValueError(f"Expected one {name} column, found {values.shape[1]}")
        return values.iloc[:, 0]
    return values


def download_asset(
    asset: dict[str, str], start_date: str, end_date: str
) -> pd.DataFrame:
    """Download one asset and return a normalized daily OHLCV table."""
    symbol = asset["symbol"]
    history = yf.download(
        symbol,
        start=start_date,
        end=end_date,
        interval="1d",
        auto_adjust=False,
        actions=False,
        progress=False,
        threads=False,
    )
    if history.empty:
        raise RuntimeError(f"Yahoo Finance returned no rows for {symbol}")

    adjusted_name = "Adj Close" if "Adj Close" in history.columns else "Close"
    result = pd.DataFrame(
        {
            "date": pd.to_datetime(history.index, utc=True).strftime("%Y-%m-%d"),
            "symbol": symbol,
            "asset_name": asset["name"],
            "asset_type": asset["asset_type"],
            "currency": asset["currency"],
            "open": _column(history, "Open").to_numpy(),
            "high": _column(history, "High").to_numpy(),
            "low": _column(history, "Low").to_numpy(),
            "close": _column(history, "Close").to_numpy(),
            "adjusted_close": _column(history, adjusted_name).to_numpy(),
            "volume": _column(history, "Volume").to_numpy(),
            "source": "Yahoo Finance",
            "source_url": f"https://finance.yahoo.com/quote/{quote(symbol, safe='')}/history/",
        }
    )
    return result.dropna(subset=["close"]).drop_duplicates(["date", "symbol"])


def add_daily_returns(raw: pd.DataFrame) -> pd.DataFrame:
    """Create the analysis-ready table and calculate asset-level daily returns."""
    processed = raw[
        [
            "date",
            "symbol",
            "asset_name",
            "asset_type",
            "currency",
            "close",
            "adjusted_close",
            "source",
            "source_url",
        ]
    ].copy()
    processed = processed.sort_values(["symbol", "date"]).reset_index(drop=True)
    processed["daily_return"] = processed.groupby("symbol", sort=False)[
        "adjusted_close"
    ].pct_change(fill_method=None)
    return processed[
        [
            "date",
            "symbol",
            "asset_name",
            "asset_type",
            "currency",
            "close",
            "adjusted_close",
            "daily_return",
            "source",
            "source_url",
        ]
    ]


def collect(config_path: Path) -> tuple[Path, Path]:
    """Download all configured assets and save raw and processed CSV files."""
    config = load_config(config_path)
    frames = [
        download_asset(asset, config["start_date"], config["end_date"])
        for asset in config["assets"]
    ]
    raw = pd.concat(frames, ignore_index=True).sort_values(["symbol", "date"])
    processed = add_daily_returns(raw)

    raw_path = REPOSITORY_ROOT / config["raw_output"]
    processed_path = REPOSITORY_ROOT / config["processed_output"]
    raw_path.parent.mkdir(parents=True, exist_ok=True)
    processed_path.parent.mkdir(parents=True, exist_ok=True)
    raw.to_csv(raw_path, index=False, float_format="%.6f")
    processed.to_csv(processed_path, index=False, float_format="%.8f")

    print(f"Collected {len(raw)} rows across {raw['symbol'].nunique()} series")
    print(f"Raw dataset: {raw_path}")
    print(f"Processed dataset: {processed_path}")
    return raw_path, processed_path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_CONFIG,
        help="Path to the JSON collection configuration",
    )
    return parser.parse_args()


if __name__ == "__main__":
    arguments = parse_args()
    collect(arguments.config.resolve())
