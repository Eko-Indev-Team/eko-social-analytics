# Unified Facebook + Instagram: plan and contracts (2026-11-30)

NADIA is one place for Eko's Facebook and Instagram work. Until now the app was mostly Instagram: "New campaign"
was an Instagram-only planning record, Ad Studio (real Meta ads) was a separate tab, leads lived in two places, the
dashboard showed Instagram only, and the Facebook Page (organic posts, comments, followers) was not connected at all.

Owner decisions (2026-11-30):
- Platform choice on every campaign: **Facebook / Instagram / Both**. Drafts are saved and listed under that label.
- **New campaign and Ad Studio become one flow.** Every Ad Studio step moves into New campaign. The separate Ad Studio
  tab goes away (`/ads/studio` redirects to the new flow; `?draft=<id>` keeps working for existing drafts).
- Ads can send people to a **website** or a **Meta lead form (Instant Form)**. A lead form asks Eko's SBI/ESAF
  questions so leads qualify automatically.
- **Facebook Page organic** is added in this round: connect the Page, see growth, list/create/delete posts, read and
  reply to comments. Real data arrives only after Meta grants the Page permissions; until then the app says
  "not connected" (api mode never shows sample numbers).
- **One Leads page** for both platforms, and a **platform switch (All / Facebook / Instagram)** on the dashboard.

Rules that still apply: no fake Meta data in api mode (demo mode = sample data, clearly labelled); secrets only in
`backend/.env`; every new UI string goes through `t()`/`msg()` (translations are done once at the end); lead
qualification rules are in `docs/LEAD_QUALIFICATION.md` and `backend/app/services/qualification.py` (do not change
them).

## Shared vocabulary

`Platform = 'facebook' | 'instagram' | 'both'` (campaigns, studio drafts). A single lead or comment uses
`'facebook' | 'instagram'` (or `null` when Meta did not say).

## Part A: backend, unified campaigns + leads + dashboard summary

Migration `b3f1c9d2e4a7` (file `backend/migrations/versions/20261130_b3f1c9d2e4a7_unified_campaigns.py`, already
created as a no-op placeholder; Part A fills it in).

- `campaigns.platform` text NOT NULL, default `'instagram'` for existing rows; check constraint in the three values.
  `campaigns.account_id` becomes nullable (a Facebook-only campaign has no Instagram account). Add
  `campaigns.studio_draft_id` (nullable FK → `ads_studio_drafts.id`, ON DELETE SET NULL).
- `ads_studio_drafts.platform` (same three values, default `'both'`) and `ads_studio_drafts.campaign_id` (nullable FK →
  `campaigns.id`, ON DELETE SET NULL).
- `ads_leads.platform` (`'facebook' | 'instagram' | NULL`). Sync asks Meta for the lead's `platform` field
  (`fb`/`ig` → `facebook`/`instagram`).
- API:
  - `POST /campaigns` and `PATCH /campaigns/{id}` accept `platform`; `GET /campaigns?platform=` filters (`both`
    campaigns match facebook and instagram filters). Campaign responses include `platform` and `studioDraftId`.
  - Studio draft create accepts `platform`, `campaignId`, and `brief.destination: 'website' | 'lead_form'`. Lead-form
    drafts carry a form spec (intro, questions, privacy-policy URL, thank-you text). Default questions: full name,
    phone, PIN code, education (10th / 12th or Intermediate / Graduate / Post-graduate), "Can you invest ₹3–5 lakh?"
    (yes/no), and "If not, would you consider ESAF (zero investment, ₹1,999 registration)?" (yes/no). The answers map
    onto the existing qualification fields.
  - Publish honours the platform: `facebook` → `publisher_platforms=["facebook"]`; `instagram` → the existing
    Instagram-only path; `both` → `["facebook","instagram"]`. Lead-form drafts create the Instant Form on
    `META_ADS_PAGE_ID` and use the leads objective with an on-ad destination. A missing privacy URL or page is a clear
    `not_configured` error, never a silent fallback.
  - `GET /leads/unified?platform=all|facebook|instagram&q=&status=&qualification=&page=&pageSize=` returns
    `{ items: UnifiedLead[], total, counts: { all, facebook, instagram } }`. Each `UnifiedLead` has: `id`
    (`ig:<id>` or `ad:<id>`), `kind` (`'instagram' | 'ad'`), `platform`, `name`, `phoneMasked`, `location`, `pincode`,
    `sourceLabel` (e.g. "Instagram comment", "Facebook lead form"), `campaignId`, `campaignName`, `adName`,
    `createdAt`, `status`, and `qualificationStatus`. PII masking follows the same rules as today (`ads:leads` to
    unmask).
  - `GET /dashboard/summary?platform=all|facebook|instagram` returns
    `{ platform, kpis: { reach, impressions, engagementRate, leads, qualifiedLeads, adSpendInr, costPerLeadInr,
    followers }, byPlatform: { facebook: {...same keys}, instagram: {...} }, sources: { instagram: bool,
    facebookAds: bool, facebookPage: bool } }`. Values come from real tables. A missing source is reported in
    `sources` and its numbers are `null`, never 0-filled guesses. Facebook Page numbers come from Part B's tables when
    they exist (import lazily so Part A works on its own).
  - **Cost is split per platform (owner, 2026-11-30): Instagram gets spend and cost per lead too, not only Facebook.**
    `byPlatform.instagram.adSpendInr` / `byPlatform.facebook.adSpendInr` come from Meta's insights broken down by
    `publisher_platform` (already stored per ad in `ads_meta_ads.breakdowns.platform`; extend the sync if spend,
    impressions, reach or clicks are missing from that breakdown). Leads per platform come from `ads_leads.platform`.
    `costPerLeadInr` = platform spend ÷ that platform's ad leads (null when there are no leads). Spend on
    `messenger`/`audience_network` placements counts under `facebook`. Ad leads with an unknown platform count only in
    `all`. The same per-platform split (spend, impressions, reach, clicks, CTR, leads, CPL) is also exposed per ad and
    per campaign, so the Ads and Campaigns screens can show Facebook vs Instagram cost side by side.

## Part B: backend, Facebook Page

Migration `c8e4a2f6d1b9` (down_revision `b3f1c9d2e4a7`).

- Tables: `facebook_pages` (workspace, page_id, name, picture_url, category, followers_count, fan_count, encrypted page
  token + key version, status `connected|action_required|expired|disconnected`, granted scopes, connected_by member,
  last_synced_at, last_error), `facebook_posts` (page FK, post id, message, permalink, created_time, type, media url,
  likes, comments, shares, reach, impressions, engaged_users, status `published|scheduled|deleted`,
  scheduled_publish_time), `facebook_comments` (post FK, comment id, parent id, author name (no FB user ids beyond
  what Meta returns), message, created_time, like_count, is_hidden, replied_by_page bool, our_reply_id),
  `facebook_page_daily` (page FK, date, followers, new_followers, unfollows, reach, impressions, engagements,
  page_views).
- Settings: `FACEBOOK_APP_ID`, `FACEBOOK_APP_SECRET`, `FACEBOOK_REDIRECT_URI` (`<API>/integrations/facebook/callback`),
  `FACEBOOK_GRAPH_API_VERSION` (default v26.0), `FACEBOOK_OAUTH_SCOPES` (default `pages_show_list,
  pages_read_engagement, pages_manage_posts, pages_manage_engagement, read_insights, pages_read_user_content`). Tokens
  are encrypted with the same Fernet keyring as Instagram (`INSTAGRAM_TOKEN_ENCRYPTION_KEY`), or a shared helper.
- Connect: Facebook Login for Business. OAuth → long-lived user token → `me/accounts` → store each chosen Page's
  long-lived page token (never the user token beyond the exchange). State/CSRF handling like the Instagram connect.
- API (prefix `/facebook`, permissions like Instagram: read for members, connect/disconnect for Admin+,
  posting/replying with new permission `facebook:publish` (Editor+)):
  - `GET /facebook/status` → `{ configured, pages: FacebookPage[] }`, plus `GET /facebook/connect-url`,
    `GET /integrations/facebook/callback`, and `DELETE /facebook/pages/{id}`.
  - `GET /facebook/pages/{id}/summary?days=30` → `{ followers, followersDelta, reach, impressions, engagements,
    engagementRate, pageViews, daily: [{ date, followers, reach, engagements }] }`.
  - `GET /facebook/pages/{id}/posts?status=&page=` and `POST /facebook/pages/{id}/posts` (`{ message, link?,
    imageAssetId?, scheduledAt? }`), plus `DELETE /facebook/posts/{postId}` and `POST /facebook/posts/{postId}/sync`.
  - `GET /facebook/pages/{id}/comments?status=unreplied|all&page=`, `POST /facebook/comments/{id}/reply`
    (`{ message }`), `POST /facebook/comments/{id}/hide` (`{ hidden }`), and `DELETE /facebook/comments/{id}`.
- Celery: periodic sync per connected Page (insights daily, posts and comments every N minutes), plus on-demand sync.
  Retries and 401/190 → `expired` status, like the Instagram worker.
- Tests use a fake Graph API (like the Instagram fake), never real Meta.

## Part C: frontend, unified campaign flow + leads + dashboard

- **New campaign** (`features/campaigns/CreateCampaignModal.tsx`, or a full page `/campaigns/new` if the steps no
  longer fit a modal; preferred) steps:
  1. **Platform** (Facebook / Instagram / Both, as big cards).
  2. **Basics** (name, objective, dates, lead goal).
  3. **Account** (Instagram account only when Instagram or Both; Facebook Page shown from config).
  4. **What is the ad for** (Ad Studio brief).
  5. **The words** (approved copy / AI copy).
  6. **Where and who** (districts, villages, age, gender, daily budget, schedule).
  7. **Where people land**: website **or** Meta lead form (editable SBI/ESAF question list with defaults).
  8. **Picture**.
  9. **Check and save**: "Save as draft" (dry run) or "Save and publish to Meta (paused)" (needs `ads:manage`).

  The draft is saved with its platform label. Campaigns list: platform filter chips (All / Facebook / Instagram) and a
  platform badge on every row and card.
- `/ads/studio` → redirect to the new flow. The drafts list moves into Campaigns (a "Drafts" filter or tab, grouped by
  platform). Remove the Ad Studio tab from `AdsTabs`.
- **Leads page**: tabs All / Facebook / Instagram with counts, from `GET /leads/unified`. Rows show a platform icon and
  source. Opening a row opens the existing Instagram lead drawer or the existing ad-lead details, depending on `kind`.
  Qualification badge and ESAF pitch work for both. The old `/ads/leads` redirects to `/leads?platform=facebook`
  (keep the ads-module components it reuses).
- **Dashboard**: an All / Facebook / Instagram switch at the top, remembered in the URL (`?platform=`). KPIs use
  `GET /dashboard/summary`, and the campaigns table is filtered by platform. Ad spend, ad leads and cost per lead show
  for **every** platform choice (All, Facebook and Instagram), because Meta ads run on both. Wording (owner,
  2026-11-30): the money tile is called **"Total spent"** (not "Ad spend") and its big number is always the combined
  Facebook + Instagram amount, with a small "Facebook ₹X · Instagram ₹Y" line under it. When Facebook or Instagram
  is selected, the tile still shows the combined total and highlights that platform's share in the line below
  (e.g. "Instagram ₹Y of ₹Total"). Cost per lead follows the selected platform. The Facebook Page card slot
  is filled by Part D's `FacebookPageCard`.
- Demo mode: sample data gets platform labels (some campaigns facebook, some both), sample unified leads mix both, and a
  sample dashboard summary per platform. Keep `data-consistency` invariants.

## Part D: frontend, Facebook Page

- `services/facebook.ts` (`facebookService`: status, connectUrl, disconnect, summary, posts, createPost, deletePost,
  comments, reply, hide, deleteComment) using `fromSource`/`mutateSource`. Demo data lives in `data/facebook.ts`
  (clearly sample).
- Pages under `pages/facebook/`:
  - `FacebookPage.tsx` (`/facebook`): Page header, followers, growth chart and KPIs.
  - `FacebookPostsPage.tsx` (`/facebook/posts`): posts table with metrics, a composer (text, link, picture, schedule)
    and delete.
  - Connect flow in Accounts/Settings, next to Instagram.
- Comments: the existing Comments page gets **Instagram / Facebook** tabs. The Facebook tab lists Page comments with
  reply, hide and delete.
- `features/facebook/FacebookPageCard.tsx`: a compact Page card (followers, 30-day reach, engagement, "Open") for the
  dashboard.
- Export the routes from `features/facebook/routes.tsx` (array of `{ path, element }`). The navigation and
  `app/routes.tsx` wiring is done by the integrator.
- "Not connected" and "Waiting for Meta permission" states are clear, with a link to the setup guide.

## Integration (done last, by the main session)

Wire Part D's routes, navigation and dashboard card. Run all backend and frontend tests and `tsc`. Extract and
translate new strings into all locales. Update `docs/` and the README. Write the list of what the owner must do in
Meta (Facebook Login for Business, Page permissions, App Review, lead-form privacy URL).

## Part B deviations

Everything in the Part B section is implemented as written; these are the additions and exact shapes (backend, 2026-11-30).

- **Connect.** `GET /facebook/connect-url` (Admin+) → `{ url, authorizationUrl, expiresInSeconds }` (`url` and
  `authorizationUrl` are the same value). The callback redirects to `<FRONTEND_URL>/accounts?facebook=connected&pages=<n>`
  or `/accounts?facebook=error&reason=<code>`. The codes are `access_denied`, `authorization_failed`, `invalid_state`,
  `state_expired`, `state_used`, `session_mismatch`, `forbidden`, `invalid_callback`, `exchange_failed`,
  `permission_missing`, `no_pages`, `rate_limited`, `provider_unavailable` and `integration_disabled`.
- **Status.** `GET /facebook/status` → `{ configured, missingConfig, apiVersion, requestedScopes, canManage, canPublish,
  pages }`. Disconnected Pages are not listed. `FacebookPage` = `{ id ('fbpg_…'), pageId (Meta id), name, pictureUrl,
  category, followersCount, fanCount, status, grantedScopes, missingScopes, connectedAt, lastSyncedAt, lastErrorCode,
  lastError }`.
- **Disconnect.** `DELETE /facebook/pages/{id}` returns the `FacebookPage` (`status: 'disconnected'`). It deletes the
  token, posts, comments and daily rows.
- **Summary.** `GET /facebook/pages/{id}/summary?days=` (1–90, default 30) also returns `pageId`, `days` and
  `lastSyncedAt`.
  - `engagementRate` = engagements / reach × 100 (2 decimals).
  - `followersDelta` = daily new follows − unfollows, or the change between the first and last daily follower counts.
  - Each value is `null` when Meta gave nothing (never 0).
- **Lists.** Every list returns `{ items, total, page, pageSize }` and accepts `pageSize` (1–100, default 20).
  - Posts: `status` is `published`, `scheduled` or `deleted`. Without it, published and scheduled posts are returned.
  - Comments: `status` is `all` (the default) or `unreplied`, which means top-level comments not written by the Page and
    not yet answered by it. An optional `postId` filter is also accepted.
- **FacebookPost** = `{ id ('fbpo_…'), pageId, fbPostId, message, link, permalink, createdTime, type (Meta
  status_type), mediaUrl, likes, comments, shares, reach, impressions, engagedUsers, status, scheduledPublishTime,
  lastSyncedAt }`.
- **FacebookComment** = `{ id ('fbcm_…'), pageId, postId, fbCommentId, parentId (Meta id of the parent), authorName,
  fromPage, message, createdTime, likeCount, isHidden, repliedByPage, ourReplyId, postMessage, postPermalink }`.
- **Create post.**
  - `POST /facebook/pages/{id}/posts` → 201 `FacebookPost`. It needs text, a link or a picture. A post cannot have both
    a link and a picture.
  - `scheduledAt` must be between 10 minutes and 30 days from now. Facebook holds the post with `published=false` and
    `scheduled_publish_time`.
  - Pictures are uploaded as bytes (`/photos`, multipart `source`), so no public URL is needed.
- **New: `PUT /facebook/assets`** (`facebook:publish`). The body is a raw JPEG (`Content-Type: image/jpeg`, ≤ 8 MB) and
  it returns `{ id ('iga_…'), byteSize, width, height, previewUrl }`. It uses the Instagram publish-asset store; the
  Instagram upload route needs `instagram:publish`, which Editors do not have.
- **New: `POST /facebook/pages/{id}/sync`** (`facebook:publish`) → 202 `{ queued, pageId }`. It queues a background
  sync and returns 503 `sync_unavailable` without Redis.
- **Other responses.**
  - `POST /facebook/posts/{postId}/sync` refreshes the post now (fields, insights and comments) and returns the
    `FacebookPost`.
  - `DELETE /facebook/posts/{postId}` and `DELETE /facebook/comments/{id}` → `{ ok: true, id }`.
  - `POST /facebook/comments/{id}/reply` and `/hide` return the updated `FacebookComment`.
- **Errors** use the usual `{ error: { code, message, details } }` body:
  - 409: `facebook_token_expired` (the Page is then marked `expired`), `facebook_permission_missing` (the Page is
    marked `action_required`) and `facebook_page_not_connected`.
  - 429: `facebook_rate_limited`.
  - 503: `facebook_unavailable` and `integration_disabled`.
  - 422: validation errors and `facebook_rejected`.
- **Settings.**
  - Added the optional `FACEBOOK_CONFIG_ID`. With a Login for Business configuration, the dialog uses `config_id`
    instead of `scope`.
  - Added the tuning settings `FACEBOOK_SYNC_INTERVAL_MINUTES` (default 60), `FACEBOOK_SYNC_MAX_POSTS`,
    `FACEBOOK_SYNC_MAX_POST_INSIGHTS`, `FACEBOOK_SYNC_COMMENT_POSTS` and `FACEBOOK_INSIGHTS_DAYS`.
  - `facebook_configured` needs `FACEBOOK_APP_ID`, `FACEBOOK_APP_SECRET`, `FACEBOOK_REDIRECT_URI` and
    `INSTAGRAM_TOKEN_ENCRYPTION_KEY`. The Instagram settings are all-or-nothing, so in practice the Instagram
    integration must be configured too.
- **Schema.**
  - OAuth states reuse `instagram_oauth_states` (ids `fbs_…`; the two flows cannot consume each other's states), so
    there is no fifth table.
  - Extra columns: `facebook_pages.posts_synced_at`, `insights_synced_at`, `last_error_code` and `disconnected_at`;
    `facebook_posts.link_url`, `created_by_member_id` and `last_synced_at`; `facebook_comments.page_id` and
    `from_page`; `facebook_page_daily.captured_at`.
- **For Part A (dashboard).** Use `facebook_pages.followers_count` for followers, and sum `facebook_page_daily.reach`,
  `impressions` and `engagements` for the period. Pages with status `connected` or `action_required` are live.
- **Worker.**
  - The Celery beat task `nadia.facebook.schedule_sync` runs every `FACEBOOK_SYNC_INTERVAL_MINUTES`. It sends
    `nadia.facebook.sync_page` for each due Page; Page insights are fetched at most once per UTC day.
  - Rate limits and outages are retried with backoff, up to 4 times.
  - Metric names Meta renamed in 2025 (impressions → media views) are probed with fallbacks. A metric no name returns
    stays `null`.

## Part A deviations

Part A follows the contract above. Where it adds to it or had to choose:

- **Campaigns.**
  - `POST /campaigns` without `platform` still works and means `instagram` (the old flow).
  - `instagram` and `both` need `accountId` (422 otherwise). For `facebook`, any `accountId` sent is ignored and stored
    as `null`.
  - `PATCH` can change `platform`, `accountId` and `studioDraftId` only while the campaign is `draft` or `scheduled`
    (409 otherwise). Switching to `facebook` clears the account.
  - `studioDraftId` (create and patch) links an existing draft, and the draft's `campaignId` is set too.
  - In responses, `studioDraftId` is absent (not `null`) when no draft is linked, so the TS type is
    `studioDraftId?: string | null`.
  - `GET /campaigns?platform=` accepts `all | facebook | instagram | both`. `both` matches only `both` campaigns.
  - Campaign responses also carry `adsByPlatform` (see "Per-platform cost" below). It is absent when the campaign has
    no synced Meta ads.
  - Seeded demo platforms match `frontend/src/data/campaigns.ts`: october and financial-literacy are `instagram`;
    mitra, digital-banking and rural-banking are `both`; festival-drive and micro-atm are `facebook`, with
    `accountId: null`.
- **Studio drafts.**
  - The destination type can be sent as `brief.destination` or `destination.type`.
  - The form spec is a top-level `leadForm` object: `{ intro, questions: [{ key, type: full_name|phone|zip|custom,
    label, options? }], privacyPolicyUrl, thankYouText }`. Its keys and defaults match
    `frontend/src/features/ad-studio/leadFormDefaults.ts`. If `leadForm` is omitted on a lead-form draft, the default
    SBI/ESAF questions are used.
  - `platform` is optional. When omitted, the linked campaign's platform is used, else `both`.
  - The response adds `platform`, `campaignId` and `destinationType` (also on the list rows). It also adds `leadForm`
    (with `qualificationMapping: { pincode, education, canInvest, esaf }`, each the question key or `null`),
    `brief.destination`, and `metaIds.leadFormId` (absent unless a form was created).
  - `GET /ads/studio/drafts` accepts `?platform=` and `?campaignId=`.
  - Options add `platforms`, `destinations`, `defaults.leadForm`, `defaults.platform` and `defaults.destination`. They
    also add `capabilities.facebookPage` (`{ id, name: null }` when `META_ADS_PAGE_ID` is set), `leadFormPublish` and
    `leadFormPrivacyUrlConfigured`.
  - New setting `META_ADS_LEAD_FORM_PRIVACY_URL` is used when the form has no privacy link. Publishing with neither
    link set returns 409 `not_configured` with `details.missing`.
- **Publish.**
  - `instagram` with the server token sends `publisher_platforms=["instagram"]`, and Meta uses the Page's linked
    Instagram account.
  - With `instagramAccountId`:
    - `instagram` takes the existing Instagram-only path.
    - `both` names the account on the creative and runs on both platforms.
    - `facebook` returns 422.
  - `facebook` and `both` need `META_ADS_PAGE_ID`.
  - A lead form is created first, with `POST /{page_id}/leadgen_forms`. Then the campaign is created with
    `OUTCOME_LEADS`, and the ad set with `LEAD_GENERATION` and `ON_AD` (the Page is the promoted object). The creative
    uses link `http://fb.me/` and a CTA with `lead_gen_form_id`. Lead ads send no `url_tags`.
  - None of this has been tested against real Meta. The leadgen form call needs a token that can manage the Page's
    ads.
- **Lead answers.**
  - The lead sync now also asks Meta for each lead's `platform`. If a later sync gets no platform for a lead, the
    stored value is kept.
  - For forms created by Ad Studio, answers are matched by the question's key (`education`, `can_invest`,
    `esaf_interest`) before the configured label markers. This matters because the default label "Can you invest ₹3–5
    lakh?" does not contain the "invest minimum" marker.
  - The qualification rules are unchanged.
  - "Post-graduate" (hyphen) parses as "Graduate", which still counts as education OK.
- **`/leads/unified`.**
  - The response also has `page` and `pageSize`.
  - `status` uses the NADIA pipeline statuses. Ad leads have `status: null`, so a status filter drops them.
  - `qualification` also accepts `qualified` (sbi_strong + esaf_strong).
  - `counts` respect `q`, `status` and `qualification`, but not `platform`.
  - Ad leads with an unknown platform count only in `all`.
  - Ad-lead `phoneMasked` is always masked. `name` is `null` without `ads:leads`, and PII search needs `ads:leads`.
    Instagram leads keep today's fields (their name is visible to every member).
  - `campaignId` is a NADIA campaign id, or `null`. An ad lead gets one only when its Meta campaign came from a
    linked Ad Studio draft. Otherwise `campaignName` is Meta's campaign name.
- **`/dashboard/summary`.**
  - The response adds `notes: string[]`.
  - Instagram leads always include NADIA's own leads table, so the count is `0`, not `null`, when it is empty.
  - Reach and impressions add organic and paid numbers.
  - Periods differ by source: Instagram uses the last synced 28 days, the Page the last 30 days, and ads their
    lifetime totals.
  - Live Pages are those with status `connected` or `action_required`.
  - Cost per lead is ad spend ÷ lead-form leads.
- **Per-platform cost** (owner update, "Cost is split per platform"). One shape everywhere:
  `{ facebook: S, instagram: S }`, where `S = { spend, impressions, reach, clicks, ctr, leads, cpl }`.
  - `ctr` and `cpl` are `null` when there are no impressions or no leads.
  - Messenger and Audience Network count as Facebook. Reach is summed per placement, so it is an upper bound.
  - Where it appears:
    - `byPlatform` on `GET /ads/summary`, on each `GET /ads` row and on `GET /ads/{id}`.
    - `adsByPlatform` on campaign responses, when present.
    - The dashboard's `byPlatform.*.adSpendInr` / `costPerLeadInr` use the same numbers.
  - The sync already requested spend, impressions, reach and clicks in that breakdown, so it needed no change.
- **Website sign-ups per platform** (2026-12-28). Kiosk website sign-ups (`ads_website_signups`) from Meta ads are split
  too: `S` also carries `websiteSignups` and `costPerSignup` (spend ÷ sign-ups, `null` with none), and the split carries
  `signupsPlatformUnknown`. The dashboard's KPI sets carry `websiteSignups` / `costPerSignupInr`, and the summary
  `signupsPlatformUnknown`.
  - The ad link: `https://kiosk.eko.in/?bank=esaf&utm_source=fb&utm_medium=paid&utm_campaign={{campaign.id}}&utm_content={{ad.id}}&utm_term={{site_source_name}}`.
    The Kiosk site keeps only `utm_source`, `utm_medium`, `utm_campaign`, `utm_term` and `utm_content` through the form,
    so the platform travels in `utm_term`. `utm_source=fb` is typed by hand on every ad, so it says nothing about the
    platform.
  - Meta fills `{{site_source_name}}` with `fb` (Facebook), `ig` (Instagram), `msg` (Messenger), `an` (Audience
    Network), and newer sources also list `th` (Threads). `{{placement}}` gives values such as `Facebook_Mobile_Feed`
    and `Instagram_Stories` (older form) or `facebook_feed` (newer form). Meta's own pages are
    https://www.facebook.com/business/help/2360940870872492 (dynamic URL parameters) and
    https://www.facebook.com/business/help/1016122818401732 (URL parameters). Their article text does not load without
    a browser, so the values were checked against https://mixedanalytics.com/blog/facebook-ads-google-analytics-url-dynamic-parameters/
    (it links Meta's page and lists `fb ig msg an` and the `Facebook_Mobile_Feed`-style placements).
  - How a sign-up gets its platform: `services/ads/platform_split.signup_platform`, from stored evidence at read time
    (no migration; the form's extra keys live in the row's `extra`). The order is:
    1. `utm_term` as a `{{site_source_name}}` code. `ig` and `th` mean Instagram; `fb`, `msg` and `an` mean Facebook.
       Any other `utm_term` is ignored.
    2. `placement`, by its first word. Facebook, Messenger, Audience Network and `an_…` mean Facebook; Instagram and
       Threads mean Instagram.
    3. `site_source_name`, if the form sends it.
    4. A `utm_source` of `ig` or `instagram` means Instagram.
    All matching ignores case. Anything else is "Not known".
  - Which sign-ups count: only Meta-ad sign-ups, meaning a known platform or attribution tier `campaign_matched` /
    `fbclid_only`. Account totals (Ads summary, dashboard) take every one of them. An ad's row takes only the sign-ups
    whose `utm_content` / `ad_id` is that ad. A campaign takes the sign-ups of its ads or its Meta campaign ids.
  - Sign-ups with no platform evidence, such as older links, are counted in no platform. They appear as "Not known: N".
    The Leads page (`lead_attribution.for_signup`) reads the same `utm_term` and `placement` first, so both screens agree.
- **Migration downgrade.** The downgrade drops the new columns. `campaigns.account_id` goes back to NOT NULL only when
  no Facebook-only campaigns remain. Otherwise it stays nullable and a warning is printed, so no campaign is deleted.

## Owner wording: "Instagram leads" and "Facebook leads" (2026-11-30)

Wherever leads are counted or listed, name them by platform. A lead belongs to the platform it came from: an
Instagram comment/DM lead and a lead from an Instagram ad placement are **Instagram leads**, and a lead from a Facebook
ad placement or the Facebook Page is a **Facebook lead**.
- Leads page tabs: "All leads", "Facebook leads", "Instagram leads" (with counts).
- Dashboard KPIs: next to the total, show "Facebook leads" and "Instagram leads" as separate numbers. With All
  selected, show both; with one platform selected, its tile says "Facebook leads" or "Instagram leads".
- Lead rows and drawers: a platform chip "Facebook lead" / "Instagram lead". When Meta did not say the platform, say
  "Platform not known" (never guess).
- The Facebook vs Instagram cost comparison uses the same words ("Facebook leads", "Instagram leads").

## Organic Facebook and Instagram, Batch 5 (2026-12-19)

- **Instagram publishing quota (P1-22).** Before creating containers, the worker reads `/content_publishing_limit` (cached for
  5 minutes per account). A full 24-hour quota puts the post back on the schedule (`status=scheduled`,
  `errorCode=publishing_quota`) at the time the oldest post NADIA published in the window leaves it (or one hour later when
  none is known). Nothing is sent to Meta while deferred. An unreadable limit does not block: Meta refuses over-quota posts itself.
- **Facebook posts (P1-21a, P1-21c).** The posts sync follows the paging cursor up to `FACEBOOK_SYNC_MAX_POSTS`.
  `PATCH /facebook/posts/{id}` (`facebook:publish`) edits a published post's text; the stored text changes only after Meta
  answers `success: true`. A post made outside NADIA needs the Owner's external-content setting `full`.
- **Instagram comments (P1-4).** `POST /integrations/instagram/comments/{id}/reply`, `POST …/hide` and
  `DELETE /integrations/instagram/comments/{id}` (permission `write`: Editor and above). Each checks read-only and demo
  mode, the connection and the comments permission, then calls Meta; the row changes only after Meta confirms. A rejected token
  marks the account for reconnection. The live Comments page shows the actions on Instagram comments.
- **Not done in this batch:** P1-3 (demographics, Reels and Stories insights: metric names must be verified for v26 first),
  P1-5 (mentions and tags), P1-21b (Facebook video upload), P2-13 (Instagram resumable video upload).


## Ad Studio delivery settings, Batch 6 (2026-12-19)

- **Schedule (P1-7).** `start_time` and `end_time` must carry a timezone offset; an end before the start or in the past is a
  422. At publish, both are converted to the ad account's `timezone_name` (same instant; an unreadable timezone keeps the stored
  offset). Draft review and the start confirmation show the window.
- **Lifetime budget and bid strategy (P1-8, partial).** `budget_type=lifetime` needs an end time and an amount; the ad set
  is sent with `lifetime_budget` instead of `daily_budget`. The draft's `daily_budget` becomes the lifetime amount divided by
  the run's days (rounded up), so the spending limit, eligibility and spend checks apply to that daily rate. The start
  confirmation states the most the ad can spend in total. A lifetime-budget ad's budget is not edited from NADIA (409).
  Bid strategies: `LOWEST_COST_WITHOUT_CAP`, `LOWEST_COST_WITH_BID_CAP` and `COST_CAP` (the last two need `bid_amount`).
  `MIN_ROAS` is not offered (no value-optimised goal). Campaign budget optimisation (CBO) is not done.
- **Placements (P1-9).** Advantage+ sends no positions. Manual placements send `facebook_positions` and
  `instagram_positions`, only for the platforms the ad runs on (an Instagram-only ad sends no Facebook positions). The
  position names must be checked against the pinned Graph API version before live use.
- **Currency (P2-11).** Budgets and bids are converted to minor units for INR only; any other account currency is refused
  before anything is sent.
- **Account and permission webhooks (X-10).** An `ad_account` event makes that workspace's Facebook credential check due now;
  a `permissions` event does so for every connected business, because NADIA does not store the Meta user id.
- **Not done in this batch:** P1-6 (live-control screens beyond the existing pause, resume and budget controls), P1-8 CBO,
  P1-10 (interests and delivery estimate), P1-11 (audiences), P1-12 (Meta previews), P1-13 (editing live objects, copies).

## Several ad accounts per workspace, Batch 7 (2026-12-19)

- **What changed (P1-24, ad accounts only).** A workspace's Facebook business connection keeps one default ad account and
  may select more of the accounts that connection grants (`facebook_business_assets`, migration `f2c4a6b8d0e1`; the existing
  default is copied in as `unlabelled`). Owners and Admins add one with `PUT /facebook/business/ad-accounts/{id}` (it must be
  granted by the connection and still listed by Meta, read with a GET) and stop using one with `DELETE` (the default is
  refused: choose another default first).
- **One workspace per account (D-3).** The `(asset_type, asset_id)` unique constraint refuses an account another workspace
  selected, as a 409 that names no workspace. No cross-workspace read was added.
- **Production and sandbox.** Each account carries the Admin's label (`production`, `sandbox`, or `unlabelled` for the
  copied default). The label is shown on the Facebook settings card and the ad wizard; it changes no check, and NADIA does not
  read Meta's own sandbox flag.
- **Reads and writes.** Reads without a named account cover every selected account the credential may read (an account
  missing the read task is skipped). Every write uses exactly one selected account: the draft's chosen account, else the
  account a live draft was published with, else the default. The task and permission checks run for that account; an
  unselected or no-longer-granted account is refused (`ad_account_mismatch`) before anything is sent. A Pixel is used with the
  default account only, so a website-conversion ad on another account is not available.
- **Not done:** several Pages per workspace (the second half of AC-P1-24b). Lead forms, the Instagram identity, the Pixel and
  Page webhooks still follow the one selected Page. Not verified against Meta.
