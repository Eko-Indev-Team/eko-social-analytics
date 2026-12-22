# V1 security review evidence — development self-review

**Status:** code-assisted self-review; not an independent security assessment. No staging or production systems, live Meta credentials, or customer data were accessed.

## Controls inspected

| Area | Evidence inspected | Result / limit |
|---|---|---|
| Workspace isolation and IDOR | `WorkspaceOwned` models and scoped query patterns; `test_isolation.py`, `test_live_data_isolation.py`, `test_ai.py`, `test_instagram_unified.py` | Existing tests cover cross-workspace reads/writes and asset ownership. This review did not constitute an independent route-by-route penetration test. |
| RBAC and read-only/demo | `test_rbac.py`, `test_integration_read_only.py`, `test_demo_provider_mutations.py`, `test_demo_provider_policy.py` | Automated refusal tests exist for protected actions and provider writes. Full regression is pending final branch CI. |
| Webhook authenticity and replay | `app/services/webhooks/security.py`, `webhooks/intake.py`, `models/webhooks.py`, `test_meta_webhooks.py`, `test_messaging.py` | Raw-body signature checks, app-specific secrets, replay/idempotency records and workspace routing are implemented in code. Live callback identity/X-11 checks remain unverified. |
| Ads operation journaling | `app/models/ads.py` (`AdsOperation`), `app/services/ads/operations.py`, `test_ads_safety.py` | Durable pre-send journal, scoped idempotency and unresolved-outcome handling are covered by tests. No real Meta mutation was performed. |
| Reports and formula injection | `app/services/live_report_delivery.py`, `test_live_report_exports.py`, `test_report_email_attachments.py` | Export tests cover formula-prefix neutralization and attachment records are derived from digest-checked immutable report figures. Real SMTP delivery is unverified. |
| Credential and log exposure | `docs/SECURITY.md`, `test_hardening.py`, `test_ai.py`, `test_instagram_publishing.py` | Secret-free responses/logging have targeted tests. Key custody, rotation and operator access remain deployment responsibilities. |
| Uploads / SSRF | `app/services/ads/importer.py`, `app/services/instagram/publishing.py`, related publishing tests | Existing image import and public-HTTPS upload URL checks were inspected. This review did not establish a comprehensive independent SSRF assessment; keep uploads and outbound fetches in the external security review scope. |
| Dependencies | `npm audit --audit-level=moderate` after the Vite/Vitest upgrade | Reported 0 vulnerabilities locally. Python dependency audit and all final CI security jobs must be confirmed on the final PR head. |

## Confirmed change

NPM-1: upgraded the frontend development tooling to Vite 6.4.6 and Vitest 4.1.12. Frontend suite (55 files, 508 tests), typecheck, production build, API build and localization extraction passed locally. The tooling audit reported 0 vulnerabilities. These are development results, not staging evidence.

## Final release-readiness review (2026-12-22)

The review was performed against source and existing targeted tests; it is still a developer self-review. Relevant automated evidence includes `test_live_data_isolation.py` (workspace-scoped list/aggregate and background-job cases), `test_rbac.py`, `test_sync_jobs.py` (duplicate enqueue, worker-loss recovery and heartbeat readiness), `test_meta_webhooks.py` (signature rejection, replay and routing), `test_ads_safety.py` (write journal/idempotency and ambiguous outcomes), and report-export/attachment tests. PR #50 CI run `50980301862` passed all five jobs (backend/lint/migrations, dependency+secret scan, Docker/Compose, E2E, frontend). It validates the parent commit, not the uncommitted change below.

**Confirmed URL validation defect and local fix:** Instagram publishing accepted private IP literal media URLs (including RFC1918 and IPv6 ULA/loopback) and URLs containing userinfo, despite requiring a public HTTPS address. `publishing._check_url` now rejects non-global IP literals, userinfo, and local/internal host suffixes. Regression cases were added in `test_instagram_publishing.py`. Local pytest collection is blocked because the Python environment lacks `celery`; the exact-head backend run passed in PR #51 CI `51022651812`.

**Dependency audit closure for this checkpoint:** Updated dev-only `jsdom` from 25.0.1 to 29.1.1. On Node 20.20.2 it installs and the full frontend suite (55 files, 508 tests), typecheck and production build pass. `npm audit --audit-level=moderate` reports 0 vulnerabilities; the lockfile contains parse5 8.1.1. Exact-head PR #51 CI run `51022651812` passed all five jobs on commit `adea6f4`, including 1,900 backend tests (2 skipped). This local Python environment still lacks `celery`; backend verification was completed in the established CI workflow.

**Residual security limits:** DNS resolution and provider-side redirects are outside this application check because Meta fetches the supplied URL; the app does not fetch it. Independent review, deployed proxy/database-policy verification, live X-11 identity checks, key custody/rotation, real alert delivery, and staging recovery remain open. No independent assessment is claimed.

## Residual findings and release gates

- Assign an independent security reviewer and record dated findings and sign-off before release.
- Verify X-11 signed callback app identity on authorized staging for each configured Meta app.
- Verify tenant isolation under the deployed database policies and worker/scheduler configuration on staging.
- Complete authorized backup/restore rehearsal and verify alert delivery and rollback procedures.
- Resolve legal retention/AI/messaging decisions, Meta App Review, Business Verification, and least-privilege admin grants.
- No claim is made here that Meta, SMTP, staging, production, or external security controls were live-verified.
