# Step 1: Market data collection

This first proof of concept downloads daily historical data from Yahoo Finance
through `yfinance`. It creates a raw dataset and a processed dataset with daily
returns. It does not train a model or make investment decisions.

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

The two output files are intentionally ignored by Git. Each teammate can recreate
them by running the command above.

## Current limitations

- `VNQ` is a US real-estate ETF used only as a property-fund proxy.
- The proof of concept covers 2024 only.
- Bank savings rates and timestamped financial news are not included yet.
- The currencies remain separate. A later step must convert USD assets to EGP on
  each decision date.
