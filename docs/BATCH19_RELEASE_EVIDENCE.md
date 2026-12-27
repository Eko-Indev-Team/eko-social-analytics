# Batch 19 release evidence readiness

## Follow-up on `feat/v1-release-closure`

- NPM-1 tooling is updated to Vite 6.4.6 / Vitest 4.1.12. PR #50 CI run 50975651705 passed frontend, typecheck/build and dependency/secret scanning; local npm audit reported zero vulnerabilities.
- P1-2 review found that completeness could compare a currency slice against campaign IDs from other currencies. Initial CI exposed a compatibility case: a legacy single-account draft has no stored selected account ID. The fix permits this unambiguous one-ID legacy mapping while keeping multi-ID unknown mappings partial. USD/EUR and legacy regressions passed in the full backend suite (1,900 passed, 2 skipped) on PR #50 CI run 50975651705.
- Security self-review notes are in `docs/V1_SECURITY_REVIEW.md`. It is not an independent assessment and adds no live/staging evidence.

This matrix records evidence still required for release. It is a preparation record only: no staging or production access, live Meta operation, callback test, independent review, backup or restore was performed for Batch 19.

| Gate | Accountable owner | Required evidence to close | Current blocker / status |
|---|---|---|---|
| P0 live checks and ADS-DATA-1 | Eko integration owner; authorized staging operator | On authorized staging with Meta test assets: record date, app/flow, test asset reference in private evidence, requested scopes, outcome and comparison with Meta for the same reporting dates. Cover OAuth, read-only insights and P0-1/2/3/9 guarded operations; no spend unless separately approved. | Checklist only. No staging authorization or Meta test assets were used here; live checks remain open. |
| X-11 signed callbacks | Meta app owner and authorized staging operator | On staging, connect a Meta test user separately through each configured app flow, send Dashboard deauthorize and data-deletion test requests, run `scripts.signed_callback_report.py`, and record matching identity results privately for each app. | Not run. Do not register callbacks as verified before both app results are recorded. |
| Independent tenant-isolation review | Eko security owner; reviewer independent of implementation | Dated review of tenant-scoped reads/writes, asset ownership, webhook routing, RBAC, read-only mode, callback handling and cross-workspace tests; record findings, severity, disposition and reviewer sign-off. | Automated tests and code-assisted review are not independent sign-off. Reviewer not assigned. |
| Migration backup / restore rehearsal | Infrastructure owner and database operator | On an authorized staging copy, capture a verified backup, record source/head and backup integrity, apply `alembic upgrade head`, verify schema/data invariants, restore the backup into a separate disposable target, and record successful restore checks. | No production-like copy or restore rehearsal performed. Do not use production. |
| Meta App Review / Advanced Access | Meta app owner; Eko product owner | For each requested permission, provide the approved use case, least-privilege scope, working staging flow and screencast; record submission, review outcome and granted access level. | External App Review and staging evidence are pending. |
| Business verification | Eko Business admin | Record Meta Business verification result and any required Tech Provider/access verification relevant to serving other businesses. | External admin action pending. |
| Business/admin grants | Eko Business admin | Record grants for the Pages, Instagram identities, ad accounts and Lead Access required by the approved staging use cases; confirm assigned tasks and least privilege. | External grants and test assets pending. |

## Batch 19 contract notes

- P1-2: the API response already contains spend, impressions, clicks, link clicks and leads from stored `AdsInsightDaily` rows. Batch 19 adds the currently missing click/link-click/paid-lead presentation and coverage in the analytics table. Values remain separated by account currency; unavailable values remain null; daily reach is not summed over a range. Meta provenance and newest sync time remain in the response.
- AI insights overview: demo output stays in demo mode. Live workspaces do not read the sample overview; they show the existing explicit unavailable state unless there is a verified generated insight with evidence. No sample KPI or generated claim will be relabelled as live data.
- P1-11: deferred. The official docs surfaced during research describe the ad-account `customaudiences` and `customaudiencestos` edges in current v27 references, but the exact v26.0 list fields, permission requirement and terms-status response were not established. Do not implement a guessed edge or acceptance flow. No custom-audience member upload or mutation is permitted under D-6.
- P1-3: no implementation. Exact pinned v26 metric names and breakdowns for demographics, Reel insights and Story retrieval remain unverified. `story_insights` is documented as delivered after expiry (the field table says one hour after expiry), which conflicts with AC-P1-3c pre-expiry capture. AC-P1-3c is unchanged and needs owner resolution.
- P1-21b: no publishing implementation. D-7 keeps standard video and Reels in scope. The v26 Page Reels reference describes `POST /{page_id}/video_reels`, `upload_phase=START|FINISH`, a returned upload URL, and draft/published/scheduled states. Exact video byte-transfer, resume/error behavior, scheduling constraints and all v26 standard-video contract details still need confirmation before coding.

## Verification distinction

Batch 19 code and tests use synthetic records and mocked providers. They do not verify Meta permissions, App Review, Business grants, actual webhook delivery, upload behavior, staging configuration, production isolation or external delivery.

## Batch 19 verification record

- Branch `feat/b19-release-analytics`, final code head `465d0f84dd42546c75a0e19f451a80e08d6cc6c5`; draft PR #49 targets `feat/p1-multi-account-analytics`.
- CI run [50871249016](https://github.com/Eko-Indev-Team/eko-social-analytics/actions/runs/50871249016) passed all five jobs: backend, frontend, dependency/secret scanning, Docker/Compose and E2E. Backend: 1,899 passed, 2 skipped. Migration apply, model drift and downgrade/upgrade round trip passed. The two skips are opt-in live AI evaluation and the single-workspace signup case.
- Frontend full suite: 55 files, 508 passed; TypeScript and production build passed. The targeted AI analytics file passed 9 tests. Local backend pytest could not collect because the active Python environment lacks `celery`; the full backend suite passed in CI.
- No schema change was needed. The campaign analytics rows were already persisted in `AdsInsightDaily`; this milestone adds frontend display and tests only. No production or staging environment was accessed, and all provider tests remain mocked.
- CI first exposed a test-only cross-workspace fixture issue. The fixture now binds the workspace before selecting the campaign and commits both savepoints inside the test's outer transaction; the final full backend suite passed.

## V1 release-closure follow-up

- Draft PR #50 targets `feat/b19-release-analytics`, head `f6bcee98e8ddbddeb237d19902ce7d6d88df76f7`.
- CI run 50975651705 passed all five jobs: backend, frontend, dependency/secret scanning, Docker/Compose and isolated E2E. Backend: 1,900 passed, 2 skipped. Migration clean-install, model drift and downgrade/upgrade round trip passed; no new migration was added.
- These are mocked/synthetic code results only. No live Meta, staging or production verification was performed.
