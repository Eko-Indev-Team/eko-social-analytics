# Meta App Review and live verification checklist (Batch 11, 19 December 2026)

**Status: nothing on this list is live verified.** The CI suites run against a simulated Meta (`httpx.MockTransport`,
and the Playwright mock in `frontend/e2e`). A green CI result is not live verification. Record every item below with
its **date, staging environment, Meta test asset ID and operator**. Never use production assets, real customer data
or real spend unless an amount is approved in writing.

Related: `docs/RELEASE_READINESS.md` §8 (blockers), docs/OPERATIONS.md "Meta release and app setup" (dashboard URLs),
`backend/scripts/live_verify/README.md` (offline-first ads verifier and staging authorisation format).

## A. Before App Review (Eko / Meta Business admin)

- [ ] Business Verification of the Eko business portfolio is complete.
- [ ] Both apps (Facebook "Kiosk_ad_maker", Instagram "SocialBoard") have their legal URLs public and loading anonymously:
      `/privacy-policy`, `/terms-of-service`, `/data-deletion`. Legal has approved the text (gate 5).
- [ ] App domain `indev.eko.in` (or the production host). Redirect URIs registered **exactly** as in
      docs/OPERATIONS.md, under `/eko-social-analytics/api/v1/…`. `python -m scripts.release_config_check` reports
      `OAUTH-ORIGIN OK` for each on the target environment.
- [ ] Data deletion and deauthorize callbacks are registered **only after** the signed-callback identity check (X-11,
      not started).
- [ ] Business admin grants (gate 4): Pages, ad accounts, **Lead Access** for the Page's forms, Instagram actor, and
      Custom Audience terms if audiences are used (P1-11 not started).

## B. Permissions to request (taken from the scopes the code checks)

| Permission | Used for (code) | Needed for release? |
|---|---|---|
| `business_management`, `pages_show_list`, `pages_read_engagement` | Business connection minimum (`services/facebook/business.py` `REQUIRED_SCOPES`) | Yes |
| `ads_read` | Ads reporting (`ADS_SCOPE`) | Yes, if ads reporting ships |
| `ads_management`, `pages_manage_ads` | Ad Studio publish, pause, edit (write) | Only with `NADIA_INTEGRATION_MODE=live` |
| `leads_retrieval` | Lead ingest, lead-form discovery | Yes, if leads ship |
| `pages_manage_posts` | Facebook publishing | Only with live mode |
| `pages_manage_engagement`, `pages_read_user_content` | Comment reply, hide, delete; reading comments | Reading: yes. Moderation: live mode |
| `pages_manage_metadata` | Page webhook subscription | Yes, for webhooks |
| `read_insights` | Page insights | Yes |
| `pages_messaging` | Messenger inbox (P1-1) | Only if `MESSAGING_ENABLED` (off) |
| `instagram_business_basic`, `instagram_business_manage_insights` | Instagram login default scopes (`INSTAGRAM_OAUTH_SCOPES`) | Yes |
| `instagram_business_manage_comments` / `instagram_manage_comments` | Instagram comments sync and moderation | Yes, if comments ship |
| `instagram_business_content_publish` / `instagram_content_publish` | Instagram publishing (`PUBLISH_SCOPES`) | Only with live mode |
| `instagram_business_manage_messages` / `instagram_manage_messages` | Instagram DMs (agents, inbox) | Only if messaging is approved |
| Human Agent feature | Messenger replies up to 7 days (`MESSAGING_HUMAN_AGENT_APPROVED`) | Only if messaging is approved |

Request only what the first release uses. Each permission needs a screencast of the working feature on the staging
environment, so live verification (C) comes before submission.

## C. Live verification on staging (plan §13 gate 6)

For each item: date · environment · asset ID · operator · result (`live_verified` / `inconclusive` / `failed`) ·
evidence location (private).

- [ ] **OAuth, Facebook app:** connect, scopes granted, Page listed, token stored encrypted, reconnect after expiry.
- [ ] **OAuth, Instagram app:** Unified Login (config ID) or legacy flow. Account connected and insights readable.
- [ ] **Google sign-in** on the target host. The flow cookie path is under `/eko-social-analytics` (PR #15 history).
- [ ] **Signed-callback identity (X-11):** deauthorize and data-deletion callbacks resolve to the identity NADIA
      recorded. **Not started; it blocks registering those callbacks.** Procedure (Batch 12 prepared the tooling only):
      1. On staging, connect a Meta test user through each flow (Facebook Login for Business, legacy Page login if
         used, Instagram Login), so NADIA stores that user's identity.
      2. Note the time, then send the App Dashboard's deauthorize and data-deletion test requests for that test user,
         one per app.
      3. Run `python -m scripts.signed_callback_report --since <time>` in the API container. A `matched` line means
         the signed `user_id` equals the stored identity; `unmatched` (or no deauthorize line) means it does not, and
         `services/facebook/signed.py` / `services/instagram/connections.py` must be revisited before registering
         the callbacks.
      4. Record date, app, flow, test user (not its ID in Git) and the report lines here; that record is AC-X-11.
- [ ] **Webhooks:** challenge and signed delivery for `feed`, `leadgen`, `comments`, `mentions` (P1-5 not started) and
      `messages` (only if messaging is enabled). Duplicate handling; logs contain no tokens or query values.
- [ ] **Publishing:** Instagram image, carousel and video; Facebook post and edit (P1-21 partial). The quota deferral
      is observed.
- [ ] **Comment moderation:** reply, hide and delete on Facebook and Instagram.
- [ ] **Content calendar and repeats (`docs/PUBLISHING.md`):** move a scheduled Facebook post (`POST /{post-id}` with
      `scheduled_publish_time`); a daily repeat whose later dates wait in NADIA and reach Meta through
      `post_calendar.tick`; cancel a series.
- [ ] **Facebook video and photos:** a scheduled video on `graph-video.facebook.com/{page-id}/videos` with a
      thumbnail, then deleted; the feed sync finds the video's post; a multi-photo post (`attached_media`) published
      and scheduled (`temporary=true` photos).
- [ ] **Website-link first comment:** added on a Facebook post (`pages_manage_engagement`) and an Instagram post
      (`instagram_business_manage_comments`), also for a scheduled post once live and for a scheduled video; without
      the permission the post goes out and the comment is skipped with a warning. Check that the Kiosk site keeps
      `placement=facebook_organic|instagram_organic` and that the sign-up shows as organic on the right platform.
- [ ] **Ads (sandbox ad account):** publish (all objects paused) → activate → pause → edit → duplicate, with **no real
      spend** (or an approved amount). The spending limit is enforced. An unanswered write stays `unconfirmed` and is
      never resent.
- [ ] **Insights sync:** Page, Instagram account and media, ads daily insights. The figures match Meta's own tools for
      the same dates.
- [ ] **Lead ingest:** a test lead via the Lead Ads testing tool arrives once, with campaign and ad attribution.
- [ ] **Grant revocation (P1-19):** disconnect removes the grant at Meta on a test user, before
      `META_GRANT_REVOCATION_ENABLED` is turned on.
- [ ] **Data deletion:** a signed deletion request removes the credential in the matching workspace only. The receipt
      page is public. Pending receipts are re-checked (PRIV-1).
- [ ] **Messaging send and receive:** only if messaging is approved and enabled.
- [ ] **Read-only mode:** with `NADIA_INTEGRATION_MODE=read_only`, every write is refused with the translated message,
      and posts show "Blocked — Read-only mode".

## D. After verification

- [ ] Submit App Review with screencasts from C. Record the review IDs and outcomes.
- [ ] Update the tracker rows from "mocked provider" to "live verified (date, asset)" **only** for items that passed
      in C.
