"""The calendar job (Celery beat, every 2 minutes): repeating-post dates that came inside Meta's window become posts,
first comments of posts that went live are added, and uploaded video bytes NADIA no longer needs are removed."""

from __future__ import annotations

import logging
from datetime import timedelta

from sqlalchemy import select, update

from app.core.config import Settings
from app.models import FacebookPost, FacebookVideoAsset
from app.services.common import utcnow

from . import first_comment, series

logger = logging.getLogger("nadia.post_calendar.tick")

VIDEO_KEEP = timedelta(hours=24)  # an uploaded video never posted is removed after a day


def release_videos(session_factory) -> int:
    """Remove the bytes of videos already sent to Facebook, or uploaded more than a day ago and never posted."""
    now = utcnow()
    with session_factory() as db:
        used = {str(v) for v in db.scalars(select(FacebookPost.media["videoAssetId"].astext)
                                           .where(FacebookPost.media["videoAssetId"].astext.is_not(None)))}
        ids = [row.id for row in db.execute(select(FacebookVideoAsset.id, FacebookVideoAsset.created_at)
                                            .where(FacebookVideoAsset.released_at.is_(None)))
               if row.id in used or row.created_at < now - VIDEO_KEEP]
        if not ids:
            return 0
        db.execute(update(FacebookVideoAsset).where(FacebookVideoAsset.id.in_(ids)).values(data=None, released_at=now)
                   .execution_options(synchronize_session=False))
        db.commit()
        return len(ids)


def run(session_factory, settings: Settings, *, facebook_client_factory, instagram_client_factory, cipher_factory) -> dict:
    def makers_factory(platform: str):
        if platform == "facebook":
            if facebook_client_factory is None:
                return None
            return series.Makers(settings=settings, facebook_client=facebook_client_factory(), cipher=cipher_factory())
        if instagram_client_factory is None:
            return None
        return series.Makers(settings=settings, instagram_client=instagram_client_factory(), cipher=cipher_factory())

    result = {"series": series.materialize_due(session_factory, settings, makers_factory=makers_factory),
              "firstComments": first_comment.process_due(session_factory, settings, facebook_client=facebook_client_factory,
                                                         instagram_client=instagram_client_factory, cipher_factory=cipher_factory),
              "videosReleased": release_videos(session_factory)}
    logger.info("calendar tick %s", result)
    return result
