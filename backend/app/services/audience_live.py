"""Live audience (Batch 14, P1-2): follower counts and the daily follower series of each connected Instagram account.

Rules (docs/METRICS.md, "LiveAudienceOut"):

* Per account only. Followers of different accounts are never added: one person can follow several accounts.
* ``followersCount`` is the profile count read at the last sync (``profileFetchedAt``), not a period figure.
* The series has one point per UTC day with the last follower count stored that day; days without a sync are null.
* ``followerChange`` is last minus first observed day in the period, and is ``unavailable`` with fewer than two days.
* Demographics are not requested from Instagram by the sync, so they are ``not_synced`` and no breakdown is shown.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import InstagramConnection
from app.models.enums import IgConnectionStatus
from app.schemas import audience_live as s
from app.services.instagram.queries import account_history

DEMOGRAPHICS_REASON = ("NADIA does not sync follower demographics (age, gender, location) yet, so no breakdown is shown. "
                       "Instagram only reports them for accounts with at least 100 followers.")


def _change(points: list) -> s.FollowerChangeOut:
    observed = [p for p in points if p.value is not None]
    if len(observed) < 2:
        return s.FollowerChangeOut(status="unavailable", value=None, from_date=None, to_date=None,
                                   reason="Needs follower counts from at least two different days in this period.")
    first, last = observed[0], observed[-1]
    return s.FollowerChangeOut(status="ok", value=last.value - first.value, from_date=first.date, to_date=last.date, reason=None)


def live_audience(db: Session, *, days: int) -> s.LiveAudienceOut:
    connections = list(db.scalars(select(InstagramConnection)
                                  .where(InstagramConnection.status != IgConnectionStatus.disconnected)
                                  .order_by(InstagramConnection.username)))
    accounts = []
    for c in connections:
        history = account_history(db, c.id, days=days)
        series = next((x for x in history.series if x.metric == "followers_count" and x.kind == "daily_snapshot"), None)
        points = series.points if series else []
        accounts.append(s.LiveAudienceAccountOut(
            id=c.id, username=c.username, name=c.name, profile_picture_url=c.profile_picture_url,
            followers_count=c.followers_count, follows_count=c.follows_count, profile_fetched_at=c.profile_fetched_at,
            last_synced_at=c.last_synced_at, follower_change=_change(points), follower_series=points,
            observed_days=series.observed_days if series else 0,
            demographics=s.DemographicsOut(status="not_synced", reason=DEMOGRAPHICS_REASON),
        ))
    synced = [c.last_synced_at for c in connections if c.last_synced_at]
    return s.LiveAudienceOut(
        days=days, synced_at=max(synced) if synced else None, accounts=accounts,
        note="Per connected Instagram account, from counts NADIA stored at each sync. Accounts are never added together; "
             "empty days are gaps, not zeros.",
    )
