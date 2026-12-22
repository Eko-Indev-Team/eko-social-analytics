# NADIA — open P0/P1 requirements and release blockers (Batch 12, 20 Dec 2026)

Sources: `NADIA_IMPLEMENTATION_TRACKER.md` (status column), `NADIA_COMPLETE_IMPLEMENTATION_PLAN.md` (acceptance criteria),
`docs/RELEASE_READINESS.md` §8 (gates), `docs/METRICS.md` §5.1 (metric register) and the code on `feat/release-readiness` (`a1e176e`).
Nothing here is marked complete that the tracker does not record as complete, and no deferred item is removed.
Batch 12 changes are recorded in the right-hand column; everything else is as found.

**Kind:** **Code** = functionality missing in this repository; **Live** = the code exists (or is not expected to change) and the
acceptance criterion needs live Meta, a Meta approval or Business admin action; **Decision** = waits for an owner or legal decision.

## 1. P0

| Item | Status found | Kind of what remains | Batch 12 |
|---|---|---|---|
| P0-1–P0-3, P0-9 | Done locally (mocked provider); not live verified | Live | — |
| P0-5, P0-6 | Done locally; D-1 retention not set by legal; not activated | Decision + Live | — |
| ADS-DATA-1 | Core done (PR #32, mocked provider); live read-only verification on the production account open | Live (+ METRICS-1 ads items: Code) | M-16 / ads part of M-2 fixed in the API (see §3) |

## 2. P1, in dependency order

| # | Item | Depends on | Status found | What remains | Kind | Batch 12 |
|---|---|---|---|---|---|---|
| 1 | **X-11** signed-callback identity | staging, both Meta apps | Not started; plan: "live check only; no code change unless the result differs" | One Dashboard test request per app, result recorded (AC-X-11) | Live | Read-only check script + procedure added; AC-X-11 still open |
| 2 | **P1-6** live ad controls UI | P0-1–P0-3 | Not started (pause/resume UI from P0-1 only; `PATCH …/business-campaign` had no UI) | Rename and budget controls; budget-increase confirmation; FE tests; campaign-detail and ads-table placement | Code (+ Live for 6a) | Draft-detail rename/budget controls + server-side increase confirmation added; **Batch 13: same controls (pause/resume, rename, daily budget, operation status) on campaign detail (by NADIA campaign) and in the Ads table's ad drawer (by Meta ad id, `GET /ads/studio/drafts?metaAdId=`, tenant-filtered)**; ads not published from NADIA say so and get no controls. Live (6a against real Meta) not verified: no live credentials |
| 3 | P1-13 edit live objects, `/copies` | P0-2, P1-6 | Not started | Ad-set/ad edits, targeting/creative edits, Meta deep copy | Code + Live | — |
| 4 | P1-8 lifetime budget, CBO, bid strategies | P0-3, P2-11 | Partial: lifetime, bid cap, cost cap done | CBO; MIN_ROAS where allowed | Code + Live | — |
| 5 | P1-12 Meta ad previews | Kind M | Not started | `generatepreviews` / `previews`, sandboxed iframe, CSP | Code + Live | — |
| 6 | P1-10 interests / behaviours | Kind M, X-13 | Not started | Targeting search + X-13 restrictions | Code + Live | — |
| 7 | P1-11 custom / saved / lookalike audiences | CA terms (Business admin), D-6 | Not started | Audience selection (no list upload) | Code + Live + Decision | — |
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
| P2-3 reports | **Batch 15: saved live reports with stored runs and scheduled delivery.** Migration `c4e6a8b0d2f5`: `reports.source` (`sample`/`live`), live rows have no sample account and a `period_days`; `report_runs` stores each generation (state, attempts, figures). `/api/v1/reports/saved-live*`: create, view, change, delete, Generate now, run CSV; FE `/reports` "Saved reports" and `/reports/saved/:id`. Beat `nadia.reports.live_tick` (15 min) schedules one run per completed week/month (workspace timezone), generates it with Batch 14's calculation and delivers it once through P2-2 `notify()` (headline figures in the text, link to the run). **AC-P2-3a met** (run figures = `/reports/live` = direct queries; two-currency, inclusive-date and partial-coverage tests in `tests/test_live_reports_accuracy.py`). **AC-P2-3b met** for the in-app notification and the opted-in e-mail (unique run per period, one notification per member and key, `notified_at`, one outbox row; `tests/test_live_report_delivery.py`). AC-P2-3c met for the sample report export (earlier); **live reports export CSV only** | **Not built:** CSV/XLSX **attachment** on the delivery e-mail (the P2-2 sender sends text only; the e-mail links to the run, whose CSV needs sign-in); **XLSX** export of live reports (AC-P2-3c for live); report types other than the performance summary (one live report kind); per-run figures history beyond the latest 20 runs in the UI (all runs are kept) | Code; depends on P1-2, P1-14, P2-2 (all met for this scope) | **Partial (3a, 3b met; 3c live XLSX and attachments open).** States: `queued`, `generating`, `ready` (synced data), `no_data` (nothing synced: no figures, lead counts of NADIA records only), `failed` (after 3 attempts; a run stuck 15 min is requeued). Demo workspaces cannot create, generate or receive live reports; sample reports never get live states. E-mail goes out only with `NOTIFICATIONS_EMAIL_ENABLED`, `SMTP_HOST` set and the member's opt-in, in live workspaces; no SMTP is configured in development, so no e-mail was sent. Downgrade below `c4e6a8b0d2f5` refuses while live reports exist (test) |
| P2-2 notifications | Done; **Batch 13: scheduled-report producer done** (`report_notifications.run`, hourly beat: one notification per report, period and member; tenant-bound per workspace; failed workspace rolled back and retried; no figures, nothing claimed as e-mailed) | Remaining NTF-3 producers | Code | Partial |

## 5. Review and release blockers

| Blocker | Kind | Batch 12 |
|---|---|---|
| Independent tenant-isolation and security review | Process (an independent reviewer) | Code-assisted route scoping review recorded in `docs/ISOLATION_REVIEW.md`; this does not replace the independent review |
| Meta App Review, Business Verification, admin grants, Lead Access | Live / external | — |
| D-1 retention, D-2 external AI, privacy/terms/messaging texts | Decision | — |
| Release gates 1–10 (`RELEASE_READINESS.md` §8) | Mixed | Status unchanged by Batch 12 except where noted above |
