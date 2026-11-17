# Assets Wealth Investor Agentic System

This repository uses a team-oriented structure for building the Assets Wealth
Investor Agentic System. Each agent has a clear owner and workspace, while shared
components remain separate and easy to review.

## File structure

```text
Assets-Wealth-Investor-Agentic-System/
|-- .env.example
|-- .gitignore
|-- README.md
|-- configs/
|-- data/
|   |-- external/
|   |-- interim/
|   |-- processed/
|   `-- raw/
|-- docs/
|-- models/
|-- notebooks/
|-- scripts/
|-- src/
|   `-- wealth_investor/
|       |-- agents/
|       |   |-- data_agent/
|       |   |-- analysis_agent/
|       |   |-- decision_agent/
|       |   `-- safety_guard/
|       |-- app/
|       |-- pipeline/
|       |-- portfolio/
|       |-- reporting/
|       `-- shared/
`-- tests/
    |-- fixtures/
    |-- integration/
    `-- unit/
        |-- data_agent/
        |-- analysis_agent/
        |-- decision_agent/
        |-- safety_guard/
        `-- portfolio/
```

## Folder explanation

### `configs/`

Contains project configuration, including asset lists, date ranges, model options,
and default user safety rules. API keys belong only in a local `.env` file created
from `.env.example`; never place them in a committed configuration file.

### `data/`

Stores datasets according to their processing stage:

- `raw/`: original data exactly as collected from its source.
- `interim/`: partially cleaned or transformed data.
- `processed/`: final datasets ready for analysis or model training.
- `external/`: externally maintained reference data, such as published bank
  interest rates.

### `docs/`

Contains project documentation, architecture decisions, data definitions, diagrams,
meeting notes, and report material.

### `models/`

Contains trained machine-learning models and related model artifacts.

### `notebooks/`

Contains Jupyter notebooks used for exploration, experiments, charts, and model
comparison. Reusable project work should later be moved into the appropriate
folder under `src/wealth_investor/`.

### `scripts/`

Contains command-line entry points for repeatable tasks. Scripts only call code
from `src/` and contain no project logic.

### `src/wealth_investor/`

Contains the main project implementation.

#### `agents/`

All code belonging to an agent, including its helpers, lives inside that agent's
folder.

| Folder | Owner | Responsibility |
| --- | --- | --- |
| `data_agent/` | Person 1 | Data providers, cleaning, and sentiment analysis |
| `analysis_agent/` | Person 2 | Features, ML training and prediction, and risk analysis |
| `decision_agent/` | Person 3 | LLM goal parsing, prompts, allocation, and explanations |
| `safety_guard/` | Person 4 | Rule checks and approve-or-block decisions |

#### Supporting folders

- `app/`: Streamlit UI only, with no project logic.
- `pipeline/`: connects the agents, controls the block-to-revise loop, and halts
  processing when the stop-loss is triggered.
- `portfolio/`: Person 4's portfolio state, simulator, backtester, and baselines.
- `reporting/`: ROI, drawdown, volatility, RMSE/MAE, and charts.
- `shared/`: Pydantic schemas exchanged between agents, settings, and constants.

### `tests/`

- `unit/`: tests each agent and the portfolio simulator independently.
- `integration/`: includes a full pipeline run that checks no user rule is ever
  broken.
- `fixtures/`: contains sample data and an example user profile for tests.

## Team rules

1. Add implementation files only inside the appropriate `src/wealth_investor/` folder.
2. Keep each agent's work inside its assigned agent folder. Do not create separate top-level folders for code that belongs to one agent.
3. If code is needed by more than one agent, put it in `shared/` instead of copying it between agents.
4. Agents exchange data only through the schemas defined in `shared/`.
5. Keep original, cleaned, and processed datasets in their matching data folders.
6. Add tests under the matching folder in `tests/`.
7. Do not commit API keys, passwords, large datasets, or personal environment files.
8. Discuss changes to `shared/`, `pipeline/`, or the folder structure before merging them into `main`.

Empty folders contain `.gitkeep` placeholder files so Git can track the structure
before implementation begins.

## Current progress

### Step 1: Data collection proof of concept

The Data Agent proof of concept is the first implemented project step. It downloads
four historical Yahoo Finance series for 2024, validates and cleans the records,
calculates daily returns for each asset independently, and writes raw and processed
CSV datasets plus a data-quality report.

The configured series are:

- Commercial International Bank Egypt (`COMI.CA`)
- Elsewedy Electric (`SWDY.CA`)
- Vanguard Real Estate ETF (`VNQ`), used as a property-fund proxy
- the USD/EGP exchange rate (`USDEGP=X`)

### Quick start

Run these commands from the repository root in PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r src\wealth_investor\agents\data_agent\requirements.txt
python src\wealth_investor\agents\data_agent\collect_market_data.py
```

The run creates these ignored, reproducible outputs:

- `data/raw/yahoo_finance_poc_2024.csv`
- `data/processed/market_data_poc_2024.csv`
- `data/processed/market_data_quality_report.json`

To inspect the results in PowerShell:

```powershell
# Show the number of collected records per asset.
Import-Csv data\raw\yahoo_finance_poc_2024.csv |
    Group-Object symbol |
    Select-Object Name, Count

# Preview the raw and processed datasets.
Get-Content data\raw\yahoo_finance_poc_2024.csv -TotalCount 6
Get-Content data\processed\market_data_poc_2024.csv -TotalCount 6

# Review the data-quality report.
Get-Content data\processed\market_data_quality_report.json
```

### Tests

Install `pytest` if it is not already available, then run the Data Agent unit tests:

```powershell
python -m pip install pytest
python -m pytest tests\unit\data_agent\test_collect_market_data.py -q
```

The tests verify configuration validation, invalid-row rejection, per-asset return
calculation, output generation, quality reporting, and partial provider failures.
For configuration details, the Python API, and current limitations, see the
[Data Agent documentation](src/wealth_investor/agents/data_agent/README.md).
