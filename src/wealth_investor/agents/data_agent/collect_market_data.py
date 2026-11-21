"""Receive live Finnhub trades, aggregate them, and persist an audit trail.

The Data Agent consumes a persistent WebSocket connection. SQLite is an output
store only; saved prices are never used as the live market-data source.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import signal
import sqlite3
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Protocol


REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
DEFAULT_CONFIG = REPOSITORY_ROOT / "configs" / "data_live.json"
REQUIRED_ASSET_FIELDS = {"symbol", "name", "asset_type", "currency"}


def utc_now() -> datetime:
    """Return an aware UTC timestamp; isolated to make tests deterministic."""
    return datetime.now(timezone.utc)


def _parse_positive_int(value: Any, field: str) -> int:
    if isinstance(value, bool):
        raise ValueError(f"{field} must be a positive integer")
    try:
        parsed = int(value)
    except (TypeError, ValueError) as error:
        raise ValueError(f"{field} must be a positive integer") from error
    if parsed <= 0:
        raise ValueError(f"{field} must be a positive integer")
    return parsed


def load_config(path: Path) -> dict[str, Any]:
    """Load and validate live-collection settings without exposing secrets."""
    with path.open(encoding="utf-8") as stream:
        config: dict[str, Any] = json.load(stream)

    required = {"database_path", "assets"}
    missing = required - config.keys()
    if missing:
        raise ValueError(f"Missing configuration fields: {sorted(missing)}")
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

    config["aggregation_seconds"] = _parse_positive_int(
        config.get("aggregation_seconds", 60), "aggregation_seconds"
    )
    config["stale_after_seconds"] = _parse_positive_int(
        config.get("stale_after_seconds", 120), "stale_after_seconds"
    )
    config["receive_timeout_seconds"] = _parse_positive_int(
        config.get("receive_timeout_seconds", 5), "receive_timeout_seconds"
    )
    config["api_key_env"] = str(config.get("api_key_env", "FINNHUB_API_KEY"))
    if not config["api_key_env"].strip():
        raise ValueError("api_key_env cannot be empty")
    return config


def _repository_path(repository_root: Path, configured_path: str) -> Path:
    path = (repository_root / configured_path).resolve()
    try:
        path.relative_to(repository_root.resolve())
    except ValueError as error:
        raise ValueError(f"Database path must stay inside the repository: {path}") from error
    return path


def load_api_key(repository_root: Path, environment_variable: str) -> str:
    """Load a Finnhub key from the process environment or project .env file."""
    try:
        from dotenv import load_dotenv
    except ImportError as error:
        raise RuntimeError(
            "python-dotenv is required. Reinstall the Data Agent requirements."
        ) from error
    load_dotenv(repository_root / ".env", override=False)
    return os.environ.get(environment_variable, "").strip()


@dataclass(frozen=True)
class LiveTrade:
    """Provider-independent representation of one live trade event."""

    symbol: str
    price: float
    volume: float
    event_time: datetime
    received_time: datetime
    source: str = "Finnhub WebSocket"
    conditions: tuple[str, ...] = ()

    @property
    def event_key(self) -> str:
        payload = "|".join(
            (
                self.source,
                self.symbol,
                self.event_time.isoformat(timespec="milliseconds"),
                format(self.price, ".12g"),
                format(self.volume, ".12g"),
                ",".join(self.conditions),
            )
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def normalize_trade(raw: dict[str, Any], received_time: datetime) -> LiveTrade:
    """Validate and normalize one Finnhub trade object."""
    required = {"s", "p", "t", "v"}
    missing = required - raw.keys()
    if missing:
        raise ValueError(f"Trade is missing fields: {sorted(missing)}")
    symbol = str(raw["s"]).strip().upper()
    if not symbol:
        raise ValueError("Trade symbol cannot be empty")
    try:
        price = float(raw["p"])
        volume = float(raw["v"])
        timestamp_ms = int(raw["t"])
    except (TypeError, ValueError) as error:
        raise ValueError("Trade price, volume, and timestamp must be numeric") from error
    if price <= 0:
        raise ValueError("Trade price must be positive")
    if volume < 0:
        raise ValueError("Trade volume cannot be negative")
    if timestamp_ms <= 0:
        raise ValueError("Trade timestamp must be positive")
    event_time = datetime.fromtimestamp(timestamp_ms / 1000, tz=timezone.utc)
    conditions_value = raw.get("c") or ()
    if isinstance(conditions_value, str):
        conditions = (conditions_value,)
    else:
        conditions = tuple(str(value) for value in conditions_value)
    return LiveTrade(
        symbol=symbol,
        price=price,
        volume=volume,
        event_time=event_time,
        received_time=received_time.astimezone(timezone.utc),
        conditions=conditions,
    )


class LiveMarketDataProvider(Protocol):
    """Contract for a provider that yields batches of live trades."""

    async def stream(
        self, symbols: tuple[str, ...], stop_event: asyncio.Event
    ) -> AsyncIterator[list[LiveTrade]]:
        """Yield trade batches; empty batches act as timer heartbeats."""


class FinnhubWebSocketProvider:
    """Persistent Finnhub WebSocket source with automatic reconnection."""

    def __init__(
        self,
        api_key: str,
        receive_timeout_seconds: int = 5,
        websocket_url: str = "wss://ws.finnhub.io",
    ) -> None:
        if not api_key.strip():
            raise ValueError("Finnhub API key cannot be empty")
        self.api_key = api_key
        self.receive_timeout_seconds = receive_timeout_seconds
        self.websocket_url = websocket_url

    async def stream(
        self, symbols: tuple[str, ...], stop_event: asyncio.Event
    ) -> AsyncIterator[list[LiveTrade]]:
        try:
            from websockets.asyncio.client import connect
        except ImportError as error:
            raise RuntimeError(
                "The websockets package is required. Install the Data Agent requirements."
            ) from error

        retry_seconds = 1
        while not stop_event.is_set():
            try:
                url = f"{self.websocket_url}?token={self.api_key}"
                async with connect(url, ping_interval=20, ping_timeout=20) as socket:
                    for symbol in symbols:
                        await socket.send(
                            json.dumps({"type": "subscribe", "symbol": symbol})
                        )
                    print(
                        "Connected to Finnhub WebSocket; subscribed to: "
                        + ", ".join(symbols)
                    )
                    retry_seconds = 1
                    while not stop_event.is_set():
                        try:
                            message = await asyncio.wait_for(
                                socket.recv(), timeout=self.receive_timeout_seconds
                            )
                        except asyncio.TimeoutError:
                            yield []
                            continue
                        received_time = utc_now()
                        payload = json.loads(message)
                        message_type = payload.get("type")
                        if message_type == "ping":
                            yield []
                            continue
                        if message_type == "error":
                            raise RuntimeError(
                                f"Finnhub WebSocket error: {payload.get('msg', payload)}"
                            )
                        if message_type != "trade":
                            continue
                        trades: list[LiveTrade] = []
                        for item in payload.get("data", []):
                            try:
                                trades.append(normalize_trade(item, received_time))
                            except ValueError:
                                continue
                        yield trades
            except asyncio.CancelledError:
                raise
            except Exception as error:
                safe_error = str(error).replace(self.api_key, "***")
                wait_seconds = 60 if "429" in safe_error else retry_seconds
                print(
                    f"Finnhub connection lost: {safe_error}; "
                    f"retrying in {wait_seconds}s"
                )
                try:
                    await asyncio.wait_for(stop_event.wait(), timeout=wait_seconds)
                except asyncio.TimeoutError:
                    pass
                retry_seconds = min(max(retry_seconds * 2, wait_seconds), 60)


@dataclass
class MutableBar:
    symbol: str
    window_start: datetime
    window_end: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float
    trade_count: int
    source: str

    @classmethod
    def from_trade(cls, trade: LiveTrade, interval_seconds: int) -> "MutableBar":
        epoch = int(trade.event_time.timestamp())
        start_epoch = epoch - (epoch % interval_seconds)
        start = datetime.fromtimestamp(start_epoch, tz=timezone.utc)
        return cls(
            symbol=trade.symbol,
            window_start=start,
            window_end=start + timedelta(seconds=interval_seconds),
            open=trade.price,
            high=trade.price,
            low=trade.price,
            close=trade.price,
            volume=trade.volume,
            trade_count=1,
            source=trade.source,
        )

    def update(self, trade: LiveTrade) -> None:
        self.high = max(self.high, trade.price)
        self.low = min(self.low, trade.price)
        self.close = trade.price
        self.volume += trade.volume
        self.trade_count += 1


class BarAggregator:
    """Create interval OHLCV bars from live trades without reading storage."""

    def __init__(self, interval_seconds: int = 60) -> None:
        self.interval_seconds = interval_seconds
        self._bars: dict[tuple[str, datetime], MutableBar] = {}

    def add(self, trade: LiveTrade) -> None:
        candidate = MutableBar.from_trade(trade, self.interval_seconds)
        key = (trade.symbol, candidate.window_start)
        current = self._bars.get(key)
        if current is None:
            self._bars[key] = candidate
        else:
            current.update(trade)

    def pop_completed(self, cutoff: datetime) -> list[MutableBar]:
        completed_keys = [
            key for key, bar in self._bars.items() if bar.window_end <= cutoff
        ]
        return [self._bars.pop(key) for key in sorted(completed_keys)]

    def pop_all(self) -> list[MutableBar]:
        bars = [self._bars[key] for key in sorted(self._bars)]
        self._bars.clear()
        return bars


class LiveMarketStore:
    """SQLite audit store for events that have already arrived live."""

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(path)
        self.connection.execute("PRAGMA journal_mode=WAL")
        self.connection.execute("PRAGMA foreign_keys=ON")
        self.connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS live_trades (
                event_key TEXT PRIMARY KEY,
                symbol TEXT NOT NULL,
                price REAL NOT NULL CHECK (price > 0),
                volume REAL NOT NULL CHECK (volume >= 0),
                event_time TEXT NOT NULL,
                received_time TEXT NOT NULL,
                source TEXT NOT NULL,
                conditions_json TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_live_trades_symbol_time
                ON live_trades(symbol, event_time);
            CREATE TABLE IF NOT EXISTS assets (
                symbol TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                asset_type TEXT NOT NULL,
                currency TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS market_bars (
                symbol TEXT NOT NULL,
                interval_seconds INTEGER NOT NULL,
                window_start TEXT NOT NULL,
                window_end TEXT NOT NULL,
                open REAL NOT NULL,
                high REAL NOT NULL,
                low REAL NOT NULL,
                close REAL NOT NULL,
                volume REAL NOT NULL,
                trade_count INTEGER NOT NULL,
                source TEXT NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (symbol, interval_seconds, window_start, source)
            );
            """
        )
        self.connection.commit()

    def upsert_assets(self, assets: list[dict[str, str]]) -> None:
        self.connection.executemany(
            """
            INSERT INTO assets (symbol, name, asset_type, currency)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(symbol) DO UPDATE SET
                name=excluded.name,
                asset_type=excluded.asset_type,
                currency=excluded.currency
            """,
            [
                (
                    asset["symbol"],
                    asset["name"],
                    asset["asset_type"],
                    asset["currency"],
                )
                for asset in assets
            ],
        )
        self.connection.commit()

    def insert_trade(self, trade: LiveTrade) -> bool:
        cursor = self.connection.execute(
            """
            INSERT OR IGNORE INTO live_trades (
                event_key, symbol, price, volume, event_time, received_time,
                source, conditions_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                trade.event_key,
                trade.symbol,
                trade.price,
                trade.volume,
                trade.event_time.isoformat(),
                trade.received_time.isoformat(),
                trade.source,
                json.dumps(trade.conditions),
            ),
        )
        return cursor.rowcount == 1

    def upsert_bars(self, bars: list[MutableBar], interval_seconds: int) -> None:
        created_at = utc_now().isoformat()
        self.connection.executemany(
            """
            INSERT INTO market_bars (
                symbol, interval_seconds, window_start, window_end, open, high,
                low, close, volume, trade_count, source, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(symbol, interval_seconds, window_start, source) DO UPDATE SET
                window_end=excluded.window_end,
                open=excluded.open,
                high=excluded.high,
                low=excluded.low,
                close=excluded.close,
                volume=excluded.volume,
                trade_count=excluded.trade_count,
                created_at=excluded.created_at
            """,
            [
                (
                    bar.symbol,
                    interval_seconds,
                    bar.window_start.isoformat(),
                    bar.window_end.isoformat(),
                    bar.open,
                    bar.high,
                    bar.low,
                    bar.close,
                    bar.volume,
                    bar.trade_count,
                    bar.source,
                    created_at,
                )
                for bar in bars
            ],
        )

    def commit(self) -> None:
        self.connection.commit()

    def close(self) -> None:
        self.connection.commit()
        self.connection.close()


@dataclass(frozen=True)
class LiveRunResult:
    database_path: Path
    trades_received: int
    duplicate_trades: int
    bars_written: int
    rejected_trades: int


class DataAgent:
    """Run the existing Data Agent as a live, WebSocket-driven pipeline."""

    def __init__(
        self,
        provider: LiveMarketDataProvider | None = None,
        repository_root: Path = REPOSITORY_ROOT,
    ) -> None:
        self.provider = provider
        self.repository_root = repository_root.resolve()

    async def run(
        self,
        config_path: Path,
        *,
        stop_event: asyncio.Event | None = None,
    ) -> LiveRunResult:
        config = load_config(config_path)
        database_path = _repository_path(
            self.repository_root, str(config["database_path"])
        )
        provider = self.provider
        if provider is None:
            api_key = load_api_key(self.repository_root, config["api_key_env"])
            if not api_key:
                raise RuntimeError(
                    f"Set {config['api_key_env']} before starting the live Data Agent"
                )
            provider = FinnhubWebSocketProvider(
                api_key,
                receive_timeout_seconds=config["receive_timeout_seconds"],
            )

        stop = stop_event or asyncio.Event()
        symbols = tuple(asset["symbol"] for asset in config["assets"])
        allowed_symbols = set(symbols)
        aggregator = BarAggregator(config["aggregation_seconds"])
        store = LiveMarketStore(database_path)
        store.upsert_assets(config["assets"])
        trades_received = 0
        duplicates = 0
        bars_written = 0
        rejected = 0
        try:
            async for batch in provider.stream(symbols, stop):
                for trade in batch:
                    if trade.symbol not in allowed_symbols:
                        rejected += 1
                        continue
                    if store.insert_trade(trade):
                        trades_received += 1
                        aggregator.add(trade)
                    else:
                        duplicates += 1
                completed = aggregator.pop_completed(utc_now())
                if completed:
                    store.upsert_bars(completed, config["aggregation_seconds"])
                    bars_written += len(completed)
                store.commit()
                if stop.is_set():
                    break
        finally:
            remaining = aggregator.pop_all()
            if remaining:
                store.upsert_bars(remaining, config["aggregation_seconds"])
                bars_written += len(remaining)
            store.close()

        return LiveRunResult(
            database_path=database_path,
            trades_received=trades_received,
            duplicate_trades=duplicates,
            bars_written=bars_written,
            rejected_trades=rejected,
        )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    return parser.parse_args()


async def _main(config_path: Path) -> None:
    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signal_name in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(signal_name, stop_event.set)
        except (NotImplementedError, RuntimeError):
            pass
    result = await DataAgent().run(
        config_path.resolve(),
        stop_event=stop_event,
    )
    print(
        f"Stored {result.trades_received} live trades and {result.bars_written} bars "
        f"in {result.database_path}"
    )
    print(
        f"Ignored {result.duplicate_trades} duplicates and "
        f"{result.rejected_trades} rejected trades"
    )


if __name__ == "__main__":
    arguments = parse_args()
    try:
        asyncio.run(_main(arguments.config))
    except KeyboardInterrupt:
        pass
