import pandas as pd
import pytest

from wealth_investor.agents.decision_agent import (
    ActionType, DecisionPlan, ProposedAction, RiskLevel, UserProfile,
)
from wealth_investor.portfolio import paper


def test_practice_trades_track_gains_losses_and_recheck_stop_loss(tmp_path):
    path = tmp_path / "paper.sqlite3"
    paper.start(1_000, path)
    profile = UserProfile(balance=1_000, max_per_transaction=500, max_asset_share=1, stop_loss=0.10)
    plan = DecisionPlan(status="PROPOSED", risk_level=RiskLevel.MODERATE, risk_aversion=2)
    buy = ProposedAction(action=ActionType.BUY, symbol="SPY", amount=500, reason="Test buy")
    sell = ProposedAction(action=ActionType.SELL, symbol="SPY", amount=240, reason="Test sell")

    def quotes(price, day):
        return {"SPY": paper.Quote(price, pd.Timestamp(day, tz="UTC"), "Daily close")}

    entry = quotes(100, "2025-01-02")
    assert paper.apply_plan("buy", 0, plan, [buy], profile, entry, path=path)
    assert not paper.apply_plan("buy", 0, plan, [buy], profile, entry, path=path)

    up = quotes(120, "2025-01-03")
    account = paper.read_account(path)
    assert account.holdings["SPY"].shares == 5
    assert account.portfolio(up).total_value() == 1_100
    _, peak = paper.observe(account, up, path)
    assert peak == 1_100

    assert paper.apply_plan("sell", 1, plan, [sell], profile, up, path=path)
    account = paper.read_account(path)
    assert account.realized == 40
    assert account.holdings["SPY"].basis == 300
    down = quotes(80, "2025-01-06")
    assert account.portfolio(down).total_value() == 980
    assert account.portfolio(down).holdings["SPY"] - account.holdings["SPY"].basis == -60
    with pytest.raises(ValueError, match="stop-loss"):
        paper.apply_plan("after-halt", 2, plan, [buy], profile, down, path=path)
    assert paper.read_account(path).revision == 2
