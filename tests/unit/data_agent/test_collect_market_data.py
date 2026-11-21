import asyncio
import importlib.util
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path


# The Windows proactor loop creates a socket pair even for offline tests, which
# is blocked in some CI sandboxes. The selector loop keeps these tests offline.
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())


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
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)


def write_config(path: Path, assets: list[dict] | None = None) -> Path:
    assets = assets or [
        {
            "symbol": "test",
            "name": "Test Asset",
            "asset_type": "stock",
            "currency": "usd",
        }
    ]
    path.write_text(
        json.dumps(
            {
                "database_path": "data/live.sqlite3",
                "aggregation_seconds": 60,
                "assets": assets,
            }
        ),
        encoding="utf-8",
    )
    return path


def trade(
    price: float,
    second: int,
    *,
    symbol: str = "TEST",
    volume: float = 1.0,
):
    event_time = datetime(2026, 1, 1, 12, 0, second, tzinfo=timezone.utc)
    return MODULE.LiveTrade(
        symbol=symbol,
        price=price,
        volume=volume,
        event_time=event_time,
        received_time=event_time,
    )


def test_normalize_finnhub_trade() -> None:
    received = datetime(2026, 1, 1, tzinfo=timezone.utc)
    result = MODULE.normalize_trade(
        {"s": "aapl", "p": 200.5, "t": 1767225600123, "v": 4, "c": ["1"]},
        received,
    )

    assert result.symbol == "AAPL"
    assert result.price == 200.5
    assert result.volume == 4.0
    assert result.event_time.microsecond == 123000
    assert result.conditions == ("1",)


def test_bar_aggregator_creates_ohlcv_bar() -> None:
    aggregator = MODULE.BarAggregator(60)
    aggregator.add(trade(100.0, 5, volume=2))
    aggregator.add(trade(103.0, 20, volume=3))
    aggregator.add(trade(99.0, 55, volume=4))

    completed = aggregator.pop_completed(
        datetime(2026, 1, 1, 12, 1, tzinfo=timezone.utc)
    )

    assert len(completed) == 1
    bar = completed[0]
    assert (bar.open, bar.high, bar.low, bar.close) == (100.0, 103.0, 99.0, 99.0)
    assert bar.volume == 9.0
    assert bar.trade_count == 3


def test_load_config_defaults_to_sixty_seconds(tmp_path: Path) -> None:
    config = MODULE.load_config(write_config(tmp_path / "config.json"))

    assert config["aggregation_seconds"] == 60
    assert config["api_key_env"] == "FINNHUB_API_KEY"
    assert config["assets"][0]["symbol"] == "TEST"


def test_load_config_rejects_duplicate_symbols(tmp_path: Path) -> None:
    asset = {
        "symbol": "abc",
        "name": "Asset",
        "asset_type": "stock",
        "currency": "usd",
    }
    config_path = write_config(tmp_path / "config.json", [asset, asset.copy()])

    try:
        MODULE.load_config(config_path)
    except ValueError as error:
        assert "Duplicate asset symbol" in str(error)
    else:
        raise AssertionError("Expected duplicate symbols to be rejected")


def test_api_key_loads_from_project_dotenv(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("FINNHUB_API_KEY", raising=False)
    (tmp_path / ".env").write_text(
        "FINNHUB_API_KEY=test-key-from-dotenv\n", encoding="utf-8"
    )

    assert MODULE.load_api_key(tmp_path, "FINNHUB_API_KEY") == "test-key-from-dotenv"


def test_data_agent_uses_live_stream_and_writes_sqlite(tmp_path: Path) -> None:
    duplicate = trade(101.0, 20, volume=2)

    class FakeLiveProvider:
        async def stream(self, symbols, stop_event):
            assert symbols == ("TEST",)
            yield [trade(100.0, 5), duplicate, duplicate]
            yield [trade(999.0, 30, symbol="UNSUBSCRIBED")]

    config_path = write_config(tmp_path / "config.json")
    result = asyncio.run(
        MODULE.DataAgent(FakeLiveProvider(), repository_root=tmp_path).run(config_path)
    )

    assert result.trades_received == 2
    assert result.duplicate_trades == 1
    assert result.rejected_trades == 1
    assert result.bars_written == 1
    with sqlite3.connect(result.database_path) as connection:
        assets = connection.execute("SELECT COUNT(*) FROM assets").fetchone()[0]
        trades = connection.execute("SELECT COUNT(*) FROM live_trades").fetchone()[0]
        bar = connection.execute(
            "SELECT open, high, low, close, volume, trade_count FROM market_bars"
        ).fetchone()
    assert assets == 1
    assert trades == 2
    assert bar == (100.0, 101.0, 100.0, 101.0, 3.0, 2)


def test_data_agent_requires_api_key_for_real_provider(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.delenv("FINNHUB_API_KEY", raising=False)
    config_path = write_config(tmp_path / "config.json")

    try:
        asyncio.run(MODULE.DataAgent(repository_root=tmp_path).run(config_path))
    except RuntimeError as error:
        assert "FINNHUB_API_KEY" in str(error)
    else:
        raise AssertionError("Expected a missing API-key error")
