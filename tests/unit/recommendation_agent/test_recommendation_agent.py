"""Recommendation Agent: better assets the user's own settings left out."""

import pandas as pd

from wealth_investor.agents.analysis_agent.result_adapter import to_results
from wealth_investor.agents.decision_agent import PortfolioState, RiskLevel, UserProfile
from wealth_investor.agents.decision_agent_ext.debate_aware import make_debate_aware_decisions
from wealth_investor.agents.decision_agent_ext.guard_loop import negotiate
from wealth_investor.agents.decision_agent_ext.llm import detect_intent, template_explanation
from wealth_investor.agents.recommendation_agent import recommend_assets

TYPES = {"SPY": "market_etf", "QQQ": "growth_etf", "VNQ": "real_estate_etf",
         "GLD": "commodity_etf", "AAPL": "stock"}
SAVINGS_RATE = 0.0176


def analysis(**preds):
    base = {"SPY": 0.0005, "QQQ": 0.0006, "VNQ": 0.0001, "GLD": 0.0004, "AAPL": 0.0007}
    base.update(preds)
    vol = {"SPY": 0.15, "QQQ": 0.22, "VNQ": 0.19, "GLD": 0.13, "AAPL": 0.28}
    return pd.DataFrame([{
        "symbol": s, "best_model": "Linear Regression", "predicted_next_return": p,
        "mae": 0.008, "rmse": 0.01, "daily_volatility": vol[s] / 252 ** 0.5,
        "annual_volatility": vol[s], "maximum_drawdown": 0.15,
    } for s, p in base.items()])


def profile(**changes):
    values = dict(balance=100_000, risk_level=RiskLevel.MODERATE, max_per_transaction=20_000,
                  max_asset_share=0.40, stop_loss=0.10)
    values.update(changes)
    return UserProfile(**values)


def run(table, prof=None, ratings=None, portfolio=None, **kwargs):
    """Decision Agent -> Safety Guard -> Recommendation Agent, like the orchestrator."""

    prof = prof or profile()
    ratings = ratings or {}
    portfolio = portfolio or PortfolioState(cash=prof.balance)
    results = to_results(table, SAVINGS_RATE, db_path="missing.sqlite3")
    plan = make_debate_aware_decisions(table, ratings, prof, portfolio,
                                       asset_types=TYPES, savings_rate=SAVINGS_RATE)
    outcome = negotiate(plan, prof, portfolio, TYPES)
    report = recommend_assets(table, ratings, results, prof, portfolio,
                              outcome.approved_actions, TYPES, SAVINGS_RATE, **kwargs)
    return outcome, report


def by_symbol(report):
    return {r.symbol: r for r in report.recommendations}


# ------------------------------------------------------------ discarded by a setting

def test_excluded_category_that_scores_better_is_recommended():
    outcome, report = run(analysis(GLD=0.0012))  # gold is strong, commodities not allowed
    rec = by_symbol(report)["GLD"]

    assert "GLD" not in report.picked
    assert rec.blocked_by == "allowed_categories"
    assert rec.profile_update == {"allowed_categories": ["stocks", "property_funds",
                                                         "savings", "commodities"]}
    assert rec.beats_compared and rec.compared_with in report.picked
    assert rec.utility > rec.compared_utility
    assert rec.passed_safety_guard and rec.requires_confirmation
    assert rec.suggested_amount > 0
    assert rec.expected_return_delta > 0


def test_asset_blocked_by_risk_level_names_the_smallest_change():
    prof = profile(risk_level=RiskLevel.CONSERVATIVE)
    _, report = run(analysis(AAPL=0.001), prof=prof, top_n=10)
    rec = by_symbol(report)["AAPL"]

    assert rec.blocked_by == "risk_level"
    assert rec.profile_update == {"risk_level": "moderate"}
    assert "conservative -> moderate" in rec.constraint_change


def test_recommendation_is_never_applied():
    outcome, report = run(analysis(GLD=0.0012))
    assert report.recommendations
    bought = {a.symbol for a in outcome.approved_actions}
    assert "GLD" not in bought  # the approved plan itself is unchanged


# ------------------------------------------------------------ not a settings issue

def test_sell_rated_asset_is_not_recommended():
    _, report = run(analysis(GLD=0.0012), ratings={"GLD": "Sell"})
    assert "GLD" not in by_symbol(report)
    assert "Sell" in report.not_recommended["GLD"]


def test_asset_that_never_beats_savings_is_not_recommended():
    _, report = run(analysis(GLD=-0.001))
    assert "GLD" not in by_symbol(report)
    assert "does not beat savings" in report.not_recommended["GLD"]


def test_nothing_better_gives_an_empty_report_with_a_note():
    table = analysis(SPY=-0.001, QQQ=-0.001, VNQ=-0.001, GLD=-0.001, AAPL=-0.001)
    _, report = run(table)
    assert report.recommendations == []
    assert report.note.startswith("No asset")


def test_halted_portfolio_gets_no_recommendations():
    held = PortfolioState(cash=100_000, trading_halted=True)
    _, report = run(analysis(GLD=0.0012), portfolio=held)
    assert report.recommendations == [] and "halted" in report.note


def test_top_n_keeps_the_best_and_explains_the_rest():
    prof = profile(risk_level=RiskLevel.CONSERVATIVE)
    _, full = run(analysis(GLD=0.0012, AAPL=0.001), prof=prof, top_n=10)
    _, short = run(analysis(GLD=0.0012, AAPL=0.001), prof=prof, top_n=1)

    assert len(full.recommendations) >= 2
    assert len(short.recommendations) == 1
    assert short.recommendations[0].symbol == full.recommendations[0].symbol
    gains = [r.expected_return_delta for r in full.recommendations]
    assert gains == sorted(gains, reverse=True)
    dropped = full.recommendations[1].symbol
    assert "ranked above" in short.not_recommended[dropped]


# ------------------------------------------------------------ explanation + chat

def test_explanation_and_chat_use_the_recommendation():
    _, report = run(analysis(GLD=0.0012))
    rec = by_symbol(report)["GLD"]
    facts = {
        "summary": "Plan.",
        "profile": {"risk_level": "moderate",
                    "allowed_categories": ["stocks", "property_funds", "savings"]},
        "asset_recommendations": [{
            "symbol": rec.symbol, "blocked_by": rec.blocked_by,
            "constraint_change": rec.constraint_change, "explanation": rec.explanation,
            "profile_update": rec.profile_update,
        }],
    }

    assert rec.explanation in template_explanation(facts)

    intent = detect_intent("Accept the gold recommendation", facts)
    assert intent["kind"] == "accept_asset_recommendation"
    assert intent["profile_update"] == rec.profile_update
