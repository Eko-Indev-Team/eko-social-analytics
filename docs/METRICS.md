# NADIA — Metric definitions and provenance (X-12)

_Created 17 December 2026 (Unit 10). Source of truth for every metric field the API returns. Enforced by
`backend/tests/test_metrics_doc.py`: a metric field without an entry here, or an entry for a field the API no longer
returns, fails CI._

**Nothing here is live verified.** Every Meta source below was read from the code and exercised only against mocked
Meta responses (ground rule 7). Meta metric names are copied from the code (`backend/app/services/**`); Graph API
version: Facebook / Meta Ads `v26.0` by default (`FACEBOOK_GRAPH_API_VERSION`, `META_ADS_API_VERSION`), Instagram as
configured (`INSTAGRAM_GRAPH_API_VERSION`; each stored insight row records its `api_version`).

## 1. How to read this document

**Status** — what kind of number a field is:

| Status | Meaning |
|---|---|
| `actual` | A value Meta reported, stored and returned as is (no arithmetic). |
| `calculated` | NADIA computes it from actual values; the formula is given. |
| `estimate` | A projection or allocation, not observed anywhere. Must be labelled as an estimate wherever it is shown. |
| `sample` | Seeded demonstration data. Served only in a demo workspace (`workspaces.is_demo = true`); a live workspace never receives it (P0-4, `app/core/tenancy.py`). |
| `count` | A count of NADIA's own records (rows, leads, items in a list), not a Meta metric. |

**Unavailable data is never zero.** Null means the value is unavailable (Meta did not return it, it was not synced, or
the inputs of a ratio are missing); the "Null means" column says which. Places where the existing code still turns a
missing value into 0 are listed in §5 as known issues, not hidden.

**Aggregation** (implementation plan, ground rule 8):
- *additive* metrics may be summed across days, objects and platforms: spend, impressions, clicks, link clicks, leads,
  views, likes, comments, shares, saves, follows;
- *non-additive* metrics are never summed or averaged: reach and any unique count, accounts engaged, frequency, CTR,
  CPC, CPM, cost per lead, engagement rate, follower snapshots. Ratios are computed from summed numerators and
  denominators of the same rows. §5 lists the places where existing code does not follow this yet.

**Period** — the date range a value covers. No endpoint in this version accepts a date range (P2-6, Unit 11): every
period is fixed by the sync (lifetime, the last 28 / 30 days, or the snapshot time).

**Adding a metric.** Add a row to the table of its response schema (columns: Status · Source · Calculation · Period ·
Aggregation · Null means). A field that matches the naming rule in `test_metrics_doc.py` but is not a metric goes in a
"Not metrics" table with the reason. Two schemas named `SummaryOut` exist (ads reports and the Facebook Page summary);
the test sees one name, so both are documented under it (§3 and §4).

## 2. Synced content and comments (Unit 10)

Routes: `GET /api/v1/content/synced`, `GET /api/v1/content/synced/{item_id}`, `GET /api/v1/comments/synced`
(`app/services/content_live.py`, `app/services/comments_live.py`, schemas in `app/schemas/synced.py`). Live data only;
read only; no Meta call. Each content metric is an object `{value, status, capturedAt}`:

| `status` | `value` | Meaning |
|---|---|---|
| `reported` | number | Meta returned it (a reported 0 stays 0). `capturedAt` is the sync that stored it. |
| `unavailable` | null | The platform has this metric for the item, but Meta did not return it or no sync has fetched it yet. Shown as "Unavailable". |
| `not_applicable` | null | The platform does not have this metric for this kind of item. Shown as "Not applicable". |

Instagram `views` and Facebook `impressions` are different metrics and are shown in separate columns, never merged.
Instagram values come from the **latest insight snapshot** of each media (all rows with its newest `captured_at`; one
sync writes every requested metric of a snapshot at the same observation time). Removed Instagram media and scheduled
or deleted Facebook posts are excluded. Nothing is summed across items or platforms on these routes.

### SyncedContentMetricsOut
Routes: `GET /api/v1/content/synced`, `GET /api/v1/content/synced/{item_id}`.

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `SyncedContentMetricsOut.likes` | actual | Instagram: `instagram_media.like_count` ← media field `like_count`. Facebook: `facebook_posts.likes` ← `likes.summary(true).total_count` (`app/services/facebook/provider.py:50-51`) | None | Value at `capturedAt` (Instagram: the sync that last saw the media, `instagram_media.last_seen_at`; only the newest media and a backfill batch are refreshed per sync, so older items can be older; Facebook: `facebook_posts.last_synced_at`) | Additive count per item; not summed here | `unavailable`: Meta did not return it |
| `SyncedContentMetricsOut.comments` | actual | Instagram: `instagram_media.comments_count`. Facebook: `facebook_posts.comments` ← `comments.summary(true).total_count` | None | As `likes` | Additive; not summed | `unavailable`: Meta did not return it. Meta's count, not the number of comments stored in NADIA (`storedComments`) |
| `SyncedContentMetricsOut.shares` | actual | Instagram: insight `shares` (`MEDIA_METRICS`, `app/services/instagram/sync.py:46`) in `instagram_media_insights`. Facebook: `facebook_posts.shares` ← post field `shares.count` | None | Instagram: lifetime as of the latest snapshot. Facebook: value at the last post sync | Additive; not summed | `unavailable`: not returned / no snapshot yet. **Facebook limit:** Graph usually omits `shares` when a post has none, so a Facebook post with 0 shares shows "Unavailable" (§5, M-6) |
| `SyncedContentMetricsOut.saves` | actual | Instagram insight `saved` | None | Lifetime, latest snapshot | Additive; not summed | `unavailable`: not returned / no snapshot. Facebook: `not_applicable` |
| `SyncedContentMetricsOut.reach` | actual | Instagram insight `reach`. Facebook: `facebook_posts.reach` ← `post_total_media_view_unique`, or else `post_impressions_unique` (`app/services/facebook/sync.py:51`; which candidate answered is not stored) | None | Lifetime, latest snapshot (Facebook: insights refreshed only for the newest 25 posts up to 90 days old) | **Non-additive** (unique accounts); never summed | `unavailable`: not returned / not fetched (e.g. Facebook posts older than 90 days) |
| `SyncedContentMetricsOut.views` | actual | Instagram insight `views` | None | Lifetime, latest snapshot | Additive; not summed | `unavailable`: not returned / no snapshot. Facebook: `not_applicable` (Facebook views are in `impressions`, see below) |
| `SyncedContentMetricsOut.impressions` | actual | Facebook: `facebook_posts.impressions` ← `post_media_view`, or else `post_impressions` (`app/services/facebook/sync.py:52`) | None | Lifetime, last post-insight refresh | Additive; not summed | `unavailable`: not returned / not fetched. Instagram: `not_applicable` (not requested; Meta replaced it with `views`) |
| `SyncedContentMetricsOut.totalInteractions` | actual | Instagram insight `total_interactions` | None | Lifetime, latest snapshot | Additive; not summed | `unavailable`: not returned / no snapshot. Facebook: `not_applicable` |

Not exposed on purpose: Facebook `engaged_users` (its fallback `post_clicks_unique` is a different metric, §5 M-7),
and no engagement rate is computed on these routes.

### SyncedContentDetailOut
Route: `GET /api/v1/content/synced/{item_id}`. `history` lists every stored Instagram insight observation of the item
(`instagram_media_insights`, oldest first; `status` `reported` / `unavailable` as above; metric `saved` is named
`saves`). Facebook keeps only the latest values (`historyAvailable: false`).

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `SyncedContentDetailOut.storedComments` | count | `instagram_comments` / `facebook_comments` rows of the item | `COUNT(*)` | All stored comments | Count | Never null. Comments are stored only when the comments permission is granted, so it can be lower than Meta's `comments` |

### SyncedCommentOut
Route: `GET /api/v1/comments/synced`.

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `SyncedCommentOut.likeCount` | actual | Instagram: `instagram_comments.like_count` ← comment field `like_count`. Facebook: `facebook_comments.like_count` ← `like_count` (`app/services/facebook/provider.py:53`) | None | Value at the comment's last sync (`syncedAt`) | Additive per comment; not summed | Null: Meta did not return it (shown "Likes: unavailable", never 0) |

Comment `hidden` is Meta's `hidden` (Instagram, null when not returned) or `is_hidden` (Facebook; the sync stores
false until Meta reports it, `app/services/facebook/sync.py:205,214`). Facebook comment `syncedAt` is the Page's last
successful sync (no per-comment "last seen" time is stored).

### SyncedContentPageOut
Route: `GET /api/v1/content/synced`. `counts` (`all`, `instagram`, `facebook`) count the items matching search and
format before the platform filter; `sources[].lastSyncedAt` is each account's last **successful** sync and
`lastSyncedAt` the newest of them.

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `SyncedContentPageOut.total` | count | Synced items matching all filters | Count before paging | Current stored rows | Count | Never null |

### SyncedCommentsPageOut
Route: `GET /api/v1/comments/synced`. `counts` as above, for comments.

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `SyncedCommentsPageOut.total` | count | Synced comments matching all filters | Count before paging | Current stored rows | Count | Never null |

### LiveCommentsOut, LiveCommentStatsOut, LiveCommentPostOut, LiveCommentOut
Route: `GET /api/v1/comments/live` (read-only) → `app/services/instagram/queries.py:254-311`. It reads the stored
`instagram_comments` of every Instagram account that is not disconnected, newest first, at most `LIVE_COMMENTS_CAP`
(5,000) rows (`queries.py:232,272`). Every count below is over those rows, not over older stored comments beyond the cap.

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `LiveCommentsOut.total` | count | The considered comments matching the search, post and sentiment filters | Count before paging (`queries.py:311`) | Current stored rows (newest 5,000) | Count | Never null; 0 when no account is connected |
| `LiveCommentStatsOut.total` | count | The considered comments; filters ignored | One per row (`queries.py:279`) | Current stored rows (newest 5,000) | Count | Never null; 0 when no account is connected |
| `LiveCommentPostOut.comments` | count | The considered comments of one post; filters ignored | One per row, grouped by post (`queries.py:293-294`) | Current stored rows (newest 5,000) | Count per post | Never null (only posts with at least one comment are listed) |
| `LiveCommentOut.likeCount` | actual | `instagram_comments.like_count` ← comment field `like_count` (`app/services/instagram/sync.py:416`) | None | Value at the comment's last sync | Additive per comment; not summed | Null: Meta did not return it, or a reply NADIA posted that has not been synced since (`app/services/instagram/actions.py:92`) |


## 2a. Live dashboard (Unit 11)

Routes: `GET /api/v1/dashboard/metrics?platform=all|facebook|instagram&days=7|28|30|90`, `GET /api/v1/dashboard/growth?days=`,
`GET /api/v1/dashboard/best-posts?days=&metric=reach|likes|comments|shares|saves|views` (`app/services/dashboard_live.py`,
schemas in `app/schemas/dashboard.py`). Live workspaces only read these; the legacy `GET /dashboard/summary` (§3
`DashboardKpisOut`) answers **only the demonstration dataset** and returns `409 data_unavailable` to a live workspace.
Read only; no Meta call. Each number is an object `{value, status, stale, capturedAt, reason, missing[]}`:

| `status` | `value` | Meaning |
|---|---|---|
| `reported` | number | Stored value Meta reported, or a count of stored records, complete for the stated period. A reported 0 stays 0. |
| `partial` | number | A sum over the period with days, ads or sources missing; `missing` names each one and why. |
| `unavailable` | null | No honest value; `reason`: `not_connected`, `not_synced`, `not_collected`, `period_not_supported`, `not_additive`, `insights_failed`, `breakdown_missing`, `no_reach`, `no_impressions`, `no_clicks`, `no_leads`, `no_lead_ads`. |
| `not_applicable` | null | The metric does not exist for this source or filter. |

**Rules (fixes M-1 … M-5, M-8, M-9, M-10, M-13, M-14 display, M-23 on the dashboard).**
**Period:** `days` complete calendar days in the workspace timezone (the IANA name at the start of `workspaces.timezone`, e.g.
`Asia/Kolkata`; unknown → UTC), ending **yesterday**; the response states `period.dateFrom`/`dateTo`/`timezone`. Every sum
uses exactly these dates. **Reach is never added** across days, accounts, platforms or campaigns, and there is no
combined reach. **Views are not impressions**: organic views are shown per source and never added to ad impressions.
**No cross-platform organic totals**: one card per Instagram account and per Facebook Page. **Stale**: older than twice the
sync interval (at least 24 h) for Instagram and ads, 48 h for Facebook Page daily insights (read once a day).
**Dashboard ads** are lifetime totals at the last sync, in their own block labelled
lifetime, never combined with the period's organic numbers; grouped by `metrics.account_currency` (stored by the ads sync
from the ad account's `currency` since Unit 11; older rows have none → a "currency not reported" group); amounts in
different currencies are never added. An ad whose lifetime insights read failed (`metrics.insights_status = "failed"`,
recorded since Unit 11) is excluded and named in `missing`. Rows synced before Unit 11 carry no status and are read as
reported (their failure cannot be told apart). Batch 13 (M-18): the Ads screens (summary, ad list/detail, Performance) do the same: failed ads get null numbers, are left out of totals and are named in `insightsMissing`.

### OrganicSourceKpisOut
Route: `GET /api/v1/dashboard/metrics`. One per Instagram account (not disconnected, or with stored insights) and per Facebook Page.

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `OrganicSourceKpisOut.followers` | actual | Instagram: `instagram_connections.followers_count` (profile snapshot). Facebook: the newest `facebook_page_daily.followers` in the period, else `facebook_pages.followers_count` | None | Snapshot at `capturedAt` (last sync / that day's capture) | One source; never added across sources | `unavailable not_synced`: no snapshot stored |
| `OrganicSourceKpisOut.newFollowers` | actual | Facebook: Σ `facebook_page_daily.new_followers`. Instagram: not collected (no follower series synced) | Sum over the period's days | The period | Additive daily counts, summed within the Page; `partial` when days are missing | Instagram `unavailable not_collected`; Facebook `not_synced` when no day has a value |
| `OrganicSourceKpisOut.reach` | actual | Instagram: newest 28-day `total_value` row of `reach` in `instagram_account_insights` | None | Instagram: only when `days = 28` (Meta's stored window, ending at the sync); other periods `period_not_supported` | Unique count: never summed. Facebook Page reach is daily-only → `not_additive` (shown per day in Growth) | `unavailable` with the reason; `not_collected` = Meta returned no value |
| `OrganicSourceKpisOut.views` | actual | Instagram: 28-day `total_value` `views`. Facebook: Σ `facebook_page_daily.impressions` ← `page_media_view`, or else `page_impressions` (the stored column is named impressions; which candidate answered is not stored) | Facebook: sum over days | As `reach` for Instagram; the period for Facebook | Additive within one source; never added to ad impressions or across sources | As `reach`; Facebook `partial` when days are missing |
| `OrganicSourceKpisOut.interactions` | actual | Instagram: 28-day `total_value` `total_interactions`. Facebook: Σ `facebook_page_daily.engagements` | Facebook: sum over days | As `views` | Additive within one source | As `views` |
| `OrganicSourceKpisOut.engagementRate` | calculated | Instagram: `interactions ÷ reach × 100` of the same 28-day snapshot | Ratio within one source and one window, 4 decimals | 28 days | Never combined across sources | Instagram: unavailable when reach or interactions is; Facebook `not_additive` (no period reach) |

Campaign-linked paid insights (Batch 18/19, P1-2) use stored daily `ads_insights_daily` rows linked to live Ads Studio campaigns. The campaign report exposes spend, impressions, clicks, link clicks and leads with account currency, inclusive date coverage, `meta_ads_api` provenance and latest sync time. Values remain separated by currency. Partial syncs are labelled partial, missing data stays null/unavailable, and reach is never added across dates or accounts.

### AdsCurrencyKpisOut
Route: `GET /api/v1/dashboard/metrics` (`ads[]`, one per account currency).

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `AdsCurrencyKpisOut.spend` | actual | `ads_meta_ads.metrics.spend` (`all`), or Σ `breakdowns.platform[].spend` with messenger/audience_network → facebook (`facebook`/`instagram`) | Σ over the currency's ads, 2 decimals | Lifetime at the last sync | Summed within one currency only; `partial` with failed or breakdown-less ads named | `unavailable`: every ad's read failed or no ads |
| `AdsCurrencyKpisOut.impressions` | actual | `metrics.impressions` or the platform breakdown | Σ | Lifetime | As `spend`; never added to organic views | As `spend` |
| `AdsCurrencyKpisOut.clicks` | actual | `metrics.clicks` (all clicks) or the platform breakdown | Σ | Lifetime | As `spend` | As `spend` |
| `AdsCurrencyKpisOut.ctrAllClicks` | calculated | clicks and impressions above | Σclicks ÷ Σimpressions × 100 (ratio of sums) | Lifetime | Within one currency group | `no_impressions` |
| `AdsCurrencyKpisOut.cpcAllClicks` | calculated | spend and clicks above | Σspend ÷ Σclicks | Lifetime | Within one currency | `no_clicks` |
| `AdsCurrencyKpisOut.leadAdSpend` | actual | spend of ads with a lead form (`ads_meta_ads.lead_form_id`) | Σ | Lifetime | Within one currency | `no_lead_ads` |
| `AdsCurrencyKpisOut.adLeads` | count | `ads_leads` assigned to those lead ads (filtered by `platform` for facebook/instagram) | COUNT DISTINCT | All stored leads of these ads (lifetime, as their spend) | Count | `no_lead_ads` |
| `AdsCurrencyKpisOut.costPerAdLead` | calculated | leadAdSpend and adLeads | leadAdSpend ÷ adLeads (M-23: traffic-ad spend excluded) | Lifetime | Within one currency | `no_lead_ads`, or `no_leads` (0 leads) |

### How ad leads enter `ads_leads` on the business path (ADS-OAUTH-3)
Three counts are kept apart and never mixed:

- **Lead submissions reported by Meta**: `AdsSummary.leads` and `AdMetrics.leads` are Meta insights `actions` (lead). They can be 0 or late.
- **Stored leads**: one `ads_leads` row per Meta lead id (unique per workspace). They are read from every Instant Form of the selected Page, including forms created at Meta after the Page was selected. They are read even when insights report 0. The card's `formsStatus.storedLeads` counts them.
- **Ad leads**: stored leads whose `ad_id` is a stored ad (X-3). Only these feed `adLeads`, `AdLeadCountsOut`, `qualifiedLeads`, `pincodeQualified` and the dashboard ad-lead counts.

**No insights cap (ADS-LEADS-CAP, owner decision).** On the workspace (business) connection, each pulled campaign gets every lead Meta's own lead object attributes to it (`campaign_id`, or the ad when Meta gives no campaign). Before this change it got at most its insights lead count; that count lags, so real leads were hidden. Ad leads can therefore exceed the insights `leads` while Meta's reports catch up; the two are shown as separate numbers, never mixed. Nothing is inferred from timing, shares or a campaign having one ad. The legacy (user-token) path still uses the capped rule.

What changed is reading: every form's leads are read and stored, even when insights report 0 or lag.

A new lead not assigned that way is stored without a pulled ad (`formsStatus.unattributedLeads`). If Meta's lead names an ad that NADIA has stored but did not pull in this run (its campaign did not deliver), the lead gets that ad. Otherwise `ad_id` is NULL: the lead may be organic, from another advertiser's campaign, or from a form that no stored ad uses. Such a lead is never counted as an ad lead.

A lead already stored keeps every field staff entered. A sync only records Meta's own attribution on it (`meta_ad_id`, campaign, ad set; never blanked), and links it to an ad only when it has none and Meta's lead object names an ad NADIA has stored (`relinkedLeads` in the run counts).

Lifting the insights cap is an open owner decision (ADS-OAUTH-3 report). It would let ad leads exceed `leads` while insights lag.

The legacy server-credential path is unchanged.

### LeadFormsStatusOut
Route: `GET /api/v1/facebook/status` and the `/facebook/business/*` responses (`formsStatus`), including `POST /facebook/business/forms/refresh`. Counts for the workspace's business connection; computed when the card is read. No lead content.
Also returned, as plain counts: `missing` (stored forms with `missingSince`, i.e. absent from Meta's last complete read) and `pendingLeadEvents` (leadgen webhook events of the selected Page in queued / retrying / failed with `result_code = lead_form_pending_check`, waiting for their form to be discovered; kept until processed or purged by `meta_webhook_events` retention).

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `LeadFormsStatusOut.total` | actual | `facebook_business_connections.forms` (forms of the selected Page, kept append-only by discovery) | Count of stored forms, including those marked `missingSince` | Current state | Within one connection | Never null (0 = no form stored) |
| `LeadFormsStatusOut.storedLeads` | actual | `ads_leads` rows whose `form_id` is one of those forms | Count (one row per Meta lead id) | All time | Within the workspace | Never null |
| `LeadFormsStatusOut.insightsLeads` | actual | Σ `leads` in the stored insights of ads whose `lead_form_id` is one of those forms | Sum; Meta's report, which lags. Ad leads are not capped by it | Ads' current insight window | Within the workspace | Never null (0 when no ad uses the forms) |
| `LeadFormsStatusOut.verifiedAttributedLeads` | count | Same `ads_leads` rows | Rows where Meta's own lead object named an ad (`meta_ad_id`) or a campaign (`campaign_attribution = 'lead'`); never inferred. People: `uniquePeople` = distinct valid Indian mobiles; `leadsWithoutMobile` = rows that cannot be de-duplicated | All time | Within the workspace | Never null |
| `LeadFormsStatusOut.unattributedLeads` | calculated | Same rows | `storedLeads` − rows whose `ad_id` is a stored ad (X-3); not an ad-lead KPI | All time | Within the workspace | Never null |

### DashboardLeadsOut
Route: `GET /api/v1/dashboard/metrics` (`leads`). Leads that became leads in the period: ad leads dated by Meta's
`created_time` (else the stored time), Instagram leads by `leads.created_at`, in the workspace timezone. Ad leads are the
lead list's set (X-3: assigned to a stored ad). **Duplicates:** one Meta lead id is one record (unique), so a webhook
delivery and a sync of the same lead count once; one person (one normalised Indian mobile number, the funnel-ROI rule
`agents/funnel_roi.normalise_phone`) counts once across forms, ads, campaigns and platforms (`adLeadPeople`; the number of
extra submissions is `duplicateSubmissions`). Instagram leads (one per handle) store only a masked number, so they cannot be
matched to ad leads: when both are present `totalIsUpperBound` is true. Sample leads are never counted in a live workspace.

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `DashboardLeadsOut.total` | count | `adLeadPeople` + Instagram leads | Sum of two distinct counts | The period | Count; an upper bound when both sources are present (`totalIsUpperBound`) | Never null (0 = none) |

### Not metrics (live dashboard)

| Field | Reason |
|---|---|
| `DashboardLeadsOut.totalIsUpperBound` | A flag: true when Instagram leads and ad leads are both present and cannot be matched, so `total` may count one person twice. |
| `DashboardMetricsOut.leads` | Container object (`DashboardLeadsOut`); its fields are the metrics. |
| `LiveReportOut.leads` | Container object (`DashboardLeadsOut`, the same object as `DashboardMetricsOut.leads` for the same period); its fields are the metrics. |

### Not metrics (saved live reports, P2-3)

A saved live report's figures are the `LiveReportOut` of §2a's calculations, stored on each run
(`app/services/saved_live_reports.py`, routes `/api/v1/reports/saved-live*`).

| Field | Reason |
|---|---|
| `ReportRunOut.attempts` | Processing state: how many times the server tried to generate the run (at most 3), not a business figure. |
| `ReportRunDetailOut.attempts` | Same as `ReportRunOut.attempts`. |

A run's `email` counts (pending, sent, failed, attachments sent, attachments left out) are outbox states read from
`notification_deliveries`, not business figures: "sent" means the SMTP server accepted the message.

## 3. Instagram, Facebook Page, dashboard, demo and lead routes

Paths are relative to `backend/`. Two kinds of workspace matter here. **Demo** workspaces serve seeded tables loaded by `app/seed/loader.py` from `app/seed/demo_data.json`. **Live** workspaces get only synced Meta tables (`instagram_*`, `facebook_*`, `ads_*`) plus NADIA's own records. `app/core/tenancy.py:13-16,146-147` adds `is_demo = false` to every `DemoMixin` model in a live workspace. The DemoMixin models are `InstagramAccount`, `SyncLog`, `AccountReportingPeriod`, `AccountDailyMetric`, `AudienceSnapshot`, `Campaign`, `CampaignDetailExtras`, `ContentItem`, `ContentAnalytics`, `Lead`, `Comment`, `CommentPeriodSummary`, `ActivityEvent` and `WorkspaceDocument`. `require_demo_view` (`app/services/common.py:74-81`) returns DataUnavailable in a live workspace. Outside `app/seed`, no code creates `InstagramAccount`, `SyncLog`, `ContentItem`, `CampaignMetrics`, `AccountKpi`, `Comment` or `CampaignDetailExtras` rows.

### AccountInsightsOut
Route: `GET /api/v1/integrations/instagram/accounts/{account_id}/insights` → `app/services/instagram/queries.py:89-109`

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `AccountInsightsOut.reachDaily` | actual (live only) | `instagram_account_insights` rows `metric_type='time_series'`, `metric='reach'`. Graph account insight `reach` (`ACCOUNT_SERIES_METRICS`, `app/services/instagram/sync.py:49`), period=day, stored at `sync.py:322-337` | None. `date` = the row's `range_end`, which is Meta's `end_time` (`queries.py:105`) | The 28 newest stored daily rows by `range_end` (`queries.py:98-100`). Each value is one day | Non-additive daily unique reach. Not summed here | `value` null = Meta's point was not a non-negative number (`sync.py:337,442`). An empty list = no series synced (no insights scope, or `account_series_unavailable`) |
| `AccountInsightsOut.totals` | actual (live only) | `instagram_account_insights` `metric_type='total_value'`, metrics `reach, views, accounts_engaged, total_interactions, likes, comments, shares, saves` (`ACCOUNT_TOTAL_METRICS`, `sync.py:48`). Fetched at `sync.py:341-345` | Value stored as Meta returned it (`total_value.value`, else `values[0].value`, `sync.py:427-439`) | A single 28-day range: `since = until − 28 d`, with `until` = the sync's observation time truncated to the hour (`sync.py:316-317`). Only rows with the newest `range_end` are returned (`queries.py:91-97`) | One Meta total per metric. `reach`/`accounts_engaged` are unique counts (non-additive). The others are additive counts. Not summed here | `value` null with `status='unavailable'` = Meta returned no value, or the metric is unsupported (#100) and remembered in `unsupported_account_metrics` (`sync.py:362-370`). An empty list = never synced |

### AccountOverviewOut
Route: `GET /api/v1/accounts/{account_id}/overview` → `app/services/core.py:148-169`. Demo only in practice: `get_account` reads `InstagramAccount` (DemoMixin, seeded only), so a live workspace gets 404.

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `AccountOverviewOut.comments` | sample | `account_kpis` row `metric='comments'` (value/delta_pct/baseline), seeded from `accountOverview.comments` (`app/seed/loader.py:193-197`) | None (`core.py:154-158`) | Workspace reporting period (`period_start = ws.reporting_start`, `core.py:140-145`) | Stored total. Not aggregated | Never null. A missing KPI row raises 404 (`core.py:156-157`) |
| `AccountOverviewOut.engagementRate` | sample | `account_kpis` `metric='engagementRate'` (seeded) | None (stored rate, %) | Reporting period | Non-additive rate, stored as is | 404 if missing |
| `AccountOverviewOut.followers` | sample | `instagram_accounts.followers` (seeded, `loader.py:125`) | None | Seed snapshot, not tied to the period | Non-additive snapshot | Never null (non-nullable int) |
| `AccountOverviewOut.leads` | sample | `account_kpis` `metric='leads'` (value, delta_pct, baseline, target) | None (`core.py:160-167`) | Reporting period | Stored count | 404 if the row or its target is missing (`core.py:161-162`) |
| `AccountOverviewOut.likes` | sample | `account_kpis` `metric='likes'` | None | Reporting period | Stored count | 404 if missing |
| `AccountOverviewOut.reach` | sample | `account_kpis` `metric='reach'` | None | Reporting period | Non-additive, stored | 404 if missing |
| `AccountOverviewOut.saves` | sample | `account_kpis` `metric='saves'` | None | Reporting period | Stored count | 404 if missing |
| `AccountOverviewOut.shares` | sample | `account_kpis` `metric='shares'` | None | Reporting period | Stored count | 404 if missing |
| `AccountOverviewOut.totalContent` | count (of sample rows) | `COUNT(content_items WHERE account_id)` (`core.py:152`) | Row count | All content of the account, **not** limited to the reporting period that the KPIs use | Count | Never null (`or 0`). In live it is unreachable (404) |
| `AccountOverviewOut.views` | sample | `account_kpis` `metric='views'` | None | Reporting period | Stored count | 404 if missing |
| `AccountOverviewOut.watchTimeHours` | sample | `account_kpis` `metric='watchTimeHours'` | None (hours) | Reporting period | Stored | 404 if missing |

### ActivitySummaryOut
Route: `GET /api/v1/activity/summary` → `app/services/engagement.py:643-666`

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `ActivitySummaryOut.previousPeriodTotal` | count (live) / sample (demo) | Demo: the constant `workspace_documents['activity_meta'].previousPeriodEventTotal` (seeded, = 125). Live: `COUNT(activity_events)` (`engagement.py:632-640`) | Live: count of events in `[start − (end − start), start)` | The equal-length window just before the reporting period (IST midnight bounds, `engagement.py:645-646`) | Count | Never null (`or 0`) |
| `ActivitySummaryOut.total` | count | `COUNT(activity_events)` in the period (`engagement.py:650-661`). In a demo workspace this includes seeded events | Row count | `ws.reporting_start 00:00 IST` to `reporting_end + 1 day` (exclusive) | Count | Never null (`int(x or 0)`) |

### AgeShareOut
Route: `GET /api/v1/audience/summary` → `app/services/core.py:736-748` (`require_demo_view`, so demo only)

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `AgeShareOut.deltaPct` | sample | `audience_breakdowns.delta_pct` (age dimension), seeded from `audience.age[].deltaPct` (`loader.py:211`) | None | Seeded reporting snapshot (`audience_snapshots` keyed by `ws.reporting_start`) | Stored percent change | **A missing value becomes 0** (`num(b.delta_pct) or 0`, `core.py:746`). `audience` is likewise `or 0` |

### AudienceSummaryOut
Route: `GET /api/v1/audience/summary` → `app/services/core.py:736-748` (demo only, `require_demo_view`)

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `AudienceSummaryOut.engagedAudience` | sample | `audience_snapshots.engaged_audience` (`loader.py:205`) | None | Seeded snapshot for the reporting period | Non-additive unique count | Non-nullable in the schema. A missing snapshot raises 404 (`core.py:731-732`) |
| `AudienceSummaryOut.followerGrowthPct` | sample | `audience_snapshots.follower_growth_pct` | None (stored %) | Reporting period | Rate | As above |
| `AudienceSummaryOut.followers` | sample | `instagram_accounts.followers` of the primary sample account (`core.py:740,743`) | None | Seed snapshot (not the period) | Non-additive snapshot | As above |
| `AudienceSummaryOut.netNewFollowers` | sample | `audience_snapshots.net_new_followers` | None | Reporting period | Stored count | As above |
| `AudienceSummaryOut.nonFollowerReachPct` | sample | `audience_snapshots.non_follower_reach_pct` | None (stored %) | Reporting period | Rate | As above |

### CampaignDetailExtrasOut
Route: `GET /api/v1/campaigns/{campaign_id}/detail` → `app/services/core.py:289-295`

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `CampaignDetailExtrasOut.comments` | sample | `campaign_detail_extras.comments_snapshot` (an untyped JSON document seeded from `campaignDetails[].comments`, `loader.py:158`) | None (returned verbatim) | Whatever the seeded document says | Untyped JSON. No aggregation | Omitted when null. The whole response is null when the campaign has no extras row, which is always the case for live-created campaigns |

### CampaignMetricsOut
Routes: `GET /api/v1/campaigns`, `GET/PATCH /api/v1/campaigns/{campaign_id}`, `POST …/duplicate`, `POST …/meta-status` → `app/services/core.py:189-193,224-235`. `metrics` comes from the `campaign_metrics` row with `period='current'`. The same schema is also used for `baseline` (`period='baseline'`).

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `CampaignMetricsOut.comments` | sample | `campaign_metrics.comments` (seeded, `loader.py:148-151`) | None | Seeded "current" period | Stored count | The whole `metrics` object is null when the campaign has no `campaign_metrics` row. This applies to every live-created or duplicated campaign: no code outside the seed writes `campaign_metrics` |
| `CampaignMetricsOut.conversionRate` | sample | `campaign_metrics.conversion_rate` (seeded) | None (stored %) | Seeded period | Rate | As above |
| `CampaignMetricsOut.engagementRate` | sample | `campaign_metrics.engagement_rate` (seeded) | None (stored %) | Seeded period | Rate | As above |
| `CampaignMetricsOut.leads` | sample | `campaign_metrics.leads` (seeded). Not a count of `leads` rows | None | Seeded period | Stored count | As above |
| `CampaignMetricsOut.likes` | sample | `campaign_metrics.likes` | None | Seeded period | Stored count | As above |
| `CampaignMetricsOut.reach` | sample | `campaign_metrics.reach` | None | Seeded period | Non-additive, stored | As above |
| `CampaignMetricsOut.saves` | sample | `campaign_metrics.saves` | None | Seeded period | Stored count | As above |
| `CampaignMetricsOut.shares` | sample | `campaign_metrics.shares` | None | Seeded period | Stored count | As above |
| `CampaignMetricsOut.views` | sample | `campaign_metrics.views` | None | Seeded period | Stored count | As above |

### CommentListOut
Route: `GET /api/v1/comments` → `app/services/engagement.py:100-113`

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `CommentListOut.totalComments` | sample (demo) / count (live) | Demo: `comment_period_summaries.total_comments` (seeded period total, `engagement.py:110`). Fallback when there is no summary row: `sample_size = COUNT(comments)` (`engagement.py:108,111-112`) | None. The value is **not** the number of items in this (filterable) list | Demo: the reporting period of the summary row. Fallback: all rows | Stored / count | Never null. **In live it is 0**: `comments` is DemoMixin and never written live. Synced `instagram_comments` are not counted |

### CommentSummaryOut
Route: `GET /api/v1/comments/summary` → `app/services/engagement.py:74-91` (`require_demo_view`, so demo only). Every value is copied from the seeded `comment_period_summaries` (`loader.py:231-237`).

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `CommentSummaryOut.avgSentimentDeltaPts` | sample | `comment_period_summaries.avg_sentiment_delta_pts` | None | Reporting period vs the seeded baseline | Stored difference | A missing summary row raises 404 (`engagement.py:66-71`) |
| `CommentSummaryOut.baselineComments` | sample | `comment_period_summaries.baseline_comments` | None | Baseline period | Stored count | 404 if no row |
| `CommentSummaryOut.potentialLeads` | sample | `comment_period_summaries.potential_leads` | None | Reporting period | Stored count | 404 if no row |
| `CommentSummaryOut.potentialLeadsDeltaLabel` | sample | `comment_period_summaries.potential_leads_delta_label` (a pre-written display string) | None (text, not computed) | Reporting period | n/a (string) | 404 if no row |
| `CommentSummaryOut.totalComments` | sample | `comment_period_summaries.total_comments` | None | Reporting period | Stored count | 404 if no row |
| `CommentSummaryOut.totalDeltaPct` | sample | `comment_period_summaries.total_delta_pct` | None (stored %) | Reporting vs baseline period | Rate | 404 if no row |

### CommentsPageOut
Route: `GET /api/v1/facebook/pages/{page_id}/comments` → `app/services/facebook/queries.py:129-141`

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `CommentsPageOut.total` | count | `COUNT(facebook_comments)` for the Page, optionally filtered by post or "unreplied" (`queries.py:131-136`) | Row count (pagination total) | Every stored comment (sync fetches comments only for the newest 15 published posts whose comment count is non-zero, `app/services/facebook/sync.py:333`) | Count | Never null (`or 0`) |

### ContentMetricsOut
Routes: `GET /api/v1/content`, `/content/{content_id}`, `/campaigns/{campaign_id}/content` → `app/services/core.py:529-560`. `content_items` is DemoMixin and seeded only (`loader.py:160-167`), so lists are empty in live and an id gives 404.

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `ContentMetricsOut.comments` | sample | `content_items.comments` | None | Lifetime of the seeded item (no date range) | Stored count | Non-nullable int |
| `ContentMetricsOut.engagementRate` | sample | `content_items.engagement_rate` (seeded) | None (stored %) | Seeded | Rate | Non-nullable |
| `ContentMetricsOut.leads` | sample | `content_items.leads` (seeded). Not a count of `leads` rows | None | Seeded | Stored count | Non-nullable |
| `ContentMetricsOut.likes` | sample | `content_items.likes` | None | Seeded | Stored count | Non-nullable |
| `ContentMetricsOut.reach` | sample | `content_items.reach` | None | Seeded | Non-additive | Non-nullable |
| `ContentMetricsOut.retention` | sample | `content_items.retention` (seeded optional `metrics.retention`) | None | Seeded | Rate | Omitted when the seed has no value (`__omit_if_none__`) |
| `ContentMetricsOut.saves` | sample | `content_items.saves` | None | Seeded | Stored count | Non-nullable |
| `ContentMetricsOut.shares` | sample | `content_items.shares` | None | Seeded | Stored count | Non-nullable |
| `ContentMetricsOut.views` | sample | `content_items.views` | None | Seeded | Stored count | Non-nullable |

### DailyPointOut
Route: `GET /api/v1/facebook/pages/{page_id}/summary` (`daily[]`) → `summary()` in `app/services/facebook/queries.py`. Batch 9: one point per day of the summary `period` (ascending); a day with no stored row has every value null, never 0. Rows come from `facebook_page_daily`, written by `sync_daily` (`app/services/facebook/sync.py:237-273`) once per UTC day, with a 90-day backfill the first time and `FACEBOOK_INSIGHTS_DAYS` (default 30) afterwards (`sync.py:342`). For each column, the first candidate metric Meta accepts wins (`sync.py:242-258`). The day is `end_time − 1 day` (`sync.py:231-234`).

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `DailyPointOut.engagements` | actual (live only) | `facebook_page_daily.engagements` ← Graph `page_post_engagements` (only candidate, `sync.py:47`) | None | One day | Additive daily count | NULL = Meta returned no value for that day (`sync.py:256`) |
| `DailyPointOut.followers` | actual (live only) | `facebook_page_daily.followers` ← Graph `page_follows` or else `page_fans` (`sync.py:42`). **Today's row is filled from `facebook_pages.followers_count`** (the Page `followers_count` field) when the insight has no value for today (`sync.py:260-261`) | None | Daily snapshot | Non-additive snapshot | NULL = no candidate returned a value that day. The series can mix two different Meta definitions (page_follows vs page_fans vs the followers_count field) |
| `DailyPointOut.reach` | actual (live only) | `facebook_page_daily.reach` ← Graph `page_total_media_view_unique` or else `page_impressions_unique` (`sync.py:45`). The stored value can come from either | None | One day | Non-additive daily unique | NULL = no value that day |

### DashboardKpisOut
**Deprecated since Unit 11: demonstration dataset only** (a live workspace gets `409 data_unavailable`; the live dashboard reads §2a). The definitions below are kept for the sample dashboard and are the defects M-1 … M-5 describe.
Route: `GET /api/v1/dashboard/summary?platform=all|facebook|instagram` → `app/services/unified.py:277-321`. There are three sources. **IG organic** (`_instagram_organic`, `unified.py:173-191`): for each non-disconnected `instagram_connections` row, the newest `total_value` 28-day rows with status `ok`. **Ads** (`_ads_by_platform`, `unified.py:194-226`): `ads_meta_ads.metrics`, which are campaign-level `date_preset=maximum` (lifetime) insights, one row per Meta campaign (`app/services/ads/meta/all_ads.py:489-490,578,636-647`). The per-platform split comes from `breakdowns.platform` (publisher_platform × platform_position, `all_ads.py:586`). **FB Page** (`_facebook_page`, `unified.py:229-264`): `SUM` over the last 30 days of `facebook_page_daily`. `_add` sums the values that are present and returns null only when all are null (`unified.py:162-164`). `_rate` = round(n/d×100, 2) (`unified.py:167-170`).

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `DashboardKpisOut.adLeads` | count | `ads_leads` rows with `ad_id` set whose ad is in `ads_meta_ads` (`unified.py:219-223`). For facebook/instagram, filtered by `ads_leads.platform` | `len(rows)` | All stored lead-form leads, no date range | Count (additive). Leads without a platform count only under `all` (`unified.py:317-318`) | null = no `ads_meta_ads` rows at all. **0** when ads exist but have no leads |
| `DashboardKpisOut.adSpendInr` | calculated | `all`: Σ `ads_meta_ads.metrics.spend` (`unified.py:211`). facebook/instagram: Σ `breakdowns.platform[].spend`, with messenger/audience_network → facebook (`app/services/ads/platform_split.py:20,35-44`) | Sum, `round(…, 2)` (`unified.py:225`). No currency conversion: the value is in the ad account's currency but labelled INR | Lifetime (`date_preset=maximum`) | Additive | null = no ads synced. A missing or unparseable spend becomes 0 (`unified.py:200-204`, `platform_split.py:24-28`). An ad with no platform breakdown contributes 0 to the facebook/instagram split |
| `DashboardKpisOut.costPerLeadInr` | calculated | adSpendInr and adLeads for the same key (`unified.py:288-290`) | `round(spend / leads, 2)` | Lifetime spend ÷ all stored lead-form leads | Ratio of two sums (not an average of ratios) | null = no ads, or 0 leads |
| `DashboardKpisOut.engagementRate` | calculated | instagram: IG `total_interactions` ÷ IG `reach` (`unified.py:299`). facebook: Page Σ`engagements` ÷ Σ`reach` (`unified.py:294`). all: (IG interactions + Page engagements) ÷ (IG reach + Page reach), counting only sources that have engagements (`unified.py:267-270,306`) | `round(n/d×100, 2)` | IG: newest 28-day total. Page: last 30 days (`unified.py:158,253`) | **Non-additive inputs summed.** The denominator adds IG 28-day reach across accounts to the Page's Σ of 30 daily unique reaches, and mixes 28-day and 30-day windows | null = no organic source with engagements, or the denominator is 0/None |
| `DashboardKpisOut.followers` | actual (live) | instagram: Σ `instagram_connections.followers_count` (Graph `/me` field `followers_count`, `app/services/instagram/connections.py:316`). facebook: Σ `facebook_pages.followers_count` (Page field, `app/services/facebook/connections.py:218`) for connected/action_required Pages. all: both added | Sum | Snapshot at each connection's last sync | Snapshot summed across accounts and platforms (overlapping audiences are counted twice) | null = no source. A connection with a null count is skipped silently |
| `DashboardKpisOut.impressions` | calculated | IG: the stored metric **`views`** (`unified.py:178,191`). Page: Σ`facebook_page_daily.impressions` ← `page_media_view` or else `page_impressions` (`app/services/facebook/sync.py:46`). Ads: Σ`metrics.impressions` or the platform breakdown | `_add(organic, paid)` (`unified.py:293,298,304-305`) | IG 28 days + Page 30 days + ads lifetime | Adds Instagram **views** and Facebook **media views** (or impressions) to ad **impressions** under the name "impressions" | null = every source is missing. A missing source is dropped silently (only the `sources` flags show it) |
| `DashboardKpisOut.leads` | count (live) / includes sample (demo) | instagram: `COUNT(leads)` (all NADIA `Lead` rows, whatever their source) + IG ad leads. facebook: FB ad leads only. all: `COUNT(leads)` + all ad leads (`unified.py:281-282,295,300,307`) | Sum of counts | All time | Count | Never null for instagram/all (the Lead count is always present). For facebook it is null when there are no ads. In a demo workspace `leads` (DemoMixin) includes seeded sample leads |
| `DashboardKpisOut.qualifiedLeads` | count | Lead rows with `qualification_status ∈ QUALIFIED_STATUSES` (`unified.py:283`) + ad leads with the same rule (`unified.py:224`) | Sum of counts | All time | Count | As `leads` |
| `DashboardKpisOut.reach` | calculated | IG: `reach` total_value. Page: Σ daily `reach` (`page_total_media_view_unique` / `page_impressions_unique`). Ads: the only ad's `metrics.reach` or one placement row's reach, otherwise null (Batch 12, M-16; `_add` then keeps the organic figure) | `_add(...)` (`unified.py:293,298,304`) | IG 28 days, Page 30 days, ads lifetime | **Non-additive reach summed** across IG accounts (`unified.py:190`), across 30 Page days (`unified.py:257`), across ad campaigns (`unified.py:209`), across placements (`platform_split.py:43`), and organic + paid (acknowledged in `notes`, `unified.py:311-312`) | null = no source. A missing source is dropped silently |
| `DashboardKpisOut.websiteSignups` | count | As `PlatformAdMetricsOut.websiteSignups`; `all` = every Meta-ad sign-up, facebook/instagram = that platform's | count of rows | All stored sign-ups | additive | 0 |
| `DashboardKpisOut.costPerSignupInr` | calculated | adSpendInr ÷ websiteSignups for the same key | `round(spend / signups, 2)` INR | Lifetime spend vs all stored sign-ups | non-additive; ratio of sums | null when no sign-ups or no ads |
| `DashboardSummaryOut.signupsPlatformUnknown` | count | As `PlatformSplitOut.signupsPlatformUnknown` | count of rows | All stored sign-ups | additive | 0 |

### FacebookCommentOut
Routes: `GET /api/v1/facebook/pages/{page_id}/comments`, `POST /facebook/comments/{comment_id}/hide|reply` → `app/services/facebook/queries.py:121-126`

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `FacebookCommentOut.likeCount` | actual (live only) | `facebook_comments.like_count` ← Graph comment field `like_count` (`COMMENT_FIELDS`, `app/services/facebook/provider.py:53`; `sync.py:213`) | None | Value at the comment's last sync | Additive count per comment | NULL = Meta did not return a non-negative number (`sync.py:92-103`) |

### FacebookPageOut
Routes: `GET /api/v1/facebook/status`, `DELETE /facebook/pages/{page_id}` → `app/services/facebook/queries.py:19-32`

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `FacebookPageOut.fanCount` | actual (live only) | `facebook_pages.fan_count` ← Graph Page field `fan_count` (`provider.py:49`, `app/services/facebook/connections.py:219`) | None | Snapshot at the last profile refresh (every Page sync, `sync.py:285`) | Non-additive snapshot | NULL = Meta omitted the field or it was invalid ("never 0", `connections.py:207-210`) |
| `FacebookPageOut.followersCount` | actual (live only) | `facebook_pages.followers_count` ← Page field `followers_count` (`connections.py:218`) | None | Snapshot at the last sync | Non-additive snapshot | As above |

### FacebookPostOut
Routes: `GET /api/v1/facebook/pages/{page_id}/posts`, `POST /facebook/posts/{post_id}/sync` → `app/services/facebook/queries.py:103-108`. Insights are refreshed only for published posts up to 90 days old (`POST_INSIGHTS_MAX_AGE`) and only the newest 25 (`facebook_sync_max_post_insights`) (`sync.py:55,324`), or on demand (`app/services/facebook/actions.py:171-194`). Older posts keep their last stored values. The candidate set is probed once on the first post and reused for all posts (`sync.py:151-171,325`).

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `FacebookPostOut.comments` | actual (live only) | `facebook_posts.comments` ← `comments.summary(true).total_count` (`POST_FIELDS`, `provider.py:50-51`; `sync.py:128-130`) | None | Value at the last sync | Additive | NULL = field absent or invalid. A key that is missing from the response leaves the old value (`if key in data`) |
| `FacebookPostOut.engagedUsers` | actual (live only) | `facebook_posts.engaged_users` ← Graph `post_engaged_users` or else **`post_clicks_unique`** (`sync.py:53`). The stored value can come from either | None (last `values[]` entry, `sync.py:106-112`) | Lifetime (`period=lifetime`, `sync.py:179`) | Non-additive unique | NULL = Meta did not return the metric (`sync.py:184-186`) |
| `FacebookPostOut.impressions` | actual (live only) | `facebook_posts.impressions` ← **`post_media_view`** (views) or else `post_impressions` (`sync.py:52`) | None | Lifetime | Additive | NULL = not returned |
| `FacebookPostOut.likes` | actual (live only) | `facebook_posts.likes` ← `likes.summary(true).total_count` | None | Value at the last sync | Additive | NULL = field absent or invalid |
| `FacebookPostOut.reach` | actual (live only) | `facebook_posts.reach` ← `post_total_media_view_unique` or else `post_impressions_unique` (`sync.py:51`) | None | Lifetime | Non-additive unique | NULL = not returned |
| `FacebookPostOut.shares` | actual (live only) | `facebook_posts.shares` ← Graph field `shares` (`{"count": n}`) | None | Value at the last sync | Additive | NULL when Graph omits `shares` on a new post. Graph usually leaves the field out when a post has no shares, so **0 shares shows as null** (`sync.py:128-130`) |

### InstagramAccountOut
Routes: `GET /api/v1/accounts`, `/accounts/{account_id}` → `app/services/core.py:72-86`. `instagram_accounts` is DemoMixin and seeded only (`loader.py:120-127`). The list is empty in live and an id gives 404.

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `InstagramAccountOut.followers` | sample | `instagram_accounts.followers` (seeded) | None | Seed snapshot | Non-additive snapshot | Per seed |
| `InstagramAccountOut.mediaCount` | sample | `instagram_accounts.media_count` (seeded) | None | Seed snapshot | Snapshot | Per seed |

### InstagramCommentOut
Route: `GET /api/v1/integrations/instagram/accounts/{account_id}/comments` → `app/services/instagram/queries.py:112-116`

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `InstagramCommentOut.likeCount` | actual (live only) | `instagram_comments.like_count` ← Graph comment field `like_count` (`COMMENT_FIELDS`, `app/services/instagram/sync.py:52,414`) | None | Value at the comment's last sync | Additive per comment | NULL = Meta did not return a non-negative number (`sync.py:442-443`) |

### InstagramConnectionOut
Routes: `GET /api/v1/integrations/instagram/accounts`, `/accounts/{account_id}`, `POST …/disconnect` → `app/services/instagram/queries.py:30-41`

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `InstagramConnectionOut.followersCount` | actual (live only) | `instagram_connections.followers_count` ← `/me` field `followers_count` (`app/services/instagram/connections.py:316`). Each sync also writes an hourly `snapshot` row (`sync.py:156-163`) | None | Snapshot at the last profile fetch | Non-additive snapshot | NULL = field absent or invalid ("never 0", `connections.py:307-310`) |
| `InstagramConnectionOut.followsCount` | actual (live only) | `instagram_connections.follows_count` ← `/me` `follows_count` (`connections.py:317`) | None | Snapshot | Snapshot | As above |
| `InstagramConnectionOut.mediaCount` | actual (live only) | `instagram_connections.media_count` ← `/me` `media_count` (`connections.py:318`) | None | Snapshot | Snapshot | As above |

### InstagramMediaOut
Route: `GET /api/v1/integrations/instagram/accounts/{account_id}/media` → `app/services/instagram/queries.py:63-86`

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `InstagramMediaOut.commentsCount` | actual (live only) | `instagram_media.comments_count` ← media field `comments_count` (`MEDIA_CORE_FIELDS`, `sync.py:43,232`) | None | Value at the last time the item was listed: the newest 50 every sync, plus a 100-item backfill batch (`sync.py:178-213`; config defaults). Older items can be stale | Additive per item | NULL = field absent or invalid (`sync.py:442`) |
| `InstagramMediaOut.likeCount` | actual (live only) | `instagram_media.like_count` ← media field `like_count` (`sync.py:231`) | None | Same as above | Additive per item | NULL = field absent or invalid |

### KpiValueOut
Route: `GET /api/v1/accounts/{account_id}/overview` (the `delta` of every non-lead KPI) → `app/services/core.py:154-158`

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `KpiValueOut.delta` | sample | `account_kpis.delta_pct` (seeded `accountOverview.<k>.delta`, `loader.py:195`) | None (stored %) | Reporting period vs the seeded baseline | Rate | Omitted when the seed has no delta (`__omit_if_none__`) |

### LeadKpiOut
Route: `GET /api/v1/accounts/{account_id}/overview` (`leads.delta`) → `app/services/core.py:167`

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `LeadKpiOut.delta` | sample | `account_kpis.delta_pct` where `metric='leads'` (seeded) | None (stored %) | Reporting vs baseline | Rate | Omitted when null |

### LeadPipelineSummaryOut
Route: `GET /api/v1/leads/summary` → `app/services/core.py:599-610` (`require_demo_view`, so demo only)

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `LeadPipelineSummaryOut.aiIntentRate` | sample | `account_reporting_periods.ai_intent_rate` (seeded `leadPipelineSummary.aiIntentRate`, `loader.py:191`) | None (stored %) | Reporting period | Rate | A missing period row raises 404 |
| `LeadPipelineSummaryOut.closeRate` | sample | `account_reporting_periods.close_rate` (seeded) | None (stored %) | Reporting period | Rate | 404 if missing |
| `LeadPipelineSummaryOut.qualifiedLeads` | sample | **`account_kpis` row `metric='leads'`** `.value` (`core.py:603,608`), not `leadPipelineSummary.qualifiedLeads` from the seed (that value is not loaded; it happens to equal 482 too) | `int(value)` | Reporting period | Stored count | 404 if the KPI row is missing |
| `LeadPipelineSummaryOut.qualifiedLeadsDelta` | sample | `account_kpis.delta_pct` where `metric='leads'` | None | Reporting vs baseline | Rate | **A missing value becomes 0** (`num(...) or 0`, `core.py:608`) |
| `LeadPipelineSummaryOut.totalCommentInquiries` | sample | `account_reporting_periods.total_comment_inquiries` (seeded) | None | Reporting period | Stored count | 404 if missing |

### PostsPageOut
Route: `GET /api/v1/facebook/pages/{page_id}/posts` → `app/services/facebook/queries.py:111-118`

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `PostsPageOut.total` | count | `COUNT(facebook_posts)` for the Page: the requested status, or all non-deleted (`queries.py:112-114`) | Row count (pagination total) | Every stored post (a sync fetches the newest 50) | Count | Never null (`or 0`) |

### ReportReferenceOut
Route: `GET /api/v1/reports/reference` → `app/services/engagement.py:376-379` (`require_demo_view`, so demo only)

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `ReportReferenceOut.boostSpendInr` | sample | `campaigns.boost_spend_inr`, a map of campaign id → INR, seeded from `campaignBoostSpendInr` (`loader.py:137,145`) | None | Seeded, no date range | Per-campaign additive amounts | Campaigns with NULL are left out of the map |

### StateShareOut
Route: `GET /api/v1/audience/summary` (`topStates[]`) → `app/services/core.py:747` (demo only)

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `StateShareOut.engaged` | sample | `audience_breakdowns.engaged` (state dimension, `loader.py:215`) | None | Seeded snapshot | Non-additive | **A missing value becomes 0** (`b.engaged or 0`) |
| `StateShareOut.leads` | sample | `audience_breakdowns.leads` | None | Seeded snapshot | Stored count | **A missing value becomes 0** |
| `StateShareOut.reach` | sample | `audience_breakdowns.reach` | None | Seeded snapshot | Non-additive | **A missing value becomes 0** |

### SummaryOut
Route: `GET /api/v1/facebook/pages/{page_id}/summary?days=1..90` (default 30) → `summary()` in `app/services/facebook/queries.py`. Only the Facebook-Page fields of `SummaryOut` are listed here (the same schema name is also used under /ads/performance). Batch 9 (M-1/2/3/5/9/13): the summary uses the live dashboard's rules (`app/services/dashboard_live.py`). The period is the `days` complete days ending yesterday in the workspace timezone (`period`). Missing days are never zero, daily unique reach is never added up, and views are not impressions. The status-aware values are in `metrics` (`FacebookSummaryMetricsOut`). The flat fields below are kept for older clients and carry only reported or partial values.

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `SummaryOut.engagementRate` | calculated: always null | None | Always null: a period rate needs deduplicated period reach, which Meta does not give (M-3) | n/a | n/a | Always null |
| `SummaryOut.engagements` | calculated | `metrics.engagements.value` | Σ `facebook_page_daily.engagements` over the days that have a value | `period` | Additive | null = no day had a value |
| `SummaryOut.followers` | actual (live only) | `metrics.followers.value`: the last daily `followers` in the period, else `facebook_pages.followers_count` | None | End of the period (or the last sync) | Non-additive snapshot | null = neither is available |
| `SummaryOut.followersDelta` | calculated | `metrics.netFollowers.value` | Σ`new_followers` − Σ`unfollows`, **only when both are reported for every day** (M-5) | `period` | Additive daily counts | null = a day or a series is missing; never a guessed 0 |
| `SummaryOut.pageViews` | calculated | `metrics.pageViews.value` | Σ `facebook_page_daily.page_views` | `period` | Additive | null = no day had a value |
| `SummaryOut.reach` | calculated: always null | None | Always null: daily unique reach is not additive (M-2). The day-by-day reach stays in `daily` | n/a | n/a | Always null |

### FacebookSummaryMetricsOut
Route: as `SummaryOut` (Facebook Page). Each field is a `DashboardMetricOut` `{value, status, stale, capturedAt, reason, missing}`. `status` is `reported` when every day of the period has the value, `partial` when some days have it (the sum covers those days; `missing` lists the others), and `unavailable` with a `reason` otherwise. Built by `summary()` in `app/services/facebook/queries.py` with `dashboard_live._fb_sum` / `_reported` / `_unavailable`.

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `FacebookSummaryMetricsOut.engagementRate` | calculated: always unavailable | None | Always `unavailable`, reason `not_additive` (M-3) | n/a | n/a | Always null |
| `FacebookSummaryMetricsOut.engagements` | calculated | `facebook_page_daily.engagements` (← `page_post_engagements`) | Σ over the days with a value | `period` | Additive; `partial` when days are missing | `unavailable` `not_synced` = no day |
| `FacebookSummaryMetricsOut.followers` | actual (live only) | Last non-null daily `followers` in the period, else `facebook_pages.followers_count` | None | End of the period | Non-additive snapshot | `unavailable` `not_synced` |
| `FacebookSummaryMetricsOut.netFollowers` | calculated | `newFollowers` − `unfollows` | Only when both are `reported` (every day) | `period` | Additive | `unavailable` `not_synced` when a day or a series is missing (M-5) |
| `FacebookSummaryMetricsOut.newFollowers` | calculated | `facebook_page_daily.new_followers` (← `page_daily_follows_unique` / `page_fan_adds_unique`) | Σ | `period` | Additive; `partial` when days are missing | `unavailable` `not_synced` |
| `FacebookSummaryMetricsOut.pageViews` | calculated | `facebook_page_daily.page_views` (← `page_views_total`) | Σ | `period` | Additive; `partial` when days are missing | `unavailable` `not_synced` |
| `FacebookSummaryMetricsOut.reach` | calculated: always unavailable | None | Always `unavailable`, reason `not_additive`: daily unique reach is not summed (M-2). Daily values are in `daily[].reach` | n/a | n/a | Always null |
| `FacebookSummaryMetricsOut.unfollows` | calculated | `facebook_page_daily.unfollows` (← `page_daily_unfollows_unique` / `page_fan_removes_unique`) | Σ | `period` | Additive; `partial` when days are missing | `unavailable` `not_synced` |
| `FacebookSummaryMetricsOut.views` | calculated | `facebook_page_daily.impressions` (← `page_media_view`: Page media views, **not impressions**, M-9) | Σ | `period` | Additive; `partial` when days are missing | `unavailable` `not_synced` |

### SyncLogOut
Routes: `GET /api/v1/accounts/sync-logs`, `/accounts/{account_id}/sync-logs` → `app/services/core.py:96-110`. `sync_logs` is DemoMixin and seeded only (`loader.py:130`).

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `SyncLogOut.comments` | sample | `sync_logs.comments` (seeded number of comments "processed" by a fictional sync) | None | Per seeded sync run | Count per run | Omitted when null. An empty list in live |

### CalendarItemOut, CalendarMetricsOut
Route: `GET /api/v1/publishing/calendar` → `app/services/post_calendar/calendar.py`. The numbers are the ones the Posts
pages already show, copied per calendar entry; nothing new is fetched from Meta.

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `CalendarMetricsOut.likes` | actual (live only) | Facebook: `facebook_posts.likes` (as `FacebookPostOut.likes`). Instagram: `instagram_media.like_count` | None | Value at the last sync | Additive; not summed | NULL = Meta did not return it |
| `CalendarMetricsOut.comments` | actual (live only) | Facebook: `facebook_posts.comments`. Instagram: `instagram_media.comments_count` | None | Value at the last sync | Additive; not summed | NULL = Meta did not return it |
| `CalendarMetricsOut.shares` | actual (live only) | Facebook: `facebook_posts.shares` (as `FacebookPostOut.shares`) | None | Value at the last sync | Additive; not summed | Always NULL for Instagram. For Facebook, as `FacebookPostOut.shares` (0 shares shows as null) |
| `CalendarMetricsOut.reach` | actual (live only) | Facebook: `facebook_posts.reach` (as `FacebookPostOut.reach`) | None | Lifetime | Non-additive unique | Always NULL for Instagram; for Facebook, not returned |
| `CalendarItemOut.organicSignups` | count | `ads_website_signups` rows whose `extra.utm_content` is the NADIA post id and whose placement is `facebook_organic` / `instagram_organic` (the first-comment link, `organic_signups`) | `COUNT(*)` per post | All time | Additive count per post; summed in the page banner | NULL = the post is not published yet. 0 = nobody signed up from its link |

### UnifiedLeadsOut
Route: `GET /api/v1/leads/unified` → `app/services/unified.py:126-153`

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `UnifiedLeadsOut.total` | count | `leads` rows (NADIA) + `ads_leads` rows with an `ad_id` in `ads_meta_ads`, after the origin/q/status/qualification filters and then the platform filter (`unified.py:130-153`) | `len(items)` | All time | Count. In demo it includes seeded `leads` | Never null |

### Not metrics (organic)

| Field | Why it is not a metric |
|---|---|
| `CommentConvertOut.lead` | The lead record (`LeadOut`) created or linked by the conversion (`app/services/engagement.py:164-210`). It is an object, not a measured value |
| `LeadCreateResultOut.lead` | The created or existing lead record (`LeadOut`) from `POST /leads` (`app/services/core.py:697`) |
| `PublishingLimitOut.quotaTotal` | Meta's configured publishing cap (`content_publishing_limit` `config.quota_total`, `app/services/instagram/provider.py:437-447`). It is a limit setting read live, not a performance measure |
| `RevocationOut.attempts` | Retry counter of a credential-revocation job (`app/schemas/credentials.py:79`) |

### Free-form documents

These are GET routes in scope whose response is untyped (`JsonDoc`, `dict`, or no `response_model`, which FastAPI treats as Any) and that carry numbers.

| Route | Source | Metrics inside | Demo-only? |
|---|---|---|---|
| `GET /api/v1/accounts/summary` (`app/api/routes/core.py:66`) | `workspace_documents['accounts_summary']` (`core.py:113-115`) | Seeded accounts summary, rate-limit notes, retention policy | Yes (`require_demo_view`) |
| `GET /api/v1/accounts/{account_id}/trends` (`routes/core.py:91`, `dict[str, list[TrendPointOut]]`) | `account_daily_metrics.current_value/previous_value` (`core.py:172-183`) | Daily current vs previous value per `TrendMetric` (seeded `dailyTrends`) | Yes (sample account, 404 in live) |
| `GET /api/v1/accounts/{account_id}/telemetry` (`routes/core.py:96`) | `account_telemetry.document` (`core.py:89-93`) | Seeded telemetry numbers | Yes |
| `GET /api/v1/content/{content_id}/analytics` (`routes/core.py:220`) | `content_analytics.document` (`core.py:563-567`) | Seeded per-content breakdowns (retention, sources, demographics) | Yes (content_items are seeded only) |
| `GET /api/v1/audience/intelligence` (`routes/core.py:268`) | `audience_snapshots.intelligence` (`core.py:751-756`) | Seeded audience intelligence figures | Yes (`require_demo_view`) |
| `GET /api/v1/dashboard/executive-brief` (`routes/core.py:279`) | `workspace_documents['executive_brief']` (`engagement.py:319-321`) | Stored "AI" brief text with embedded figures | Yes (`require_demo_view`) |
| `GET /api/v1/insights/overview` (`routes/engagement.py:89`) | `workspace_documents['insights_overview']` (`engagement.py:314-316`) | Stored AI synthesis copy with figures | Yes (`require_demo_view`) |
| `GET /api/v1/connections` (`routes/connections.py:12`) | `connections_status` (`app/services/connections_sync.py:41-61`) | `connected` = number of live IG + FB connections, `synced` = how many have `lastSyncedAt` (NADIA counts) | No (live only, never sample) |
| `GET /api/v1/analytics/campaigns` (`routes/ai.py:72`, no response_model) | `app/services/intelligence/analytics.py` `campaign_report` | Facts: posts, views, reach (Σ over content items, non-additive), engagements, engagement rate (Σeng/Σreach), leads, conversion rate, lead yield per 1,000 reach, followers first/last, period change % | Mixed: content comes from `content_items` (seeded only); `source` is tagged `demo_dataset` vs `workspace_data` (`analytics.py:128`). In live the content facts are empty or insufficient |
| `GET /api/v1/ai/leads/priorities` (`routes/ai.py:153`) | `lead_ai.priorities` | Deterministic priority scores for leads | Uses `leads` (seeded rows in demo) |
| `GET /api/v1/agents`, `GET /api/v1/agents/metrics` (`routes/agents.py:52,57`) | `app/agents/service.py:460+` | Acceptance / completion rates, average edit distance, median minutes to decide, per-agent counts, **minutes saved = done × a constant `minutes_saved_per_action`** (an estimate) | No |
| `GET /api/v1/agents/funnel_roi/summary` (`routes/agents_funnel.py:43`) | `app/agents/funnel_roi.py:366-380` | Cost per application / CSP by campaign, platform and district, from ad spend + an uploaded CSV + Kiosk KAI | No |
| `GET /api/v1/ops/status` (`routes/ops.py:33`) | Inline | Sync / AI job counts by status and average duration in the last 24 h, AI tokens/requests/failures this month, average latency | No |
| `GET /api/v1/notifications/unread-count` (`routes/engagement.py:192`, `int`) | NADIA notifications | A single unread count | No |

## 4. Advertising routes (/api/v1/ads*)

See also docs/ADS.md, section "Metric provenance".

Common facts used below, so cells can stay short:

- **Ad metrics source.** `app/services/ads/meta/all_ads.py:489-491` calls `{campaign_id}/insights` with `fields=impressions,reach,clicks,ctr,cpc,cpm,spend,inline_link_clicks,actions` (`BASE_FIELDS`, `all_ads.py:34`) and `date_preset=maximum`. The result is stored in `ads_meta_ads.metrics` (JSON) by `app/services/ads/sync.py:343`. These are **campaign-level** numbers. Each campaign is stored as **one** "ad" row, keyed by the campaign's first listed ad (`ads[0]`, `all_ads.py:578`).
- **Breakdown source.** `all_ads.py:493-497` calls `{campaign_id}/insights` with `fields=impressions,reach,clicks,spend,actions`, `date_preset=maximum` and `breakdowns` = `age,gender` / `publisher_platform,platform_position` / `region`. The rows are stored raw in `ads_meta_ads.breakdowns`.
- **Leads (Meta count).** `extract_actions` (`all_ads.py:221-241`) takes the **max** of action types `lead` and `onsite_conversion.lead_grouped`, and sums `link_click` and `landing_page_view`.
- **Lead rows (NADIA).** `ads_leads`: every lead ever returned by `{form_id}/leads` (all pages), assigned to campaigns by `assign_leads_across_shared_forms` (`all_ads.py:660-683`). Leads are never deleted.
- **Signups.** `ads_website_signups` holds every application returned by the Eko signup admin API (`app/services/ads/signups.py:118`), upserted by `sync.py:537-567`.
- **Period.** "Lifetime@sync" means Meta lifetime (`date_preset=maximum`) as of that ad's last successful sync. `ads_meta_ads` rows are upserted and never deleted (`sync.py:330-346`), so ads Meta no longer returns keep their last-synced numbers.
- **Zero-fill.** If any insights read fails, the code falls back to `{}` / `[]` (`all_ads.py:596-599`), and every missing field is stored as 0 (`all_ads.py:639-648`). `normalize_ad` zero-fills again (`app/services/ads/reports/performance.py:62-83`).
- **Sample data.** No demo/sample seed writes the ads tables (only `sync.py:332/399/554` create rows), so no field below is `sample`.

### AdDetailOut
Route: `GET /api/v1/ads/{ad_id}`. All fields in scope are not metrics (see the last section).

### AdLeadCountsOut
Routes: `GET /api/v1/ads`, `GET /api/v1/ads/{ad_id}` (`lead_counts` of each ad row).

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `AdLeadCountsOut.total` | count | `ads_leads` rows with `ad_id` = this ad (`leads_data`, `app/services/ads/records.py:91-93`), `app/services/ads/queries.py:136` | `len(leads_data)` | All leads ever stored for the ad's lead form (never deleted) | additive | Never null; 0 = no stored lead rows (Meta's own count is `AdMetricsOut.leads`) |

### AdMetricsOut
Routes: `GET /api/v1/ads`, `GET /api/v1/ads/{ad_id}` (`metrics`, built by `app/services/ads/queries.py` `_metrics_out` from `ads_meta_ads.metrics`). `insightsStatus` (not a metric) carries the sync's
`metrics.insights_status`: `ok` / `no_data` / `failed`, or `not_recorded` for rows synced before Unit 11 (read as reported).

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `AdMetricsOut.clicks` | actual | Insights `clicks` (all clicks), `app/services/ads/meta/all_ads.py:641` → `ads_meta_ads.metrics.clicks` | `int(float(clicks))`, no other change | Lifetime@sync, whole campaign | additive; one value per campaign row | **null** when `insightsStatus` = `failed` (Batch 13, M-18); otherwise 0 when Meta omitted it (`no_data` = Meta reported no delivery) |
| `AdMetricsOut.cpc` | actual | Insights `cpc`, `app/services/ads/meta/all_ads.py:643` | Meta's cost per (all) click, rounded to 2 dp, INR | Lifetime@sync, whole campaign | non-additive (ratio); not aggregated here | **null** when `insightsStatus` = `failed` (Batch 13, M-18); also null when `clicks` is 0 |
| `AdMetricsOut.cpm` | actual | Insights `cpm`, `app/services/ads/meta/all_ads.py:644` | Meta's cost per 1,000 impressions, rounded to 2 dp, INR | Lifetime@sync, whole campaign | non-additive (ratio); not aggregated here | **null** when `insightsStatus` = `failed` (Batch 13, M-18); also null when `impressions` is 0 (no base for the ratio) |
| `AdMetricsOut.ctr` | actual | Insights `ctr` (all-clicks CTR, %), `app/services/ads/meta/all_ads.py:642` | rounded to 2 dp, percent 0-100 | Lifetime@sync, whole campaign | non-additive (ratio); not aggregated here | **null** when `insightsStatus` = `failed` (Batch 13, M-18); also null when `impressions` is 0 (no base for the ratio) |
| `AdMetricsOut.impressions` | actual | Insights `impressions`, `app/services/ads/meta/all_ads.py:611,639` | `int(float(impressions))` | Lifetime@sync, whole campaign | additive | **null** when `insightsStatus` = `failed` (Batch 13, M-18); otherwise 0 when Meta omitted it (`no_data` = Meta reported no delivery) |
| `AdMetricsOut.landingPageViews` | actual | Insights `actions` type `landing_page_view` (`extract_actions`, `all_ads.py:226,647`) | sum of `landing_page_view` action values | Lifetime@sync, whole campaign | additive | **null** when `insightsStatus` = `failed` (Batch 13, M-18); otherwise 0 when Meta omitted it (`no_data` = Meta reported no delivery) |
| `AdMetricsOut.leads` | actual | Insights `actions` types `lead` / `onsite_conversion.lead_grouped`, `app/services/ads/meta/all_ads.py:223,609-610,648` | max (not sum) of the two action values | Lifetime@sync, whole campaign | additive | **null** when `insightsStatus` = `failed` (Batch 13, M-18); otherwise 0 when Meta omitted it (`no_data` = Meta reported no delivery) |
| `AdMetricsOut.linkClicks` | actual | Insights `actions` type `link_click`, with fallback to insights `inline_link_clicks` (`all_ads.py:225,646`) | link_click action sum, else `inline_link_clicks` | Lifetime@sync, whole campaign | additive | **null** when `insightsStatus` = `failed` (Batch 13, M-18); otherwise 0 when Meta omitted it (`no_data` = Meta reported no delivery) |
| `AdMetricsOut.reach` | actual | Insights `reach`, `app/services/ads/meta/all_ads.py:640` | `int(float(reach))` | Lifetime@sync, whole campaign (deduplicated by Meta over that window) | non-additive (unique people); not aggregated here | **null** when `insightsStatus` = `failed` (Batch 13, M-18); otherwise 0 when Meta omitted it (`no_data` = Meta reported no delivery) |
| `AdMetricsOut.spend` | actual | Insights `spend`, `app/services/ads/meta/all_ads.py:645` | rounded to 2 dp, account currency (shown as INR) | Lifetime@sync, whole campaign | additive | **null** when `insightsStatus` = `failed` (Batch 13, M-18); otherwise 0 when Meta omitted it (`no_data` = Meta reported no delivery) |

### AdRowOut
Route: `GET /api/v1/ads`. All fields in scope are not metrics (see the last section).

### AdsStatusOut
Route: `GET /api/v1/ads/status`. All fields in scope are not metrics (see the last section).

### AdsSummaryOut
Route: `GET /api/v1/ads/summary` (`app/services/ads/queries.py` `summary()`, over every stored ad in `records.load_ad_records`).
Batch 13 (M-18): `insightsComplete` (false when any ad's insights read failed) and `insightsMissing` (`{adId, adName, status}`
per ad left out of the insights totals) are labels, not metrics.

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `AdsSummaryOut.clicks` | calculated | Σ `ads_meta_ads.metrics.clicks` (insights `clicks`), `app/services/ads/queries.py:68-72` | Σ over all stored ads | Lifetime@sync per ad, including ads no longer returned by Meta | additive; summed across campaign rows (correct) | Never null; missing per-ad values count as 0 (`queries.py:69`); Ads whose insights read failed are left out (Batch 13, M-18; named in `insightsMissing`). |
| `AdsSummaryOut.costPerLead` | calculated | `spend` and `leads` of this schema, `app/services/ads/queries.py:80` | `round(spend / leads, 2)` INR; spend covers every ad, including website/other objectives | Lifetime@sync | non-additive; ratio of sums (correct form) | null when `leads` = 0 (division by zero); Ads whose insights read failed are left out (Batch 13, M-18; named in `insightsMissing`). |
| `AdsSummaryOut.costPerQualifiedLead` | calculated | `spend` (Meta) ÷ `qualifiedLeads` (NADIA lead rows), `app/services/ads/queries.py:81` | `round(spend / qualified, 2)` INR | Lifetime@sync spend vs all stored leads | non-additive; ratio of sums, but the numerator includes spend of non-lead-form ads | null when no qualified lead rows |
| `AdsSummaryOut.impressions` | calculated | Σ `metrics.impressions` (insights `impressions`), `app/services/ads/queries.py:72` | Σ over all stored ads | Lifetime@sync | additive | missing → 0; Ads whose insights read failed are left out (Batch 13, M-18; named in `insightsMissing`). |
| `AdsSummaryOut.landingPageViews` | calculated | Σ `metrics.landing_page_views` (action `landing_page_view`), `app/services/ads/queries.py:73` | Σ over all stored ads | Lifetime@sync | additive | missing → 0; Ads whose insights read failed are left out (Batch 13, M-18; named in `insightsMissing`). |
| `AdsSummaryOut.leads` | calculated | Σ `metrics.leads` (actions `lead`/`onsite_conversion.lead_grouped`, max), `app/services/ads/queries.py:63` | Σ over all stored ads, every objective | Lifetime@sync | additive | missing → 0; Meta's count, which can differ from the number of `ads_leads` rows; Ads whose insights read failed are left out (Batch 13, M-18; named in `insightsMissing`). |
| `AdsSummaryOut.linkClicks` | calculated | Σ `metrics.link_clicks` (action `link_click` / `inline_link_clicks`), `app/services/ads/queries.py:73` | Σ over all stored ads | Lifetime@sync | additive | missing → 0; Ads whose insights read failed are left out (Batch 13, M-18; named in `insightsMissing`). |
| `AdsSummaryOut.pincodeQualifiedLeads` | count | `ads_leads.pincode_qualified` is true, for leads assigned to a stored ad, `app/services/ads/queries.py:74` | count of rows | All leads ever stored | additive | Never null; 0 = no such rows |
| `AdsSummaryOut.qualifiedLeads` | count | `ads_leads.qualified` is true (status sbi_strong/esaf_strong), `app/services/ads/queries.py:64` | count of rows | All leads ever stored | additive | Never null; 0 = no such rows |
| `AdsSummaryOut.reach` | actual (one ad) | the only ad's `metrics.reach` (insights `reach`), `app/services/ads/queries.py` `summary()` | none: never added across ads (Batch 12, M-16) | Lifetime@sync | non-additive; `reachStatus` `reported` (one ad), `not_additive` (several ads: null), `unavailable` (no ads: null) | null |
| `AdsSummaryOut.reachStatus` | calculated (label) | number of stored ads that reported reach, `app/services/ads/queries.py` `summary()` | one ad → `reported`; several → `not_additive` (`reach` null); none → `unavailable` (Batch 12, M-16) | Lifetime@sync | not aggregated | never null |
| `AdsSummaryOut.spend` | calculated | Σ `metrics.spend` (insights `spend`), `app/services/ads/queries.py:62` | `round(Σ spend, 2)` INR | Lifetime@sync | additive | missing → 0; Ads whose insights read failed are left out (Batch 13, M-18; named in `insightsMissing`). |
| `AdsSummaryOut.strongSignups` | count | `ads_website_signups.qualification_verdict = 'STRONG_QUALIFY'`, `app/services/ads/queries.py:66` | SQL `count(*)` | Every signup ever fetched (not limited to ad dates) | additive | `or 0`: 0 = no rows |
| `AdsSummaryOut.websiteSignups` | count | `ads_website_signups` rows, `app/services/ads/queries.py:65` | SQL `count(*)`, all attribution tiers (including `none`) | Every signup ever fetched | additive | `or 0`: 0 = no rows |

### AwardsOut
Route: `GET /api/v1/ads/performance`. All fields in scope are not metrics (see the last section).

### BreakdownRowOut
Route: `GET /api/v1/ads/{ad_id}` (`breakdowns.age_gender` / `platform` / `region`, `app/services/ads/queries.py:170-182`). One row per Meta breakdown row.

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `BreakdownRowOut.clicks` | actual | Breakdown insights `clicks`, `app/services/ads/queries.py:179` | `int(float(clicks))` | Lifetime@sync, whole campaign, per age×gender / publisher_platform×platform_position / region | additive; not aggregated here | 0 when absent (`queries.py:179`); an empty list when the breakdown read failed (`all_ads.py:597-599`) |
| `BreakdownRowOut.impressions` | actual | Breakdown insights `impressions`, `app/services/ads/queries.py:178` | `int(float(impressions))` | as above | additive; not aggregated here | 0 when absent |
| `BreakdownRowOut.leads` | actual | Breakdown insights `actions` types `lead`/`onsite_conversion.lead_grouped` via `extract_actions`, `app/services/ads/queries.py:180` | max of the two action values | as above | additive; not aggregated here | 0 when there is no lead action |
| `BreakdownRowOut.reach` | actual | Breakdown insights `reach`, `app/services/ads/queries.py:178` | `int(float(reach))` | as above | non-additive (rows should not be summed); not aggregated here | 0 when absent |
| `BreakdownRowOut.spend` | actual | Breakdown insights `spend`, `app/services/ads/queries.py:179` | rounded to 2 dp, INR | as above | additive; not aggregated here | 0 when absent |

### CreativeGroupOut
Route: `GET /api/v1/ads/experiments` (`creative.groups`, `app/services/ads/reports/experiments.py:207-219` over Performance rows with spend > 0 that have stored creative text or a picture). One group = channel + picture hash + caption + headline.

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `CreativeGroupOut.costPerQuality` | calculated | group `spend` ÷ group `quality`, `app/services/ads/reports/experiments.py:161` | `round(spend / quality, 2)` INR; quality = pincode-qualified lead rows (Lead Form) or STRONG_QUALIFY signups (Website) | Lifetime@sync spend vs all stored leads/signups | non-additive; ratio of sums (correct form) | null when quality = 0 |
| `CreativeGroupOut.costPerResult` | calculated | group `spend` ÷ group `results`, `app/services/ads/reports/experiments.py:159` | `round(spend / results, 2)` INR | as above | non-additive; ratio of sums | null when results = 0 |
| `CreativeGroupOut.qualityRate` | calculated | group `quality` ÷ group `results`, `app/services/ads/reports/experiments.py:160` | `round(100 × quality / results, 1)` %; for Lead Form, quality = NADIA lead rows and results = Meta lead actions | as above | non-additive; ratio of sums, but the numerator and the denominator come from different sources | null when results = 0 |
| `CreativeGroupOut.results` | calculated | Σ PerfRow `results` (Lead Form: insights lead actions; Website: signups whose `utm_campaign` = campaign id), `app/services/ads/reports/experiments.py:156` | Σ over the group's ads | Lifetime@sync / all stored signups | additive | 0 = none (zero-filled upstream) |
| `CreativeGroupOut.spend` | calculated | Σ PerfRow `spend` (insights `spend`), `app/services/ads/reports/experiments.py:155` | `round(Σ, 2)` INR | Lifetime@sync | additive | Never null; only ads with spend > 0 are included (`experiments.py:179`) |

### DeliveryRowOut
Route: `GET /api/v1/ads/performance` (`delivered[].rows`). Built from breakdown rows by `_add_delivery` / `_delivery_table` (`app/services/ads/reports/performance.py:298-331`), per channel and dimension (age, gender, platform, position), over ads with spend > 0.

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `DeliveryRowOut.costPerResult` | calculated | row `spend` ÷ row `results`, `app/services/ads/reports/performance.py:322` | `round(spend / results, 2)` INR (Lead Form: cost per lead; Website: cost per landing-page view) | Lifetime@sync | non-additive; ratio of sums | null when results = 0 |
| `DeliveryRowOut.ctr` | calculated | Σ action `link_click` ÷ Σ breakdown `impressions`, `app/services/ads/reports/performance.py:305,320` | `round(100 × link_clicks / impressions, 2)` %, i.e. **link** CTR, not Meta's all-clicks `ctr` | Lifetime@sync | non-additive; ratio of sums (correct form) | null when impressions = 0 |
| `DeliveryRowOut.impressions` | calculated | Σ breakdown `impressions`, `app/services/ads/reports/performance.py:303` | Σ over ads and over the breakdown rows mapped to the group (for example all positions of a platform) | Lifetime@sync | additive | 0 when absent; rows with spend < 1 are dropped (`performance.py:313`) |
| `DeliveryRowOut.results` | calculated | Lead Form: Σ max(`lead`, `onsite_conversion.lead_grouped`) actions; Website: Σ `landing_page_view` actions, `app/services/ads/reports/performance.py:306-307,315` | Σ per-row action values | Lifetime@sync | additive | 0 = no action; Website "results" here are landing-page views, not signups as on PerfRowOut |
| `DeliveryRowOut.shareOfSpend` | calculated | row `spend` ÷ Σ spend of the rows kept in this table, `app/services/ads/reports/performance.py:324-326` | `round(100 × spend / total, 1)` %; the denominator excludes rows with spend < 1 | Lifetime@sync | non-additive (share) | Never null; the denominator falls back to 1 when the total is 0 |
| `DeliveryRowOut.spend` | calculated | Σ breakdown `spend`, `app/services/ads/reports/performance.py:302,318` | `round(Σ, 2)` INR | Lifetime@sync | additive | 0 when absent |

### DraftGuardrailsOut
Routes: `/api/v1/ads/studio/drafts*`. All fields in scope are not metrics (see the last section).

### ExperimentsOut
Route: `GET /api/v1/ads/experiments`. All fields in scope are not metrics (see the last section).

### GroupOut
Route: `GET /api/v1/ads/performance` (`byAge`, `byGender`, `byPlacement`, `byInterest`, `byAudience`, `byGeo`). Each is `_summarize` over the PerfRows of one channel and setting group (`app/services/ads/reports/performance.py:334-376, 537-552`). `byInterest` groups overlap: one ad appears in every interest bundle it used.

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `GroupOut.costPerQuality` | calculated | group `spend` ÷ group `quality`, `app/services/ads/reports/performance.py:350` | `round(spend / quality, 2)` INR | Lifetime@sync vs all stored leads/signups | non-additive; ratio of sums | null when quality = 0 |
| `GroupOut.costPerResult` | calculated | group `spend` ÷ group `results`, `app/services/ads/reports/performance.py:347` | `round(spend / results, 2)` INR | as above | non-additive; ratio of sums | null when results = 0 |
| `GroupOut.ctr` | calculated | Σ PerfRow `link_clicks` ÷ Σ `impressions`, `app/services/ads/reports/performance.py:337,345` | `round(100 × link_clicks / impressions, 2)` %: a link CTR, while PerfRowOut.ctr is Meta's all-clicks `ctr` | Lifetime@sync | non-additive; ratio of sums (correct form) | null when impressions = 0 |
| `GroupOut.impressions` | calculated | Σ PerfRow `impressions` (insights `impressions`), `app/services/ads/reports/performance.py:336` | Σ | Lifetime@sync | additive | 0 when missing (zero-filled) |
| `GroupOut.landingPageViews` | calculated | Σ PerfRow `landing_page_views` (action `landing_page_view`), `app/services/ads/reports/performance.py:351` | Σ | Lifetime@sync | additive | 0 when missing |
| `GroupOut.linkClicks` | calculated | Σ PerfRow `link_clicks` (action `link_click` / `inline_link_clicks`), `app/services/ads/reports/performance.py:337,344` | Σ | Lifetime@sync | additive | 0 when missing |
| `GroupOut.qualityRate` | calculated | group `quality` ÷ group `results`, `app/services/ads/reports/performance.py:349` | `round(100 × quality / results, 1)` %; Lead Form mixes NADIA lead rows with Meta lead actions | as above | non-additive; ratio of sums, mixed sources | null when results = 0 |
| `GroupOut.results` | calculated | Σ PerfRow `results`, `app/services/ads/reports/performance.py:338` | Σ (Lead Form: Meta lead actions; Website: matched signups) | Lifetime@sync / all signups | additive within a channel (channels are kept apart, `performance.py:364-376`) | 0 when none |
| `GroupOut.spend` | calculated | Σ PerfRow `spend`, `app/services/ads/reports/performance.py:335` | `round(Σ, 2)` INR | Lifetime@sync | additive | Never null; only ads with spend > 0 |

### InsightMetricsOut
Route: `GET /api/v1/ads/studio/drafts/{draft_id}/insights` (`insights()` in `app/services/ads/studio/service.py`). A live read of `{campaign_id}/insights` with `fields=date_start,date_stop,reach,impressions,frequency,clicks,ctr,cpc,cpm,spend,actions` and **`date_preset=maximum`** (lifetime totals, M-27), parsed by `parse_insights()` in `app/services/ads/studio/meta.py`. Nothing is stored. The response states the window (`metricsWindow: "maximum"`), when it was read (`capturedAt`) and `metricsStatus`: `ok`, or `unavailable` when Meta returned no row (M-19: then `metrics` is null and no advice is given; zeros are never invented).

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `InsightMetricsOut.clicks` | actual | Insights `clicks` | `int(float(clicks))` | Lifetime (`date_preset=maximum`) | additive; not aggregated | 0 when the row has no value; the whole object is null when Meta returned no row |
| `InsightMetricsOut.cpc` | actual | Insights `cpc` | as reported (not rounded) | Lifetime | non-additive | 0 when absent (for example no clicks) |
| `InsightMetricsOut.cpm` | actual | Insights `cpm` | as reported | Lifetime | non-additive | 0 when absent |
| `InsightMetricsOut.ctr` | actual | Insights `ctr` (%) | as reported | Lifetime | non-additive | 0 when absent |
| `InsightMetricsOut.frequency` | actual | Insights `frequency` | as reported; compared with 4 for fatigue advice (`optimizer.py`) | Lifetime | non-additive | 0.0 when absent |
| `InsightMetricsOut.impressions` | actual | Insights `impressions` | `int(float(impressions))` | Lifetime | additive | 0 when absent |
| `InsightMetricsOut.leads` | calculated | Insights `actions` types `lead` and `onsite_conversion.lead_grouped`, `lead_count()` in `app/services/ads/lead_actions.py` | the **larger** of the two values, never their sum (Meta reports one lead under both types; M-17). The ads sync (`all_ads.py`) uses the same function, so Studio and reports agree | Lifetime | additive | 0 when there is no lead action |
| `InsightMetricsOut.reach` | actual | Insights `reach` | `int(float(reach))` | Lifetime | non-additive | 0 when absent |
| `InsightMetricsOut.spend` | actual | Insights `spend` | `float(spend)`, not rounded | Lifetime. **Not** compared with the daily limit (see `DailyBudgetCheckOut`) | additive | 0.0 when absent |

### DailyBudgetCheckOut
`dailyCheck` in the same response (M-27). The optimizer compares **today's** spend, never the lifetime total, with the draft's `max_daily_spend` (`_today_spend()` in `app/services/ads/studio/service.py`). `status` is `within` / `over`, `not_set` (no cap) or `unavailable` (today's spend unknown; `reason` says why: no row for today, a row for another day, time zone unreadable). When unavailable the advice is `budget_unavailable` and no budget increase is suggested. `window` is always `today`; `date` and `timezone` name the local day checked.

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `DailyBudgetCheckOut.spend` | actual | Insights `spend` with `date_preset=today` | `float(spend)`; accepted only when the row's `date_start` and `date_stop` equal today's date in the ad account's time zone | today in the ad account's time zone (`GET /act_X?fields=timezone_name`) | additive | null when the check is unavailable |

### OverviewOut
Route: `GET /api/v1/ads/overview` (`app/services/ads/reports/overview.py:37-63`).

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `OverviewOut.formLeads` | calculated | Σ `metrics.leads` (insights lead actions) over ads whose objective is `LEAD_GENERATION`/`OUTCOME_LEADS`, `app/services/ads/reports/overview.py:39-40` | Σ Meta lead counts (not NADIA lead rows) | Lifetime@sync | additive | 0 when missing (zero-filled by `normalize_ad`) |
| `OverviewOut.overallTotal` | calculated | `formLeads` + `urlSignupsTotal`, `app/services/ads/reports/overview.py:62` | Meta lead-action count + NADIA signup row count | Lifetime@sync + every signup ever fetched (including non-Facebook ones) | additive, but adds two different units from two sources | Never null |
| `OverviewOut.urlSignupsFacebook` | count | signups whose `attribution_tier` ≠ `none` (`campaign_matched` or `fbclid_only`), `app/services/ads/reports/overview.py:46` | count of rows | Every signup ever fetched | additive | Never null |
| `OverviewOut.urlSignupsTotal` | count | `ads_website_signups` rows, `app/services/ads/reports/overview.py:45` | `len(signups)` | Every signup ever fetched | additive | Never null |

### PerfRowOut
Route: `GET /api/v1/ads/performance` (`rows`; also nested in awards and verdicts). One row per stored ad with `metrics.spend > 0` (`app/services/ads/reports/performance.py:406-513`).

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `PerfRowOut.costPerLpv` | calculated | `spend` ÷ `landing_page_views`, `app/services/ads/reports/performance.py:489` | `round(spend / lpv, 2)` INR | Lifetime@sync | non-additive | null when lpv = 0 |
| `PerfRowOut.costPerQuality` | calculated | `spend` ÷ `quality`, `app/services/ads/reports/performance.py:495` | `round(spend / quality, 2)` INR; quality = pincode-qualified lead rows (Lead Form, `:419-420`) or STRONG_QUALIFY signups (Website, `:447`) | Lifetime@sync vs all stored leads/signups | non-additive | null when quality = 0 |
| `PerfRowOut.costPerResult` | calculated | `spend` ÷ `results`, `app/services/ads/reports/performance.py:491` | `round(spend / results, 2)` INR | as above | non-additive | null when results = 0 |
| `PerfRowOut.cpc` | calculated | `spend` ÷ `metrics.link_clicks`, `app/services/ads/reports/performance.py:487` | `round(spend / link_clicks, 2)` INR: cost per **link** click, not Meta's `cpc` (AdMetricsOut.cpc) | Lifetime@sync | non-additive | null when link_clicks = 0 |
| `PerfRowOut.ctr` | actual | `metrics.ctr` = insights `ctr` (all clicks), `app/services/ads/reports/performance.py:485` | as stored (2 dp) | Lifetime@sync | non-additive | 0 (not null, despite the nullable type) when Meta omitted it (`performance.py:83`) |
| `PerfRowOut.impressions` | actual | `metrics.impressions` (insights `impressions`), `app/services/ads/reports/performance.py:483` | as stored | Lifetime@sync | additive | 0 when missing |
| `PerfRowOut.landingPageViews` | actual | `metrics.landing_page_views` (action `landing_page_view`), `app/services/ads/reports/performance.py:488` | as stored | Lifetime@sync | additive | 0 when missing |
| `PerfRowOut.linkClicks` | actual | `metrics.link_clicks` (action `link_click` / `inline_link_clicks`), `app/services/ads/reports/performance.py:486` | as stored | Lifetime@sync | additive | 0 when missing |
| `PerfRowOut.qualityRate` | calculated | `quality` ÷ `results`, `app/services/ads/reports/performance.py:494` | `round(100 × quality / results, 1)` %; Lead Form: NADIA lead rows ÷ Meta lead actions | as above | non-additive; mixed sources, can exceed 100 | null when results = 0 |
| `PerfRowOut.reach` | actual | `metrics.reach` (insights `reach`), `app/services/ads/reports/performance.py:484` | as stored | Lifetime@sync | non-additive | 0 when missing |
| `PerfRowOut.results` | calculated | Lead Form: `metrics.leads` (insights lead actions, `:418`); Website: count of signups whose `utm_campaign` = this campaign id (`:394-398, 445-446`) | Meta count, or count of signup rows | Lifetime@sync / every signup ever fetched | additive | 0 when none; Website results are a floor (signups without `utm_campaign` are never credited) |
| `PerfRowOut.resultsPerThousandReach` | calculated | `results` ÷ `metrics.reach`, `app/services/ads/reports/performance.py:492` | `round(1000 × results / reach, 2)` | Lifetime@sync | non-additive | null when reach = 0 (including reach zero-filled after a failed read) |
| `PerfRowOut.spend` | actual | `metrics.spend` (insights `spend`), `app/services/ads/reports/performance.py:408,482` | as stored (2 dp) INR | Lifetime@sync | additive | Never null; rows with spend ≤ 0 are skipped (`:409`) |

### PerformanceOut
Route: `GET /api/v1/ads/performance` (`app/services/ads/reports/performance.py:631-659`).

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `PerformanceOut.totalSignups` | count | `ads_website_signups` rows, `app/services/ads/reports/performance.py:654` | `len(signups)` | Every signup ever fetched | additive | Never null |
| `PerformanceOut.unattributedSignups` | count | signups with a blank `utm_campaign`, `app/services/ads/reports/performance.py:631` | count of rows | Every signup ever fetched | additive | Never null |

### PincodeOut
Route: `GET /api/v1/ads/performance` (`topPincodes`, `deadPincodes`; `app/services/ads/reports/performance.py:430-443, 592-598`). Lead Form ads with spend > 0 only.

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `PincodeOut.estCostPerMatch` | estimate | `estSpend` ÷ matched pincode-qualified lead rows whose `submitted_pincode` = this pincode, `app/services/ads/reports/performance.py:595` | `round(est_spend / matched, 2)` INR | Lifetime@sync vs all stored leads | non-additive | null when matched = 0 |
| `PincodeOut.estSpend` | estimate | Insights `spend` per ad split **evenly** across its targeted pincodes, `app/services/ads/reports/performance.py:431,437,594` | Σ over ads of `spend / len(targeted_pincodes)`, rounded to 2 dp; an assumption, Meta does not report spend per pincode | Lifetime@sync | additive (as an estimate) | Never null |

### PlatformAdMetricsOut
Routes: `GET /api/v1/ads`, `/ads/{ad_id}` (one ad), `/ads/summary` (all ads); also `/api/v1/campaigns*` (out of scope here). Built by `app/services/ads/platform_split.py:35-80` from the stored `publisher_platform,platform_position` breakdown. `messenger`/`audience_network` count as facebook; any other placement is dropped.

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `PlatformAdMetricsOut.clicks` | calculated | Σ breakdown `clicks` per mapped platform, `app/services/ads/platform_split.py:44` | Σ over placements (and over ads on `/ads/summary`) | Lifetime@sync | additive | 0 when absent (`_num`, `platform_split.py:24-28`) or no breakdown stored |
| `PlatformAdMetricsOut.cpl` | calculated | platform `spend` (Meta) ÷ platform `leads` (NADIA lead rows), `app/services/ads/platform_split.py:55` | `round(spend / leads, 2)` INR | Lifetime@sync vs all stored leads | non-additive; ratio of sums, mixed sources | null when leads = 0 |
| `PlatformAdMetricsOut.ctr` | calculated | Σ clicks ÷ Σ impressions, `app/services/ads/platform_split.py:54` | `round(100 × clicks / impressions, 2)` % (all clicks) | Lifetime@sync | non-additive; ratio of sums (correct form) | null when impressions = 0 |
| `PlatformAdMetricsOut.impressions` | calculated | Σ breakdown `impressions`, `app/services/ads/platform_split.py:42` | Σ over placements/ads | Lifetime@sync | additive | 0 when absent or no breakdown |
| `PlatformAdMetricsOut.leads` | count | `ads_leads` rows grouped by `platform`, `app/services/ads/platform_split.py:60-69,77-79` | count of rows per platform | All leads ever stored | additive | 0; leads with a null `platform` are in no platform |
| `PlatformAdMetricsOut.reach` | actual (one row) | breakdown `reach`, `app/services/ads/platform_split.py` | none: null when more than one placement row or ad contributed (Batch 12, M-16) | Lifetime@sync | non-additive, never added | null |
| `PlatformAdMetricsOut.spend` | calculated | Σ breakdown `spend`, `app/services/ads/platform_split.py:41,51` | `round(Σ, 2)` INR | Lifetime@sync | additive | 0 when absent or no breakdown (an ad whose breakdown read failed contributes 0) |
| `PlatformAdMetricsOut.websiteSignups` | count | `ads_website_signups` from Meta ads, platform read from stored evidence (`utm_term` = `{{site_source_name}}`, then `placement`, then `utm_source` ig/instagram), `app/services/ads/platform_split.py` `signup_platform` | count of rows per platform | All stored sign-ups | additive | 0; sign-ups whose platform is not known are in no platform (`signupsPlatformUnknown`) |
| `PlatformAdMetricsOut.costPerSignup` | calculated | platform `spend` (Meta) ÷ platform `websiteSignups` (Kiosk form), `app/services/ads/platform_split.py` `finish` | `round(spend / signups, 2)` INR | Lifetime@sync vs all stored sign-ups | non-additive; ratio of sums, mixed sources | null when no sign-ups |
| `PlatformSplitOut.signupsPlatformUnknown` | count | Meta-ad website sign-ups (tier `campaign_matched` / `fbclid_only`) with no platform evidence, `app/services/ads/platform_split.py` | count of rows | All stored sign-ups | additive | 0 |

### SignupTotalsOut
Route: `GET /api/v1/ads/signups` (`totals`, `app/services/ads/reports/overview.py:66-79`; always over all signups, before filters).

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `SignupTotalsOut.facebookLeadFormLeads` | calculated | Σ `metrics.leads` (insights lead actions) over `LEAD_GENERATION`/`OUTCOME_LEADS` ads, `app/services/ads/reports/overview.py:76` | Σ Meta lead counts | Lifetime@sync | additive | 0 when missing |
| `SignupTotalsOut.totalSignups` | count | `ads_website_signups` rows, `app/services/ads/reports/overview.py:71` | `len(signups)` | Every signup ever fetched | additive | Never null |

### SignupsOut
Route: `GET /api/v1/ads/signups`. All fields in scope are not metrics (see the last section).

### StateLeadsOut
Route: `GET /api/v1/ads/performance` (`leadsOutsideDelivery`, `app/services/ads/reports/performance.py:423-429, 581-583`).

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `StateLeadsOut.leads` | count | `ads_leads` rows of Lead Form ads with spend > 0, bucketed by the state of the first 3 digits of `submitted_pincode` (`state_for_pincode`), only for states with no Meta region row, `app/services/ads/reports/performance.py:424-426,582` | count of rows | All leads ever stored | additive | Never null; leads without a valid pincode go to "No pincode given" |

### StateOut
Route: `GET /api/v1/ads/performance` (`states`, Lead Form only; `app/services/ads/reports/performance.py:464-470, 565-580`). Spend, impressions and clicks come from the stored `region` breakdown; leads come from NADIA lead rows mapped to a state by pincode prefix.

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `StateOut.costPerLead` | calculated | region `spend` (Meta) ÷ `leads` (NADIA rows whose pincode maps to a state with the same name), `app/services/ads/reports/performance.py:576` | `round(spend / leads, 2)` INR; Meta region names vs prefix-derived state names, approximate by design (`:33-36`) | Lifetime@sync vs all stored leads | non-additive; ratio of sums, mixed sources | null when leads = 0 |
| `StateOut.ctr` | calculated | Σ region `clicks` ÷ Σ region `impressions`, `app/services/ads/reports/performance.py:574` | `round(100 × clicks / impressions, 2)` % (all clicks, unlike the link CTR of GroupOut/DeliveryRowOut) | Lifetime@sync | non-additive; ratio of sums | null when impressions = 0 |
| `StateOut.impressions` | calculated | Σ region breakdown `impressions`, `app/services/ads/reports/performance.py:469` | Σ over Lead Form ads | Lifetime@sync | additive | 0 when absent |
| `StateOut.leads` | count | `ads_leads` rows bucketed by pincode-prefix state, `app/services/ads/reports/performance.py:426,575` | count of rows | All leads ever stored | additive | 0 when no lead maps to that state |
| `StateOut.spend` | calculated | Σ region breakdown `spend`, `app/services/ads/reports/performance.py:468,572` | `round(Σ, 2)` INR | Lifetime@sync | additive | 0 when absent |

### SummaryOut
Route: `GET /api/v1/ads/performance` (`channels.leadForm`, `channels.website`; `_summarize` per channel, `app/services/ads/reports/performance.py:334-354, 531`). The input also lists `/api/v1/facebook/pages/{page_id}/summary` for `SummaryOut.impressions`. That route serves a **different class of the same name** (`app/schemas/facebook.py:100`), so it is not documented here.

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `SummaryOut.costPerQuality` | calculated | channel `spend` ÷ channel `quality`, `app/services/ads/reports/performance.py:350` | `round(spend / quality, 2)` INR | Lifetime@sync vs all stored leads/signups | non-additive; ratio of sums | null when quality = 0 |
| `SummaryOut.costPerResult` | calculated | channel `spend` ÷ channel `results`, `app/services/ads/reports/performance.py:347` | `round(spend / results, 2)` INR | as above | non-additive; ratio of sums | null when results = 0 |
| `SummaryOut.ctr` | calculated | Σ `link_clicks` ÷ Σ `impressions`, `app/services/ads/reports/performance.py:345` | `round(100 × link_clicks / impressions, 2)` % (link CTR) | Lifetime@sync | non-additive; ratio of sums | null when impressions = 0 |
| `SummaryOut.impressions` | calculated | Σ PerfRow `impressions`, `app/services/ads/reports/performance.py:336` | Σ | Lifetime@sync | additive | 0 when missing |
| `SummaryOut.landingPageViews` | calculated | Σ PerfRow `landing_page_views`, `app/services/ads/reports/performance.py:351` | Σ | Lifetime@sync | additive | 0 when missing |
| `SummaryOut.linkClicks` | calculated | Σ PerfRow `link_clicks`, `app/services/ads/reports/performance.py:337,344` | Σ | Lifetime@sync | additive | 0 when missing |
| `SummaryOut.qualityRate` | calculated | channel `quality` ÷ channel `results`, `app/services/ads/reports/performance.py:349` | `round(100 × quality / results, 1)` %; Lead Form mixes sources | as above | non-additive; ratio of sums | null when results = 0 |
| `SummaryOut.results` | calculated | Σ PerfRow `results`, `app/services/ads/reports/performance.py:338` | Σ (Lead Form: Meta lead actions; Website: matched signups) | Lifetime@sync / all signups | additive within a channel | 0 when none |
| `SummaryOut.spend` | calculated | Σ PerfRow `spend`, `app/services/ads/reports/performance.py:335` | `round(Σ, 2)` INR | Lifetime@sync | additive | Never null |

### VerdictEntryOut
Route: `GET /api/v1/ads/performance` (`verdicts[].winner` / `worst`). Each entry is either a GroupOut (setup dimension) or a DeliveryRowOut (delivery dimension), chosen by `_pick_winner` or by lowest `cost_per_result` (`app/services/ads/reports/performance.py:283-295, 605-629`). The values are copied unchanged.

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `VerdictEntryOut.costPerQuality` | calculated | GroupOut `cost_per_quality`, `app/services/ads/reports/performance.py:350,617` | spend ÷ quality, 2 dp INR | Lifetime@sync | non-additive | null for delivery entries (field absent) or quality = 0 |
| `VerdictEntryOut.costPerResult` | calculated | GroupOut/DeliveryRowOut `cost_per_result`, `app/services/ads/reports/performance.py:322,347` | spend ÷ results, 2 dp INR | Lifetime@sync | non-additive | null when results = 0 (entries without it are not eligible to win) |
| `VerdictEntryOut.ctr` | calculated | GroupOut/DeliveryRowOut `ctr` (link CTR), `app/services/ads/reports/performance.py:320,345` | 100 × link_clicks ÷ impressions, 2 dp | Lifetime@sync | non-additive | null when impressions = 0 |
| `VerdictEntryOut.qualityRate` | calculated | GroupOut `quality_rate`, `app/services/ads/reports/performance.py:349` | 100 × quality ÷ results, 1 dp | Lifetime@sync | non-additive | null for delivery entries or results = 0 |
| `VerdictEntryOut.results` | calculated | GroupOut/DeliveryRowOut `results`, `app/services/ads/reports/performance.py:315,338` | Σ results (setup: leads/signups; delivery: lead or landing_page_view actions) | Lifetime@sync | additive | Never null |
| `VerdictEntryOut.shareOfSpend` | calculated | DeliveryRowOut `share_of_spend`, `app/services/ads/reports/performance.py:326` | 100 × spend ÷ table spend, 1 dp | Lifetime@sync | non-additive | null for setup-group entries |
| `VerdictEntryOut.spend` | calculated | GroupOut/DeliveryRowOut `spend`, `app/services/ads/reports/performance.py:318,335` | Σ insights spend, 2 dp INR | Lifetime@sync | additive | Never null |

### WebsiteStateOut
Route: `GET /api/v1/ads/performance` (`websiteStates`, Website-channel ads; `app/services/ads/reports/performance.py:586-590`).

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `WebsiteStateOut.ctr` | calculated | Σ region `clicks` ÷ Σ region `impressions`, `app/services/ads/reports/performance.py:588` | `round(100 × clicks / impressions, 2)` % (all clicks) | Lifetime@sync | non-additive; ratio of sums | null when impressions = 0 |
| `WebsiteStateOut.impressions` | calculated | Σ region breakdown `impressions`, `app/services/ads/reports/performance.py:469,587` | Σ over Website ads | Lifetime@sync | additive | 0 when absent |
| `WebsiteStateOut.spend` | calculated | Σ region breakdown `spend`, `app/services/ads/reports/performance.py:468,587` | `round(Σ, 2)` INR | Lifetime@sync | additive | 0 when absent |

### RangeMetricsOut (ADS-DATA-1)
Routes: `GET /api/v1/ads/data`, `GET /api/v1/ads/data/{level}/{id}` (`app/api/routes/ads_data.py`; `hierarchy.range_metrics`). One account, campaign, ad set or ad, summed over the stored days in `since`..`until`. The whole object is null when no day of the range is stored for it (missing, not zero); `AdsDataAccountOut.coverage` says whether the stored days cover the range.

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `RangeMetricsOut.impressions` | actual | `ads_insights_daily` (`app/services/ads/hierarchy.py` `sync_insights`: `act_<id>/insights`, `level`, `time_increment=1`, `time_range`) `impressions` | Σ of the stored days | Daily rows in the requested range (account time zone dates as Meta returns them) | additive | Never null |
| `RangeMetricsOut.clicks` | actual | `ads_insights_daily` (`app/services/ads/hierarchy.py` `sync_insights`: `act_<id>/insights`, `level`, `time_increment=1`, `time_range`) `clicks` (all clicks) | Σ of the stored days | Daily rows in the requested range (account time zone dates as Meta returns them) | additive | Never null |
| `RangeMetricsOut.linkClicks` | actual | `ads_insights_daily` (`app/services/ads/hierarchy.py` `sync_insights`: `act_<id>/insights`, `level`, `time_increment=1`, `time_range`) `inline_link_clicks` | Σ of the stored days | Daily rows in the requested range (account time zone dates as Meta returns them) | additive | Never null |
| `RangeMetricsOut.leads` | actual | `ads_insights_daily` (`app/services/ads/hierarchy.py` `sync_insights`: `act_<id>/insights`, `level`, `time_increment=1`, `time_range`) `actions`: the first present of `lead`, `onsite_conversion.lead_grouped`, `offsite_conversion.fb_pixel_lead` (`leads_of`), never their sum | Σ of the stored days | Daily rows in the requested range (account time zone dates as Meta returns them) | additive | Never null. Meta's insights count, not stored lead submissions |
| `RangeMetricsOut.spend` | actual | `ads_insights_daily` (`app/services/ads/hierarchy.py` `sync_insights`: `act_<id>/insights`, `level`, `time_increment=1`, `time_range`) `spend`, Numeric(14,2) | Σ of the stored days, in the account's currency (`AdsDataAccountOut.currency`) | Daily rows in the requested range (account time zone dates as Meta returns them) | additive | Never null |
| `RangeMetricsOut.ctr` | calculated | clicks ÷ impressions (`hierarchy.derived`) | `round(100 × clicks / impressions, 2)` % | Daily rows in the requested range (account time zone dates as Meta returns them) | non-additive; ratio of sums | null when impressions = 0 |
| `RangeMetricsOut.cpc` | calculated | spend ÷ clicks (`hierarchy.derived`) | `round(spend / clicks, 2)` | Daily rows in the requested range (account time zone dates as Meta returns them) | non-additive; ratio of sums | null when clicks = 0 |
| `RangeMetricsOut.cpm` | calculated | spend ÷ impressions × 1000 (`hierarchy.derived`) | `round(1000 × spend / impressions, 2)` | Daily rows in the requested range (account time zone dates as Meta returns them) | non-additive; ratio of sums | null when impressions = 0 |
| `RangeMetricsOut.cpl` | calculated | spend ÷ leads (`hierarchy.derived`) | `round(spend / leads, 2)` | Daily rows in the requested range (account time zone dates as Meta returns them) | non-additive; ratio of sums | null when leads = 0 |
| `RangeMetricsOut.reach` | actual | `ads_insights_daily` (`app/services/ads/hierarchy.py` `sync_insights`: `act_<id>/insights`, `level`, `time_increment=1`, `time_range`) `reach` | the day's value (one-day range only) | One day | non-additive: unique people; never summed over days | null for a range longer than one day (`reachStatus` = `not_additive`) or when Meta sent no reach (`unavailable`) |

### AdsPeriodTotalsOut (Batch 13, M-9)
Route: `GET /api/v1/ads/data/totals?since=&until=` (`app/services/ads/hierarchy.py` `period_totals`). The Ads dashboard's
"Ads in a date range" block. Each `groups[]` entry is one currency: `metrics` is a `RangeMetricsOut` summed over the
account-level daily rows of that currency's ad accounts (additive fields only; ratios from the sums; amounts in different
currencies are never added). **Period:** `since`..`until` inclusive, Meta calendar days in each ad account's own timezone
(`dayBasis`); no range given → the last 30 complete days ending yesterday in the workspace timezone (`defaultRange`,
`timezone`). **Reach** only for one account and one day (`reported`), otherwise `not_additive` (null). `coverage` is the
weakest of the group's accounts (`full` / `partial` / `none`); `metrics` null = no stored day in the range (not zero);
`complete` is true only when every group is `full` and every account's sync is `complete` (not stale/partial/failed).

### LiveAudienceOut (Batch 14, P1-2)
Route: `GET /api/v1/audience/live?days=` (`app/services/audience_live.py` `live_audience`). The live workspace's Audience
screen. One entry per connected Instagram account (disconnected ones are left out); accounts are never added together,
because one person can follow several accounts. `days` is 7, 28, 30 or 90 UTC days ending today. `syncedAt` is the latest
successful sync of any listed account. Demographics are not synced (`demographics.status = not_synced`, with a reason), so
no age, gender or location breakdown is shown in a live workspace.

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `LiveAudienceAccountOut.followersCount` | actual | `instagram_connections.followers_count` (profile read at each sync, `profileFetchedAt`) | as stored | Point in time (last sync) | per account; never added across accounts | Never synced, or Instagram did not return it |
| `LiveAudienceAccountOut.followsCount` | actual | `instagram_connections.follows_count` (profile read at each sync) | as stored | Point in time (last sync) | per account | Never synced, or Instagram did not return it |
| `LiveAudienceAccountOut.followerSeries` | actual | `instagram_account_insights` `followers_count` snapshots (`app/services/audience_live.py` `live_audience` via `instagram/queries.account_history`) | the last stored follower count of each UTC day | `days` days ending today (UTC) | per account; not additive across days | A point's value is null when no sync stored a count that day (a gap, never filled) |
| `LiveAudienceAccountOut.followerChange` | calculated | `followerSeries` | last observed day's count − first observed day's count in the period (`fromDate`, `toDate`) | `days` days ending today (UTC) | per account | `status = unavailable` with a reason when fewer than two days have a stored count; never 0 by default |

### LiveReportOut (Batch 14, P1-2; P2-3 AC-a)
Route: `GET /api/v1/reports/live?days=` and `GET /api/v1/reports/live.csv?days=` (`app/services/reports_live.py`). The live
workspace's on-demand performance report, computed by the server when requested; it has no figures of its own.
`organic` and `leads` are `dashboard_live.metrics` for the same `days` (`OrganicSourceKpisOut`, `DashboardLeadsOut`
above: complete days in the workspace timezone ending yesterday). `ads.groups` are `hierarchy.period_totals` over the
same `dateFrom`..`dateTo` (`AdsPeriodGroupOut` / `RangeMetricsOut` above: per currency, each ad account's own day, reach
never summed). `status` is `ready` when at least one source has synced data, else `no_data` (the screen shows no
figures). The CSV has one row per figure with its `status`; a missing value is an empty cell, never 0, and text cells that
start with `=`, `+`, `-` or `@` are prefixed with `'`.

### AdsDataDayOut (ADS-DATA-1)
Route: `GET /api/v1/ads/data/{level}/{id}` (`days`, `hierarchy.daily_series`). One stored day.

| Field | Status | Source | Calculation | Period | Aggregation | Null means |
|---|---|---|---|---|---|---|
| `AdsDataDayOut.impressions` | actual | `ads_insights_daily` (`app/services/ads/hierarchy.py` `sync_insights`: `act_<id>/insights`, `level`, `time_increment=1`, `time_range`) `impressions` | the stored day | One day | additive | Never null |
| `AdsDataDayOut.clicks` | actual | `ads_insights_daily` (`app/services/ads/hierarchy.py` `sync_insights`: `act_<id>/insights`, `level`, `time_increment=1`, `time_range`) `clicks` (all clicks) | the stored day | One day | additive | Never null |
| `AdsDataDayOut.linkClicks` | actual | `ads_insights_daily` (`app/services/ads/hierarchy.py` `sync_insights`: `act_<id>/insights`, `level`, `time_increment=1`, `time_range`) `inline_link_clicks` | the stored day | One day | additive | Never null |
| `AdsDataDayOut.leads` | actual | `ads_insights_daily` (`app/services/ads/hierarchy.py` `sync_insights`: `act_<id>/insights`, `level`, `time_increment=1`, `time_range`) `actions`: the first present of `lead`, `onsite_conversion.lead_grouped`, `offsite_conversion.fb_pixel_lead` (`leads_of`), never their sum | the stored day | One day | additive | Never null. Meta's insights count, not stored lead submissions |
| `AdsDataDayOut.spend` | actual | `ads_insights_daily` (`app/services/ads/hierarchy.py` `sync_insights`: `act_<id>/insights`, `level`, `time_increment=1`, `time_range`) `spend`, Numeric(14,2) | the stored day, in the account's currency (`AdsDataAccountOut.currency`) | One day | additive | Never null |
| `AdsDataDayOut.ctr` | calculated | clicks ÷ impressions (`hierarchy.derived`) | `round(100 × clicks / impressions, 2)` % | One day | non-additive; ratio of sums | null when impressions = 0 |
| `AdsDataDayOut.cpc` | calculated | spend ÷ clicks (`hierarchy.derived`) | `round(spend / clicks, 2)` | One day | non-additive; ratio of sums | null when clicks = 0 |
| `AdsDataDayOut.cpm` | calculated | spend ÷ impressions × 1000 (`hierarchy.derived`) | `round(1000 × spend / impressions, 2)` | One day | non-additive; ratio of sums | null when impressions = 0 |
| `AdsDataDayOut.cpl` | calculated | spend ÷ leads (`hierarchy.derived`) | `round(spend / leads, 2)` | One day | non-additive; ratio of sums | null when leads = 0 |
| `AdsDataDayOut.reach` | actual | `ads_insights_daily` (`app/services/ads/hierarchy.py` `sync_insights`: `act_<id>/insights`, `level`, `time_increment=1`, `time_range`) `reach` | as reported | One day | non-additive (unique people) | null when Meta sent no reach |

### AdAccountBalanceOut (outstanding balance)
Route: `GET /api/v1/ads/studio/account-balance` (Ads dashboard, "Outstanding balance" card). One read-only Graph call when
the card is loaded, nothing stored: `GET /act_<id>?fields=account_status,disable_reason,currency,spend_cap,amount_spent,name,balance,is_prepay_account`
(`MetaStudioClient.account_health(billing=True)`, `app/services/ads/balance.py`), for the workspace's selected ad account.
**Units are assumed:** Meta's ad-account reference gives `balance` ("Bill amount due for this Ad Account") and
`amount_spent` as numeric strings without a unit; NADIA divides them by 100 as minor units (paise), like `spend_cap` in
the same table. Not live verified. A demonstration workspace never calls Meta and gets fixed sample figures
(`sample: true`, `source: "sample"`). When Meta cannot be read (no credential, no ad account, a failed read) every amount
is null with `available: false` and a `reason`, never 0.

None of this schema's field names match the naming rule of `test_metrics_doc.py` (`amountSpent` says "spent", not
"spend"), so its amounts are documented here rather than as table rows (a row for a field the rule does not see fails
the test as stale). Every amount is in `currency`, 2 decimals, for one ad account at `asOf`, never added across currencies:

- `amountSpent` — **actual** (sample in a demonstration workspace): ad account `amount_spent ÷ 100` (minor units
  assumed), account lifetime. Null: Meta not read, or the field was missing.
- `outstandingBalance` — **actual** (sample in a demonstration workspace): ad account `balance ÷ 100` (minor units
  assumed), 2 decimals, before GST, at `asOf`. Null: Meta not read, or `balance` missing (`reason: "balance_missing"`).
- `gstPercent` — **setting**: `ADS_GST_PERCENT` (default 18; Indian GST on Meta ads is an unverified assumption). Null
  when the account's currency is not INR (or unavailable).
- `gstAmount` — **estimate**: `outstandingBalance × gstPercent ÷ 100`, rounded half-up to the paisa. Meta's reference
  does not say whether `balance` includes tax; the card labels it "Estimate: check your Meta invoice". Null when not INR
  or the balance is null.
- `outstandingWithGst` — **estimate**: `outstandingBalance + gstAmount`. Null when `gstAmount` is null.

### Not metrics (ads)

| Field | Why it is not a metric |
|---|---|
| `AdDetailOut.firstImpressionDate` | A date: insights `date_start` of the `date_preset=maximum` row when impressions > 0 (`app/services/ads/meta/all_ads.py:613`), stored in `ads_meta_ads.first_impression_date`. |
| `AdDetailOut.firstImpressionHour` | A time of day: the first hour with impressions, from the `hourly_stats_aggregated_by_advertiser_time_zone` breakdown on that date (`app/services/ads/meta/all_ads.py:499-507`). |
| `AdRowOut.firstImpressionDate` | The same date as on AdDetailOut (`app/services/ads/queries.py:155`). |
| `AdRowOut.firstImpressionHour` | The same hour as on AdDetailOut (`app/services/ads/queries.py:155`). |
| `AdsStatusOut.canSeeLeads` | A permission flag: `ctx.can("ads:leads")` (`app/services/ads/queries.py:54`). |
| `AdsStatusOut.signupsConfigured` | A configuration flag: signup admin credentials set and the workspace owns the Ads credentials (`app/services/ads/queries.py:43`). |
| `AwardsOut.bestCtr` | A selected PerfRowOut record (highest Meta `ctr` among rows with ≥ 5,000 impressions, `app/services/ads/reports/performance.py:527`); its metrics are documented under PerfRowOut. |
| `AwardsOut.mostResults` | A selected PerfRowOut record (most `results`, `app/services/ads/reports/performance.py:525`); its metrics are documented under PerfRowOut. |
| `InterestSearchOut.results` | P1-10: interests/behaviours from Meta's targeting search (id, name, path; `audienceLower`/`audienceUpper` are Meta's size bounds for a behaviour, shown as-is and never summed or stored). Search rows, not measurements. |
| `DraftGuardrailsOut.maxDailySpend` | A budget setting: the draft's `daily_budget` copied into `guardrails` (`app/services/ads/studio/service.py:260`, `app/api/routes/ads_studio.py:197`). |
| `MetaPreviewOut.previews` | A list of Meta ad-preview links ("Preview on Meta": placement, format and a sandboxed iframe `src` from `generatepreviews`, `app/services/ads/studio/meta_preview.py`), not a count of views. |
| `ExperimentsOut.signupsConfigured` | A configuration flag (`signups_configured(settings)`, `app/api/routes/ads_reports.py:30-33` `_flags`). |
| `OverviewOut.signupsConfigured` | A configuration flag (`_flags`, `app/api/routes/ads_reports.py:30-33`). |
| `PerformanceOut.minResults` | A threshold constant `MIN_RESULTS_FOR_COST_AWARD` = 10 (`app/services/ads/reports/performance.py:28,657`). |
| `PerformanceOut.signupsConfigured` | A configuration flag (`_flags`, `app/api/routes/ads_reports.py:30-33`). |
| `SignupsOut.signups` | A list of signup records (identity, verdict and UTM fields), not a number (`app/api/routes/ads_reports.py:88`, `_signup_out`). |
| `AdsDataListOut.total` | A row count for paging: how many campaigns / ad sets / ads match the level and parent (`app/api/routes/ads_data.py`). |
| `RangeMetricsOut.reachStatus` | A label: `reported` (one-day range), `not_additive` (longer range; unique people cannot be summed) or `unavailable` (`hierarchy.range_metrics`). |
| `SignupsOut.signupsConfigured` | A configuration flag (`_flags`, `app/api/routes/ads_reports.py:30-33`). |
| `SignupsOut.totals` | A container object; its numbers are documented under SignupTotalsOut. |
| `StudioOptionsOut.spendingPolicy` | A setting: the workspace's `ads_spending_policy.max_daily_budget` with note and metadata (`app/services/ads/eligibility.py:107-114`). |
| `ThresholdsOut.minImpressionsForCtrAward` | A threshold constant `MIN_IMPRESSIONS_FOR_CTR_AWARD` = 5000 (`app/services/ads/reports/performance.py:30`). |
| `ThresholdsOut.minResultsForCostAward` | A threshold constant `MIN_RESULTS_FOR_COST_AWARD` = 10 (`app/services/ads/reports/performance.py:28`). |

### Not metrics (messaging and webhooks)

| Field | Why it is not a metric |
|---|---|
| `ConversationPageOut.total` | A pagination count: conversations matching the filters (`app/api/routes/messaging.py:97`). |
| `ConversationPageOut.unreadTotal` | An inbox badge count: the sum of `conversations.unread_count` in the workspace (`app/api/routes/messaging.py:98`). |
| `ImportAccountOut.messagesSaved` | An operational counter of the old-chat import: messages newly stored for one account in one import run (`app/services/messaging/history.py`). |
| `ImportCountsOut.messagesSaved` | An operational counter of the old-chat import: messages newly stored across all accounts in one import run (`app/services/messaging/history.py`). |
| `WebhookEventOut.attempts` | An operational counter: processing attempts for one webhook event (`meta_webhook_events.attempts`, `app/models/webhooks.py:52`). |
| `WebhookEventPageOut.retentionDays` | A configuration value: `META_WEBHOOK_RETENTION_DAYS` (`app/api/routes/webhooks.py:170`). |
| `WebhookEventPageOut.total` | A pagination count: webhook events matching the filters (`app/api/routes/webhooks.py:161`). |

## 5. Known accuracy issues in existing metrics (found in Unit 10, not yet fixed)

Found by reading the code while writing this document (Unit 10 adds no metric with these problems and changes none of
these routes). Paths are under `backend/`. Each is tracked as **METRICS-1** in the implementation tracker; the fix
belongs to the unit that owns the screen (dashboard and campaign metrics: Unit 11 / P1-2, P1-14, P2-6; ads: P1-14 /
P1-15). Until fixed, these numbers must not be presented as more precise than described here.

**Dashboard, Facebook Page and organic routes**

- **M-1 Instagram `views` shown as `impressions`.** `app/services/unified.py:178,191` returns the Instagram account
  metric `views` as `impressions` and adds it to ad impressions (`:298,305`). Facebook Page "impressions" are
  `page_media_view` first (`app/services/facebook/sync.py:46`).
- **M-2 Reach summed although it is a unique count**: across Instagram accounts (`unified.py:190`), across 30 daily
  Page values (`unified.py:257`, `app/services/facebook/queries.py:95`), across ad campaigns (`unified.py:209`), across
  placements (`app/services/ads/platform_split.py:43`), and organic + paid (disclosed only in `notes`,
  `unified.py:311-312`).
- **M-3 Engagement rates on summed reach and mixed windows**: `queries.py:96`; the dashboard's combined rate mixes the
  Instagram 28-day and Page 30-day windows (`unified.py:267-270,306`).
- **M-4 A missing source silently gives a partial total**: `_add` drops nulls (`unified.py:162-164`); accounts without
  synced insights are skipped (`unified.py:184-188`).
- **M-5 Missing values become 0**: dashboard ad spend / reach / impressions (`unified.py:200-204`,
  `platform_split.py:24-28`); Facebook `followersDelta` (`queries.py:90`); `qualifiedLeadsDelta`
  (`app/services/core.py:608`); audience age / state numbers (`core.py:746-747`); `/comments` `totalComments` is 0 in a
  live workspace (`app/services/engagement.py:108-113`; the live Comments screen uses `/comments/synced` instead).
- **M-6 Facebook post shares: 0 appears as unavailable.** Graph usually omits `shares` when there are none and
  `apply_post` writes it only when present (`sync.py:128-130`). Affects `FacebookPostOut.shares` and
  `SyncedContentMetricsOut.shares`.
- **M-7 Fallback metrics change a column's meaning, unmarked**: `engaged_users` ← `post_clicks_unique`
  (`sync.py:53`); reach ← `*_impressions_unique` (`sync.py:45,51`); Page followers ← `page_fans`, and today's daily row
  is overwritten from `followers_count` (`sync.py:42,260-261`).
- **M-8 Ad spend labelled INR without a currency check** (`unified.py:211,288-290`).
- **M-9 Mixed periods on the dashboard**: Instagram 28 days, Page 30 days by the server's local date
  (`unified.py:253`), ads lifetime (`app/services/ads/meta/all_ads.py:490`); the Facebook summary uses the UTC date
  (`queries.py:78`).
- **M-10 Dashboard leads**: include seeded leads in a demo workspace, and every NADIA lead counts as Instagram
  (`unified.py:281`).
- **M-11 `LeadPipelineSummaryOut.qualifiedLeads` is the "leads" KPI value** (sample data; `core.py:603,608`).
- **M-12 `CommentListOut.totalComments` ignores the list filters** (sample period total, `engagement.py:110`).
- **M-13 Daily reach dated one day apart between endpoints**: `range_end` (`app/services/instagram/queries.py:105`) vs
  `range_start` (`queries.py:173`).
- **M-14 Stale values look current**: Facebook post insights refresh only for the newest 25 posts up to 90 days old
  (`sync.py:55,324`); Instagram like / comment counts only for the newest 50 media plus a backfill batch
  (`app/services/instagram/sync.py:178-213`; the Unit 10 screens show each value's `capturedAt`); `SummaryOut.followers`
  is the last-sync snapshot (`queries.py:87`).
- **M-15 `AccountOverviewOut.totalContent` covers all time** while the other KPIs cover the reporting period (sample
  data; `core.py:152`).

**Advertising routes**

- **M-16 Reach summed across campaigns**: `AdsSummaryOut.reach` (`app/services/ads/queries.py:72`) and the reports
  overview (`app/services/ads/reports/overview.py:22`).
- **M-17 Ad Studio leads double-counted**: `InsightMetricsOut.leads` sums `lead` and `onsite_conversion.lead_grouped`
  (`app/services/ads/studio/meta.py:216-222`); the sync takes the max (`all_ads.py:222-240`).
- **M-18 Missing or failed ad insights become 0 or empty**: `all_ads.py:596-599,640-645`, again in
  `queries.py:132` and `app/services/ads/reports/performance.py:62-83`; `PerfRowOut.ctr` is 0 instead of null.
- **M-19 Ad Studio returns zeros when Meta returns no row** (`studio/meta.py:214-215,224-228`).
- **M-20 "Ad" metrics are campaign-level**, labelled with the campaign's first ad (`all_ads.py:490,578`).
- **M-21 Quality rate mixes NADIA lead rows with Meta's lead count** and can exceed 100%
  (`performance.py:418-420,494`, `app/services/ads/reports/experiments.py:160`).
- **M-22 Cross-source ratios and totals**: `PlatformAdMetricsOut.cpl` (`platform_split.py:55`),
  `StateOut.costPerLead` (`performance.py:576`), `OverviewOut.overallTotal` (`overview.py:62`).
- **M-23 Blended cost per lead**: spend of all ads divided by lead-form leads (`queries.py:80-81`).
- **M-24 Two CTR definitions under one name**: all-clicks (`performance.py:485,527,574,588`, `platform_split.py:54`)
  vs link-click (`performance.py:320,345`).
- **M-25 Two CPC definitions**: spend ÷ link clicks (`performance.py:487`) vs Meta's `cpc` (`all_ads.py:643`).
- **M-26 Pincode spend is an estimate** (even split across targeted pincodes, `performance.py:431,437,595`); fields
  are prefixed `est` and documented as `estimate`.
- **M-27 Studio budget guardrail compares Meta's default window with a daily cap**
  (`app/services/ads/studio/optimizer.py:20`, `studio/meta.py:207`).
- **M-28 Placements other than Facebook, Messenger, Audience Network and Instagram are dropped from the platform split**
  (`platform_split.py:20,37-39`).
- **M-29 Ads Meta no longer returns keep their last numbers in totals** (`app/services/ads/sync.py:330-346`).

### 5.1 Remediation register (METRICS-1)

Severity: **High** = a live workspace can show a wrong number as fact (or a spending guardrail can be wrong);
**Medium** = a real number whose definition is ambiguous, mixed or stale without saying so; **Low** = sample-only data,
or an estimate already labelled as one. Screens are the live screens that read the route today ("sample only" = the
screen shows seeded data and is not shown in live workspaces). Owners follow the implementation plan: **Unit 11** =
dashboard metric accuracy and the remaining real-data dashboard (P1-2 dashboard slice, P2-6 date ranges); **Unit 12** =
remaining sample-only screens (Audience, reports, insights; P2-16); **Ads sync unit** = P1-14 / P1-15
(`feat/ads-sync-complete`); **Ad Studio unit** = the Ad Studio read path, with P1-15.

| ID | Severity | Affected screens | Planned fix | Owner |
|---|---|---|---|---|
| M-1 | High | Dashboard (KPIs, platform cards), Facebook Page | Label Instagram `views` and Facebook media views as views; stop adding them to ad impressions; show impressions only where Meta reports impressions | Unit 11 · **Unit 11: fixed on the live dashboard** (§2a: views per source, never added to impressions); **Batch 9: Facebook Page screen fixed** (§4 `SummaryOut` / `FacebookSummaryMetricsOut`); **Batch 13: Ads dashboard** gets one explicit range (`AdsPeriodTotalsOut`, ad-account days, per currency, coverage); the lifetime Ads tiles stay lifetime |
| M-2 | High | Dashboard, Facebook Page, Ads dashboard, Ads reports, platform split | Never sum unique counts: show reach per source and per period, or ask Meta for the period's deduplicated reach; label any organic + paid combination as two numbers | Unit 11 (organic, dashboard) · Ads sync unit (ads) · **Unit 11: fixed on the live dashboard** (no summed reach); **Batch 9: Facebook Page screen fixed** (§4 `SummaryOut` / `FacebookSummaryMetricsOut`); ads open · **Batch 12: ads summary, platform split and Ads reports totals no longer add reach** (see M-16); period reach from Meta still open |
| M-3 | High | Dashboard, Facebook Page | Compute each rate within one source and one window; drop the cross-platform combined rate until windows match | Unit 11 · **Unit 11: fixed on the live dashboard** (rate within one source and window); **Batch 9: Facebook Page screen fixed** (§4 `SummaryOut` / `FacebookSummaryMetricsOut`) |
| M-4 | High | Dashboard | Return totals with a `partial` status and the list of missing sources; the UI says which account is missing instead of showing a smaller total | Unit 11 · **Unit 11: fixed** (`partial` + `missing` on the live dashboard) |
| M-5 | High | Dashboard, Facebook Page, Leads (KPI deltas), Audience (sample only), legacy Comments total (sample only) | Missing → `null` with status `unavailable`, never 0; deltas null when the previous period is missing | Unit 11 (dashboard, Facebook, leads) · Unit 12 (Audience) · **Unit 11: fixed on the live dashboard** (unavailable, never 0); **Batch 9: Facebook Page screen fixed** (§4 `SummaryOut` / `FacebookSummaryMetricsOut`); lead KPI deltas open; Audience Unit 12 |
| M-6 | Medium | Facebook Page posts, Content (Unit 10) | Verify against a live Page whether an omitted `shares` means 0; if Meta confirms, store 0 as reported when the post object was returned without `shares` | Unit 11 (needs one live-verified fixture) |
| M-7 | Medium | Facebook Page, Content (Unit 10 labels the column "Views / impressions (Facebook)" with an explanatory note) | Store which Graph metric answered (`source_metric`), show a "fallback" marker, stop overwriting today's follower row from `followers_count` | Unit 11 (may need a migration; justify in the proposal) |
| M-8 | Medium | Dashboard, Ads dashboard | Read each ad account's `currency`; label per currency and refuse to add different currencies | Unit 11 (dashboard) · Ads sync unit · **Unit 11: fixed on the live dashboard** (sync stores `account_currency`; grouped per currency); Ads screens open |
| M-9 | High | Dashboard, Facebook Page | One explicit date range (P2-6) applied to every source, one timezone rule (the workspace timezone), period shown on every KPI | Unit 11 · **Unit 11: fixed on the live dashboard** (one period, workspace timezone, stated in the response); **Batch 9: Facebook Page screen fixed** (§4 `SummaryOut` / `FacebookSummaryMetricsOut`) |
| M-10 | Medium | Dashboard (leads KPI) | Attribute each lead to its real platform (lead source / form platform); keep demo leads demo-only | Unit 11 · **Unit 11: fixed** (ad leads by form platform, Instagram leads separate, people de-duplicated, samples never counted live) |
| M-11 | Low | Leads pipeline summary (sample only) | Retire with the sample screen; the live leads KPI (Unit 9, X-3) already has its own definition | Unit 12 |
| M-12 | Low | Comments total (sample only) | Retire; live Comments use `/comments/synced` totals, which follow the filters | Unit 12 |
| M-13 | Medium | Instagram insights trend, Dashboard trend | One date convention (the day the value covers) on both endpoints, with a test | Unit 11 · **Unit 11: dashboard Growth fixed** (the day each value covers, workspace timezone) · **Batch 9: Facebook Page daily series uses the same convention** (one point per period day); Instagram insights trend open |
| M-14 | Medium | Facebook Page, Content (shows each value's `capturedAt`), Dashboard | Show "as of" on every stored value; widen or schedule the refresh window; mark values older than the refresh policy as stale | Unit 11 (display) · sync tuning with P1-15 · **Unit 11: dashboard display fixed** (`capturedAt` + `stale`); refresh tuning open (P1-15) |
| M-15 | Low | Account overview (sample only) | Retire with the sample screen | Unit 12 |
| M-16 | High | Ads dashboard, Ads reports overview | Ask Meta for account-level reach for the period (no summing across campaigns); otherwise show reach per campaign only | Ads sync unit · **Batch 12: summing removed** (`GET /ads/summary` `reach` is the single ad's figure or null with `reachStatus` `not_additive`; the platform split and the Ads reports totals no longer add reach); reading account-level reach for the period from Meta is **still open** (needs a live read) |
| M-17 | High | Ad Studio (draft performance) | Count one lead action type (the same rule as the sync: the larger of the two, not their sum), with a test | Ad Studio unit · **Wave 0: fixed** (`lead_actions.lead_count()` shared by Studio and the sync; parity test) |
| M-18 | High | Ads dashboard, Ads reports | Missing or failed insights → `unavailable` with the failure reason; CTR null when impressions are missing | Ads sync unit · Unit 11 (prerequisite): the sync now records `insights_status`; the dashboard excludes failed ads; **Batch 13: fixed on the Ads summary, ad list/detail and Performance report** (null numbers, excluded from totals, `insightsMissing`; `PerfRowOut.ctr` null without impressions). Overview and Experiments still read the placeholder zeros |
| M-19 | High | Ad Studio | No insight row from Meta → `unavailable`, not zeros | Ad Studio unit · **Wave 0: fixed** (`metricsStatus: unavailable`, metrics null, no advice) |
| M-20 | Medium | Ads dashboard (ad list) | Label rows as campaign-level, or fetch ad-level insights | Ads sync unit |
| M-21 | Medium | Ads reports (quality rate) | Use the same source for numerator and denominator; never show above 100% | Ads sync unit |
| M-22 | Medium | Ads dashboard platform split, Ads reports | Compute ratios only within one source; show cross-source totals as separate numbers | Ads sync unit |
| M-23 | Medium | Ads dashboard (cost per lead) | Divide only the spend of lead-generation ads by their leads; label the blended figure if kept | Ads sync unit · **Unit 11: fixed on the dashboard** (`costPerAdLead`); Ads dashboard open |
| M-24 | Medium | Ads reports, Ads dashboard | Two named metrics: CTR (all clicks) and link CTR; one definition per column | Ads sync unit |
| M-25 | Medium | Ads reports | Two named metrics: CPC (all clicks, Meta's `cpc`) and cost per link click | Ads sync unit |
| M-26 | Low | Ads reports (pincode table) | Keep the `est` prefix and show an "Estimate" label in the UI | Ads sync unit |
| M-27 | High | Ad Studio (budget guardrail) | Request insights for the same window as the cap (today, in the ad account's timezone) before comparing; test that a lifetime total can never pass a daily check | Ad Studio unit (first item; spending safety) · **Wave 0: fixed** (`date_preset=today`, row dates checked against the account's local day; unknown → `budget_unavailable`; totals labelled lifetime) |
| M-28 | Medium | Ads dashboard platform split | Add an "Other placements" bucket so the split adds up to the account total | Ads sync unit |
| M-29 | Medium | Ads dashboard totals | Exclude ads Meta no longer returns from current totals, or mark them "not returned since <date>" | Ads sync unit |

Priority order (High first, then by how many live screens are affected): M-9, M-2, M-4, M-5, M-1, M-3 (Unit 11);
M-27, M-17, M-19 (Ad Studio); M-16, M-18 (ads); then the Medium items with their owning units; Low items close when the
sample screens are retired.

### Batch 18: linked campaign paid insights

`GET /api/v1/analytics/campaigns` includes `campaigns[].paidInsights` only for live NADIA campaigns linked to a Meta campaign. Values come from stored `ads_insights_daily` rows (`level='campaign'`) for the requested date range; this route does not call Meta. `source` is `meta_ads_api`, `syncedAt` is the newest source-row sync time, and coverage reports distinct stored days against the requested calendar-day count. Spend is grouped by the synced ad-account currency; unknown currency is null. Missing linked rows produce `status='unavailable'` with null figures. Incomplete coverage produces `partial`, with only stored figures shown. A reported zero remains zero. Daily reach is exposed only for a single day and is never summed over a range (`reachStatus='not_additive'` otherwise). Live Meta verification remains open.

The AI Insights campaign analytics table presents all five stored paid metrics: spend, impressions, clicks, link clicks and leads. Each currency is displayed separately. The date-coverage cell shows reported days / expected days and the response status per currency; its source tooltip includes Meta provenance and latest sync time. The campaign panel does not convert currencies or infer missing values. Its organic reach column is separate from paid reach; range paid reach remains unavailable because daily reach is not additive.
