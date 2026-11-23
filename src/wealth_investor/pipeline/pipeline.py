from wealth_investor.agents.decision_agent import revise_action
from wealth_investor.agents.safety_guard import GuardStatus, review_plan


def run_guarded_loop(plan, profile, portfolio, asset_types, peak_value=None, max_rounds=10):
    for _ in range(max_rounds):
        report = review_plan(plan, profile, portfolio, asset_types, peak_value)

        if report.status != GuardStatus.BLOCKED:
            return report  # approved, or halted: stop looping

        revised = revise_action(report.request, profile, report.portfolio_at_block)
        actions = [revised if a is report.request.action else a for a in plan.actions]
        plan = plan.model_copy(update={"actions": actions})

    raise RuntimeError("loop did not finish")