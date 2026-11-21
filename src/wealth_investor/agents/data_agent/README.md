# Live Data Agent

The existing Data Agent is a live, event-driven market-data pipeline. It keeps a
persistent connection to Finnhub's WebSocket API, validates incoming trades,
removes duplicate events, and aggregates them into 60-second OHLCV bars.

SQLite is an output and audit store. The agent never reads saved prices as its
live source and does not poll files for changes.

## Data flow

```text
Finnhub WebSocket -> validation -> deduplication -> 60-second bars -> SQLite
```

The default symbols are `SPY`, `QQQ`, `VNQ`, `GLD`, `AAPL`, and
`BINANCE:BTCUSDT`. The crypto subscription provides live weekend data while the
US equity market is closed. Edit `configs/data_live.json` to change the
subscription list or aggregation period.

## Setup

Create a Finnhub API key, then install the Data Agent dependencies:

```powershell
python -m pip install -r src\wealth_investor\agents\data_agent\requirements.txt
$env:FINNHUB_API_KEY = "your-key-here"
```

The key is read from the environment and must never be added to the repository.

## Run continuously

```powershell
python src\wealth_investor\agents\data_agent\collect_market_data.py
```

The agent continues streaming until it is stopped. Press `Ctrl+C` for a graceful
shutdown.

The US market must be open for US equity trade events to arrive. Finnhub account
entitlements also determine which real-time events are available.

## SQLite output

The default database is `data/live/market_data.sqlite3` and contains:

- `assets`: configured asset names, types, and currencies.
- `live_trades`: normalized events received from the live WebSocket.
- `market_bars`: completed OHLCV intervals produced from those events.

Raw trade duplicates are rejected through a deterministic event key. Bars use a
unique `(symbol, interval_seconds, window_start, source)` key so writes are
idempotent.

### Table contract for other agents

`market_bars` contains only bars created from live WebSocket events:

| Column | Type | Description |
| --- | --- | --- |
| `symbol` | `TEXT` | Subscribed Finnhub symbol |
| `interval_seconds` | `INTEGER` | Bar duration; `60` by default |
| `window_start` | `TEXT` | Inclusive UTC ISO-8601 timestamp |
| `window_end` | `TEXT` | Exclusive UTC ISO-8601 timestamp |
| `open` | `REAL` | First accepted trade price |
| `high` | `REAL` | Highest accepted trade price |
| `low` | `REAL` | Lowest accepted trade price |
| `close` | `REAL` | Last accepted trade price |
| `volume` | `REAL` | Sum of received trade volumes |
| `trade_count` | `INTEGER` | Number of accepted trades |
| `source` | `TEXT` | `Finnhub WebSocket` |
| `created_at` | `TEXT` | UTC time at which the bar was stored |

The `assets` table provides `name`, `asset_type`, and `currency` metadata. The
`live_trades` table is the lower-level audit trail and normally should not be the
Analysis Agent's input.

Example downstream read:

```python
import sqlite3
import pandas as pd

with sqlite3.connect("data/live/market_data.sqlite3") as connection:
    bars = pd.read_sql_query(
        """
        SELECT symbol, window_start, window_end, open, high, low, close,
               volume, trade_count
        FROM market_bars
        ORDER BY window_start, symbol
        """,
        connection,
    )
```

The previous historical fields `adjusted_close` and `daily_return` are not part
of live trade messages. Downstream analysis should calculate interval returns
from consecutive `close` values.

## Python contract

`DataAgent.run` is asynchronous because the agent continuously receives live
events:

```python
import asyncio
from pathlib import Path

from wealth_investor.agents.data_agent import DataAgent


async def main():
    result = await DataAgent().run(Path("configs/data_live.json"))
    print(result.database_path)


asyncio.run(main())
```

The provider boundary can be replaced with a fake async stream for offline unit
tests. The production implementation reconnects automatically with exponential
backoff when the Finnhub connection is interrupted.

## Migration from the historical collector

- `configs/data_live.json` is the active configuration.
- `configs/data_poc.json` is legacy and is not read by the live entry point.
- The agent no longer downloads date ranges or produces historical CSV files.
- SQLite is written only after an event arrives from Finnhub; it is never the
  Data Agent's market-data input.
- The Analysis Agent was deliberately left unchanged for its owner to integrate.

## Tests

```powershell
python -m pytest tests\unit\data_agent\test_collect_market_data.py -q
```

The tests do not require a Finnhub key or internet access. They cover
configuration validation, Finnhub message normalization, OHLCV aggregation,
deduplication, symbol filtering, and SQLite persistence.
