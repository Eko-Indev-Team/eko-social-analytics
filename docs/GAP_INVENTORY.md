# NADIA — open P0/P1 requirements and release blockers (Batch 12; refreshed in Batch 17, 20 Dec 2026)

Sources: `NADIA_IMPLEMENTATION_TRACKER.md` (status column), `NADIA_COMPLETE_IMPLEMENTATION_PLAN.md` (acceptance criteria),
`docs/RELEASE_READINESS.md` §8 (gates), `docs/METRICS.md` §5.1 (metric register) and the code on `feat/release-readiness` (`a1e176e`).
Nothing here is marked complete that the tracker does not record as complete, and no deferred item is removed.
Changes from Batch 12 onwards are recorded in the right-hand column; everything else is as found. P2-3 (Batches 15–16) is in §4.
Owner decision (20 Dec 2026, Batch 17 scope): P1-3, P1-5, P1-21b and the Pages half of P1-24 are deferred **from Batch 17 only**; this is not a written release deferral and their gates stay open. MIN_ROAS bidding is deferred until Meta compatibility is verified; D-3, D-6 stand; D-12 stays pending (existing restrictions enforced, fail closed).

**Kind:** **Code** = functionality missing in this repository; **Live** = the code exists (or is not expected to change) and the
acceptance criterion needs live Meta, a Meta approval or Business admin action; **Decision** = waits for an owner or legal decision.

## 1. P0

| Item | Status found | Kind of what remains | Batch 12 onwards |
|---|---|---|---|
| P0-1–P0-3, P0-9 | Done locally (mocked provider); not live verified | Live | — |
| P0-5, P0-6 | Done locally; D-1 retention not set by legal; not activated | Decision + Live | — |
| ADS-DATA-1 | Core done (PR #32, mocked provider); live read-only verification on the production account open | Live (+ METRICS-1 ads items: Code) | M-16 / ads part of M-2 fixed in the API (see §3) |

## 2. P1, in dependency order

| # | Item | Depends on | Status found | What remains | Kind | Batch 12 onwards |
|---|---|---|---|---|---|---|
| 1 | **X-11** signed-callback identity | staging, both Meta apps | Not started; plan: "live check only; no code change unless the result differs" | One Dashboard test request per app, result recorded (AC-X-11) | Live | Read-only check script + procedure added; AC-X-11 still open |
| 2 | **P1-6** live ad controls UI | P0-1–P0-3 | Not started (pause/resume UI from P0-1 only; `PATCH …/business-campaign` had no UI) | Code-complete after Batch 13; only AC-P1-6a against real Meta remains | Live | Draft-detail rename/budget controls + server-side increase confirmation added; **Batch 13: same controls (pause/resume, rename, daily budget, operation status) on campaign detail (by NADIA campaign) and in the Ads table's ad drawer (by Meta ad id, `GET /ads/studio/drafts?metaAdId=`, tenant-filtered)**; ads not published from NADIA say so and get no controls. Live (6a against real Meta) not verified: no live credentials |
| 3 | P1-13 edit live objects, `/copies` | P0-2, P1-6 | **Batch 17: code-complete with mocked Meta (13a/13b/13c), not live verified.** Journalled edits (migration e7b9d1f3a5c8): ad-set targeting, bid amount (bid/cost cap), end time (daily budget only); ad name. Meta deep copy always `status_option=PAUSED`, read back, tracked as a new NADIA draft + campaign linked to the new Meta ids | Creative swap (Meta contract not established: blocker), budget type, optimisation goal, ad move (not offered); `rename_options` not sent; copy reconciliation needs a person (no documented read of copies) | Live | AC-P1-13a/b/c met in tests (`test_ads_studio_edits.py`, `test_ads_studio_copies.py`) |
| 4 | P1-8 lifetime budget, CBO, bid strategies | P0-3, P2-11 | **Batch 17: code-complete with mocked Meta, not live verified.** CBO (`budgetLevel=campaign`: budget + bid strategy on the campaign, cap on the ad set); lifetime guard on the daily-equivalent; confirmation shows total possible spend | MIN_ROAS deferred by the owner until Meta compatibility is verified (not offered) | Live | AC-P1-8a/b/c met in tests (`test_ads_studio_cbo.py`) |
| 5 | P1-12 Meta ad previews | Kind M | **Batch 17: partial.** Published ads: `GET /{ad_id}/previews` (feed/story/reels × FB/IG), only the validated iframe src passed on, sandboxed iframe with no referrer; dry runs get a mock-up labelled "Not a Meta preview"; `META_ADS_PREVIEW_ORIGINS` + web CSP `frame-src https://www.facebook.com` (kept in step by a test) | Pre-publish Meta preview blocked: `generatepreviews` needs an image already uploaded to Meta (a write). CSP frame-src is static in nginx, not templated from the setting. Not live verified | Code + Live | AC-P1-12a/b met in tests (`test_ads_studio_previews.py`) |
| 6 | P1-10 interests / behaviours | Kind M, X-13 | **Batch 17: code-complete with mocked Meta, not live verified.** `GET /ads/studio/interests` relays `/search?type=adinterest` and `adTargetingCategory&class=behaviors`; picks become one `flexible_spec` group by id; `GET /drafts/{id}/estimate` reads `/act_X/delivery_estimate` or says unavailable; special categories keep refusing detailed targeting (fail closed) | Estimate field names (`estimate_mau_*`) are an assumption to verify live; search permission not stated by Meta; no exclusions (no documented format) | Live | AC-P1-10a/b/c met in tests (`test_ads_studio_audience.py`) |
| 7 | P1-11 custom / saved / lookalike audiences | CA terms (Business admin), D-6 | Not started (**Batch 17 M6 not begun**: the audience listing read, terms-acceptance check and lookalike spec were not verified against Meta's docs, so the optional milestone's precondition was not met) | Audience selection (no list upload) | Code + Live + Decision | — |
| 8 | P1-2 real-data screens | P0-4 | Partial: content, post details, comments, dashboard KPIs, growth, best posts; **Batch 14:** Audience (`GET /audience/live`, stored follower snapshots; demographics shown "not synced"), Reports + Report detail (`GET /reports/live`, `/reports/live.csv`, computed by the server), Instagram account (`/accounts/:id` → `/accounts/live/:id`). No route shows `SeededPage` any more | Audience demographics (not synced; P1-3), reel-level metrics, campaign metrics derived from linked ads, AI insights overview (sample content, labelled) | Code + Live | — |
| 9 | P1-3 IG demographics / Reels / Stories | App Review, metric names (AC-P1-3a) | Not started | Metric names must be verified on the pinned Graph version first | Live first, then Code | — |
| 10 | P1-5 mentions and tags | P1-4 | Not started | Migration + webhook + UI | Code + Live | — |
| 11 | P1-21 FB posts | Kind M | Partial: paging, edit | Video upload, Facebook Reels (AC-P1-21b) | Code + Live | — |
| 12 | P1-24 several assets per workspace | Business admin grants | Partial: several ad accounts done | Several Pages / IG accounts per workspace | Code + Live | — |

## 3. Metric accuracy (METRICS-1), High severity only

| M | Found | Kind | Batch 12 |
|---|---|---|---|
| M-16 | `GET /ads/summary` added `reach` over every stored ad; the platform split added reach per placement row | Code (period reach from Meta is Live) | Reach is no longer summed in the ads summary, platform split, Ads reports totals or the unified dashboard: the single figure Meta reported, otherwise `null` (`reachStatus` on the summary). Account-level period reach from Meta: still open (live) |
| M-2 (ads part) | Same summed reach | Code | Same fix |
| M-18 (Ads screens) | Sync records `insights_status`; Performance (Batch 13) and, in Batch 14, Overview, Experiments (dashboard totals) and Signups leave failed reads out and name the ads (`insights_missing`) | Code | Done in code (tests: `test_ads_reports_builders.py::test_failed_insights_are_named_and_never_counted_as_zero`, `ads-pages.test.tsx` M-18) |
| M-9 (ads part) | No date-ranged ad totals on the Ads screens | Code | Not done |

Medium and Low items (M-6, 7, 11, 12, 15, 20–22, 24–26, 28, 29) stay open as recorded in METRICS.md.

## 4. P2 items named in the Batch 12 brief

| Item | Status found | What remains | Kind | Batch 12 |
|---|---|---|---|---|
| P2-3 reports | **Batches 15–16: saved live reports, stored runs, scheduled delivery, XLSX export and e-mail attachments.** Migrations `c4e6a8b0d2f5` (live reports, `report_runs`) and `d5f7a9c1e3b6` (per-report `attachment_format`; `report_runs.figures_sha256` with a trigger that makes stored figures immutable; `notification_deliveries.attachments`/`attachment_note`). `/api/v1/reports/saved-live*`: create, view, change, delete, Generate now, run CSV and XLSX; FE `/reports` "Saved reports" and `/reports/saved/:id` (Download CSV/Excel, attachment choice, e-mail status as recorded). Beat `nadia.reports.live_tick` (15 min) schedules one run per completed week/month (workspace timezone), generates it with Batch 14's calculation and delivers it once through P2-2 `notify()`. Report e-mails attach CSV and/or XLSX rebuilt at each attempt from the run's digest-checked stored figures (identical bytes on retry), within `REPORT_ATTACHMENT_MAX_BYTES`; the attachment record is written only after the SMTP server accepted. **AC-P2-3a met** (`tests/test_live_reports_accuracy.py`, `test_reports_live.py`). **AC-P2-3b met** (`test_live_report_delivery.py`, `test_report_email_attachments.py`). **AC-P2-3c met in code** for sample and live reports (`test_live_report_exports.py`: the XLSX opens with openpyxl and equals the CSV cell for cell, incl. two currencies, partial coverage, unavailable metrics and formula text); opening in Excel/LibreOffice is a live check | **Not built:** report kinds other than the live performance summary (no campaign/content/audience live reports; sample report kinds stay sample); PDF of live reports; per-recipient formats; storing sent files (they are rebuilt from the immutable figures). **Not verified live:** real SMTP delivery and provider attachment limits, opening the XLSX in Excel/LibreOffice, figures against Meta for the same dates (RELEASE_READINESS "P2-3 live verification") | Code; depends on P1-2, P1-14, P2-2 (met for this scope) | **Met in code for the live performance report (3a, 3b, 3c); live verification open.** States: `queued`, `generating`, `ready`, `no_data`, `failed` (3 attempts; stuck 15 min requeued). Demo workspaces cannot create, generate or receive live reports; sample reports never get live states or attachments. E-mail needs `NOTIFICATIONS_EMAIL_ENABLED`, SMTP and the member's opt-in in a live workspace, and the member must still be a recipient at send time; oversized or unverifiable files are left out (link-only e-mail that says so); failures retry with backoff up to `NOTIFICATIONS_EMAIL_MAX_ATTEMPTS`. Delivery is at-least-once (a worker killed after SMTP acceptance can re-send once). No SMTP in development: no e-mail was sent |
| P2-2 notifications | Done; **Batch 13: scheduled-report producer done** (`report_notifications.run`, hourly beat: one notification per report, period and member; tenant-bound per workspace; failed workspace rolled back and retried; no figures, nothing claimed as e-mailed) | Remaining NTF-3 producers | Code | Partial |

## 5. Review and release blockers

| Blocker | Kind | Batch 12 |
|---|---|---|
| Independent tenant-isolation and security review | Process (an independent reviewer) | Code-assisted route scoping review recorded in `docs/ISOLATION_REVIEW.md`; this does not replace the independent review |
| Meta App Review, Business Verification, admin grants, Lead Access | Live / external | — |
| D-1 retention, D-2 external AI, privacy/terms/messaging texts | Decision | — |
| Release gates 1–10 (`RELEASE_READINESS.md` §8) | Mixed | Status unchanged by Batch 12 except where noted above |
