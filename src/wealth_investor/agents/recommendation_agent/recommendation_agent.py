"""Recommendation Agent: runs after the Decision Agent and the Safety Guard.

The Decision Agent only buys what the user's settings allow. An asset can be
left out because of a user setting (soft constraint) even though it scores
better than something the plan picked. This agent finds those assets and
tells the user, one by one, what setting would let each one in.

For every asset the approved plan does not hold:
  1. Find the user setting that kept it out:
       - its category is not in allowed_categories, and/or
       - at the user's risk level its return after risk does not beat
         savings, but at a higher risk level it does.
     Assets rated Sell by the debate, or that never beat savings, are not
     a settings problem, so they are listed as not recommended.
  2. Compare it with the weakest asset the plan picked (or savings), using
     the same utility (return - lambda * variance) and the lambda of the
     changed profile. It must score higher to count as "better".
  3. Re-run the debate-aware Decision Agent with only that setting changed
     and send the plan through the Safety Guard negotiation. The hard rules
     are never relaxed: the asset is recommended only if the guard approves
     a plan that actually buys it.
  4. Rank by the gain in portfolio expected return and keep the top N.

Nothing is applied automatically; each recommendation carries the
profile_update the user can accept.
"""

from __future__ import annotations

import pandas as pd

from wealth_investor.agents.decision_agent import (
    SAVINGS,
    ActionType,
    PortfolioState,
    ProposedAction,
    RiskLevel,
    UserProfile,
)
from wealth_investor.agents.decision_agent.allocation import (
    CATEGORY_OF_ASSET_TYPE,
    MIN_TRADE,
    RISK_AVERSION,
    score_assets,
)
from wealth_investor.agents.decision_agent.explanations import money, pct
from wealth_investor.agents.decision_agent_ext.debate_aware import (
    apply_ratings,
    make_debate_aware_decisions,
)
from wealth_investor.agents.decision_agent_ext.guard_loop import negotiate
from wealth_investor.agents.decision_agent_ext.portfolio_metrics import end_state, plan_metrics
from wealth_investor.common.config import RECOMMENDATION_TOP_N
from wealth_investor.common.schemas import (
    AnalysisResult,
    AssetRecommendation,
    RecommendationReport,
)

RISK_STEPS = [RiskLevel.CONSERVATIVE, RiskLevel.MODERATE, RiskLevel.AGGRESSIVE]


def recommend_assets(
    analysis: pd.DataFrame | None,
    ratings: dict[str, str],
    results: list[AnalysisResult],
    profile: UserProfile,
    portfolio: PortfolioState,
    approved_actions: list[ProposedAction],
    asset_types: dict[str, str],
    savings_rate: float,
    peak_value: float | None = None,
    top_n: int = RECOMMENDATION_TOP_N,
) -> RecommendationReport:
    """Assets left out only by the user's settings that would do better."""

    if analysis is None or analysis.empty:
        return RecommendationReport(note="No analysis available, so nothing to recommend.")

    if portfolio.trading_halted:
        return RecommendationReport(note="Trading is halted by the stop-loss, "
                                         "so no new assets are recommended.")

    # Same inputs the Decision Agent used: debate-adjusted returns
    adjusted = apply_ratings(analysis, ratings)
    scores = {s.symbol: s for s in score_assets(adjusted, asset_types, profile.risk_level)}

    base_values = end_state(portfolio, approved_actions)
    base = plan_metrics(base_values, results, savings_rate)
    picked = [s for s, v in base_values.items()
              if v >= MIN_TRADE and (s in scores or s == SAVINGS)]

    found: list[AssetRecommendation] = []
    not_recommended: dict[str, str] = {}

    for symbol, score in scores.items():
        if symbol in picked:
            continue

        category = CATEGORY_OF_ASSET_TYPE.get(score.asset_type)
        if category is None:
            not_recommended[symbol] = f"unknown asset type '{score.asset_type}'"
            continue

        if ratings.get(symbol) == "Sell":
            not_recommended[symbol] = ("rated Sell by the Bull/Bear debate; "
                                       "not a settings issue")
            continue

        change = _blocking_change(score.expected_return, score.annual_volatility,
                                  category, profile, savings_rate)
        if change is None:
            not_recommended[symbol] = _why_not_settings(score.expected_return,
                                                        score.annual_volatility,
                                                        category, profile, savings_rate)
            continue

        blocked_by, label, update = change
        relaxed = profile.model_copy(update=update)
        lam = RISK_AVERSION[relaxed.risk_level]
        utility = _utility(score.expected_return, score.annual_volatility, lam)

        # Compare with the weakest picked asset, same lambda
        compared_with, compared_utility = _weakest_pick(picked, scores, savings_rate, lam)
        beats = utility > compared_utility
        if not beats:
            not_recommended[symbol] = (
                f"even with {label} it scores {utility:.4f}, below "
                f"{compared_with} ({compared_utility:.4f}) in your plan")
            continue

        # Re-run decision + Safety Guard with only this setting changed
        plan = make_debate_aware_decisions(analysis, ratings, relaxed, portfolio,
                                           asset_types=asset_types, savings_rate=savings_rate)
        if plan.status != "PROPOSED":
            not_recommended[symbol] = f"with {label} the Decision Agent proposes nothing"
            continue

        outcome = negotiate(plan, relaxed, portfolio, asset_types, peak_value)
        bought = sum(a.amount for a in outcome.approved_actions
                     if a.action == ActionType.BUY and a.symbol == symbol)
        if outcome.status != "APPROVED" or bought < MIN_TRADE:
            not_recommended[symbol] = (f"with {label} the Safety Guard does not approve "
                                       f"a purchase of {symbol}")
            continue

        after = plan_metrics(end_state(portfolio, outcome.approved_actions),
                             results, savings_rate)
        d_ret = round(after.expected_return - base.expected_return, 6)
        d_vol = round(after.volatility - base.volatility, 6)
        d_dd = round(after.drawdown - base.drawdown, 6)

        found.append(AssetRecommendation(
            symbol=symbol,
            asset_type=score.asset_type,
            category=category,
            rating=ratings.get(symbol),
            blocked_by=blocked_by,
            why_left_out=_skip_reason(profile, category),
            constraint_change=label,
            profile_update=_jsonable(update),
            expected_return=round(score.expected_return, 6),
            annual_volatility=round(score.annual_volatility, 6),
            max_drawdown=round(score.maximum_drawdown, 6),
            utility=round(utility, 6),
            compared_with=compared_with,
            compared_utility=round(compared_utility, 6),
            beats_compared=True,
            suggested_amount=round(bought, 2),
            expected_return_delta=d_ret,
            volatility_delta=d_vol,
            drawdown_delta=d_dd,
            passed_safety_guard=True,
            explanation=_explain(symbol, category, _in_words(update, profile),
                                 score.expected_return,
                                 score.annual_volatility, compared_with, bought,
                                 d_ret, d_vol, d_dd, ratings.get(symbol)),
        ))

    # Best gain first; ties go to the smaller added risk
    found.sort(key=lambda r: (-(r.expected_return_delta or 0.0), r.volatility_delta or 0.0))
    for extra in found[top_n:]:
        not_recommended[extra.symbol] = "a better recommendation was ranked above it"
    found = found[:top_n]

    if found:
        names = ", ".join(r.symbol for r in found)
        note = (f"{len(found)} asset(s) your settings left out would score better than "
                f"part of your plan: {names}. Nothing changes unless you accept one.")
    else:
        note = "No asset your settings left out would do better and pass the Safety Guard."

    return RecommendationReport(picked=picked, recommendations=found,
                                not_recommended=not_recommended, note=note)


# ------------------------------------------------------------------ helpers

def _utility(expected: float, volatility: float, lam: float) -> float:
    return expected - lam * volatility ** 2


def _blocking_change(expected: float, volatility: float, category: str,
                     profile: UserProfile, savings_rate: float
                     ) -> tuple[str, str, dict] | None:
    """(blocked_by, label, profile_update) for the smallest change that lets it in."""

    blocked: list[str] = []
    labels: list[str] = []
    update: dict = {}

    if category not in profile.allowed_categories:
        blocked.append("allowed_categories")
        labels.append(f"allow {category}")
        update["allowed_categories"] = [*profile.allowed_categories, category]

    if _utility(expected, volatility, RISK_AVERSION[profile.risk_level]) <= savings_rate:
        level = _lowest_level_that_beats_savings(expected, volatility, profile, savings_rate)
        if level is None:
            return None  # no setting helps: it never beats savings
        blocked.append("risk_level")
        labels.append(f"risk_level: {profile.risk_level.value} -> {level.value}")
        update["risk_level"] = level

    if not update:
        return None  # allowed and beats savings: left out for budget, not settings
    return ", ".join(blocked), " and ".join(labels), update


def _lowest_level_that_beats_savings(expected: float, volatility: float,
                                     profile: UserProfile, savings_rate: float
                                     ) -> RiskLevel | None:
    start = RISK_STEPS.index(profile.risk_level) + 1
    for level in RISK_STEPS[start:]:
        if _utility(expected, volatility, RISK_AVERSION[level]) > savings_rate:
            return level
    return None


def _why_not_settings(expected: float, volatility: float, category: str,
                      profile: UserProfile, savings_rate: float) -> str:
    beats_now = _utility(expected, volatility, RISK_AVERSION[profile.risk_level]) > savings_rate
    if category in profile.allowed_categories and beats_now:
        return "allowed by your settings; better-scoring assets used the budget first"
    return "its return after risk does not beat savings at any risk level"


def _weakest_pick(picked: list[str], scores: dict, savings_rate: float,
                  lam: float) -> tuple[str, float]:
    """The picked asset with the lowest utility at this lambda (savings if none)."""

    options = [(s, _utility(scores[s].expected_return, scores[s].annual_volatility, lam))
               for s in picked if s in scores]
    if SAVINGS in picked or not options:
        options.append((SAVINGS, savings_rate))
    return min(options, key=lambda pair: pair[1])


def _skip_reason(profile: UserProfile, category: str) -> str:
    if category not in profile.allowed_categories:
        return f"{category} is not in your allowed asset types"
    return "its return after risk does not beat savings at your risk level"


def _in_words(update: dict, profile: UserProfile) -> str:
    """The profile change as a plain phrase: 'allow commodities and raise ...'."""

    parts = []
    if "allowed_categories" in update:
        added = [c for c in update["allowed_categories"] if c not in profile.allowed_categories]
        parts.append("allow " + ", ".join(added))
    if "risk_level" in update:
        parts.append(f"raise your risk level from {profile.risk_level.value} "
                     f"to {update['risk_level'].value}")
    return " and ".join(parts)


def _jsonable(update: dict) -> dict:
    return {k: (v.value if isinstance(v, RiskLevel) else v) for k, v in update.items()}


def _explain(symbol: str, category: str, change: str, expected: float, volatility: float,
             compared_with: str, bought: float, d_ret: float, d_vol: float, d_dd: float,
             rating: str | None) -> str:
    def points(x: float) -> str:
        return f"{x * 100:+.1f} points"

    rated = f", debate rating {rating}" if rating else ""
    return (f"{symbol} ({category}{rated}) was left out by your settings, yet it scores "
            f"higher than {compared_with} in your plan: expected return {pct(expected)} a "
            f"year with {pct(volatility)} volatility. If you {change}, the plan would put "
            f"{money(bought)} into {symbol} and the Safety Guard approves it. Whole "
            f"portfolio: return {points(d_ret)}, volatility {points(d_vol)}, drawdown "
            f"{points(d_dd)}. Nothing changes unless you accept.")
