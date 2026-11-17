"""Collect, validate, clean, and persist market data for the Data Agent.

Network access stays behind a provider interface so tests and future providers
can be used without changing the agent orchestration.
"""

from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path
from typing import Any, NamedTuple, Protocol
from urllib.parse import quote

import pandas as pd
import yfinance as yf


REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
DEFAULT_CONFIG = REPOSITORY_ROOT / "configs" / "data_poc.json"
REQUIRED_ASSET_FIELDS = {"symbol", "name", "asset_type", "currency"}
RAW_COLUMNS = [
    "date",
    "symbol",
    "asset_name",
    "asset_type",
    "currency",
    "open",
    "high",
    "low",
    "close",
    "adjusted_close",
    "volume",
    "source",
    "source_url",
]


class MarketDataProvider(Protocol):
    """Contract implemented by market-data sources."""

    name: str

    def fetch(
        self, asset: dict[str, str], start_date: str, end_date: str
    ) -> pd.DataFrame:
        """Return normalized OHLCV rows for one asset."""


class YahooFinanceProvider:
    """Yahoo Finance implementation of the market-data provider contract."""

    name = "Yahoo Finance"

    def __init__(self, cache_directory: Path | None = None) -> None:
        self.cache_directory = cache_directory or (
            REPOSITORY_ROOT / "data" / "raw" / ".yfinance_cache"
        )

    def fetch(
        self, asset: dict[str, str], start_date: str, end_date: str
    ) -> pd.DataFrame:
        self.cache_directory.mkdir(parents=True, exist_ok=True)
        yf.cache.set_cache_location(str(self.cache_directory))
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
        return pd.DataFrame(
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
                "source": self.name,
                "source_url": (
                    "https://finance.yahoo.com/quote/"
                    f"{quote(symbol, safe='')}/history/"
                ),
            }
        )


class CollectionResult(NamedTuple):
    """Paths and summary produced by one Data Agent run."""

    raw_path: Path
    processed_path: Path
    quality_report_path: Path
    rows_collected: int
    rows_rejected: int
    successful_symbols: tuple[str, ...]
    failed_symbols: dict[str, str]


def _parse_date(value: Any, field: str) -> date:
    try:
        return date.fromisoformat(str(value))
    except ValueError as error:
        raise ValueError(f"{field} must be an ISO date (YYYY-MM-DD)") from error


def load_config(path: Path) -> dict[str, Any]:
    """Load and validate the data-collection configuration."""
    with path.open(encoding="utf-8") as stream:
        config: dict[str, Any] = json.load(stream)

    required = {"start_date", "end_date", "raw_output", "processed_output", "assets"}
    missing = required - config.keys()
    if missing:
        raise ValueError(f"Missing configuration fields: {sorted(missing)}")

    start = _parse_date(config["start_date"], "start_date")
    end = _parse_date(config["end_date"], "end_date")
    if start >= end:
        raise ValueError("start_date must be earlier than end_date")
    if not isinstance(config["assets"], list) or not config["assets"]:
        raise ValueError("The asset list cannot be empty")

    symbols: set[str] = set()
    for index, asset in enumerate(config["assets"]):
        if not isinstance(asset, dict):
            raise ValueError(f"Asset at index {index} must be an object")
        missing_fields = REQUIRED_ASSET_FIELDS - asset.keys()
        if missing_fields:
            raise ValueError(
                f"Asset at index {index} is missing fields: {sorted(missing_fields)}"
            )
        if any(not str(asset[field]).strip() for field in REQUIRED_ASSET_FIELDS):
            raise ValueError(f"Asset at index {index} contains an empty field")
        symbol = str(asset["symbol"]).strip().upper()
        if symbol in symbols:
            raise ValueError(f"Duplicate asset symbol: {symbol}")
        symbols.add(symbol)
        asset["symbol"] = symbol
        asset["currency"] = str(asset["currency"]).strip().upper()

    config.setdefault(
        "quality_report_output", "data/processed/market_data_quality_report.json"
    )
    config.setdefault("fail_on_asset_error", True)
    if not isinstance(config["fail_on_asset_error"], bool):
        raise ValueError("fail_on_asset_error must be true or false")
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
    """Backward-compatible helper that downloads one Yahoo Finance asset."""
    return clean_market_data(YahooFinanceProvider().fetch(asset, start_date, end_date))[0]


def clean_market_data(frame: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """Normalize a provider frame and reject rows that cannot be trusted."""
    missing = set(RAW_COLUMNS) - set(frame.columns)
    if missing:
        raise ValueError(f"Provider data is missing columns: {sorted(missing)}")

    cleaned = frame[RAW_COLUMNS].copy()
    input_rows = len(cleaned)
    cleaned["date"] = pd.to_datetime(cleaned["date"], errors="coerce", utc=True)
    numeric_columns = ["open", "high", "low", "close", "adjusted_close", "volume"]
    for column in numeric_columns:
        cleaned[column] = pd.to_numeric(cleaned[column], errors="coerce")

    required_prices = ["open", "high", "low", "close", "adjusted_close"]
    valid = cleaned["date"].notna() & cleaned[required_prices].notna().all(axis=1)
    valid &= cleaned[required_prices].gt(0).all(axis=1)
    valid &= cleaned["high"] >= cleaned[["open", "close", "low"]].max(axis=1)
    valid &= cleaned["low"] <= cleaned[["open", "close", "high"]].min(axis=1)
    valid &= cleaned["volume"].isna() | (cleaned["volume"] >= 0)
    cleaned = cleaned.loc[valid].copy()
    cleaned["volume"] = cleaned["volume"].fillna(0)
    cleaned["date"] = cleaned["date"].dt.strftime("%Y-%m-%d")
    cleaned = (
        cleaned.drop_duplicates(["date", "symbol"], keep="last")
        .sort_values(["symbol", "date"])
        .reset_index(drop=True)
    )
    return cleaned, input_rows - len(cleaned)


def add_daily_returns(raw: pd.DataFrame) -> pd.DataFrame:
    """Create an analysis-ready table with asset-level daily returns."""
    selected = [
        "date", "symbol", "asset_name", "asset_type", "currency", "close",
        "adjusted_close", "source", "source_url",
    ]
    processed = (
        raw[selected].copy().sort_values(["symbol", "date"]).reset_index(drop=True)
    )
    processed["daily_return"] = processed.groupby("symbol", sort=False)[
        "adjusted_close"
    ].pct_change(fill_method=None)
    output = selected[:7] + ["daily_return"] + selected[7:]
    return processed[output]


def build_quality_report(
    raw: pd.DataFrame,
    rows_rejected: int,
    failed_symbols: dict[str, str],
    start_date: str,
    end_date: str,
) -> dict[str, Any]:
    """Build a serializable audit summary for downstream agents."""
    assets: dict[str, Any] = {}
    for symbol, rows in raw.groupby("symbol", sort=True):
        assets[str(symbol)] = {
            "rows": int(len(rows)),
            "first_date": str(rows["date"].min()),
            "last_date": str(rows["date"].max()),
            "missing_values": int(rows.isna().sum().sum()),
        }
    return {
        "requested_start_date": start_date,
        "requested_end_date_exclusive": end_date,
        "rows_collected": int(len(raw)),
        "rows_rejected": int(rows_rejected),
        "successful_asset_count": len(assets),
        "failed_assets": failed_symbols,
        "assets": assets,
    }


def _output_path(repository_root: Path, configured_path: str) -> Path:
    path = (repository_root / configured_path).resolve()
    try:
        path.relative_to(repository_root.resolve())
    except ValueError as error:
        raise ValueError(f"Output path must stay inside the repository: {path}") from error
    return path


class DataAgent:
    """Orchestrate provider calls, validation, cleaning, and persistence."""

    def __init__(
        self,
        provider: MarketDataProvider | None = None,
        repository_root: Path = REPOSITORY_ROOT,
    ) -> None:
        self.repository_root = repository_root.resolve()
        self.provider = provider or YahooFinanceProvider(
            self.repository_root / "data" / "raw" / ".yfinance_cache"
        )

    def run(self, config_path: Path) -> CollectionResult:
        config = load_config(config_path)
        frames: list[pd.DataFrame] = []
        failures: dict[str, str] = {}
        rows_rejected = 0

        for asset in config["assets"]:
            symbol = asset["symbol"]
            try:
                downloaded = self.provider.fetch(
                    asset, config["start_date"], config["end_date"]
                )
                cleaned, rejected = clean_market_data(downloaded)
                if cleaned.empty:
                    raise RuntimeError("no valid rows remained after cleaning")
                frames.append(cleaned)
                rows_rejected += rejected
            except Exception as error:
                failures[symbol] = f"{type(error).__name__}: {error}"
                if config["fail_on_asset_error"]:
                    raise RuntimeError(
                        f"Collection failed for {symbol}: {error}"
                    ) from error

        if not frames:
            raise RuntimeError("Collection failed: no asset produced valid data")

        raw = pd.concat(frames, ignore_index=True).sort_values(["symbol", "date"])
        processed = add_daily_returns(raw)
        raw_path = _output_path(self.repository_root, config["raw_output"])
        processed_path = _output_path(
            self.repository_root, config["processed_output"]
        )
        report_path = _output_path(
            self.repository_root, config["quality_report_output"]
        )
        for output in (raw_path, processed_path, report_path):
            output.parent.mkdir(parents=True, exist_ok=True)

        raw.to_csv(raw_path, index=False, float_format="%.6f")
        processed.to_csv(processed_path, index=False, float_format="%.8f")
        report = build_quality_report(
            raw, rows_rejected, failures, config["start_date"], config["end_date"]
        )
        report_path.write_text(
            json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        return CollectionResult(
            raw_path=raw_path,
            processed_path=processed_path,
            quality_report_path=report_path,
            rows_collected=len(raw),
            rows_rejected=rows_rejected,
            successful_symbols=tuple(sorted(raw["symbol"].unique())),
            failed_symbols=failures,
        )


def collect(config_path: Path) -> tuple[Path, Path]:
    """Run the agent while preserving the proof-of-concept return contract."""
    result = DataAgent().run(config_path)
    print(
        f"Collected {result.rows_collected} rows across "
        f"{len(result.successful_symbols)} series; rejected {result.rows_rejected} rows"
    )
    if result.failed_symbols:
        print(f"Skipped failed series: {', '.join(result.failed_symbols)}")
    print(f"Raw dataset: {result.raw_path}")
    print(f"Processed dataset: {result.processed_path}")
    print(f"Quality report: {result.quality_report_path}")
    return result.raw_path, result.processed_path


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
