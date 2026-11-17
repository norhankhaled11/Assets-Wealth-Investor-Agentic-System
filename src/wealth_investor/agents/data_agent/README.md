# Data Agent

The Data Agent downloads daily historical data, validates and cleans every row,
calculates returns independently per asset, and writes an audit-friendly quality
report. It does not train a model or make investment decisions.

The implementation separates orchestration from the data provider. Yahoo Finance
is the default provider; another provider can implement `MarketDataProvider` and
be injected into `DataAgent` without modifying the pipeline.

## Run it

From the repository root:

```bash
python -m pip install -r src/wealth_investor/agents/data_agent/requirements.txt
python src/wealth_investor/agents/data_agent/collect_market_data.py
```

The asset list, currencies, dates, and output paths are defined in
`configs/data_poc.json`.

## Outputs

- `data/raw/yahoo_finance_poc_2024.csv`: dated OHLCV and adjusted-close records.
- `data/processed/market_data_poc_2024.csv`: selected fields plus daily returns.
- `data/processed/market_data_quality_report.json`: row counts, date coverage,
  rejected rows, and provider failures for each configured asset.

Generated output files are intentionally ignored by Git. Each teammate can
recreate them by running the command above.

## Configuration

Every asset requires `symbol`, `name`, `asset_type`, and `currency`. Dates use
ISO `YYYY-MM-DD` format and the end date is exclusive. `fail_on_asset_error`
defaults to `true`; set it to `false` when one unavailable asset should be logged
in the quality report while the remaining assets continue.

## Agent contract

```python
from pathlib import Path
from wealth_investor.agents.data_agent import DataAgent

result = DataAgent().run(Path("configs/data_poc.json"))
print(result.processed_path, result.failed_symbols)
```

## Current limitations

- `VNQ` is a US real-estate ETF used only as a property-fund proxy.
- The supplied example configuration covers 2024 only.
- Bank savings rates and timestamped financial news are not included yet.
- The currencies remain separate. A later step must convert USD assets to EGP on
  each decision date.
