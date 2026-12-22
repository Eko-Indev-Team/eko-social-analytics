"""Rule-based advice for a built ad (port of AdMarketer ``src/agent/optimizer.py`` + the webapp's plain-language texts).

Bounded and advisory only: it never acts on its own and never raises its own spend ceiling.

The daily budget check compares **today's** spend (Meta ``date_preset=today``, a day in the ad account's timezone) with
``max_daily_spend``. A total over any other window can never pass or fail it, and an unknown today is reported as
``budget_unavailable``, never as "under budget" (M-27). Unavailable metrics get no advice at all (M-19): the caller does
not call :func:`evaluate` without a metrics row.
"""

from __future__ import annotations

ACTION_EXPLANATIONS = {
    "pause": {"tone": "warn", "text": "You've spent more than your daily budget. Consider pausing this ad or raising the budget."},
    "increase_budget": {"tone": "good", "text": "This ad is getting good results for a low cost. You could reach more people by increasing the budget."},
    "flag_fatigue": {"tone": "warn", "text": "The same people are seeing this ad too many times. It may be time to refresh the picture or wording."},
    "budget_unavailable": {"tone": "warn", "text": "Today's spend could not be read from Meta, so NADIA cannot say whether this ad is within its daily budget."},
    "hold": {"tone": "good", "text": "Everything looks fine. No action needed right now."},
}


def evaluate(metrics: dict, guardrails: dict, *, today_spend: float | None) -> list[tuple[str, str]]:
    """guardrails: {"max_daily_spend": float, "target_cpa": float | None}; ``today_spend``: today's spend in the ad
    account's timezone, or None when it could not be read → [(action, reason)]."""
    actions: list[tuple[str, str]] = []
    cap = guardrails.get("max_daily_spend")
    if cap is not None:
        if today_spend is None:
            actions.append(("budget_unavailable", "Today's spend is unavailable; the daily budget check was not made"))
        elif today_spend > cap:
            actions.append(("pause", f"Today's spend {today_spend} exceeded max_daily_spend {cap}"))

    cpa = metrics.get("cpa")
    target = guardrails.get("target_cpa")
    if cpa is not None and target and cpa > target * 1.5:
        actions.append(("pause", f"CPA {cpa} is 1.5x above target_cpa {target}"))
    elif cpa is not None and target and cpa < target * 0.7 and not (cap is not None and today_spend is None):
        # Never suggest spending more while today's spend against the cap is unknown.
        actions.append(("increase_budget", f"CPA {cpa} well under target {target}, performing well"))

    if (metrics.get("frequency") or 0) > 4:
        actions.append(("flag_fatigue", f"Frequency {metrics['frequency']} is high, audience may be fatigued"))

    if not actions:  # "hold" only when every check could be made
        actions.append(("hold", "Within guardrails, no action needed"))
    return actions


def explain(actions: list[tuple[str, str]]) -> list[dict]:
    return [{"action": a, "reason": r, **ACTION_EXPLANATIONS.get(a, {"tone": "good", "text": r})} for a, r in actions]
