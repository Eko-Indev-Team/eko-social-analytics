"""One lead count for every Meta insights reader (M-17).

Meta reports one on-Facebook lead under both ``lead`` and ``onsite_conversion.lead_grouped``. They are the same
conversions, so the count is the larger of the two, never their sum. Ad Studio insights and the Meta Ads sync both use
:func:`lead_count`, so the same Meta row always gives the same number in both places.
"""

from __future__ import annotations

from collections.abc import Iterable

LEAD_ACTION_TYPES = ("lead", "onsite_conversion.lead_grouped")


def lead_count(actions: Iterable[dict] | None) -> int:
    best = 0
    for action in actions or []:
        if not isinstance(action, dict) or action.get("action_type") not in LEAD_ACTION_TYPES:
            continue
        try:
            best = max(best, int(float(action.get("value", 0))))
        except (TypeError, ValueError):
            continue
    return best
