# Assets Wealth Investor Agentic System

This repository is organized so every team member can work on a separate part of
the project without mixing files or duplicating responsibilities.

## File structure

```text
Assets-Wealth-Investor-Agentic-System/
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
|       |   |-- analysis_agent/
|       |   |-- data_agent/
|       |   |-- decision_agent/
|       |   `-- safety_guard/
|       |-- analysis/
|       |-- app/
|       |-- data/
|       |   `-- providers/
|       |-- llm/
|       |-- pipeline/
|       |-- portfolio/
|       |-- reporting/
|       `-- shared/
`-- tests/
    |-- fixtures/
    |-- integration/
    `-- unit/
        |-- analysis_agent/
        |-- data_agent/
        |-- decision_agent/
        `-- safety_guard/
```

## Folder explanation

### `configs/`

Stores project configuration files, such as asset lists, date ranges, model
settings, and application options. API keys and passwords must not be stored here.

### `data/`

Stores datasets according to their processing stage:

- `raw/`: original data exactly as collected from its source.
- `interim/`: partially cleaned or transformed data.
- `processed/`: final datasets ready for analysis or model training.
- `external/`: data supplied manually or collected from external references.

### `docs/`

Contains project documentation, architecture decisions, data definitions, meeting
notes, and final technical explanations.

### `models/`

Stores trained machine-learning model files and related model artifacts.

### `notebooks/`

Contains Jupyter notebooks used for exploration, experiments, charts, and model
comparison. Reusable project work should later be moved into `src/`.

### `scripts/`

Contains small scripts for repeatable project tasks, such as preparing data,
training a model, running an evaluation, or generating a report.

### `src/wealth_investor/`

Contains the main project implementation. Each area has one clear responsibility.

#### `agents/`

The four main team workspaces:

- `data_agent/`: collects and prepares market, exchange-rate, bank-rate, and news data.
- `analysis_agent/`: calculates features, expected returns, and risk scores.
- `decision_agent/`: creates portfolio allocation proposals and decision explanations.
- `safety_guard/`: checks every proposed action against the user's limits and rules.

#### Supporting folders

- `analysis/`: shared feature engineering, forecasting, and risk-analysis work.
- `app/`: the user interface and application entry point.
- `data/providers/`: connections to financial data sources and APIs.
- `llm/`: goal-understanding and explanation components that use a language model.
- `pipeline/`: connects the agents and controls their execution order.
- `portfolio/`: portfolio allocation, holdings, transactions, and backtesting work.
- `reporting/`: performance metrics, charts, summaries, and exported results.
- `shared/`: common schemas, constants, settings, and utilities used by multiple areas.

### `tests/`

Keeps testing files separate from the main implementation:

- `unit/`: tests each agent independently.
- `integration/`: tests that multiple project components work together.
- `fixtures/`: small sample datasets shared by tests.

## Team rules

1. Add implementation files only inside the appropriate `src/wealth_investor/` folder.
2. Keep each agent's work inside its assigned agent folder.
3. Put shared definitions in `shared/` instead of copying them between agents.
4. Keep original, cleaned, and processed datasets in their matching data folders.
5. Add tests under the matching folder in `tests/`.
6. Do not commit API keys, passwords, large datasets, or personal environment files.
7. Discuss changes to shared folders before merging them into `main`.

Empty directories contain `.gitkeep` placeholder files so Git can track the
structure before implementation begins.
