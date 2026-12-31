# Publishing: content calendar, repeating posts, Facebook video and photos, website-link comment

This page covers organic posting on the Facebook Page and the Instagram account: what NADIA sends to Meta, what it
keeps itself, and what is still to be checked against the live Graph API (marked **not verified live**).

## Content calendar (Publish → Calendar, `/publishing/calendar`)

- One calendar for both platforms: month, week and list views, a platform filter, and the posts' status
  (scheduled, published, failed). Posts the content agent made carry an **Agent** tag; posts of a repeat carry a
  repeat mark.
- Data: `GET /api/v1/publishing/calendar?from&to&platform` (range at most 100 days, at most 1,500 posts). It joins
  Facebook Page posts (`facebook_posts`), Instagram posts made in NADIA (`instagram_publications`), Instagram posts
  read from Meta (`instagram_media`), and repeat dates still waiting in NADIA (`post_series_items`).
- Each post says what can be done with it (`editable`, `reschedulable`, `cancellable`) and, when not, why
  (`lockedReason`). Dragging a post to another day keeps its time and only works where `reschedulable` is true.
- Edit / move: `PATCH /publishing/calendar/items/{ref}` (`message`, `scheduledAt`). Cancel one post:
  `POST /publishing/calendar/items/{ref}/cancel`.

What can be changed:

| Post | Text | Time | Cancel |
|---|---|---|---|
| Facebook post scheduled from NADIA (text, link, photo, photos) | yes | yes, `POST /{post-id}` with `scheduled_publish_time` (**not verified live**) | yes (delete) |
| Facebook video scheduled from NADIA | no | no: cancel and schedule again | yes |
| Facebook post published | yes (NADIA-made only) | no | no (delete from the Posts page) |
| Instagram post scheduled in NADIA (not yet at Meta) | yes | yes | yes |
| Instagram post published | no (Meta has no caption edit for the content API) | no | no |
| Repeat date still waiting in NADIA | yes | yes | yes |
| Posts made outside NADIA | no | no | no |

## Repeating posts ("Repeat" in both composers)

- Daily, Weekdays (Mon–Fri) or Weekly on chosen days; ends after N posts (2–90) or on a date (within 365 days).
  Times are India time (`Asia/Kolkata`). The first post is always the time chosen in the composer.
- `POST /api/v1/publishing/series` makes a `post_series` row and one `post_series_item` per date. Each date is
  checked by the same rules as a single post (write policy, permissions, compliance_guard caption rules).
- Meta only takes scheduled posts a limited time ahead: Facebook 10 minutes to 30 days
  (https://developers.facebook.com/docs/pages-api/posts/), Instagram up to 75 days in NADIA's own scheduler.
  A date inside the window goes to Meta (Facebook) or to NADIA's Instagram scheduler right away; a later date
  waits in NADIA (`waiting_for_window`) and the Celery beat job `post_calendar.tick` (every 2 minutes) sends it
  when it comes within reach. A date that was missed (worker down) is marked `missed`, never sent late.
- `POST /publishing/series/{id}/cancel` cancels every date still to come (deletes the scheduled Facebook posts at
  Meta, cancels the Instagram ones); published posts stay. Videos cannot repeat.
- Every send and cancel is written to the audit trail through the existing Facebook / Instagram actions.

## Facebook video and multi-photo posts

- **Video:** upload with `PUT /api/v1/facebook/videos` (MP4 / MOV, at most `FACEBOOK_VIDEO_MAX_MB`, default 50 MB),
  then post with `videoAssetId` (+ optional `thumbnailAssetId`, `title`). NADIA posts to
  `https://graph-video.facebook.com/{page-id}/videos` (`description`, `title`, `thumb`, and for a scheduled video
  `published=false` + `scheduled_publish_time`). Docs: https://developers.facebook.com/docs/video-api/guides/publishing/.
  The stored file is removed once Facebook accepted it. **Not verified live:** scheduling on graph-video, the
  thumbnail, deleting a scheduled video, and whether the feed sync sees the video's post id.
- **Several photos (2–10):** each photo is uploaded unpublished to `/{page-id}/photos` (`published=false`, and
  `temporary=true` for a scheduled post), then one `/{page-id}/feed` post carries `attached_media`.
  Docs: https://developers.facebook.com/docs/pages-api/posts/#publish-posts-with-multiple-photos (**not verified
  live**, notably `temporary=true` with a scheduled post).

## Website link as the first comment

- On by default in both composers ("Add website link as first comment", editable text, `{link}` placeholder). The
  content agent has the same setting (`content_scheduler` → `firstComment`, on by default).
- Right after a post goes live, NADIA comments the tracked Kiosk link:
  `https://kiosk.eko.in/?utm_source=facebook|instagram&utm_medium=organic&utm_campaign=nadia_post&utm_content={post id}&placement=facebook_organic|instagram_organic`
  (`POST_FIRST_COMMENT_URL`). For scheduled posts the `post_calendar.tick` job adds it once the post is published.
- Facebook: `POST /{post-id}/comments` (`pages_manage_engagement`). Instagram: `POST /{ig-media-id}/comments`
  (`instagram_business_manage_comments` / `instagram_manage_comments`). Without the permission, or if Meta refuses,
  the comment is skipped with a warning; the post itself never fails. Each comment is audited.
- Links in Instagram comments cannot be tapped (Instagram shows them as text). The composer says so and suggests
  "link in bio".
- The default text passes the compliance rules (tested in `tests/test_post_calendar.py`).

## Sign-ups by platform (organic)

- The Kiosk site keeps `utm_source`, `utm_medium`, `utm_campaign`, `utm_content` and `placement` (not `utm_term`).
- Lead attribution (`services/lead_attribution.py`) counts a sign-up with `utm_medium=organic` or
  `placement=facebook_organic|instagram_organic` as **organic** on that platform (`facebook_organic`,
  `instagram_organic`), never as ad spend. A paid `utm_source=fb` stays "platform not recorded" unless `placement`
  or `utm_term` says otherwise. `services/ads/platform_split.py` leaves organic sign-ups out of the ad split.
- The calendar's details show "Kiosk sign-ups from this post (organic)" by matching `utm_content` to the post.
