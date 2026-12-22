# NADIA release readiness (Batch 11, 19 December 2026)

**Verdict: not ready for a production launch.** CI passing is not readiness evidence. The blockers are listed in
§8. This document prepares a release. It does not authorise one: the release needs written approval through Eko's
release process (plan §13 gate 10).

Scope: branch stack `feat/meta-webhook-integration` … `feat/release-readiness` (PRs #17–#41) against `main` at
`7078634` (3 December 2026). Nothing has been merged or deployed. No live Meta, Google or production system was used
in preparing this document.

## 1. How a release happens (from the repository, not assumed)

- `.github/workflows/deploy.yml` deploys **automatically on every push to `main`**, but only when both repository
  variables `PRODUCTION_DEPLOY_ENABLED` and `SERVER_SIDE_BUILD_ENABLED` are `'true'`. It then sends the commit's source
  archive to the server's Rainbow wrapper (`deploy/server/eko-social-analytics-deploy`), which builds and starts it.
  **Merging into `main` is therefore a production deployment** whenever those variables are on. Their current values
  were not read (no access to repository settings).
- `deploy/app.yml`: served under the public path `/eko-social-analytics/`, with web health `/healthz`, API health
  `/health` and readiness `/ready`. The database and Redis are private. The image tag is the short commit SHA.
- `docker-compose.yml` sets `APP_ENV=production` and builds `DATABASE_URL` / `REDIS_URL` from
  `POSTGRES_*` / `REDIS_PASSWORD`. Production startup refuses unsafe settings (`_production_guards` in
  `app/core/config.py`).

**Deployment configuration validated without deploying (19 Dec 2026, local):**
- `docker compose config -q` on the production `docker-compose.yml` with a synthetic `.env`: valid. The services are
  db, migrate, redis, api, beat, web and worker. Rendered values: `APP_ENV=production`, `COOKIE_SECURE=true`,
  `ENABLE_DOCS=false`, `NADIA_INTEGRATION_MODE=read_only`.
- `nginx -t` on `frontend/deploy/nginx.conf` + `security-headers.conf` in the Dockerfile's base image
  `nginxinc/nginx-unprivileged:1.27-alpine` (with a stand-in host for the `api` upstream): syntax ok.
- `bash -n` on `deploy/backup.sh`, `deploy/restore.sh`, `deploy/server/eko-social-analytics-deploy` and
  `frontend/deploy/15-nadia-real-ip.sh`: ok.
- CI job "Docker images and Compose config" builds both images on every PR.
- Not validated: the server's Rainbow wrapper in place, the outer reverse proxy, TLS certificates, the repository
  deploy variables and secrets (no access, by design).

## 2. Environment and OAuth redirect configuration

- Every setting the API reads (169) is now in `docs/ENVIRONMENT.md`. Batch 11 found that 64 were missing and 5 secrets
  were not marked. `backend/tests/test_environment_docs.py` keeps the reference complete.
- Redirect URIs (indev public base `https://indev.eko.in/eko-social-analytics`, docs/OPERATIONS.md "Meta release and
  app setup"):
  - Facebook: `…/api/v1/integrations/facebook/callback`
  - Instagram: `…/api/v1/integrations/instagram/callback`
  - Google: `…/api/v1/auth/google/callback`, derived from `API_PUBLIC_URL` or `FRONTEND_URL` when `GOOGLE_REDIRECT_URI` is unset.
- The config validators enforce `https://` in production and the exact callback path. They did **not** check that a
  redirect is on the API's own origin. `scripts/release_config_check.py` now reports that.
- **Release configuration check:** on the server, before a release, run
  `docker compose exec api python -m scripts.release_config_check`. It is read-only, prints no values and contacts
  nothing. Exit code 0 means no FAIL; WARN lines need a person. Batch 11 ran it only on `.env.example`, which was
  refused for a placeholder `SECRET_KEY`, and on a synthetic production file (exit 0, 2 WARN:
  `API_PUBLIC_URL` unset, no SMTP). **It has not been run on the indev or production environment.**

## 3. Release manifest: PR stack (all open, none merged)

Merge order is bottom-up. Each PR's base is the one above it; #17 targets `main`.

| PR | Branch | Content |
|---|---|---|
| #17 | feat/meta-webhook-integration | Meta webhooks, Business Integration onboarding, Unified Login (base `main`) |
| #18 | feat/p0-quick-fixes | Unit 1: critical fixes, audit security, AI privacy |
| #19 | feat/live-data-isolation | Unit 2: live data isolation |
| #20 | feat/notifications-core | Unit 3: notifications, member preferences |
| #21 | feat/credential-lifecycle | Unit 4: credential lifecycle, durable Facebook sync |
| #22 | feat/ads-safety-reconciliation | Unit 5: advertising safety, spending eligibility |
| #23 | feat/grant-revocation-live-harness | Unit 6: Meta grant revocation, live-verification harness |
| #24 | feat/playwright-e2e-infrastructure | Playwright E2E |
| #25 | feat/privacy-retention-infra | Unit 8: privacy, deletion, guarded retention |
| #26 | feat/leads-workflow | Unit 9: lead integrity, ad lead workflow |
| #27 | feat/real-data-analytics | Unit 10: metric provenance, real-data content |
| #28 | feat/dashboard-accuracy | Unit 11: dashboard accuracy |
| #29 | feat/integration-read-only-mode | B5: server-enforced read-only mode |
| #30 | feat/lead-form-discovery | ADS-OAUTH-3 |
| #31 | feat/ads-oauth-workspace-status | Batch 1: per-workspace ads status, Pixel |
| #32 | feat/ads-data-hierarchy | Batch 2: ads hierarchy, daily insights |
| #33 | feat/ads-leads-counts | Batch 3: lead counts |
| #34 | feat/wave0-safety | Batch 4: one ad-write policy |
| #35 | feat/organic-complete | Batch 5: organic Facebook and Instagram |
| #36 | feat/ads-studio | Batch 6: Ad Studio |
| #37 | feat/multi-account | Batch 7: several ad accounts |
| #38 | feat/messaging | Batch 8: messaging inbox (off by default) |
| #39 | feat/dashboard-reports | Batch 9: dashboard KPIs, settings, controls |
| #40 | feat/security-quality | Batch 10: test stability, dependencies, OpenAPI, PRIV-1 |
| #41 | feat/release-readiness | Batch 11: this document, ENV-DOC-1, REL-CFG-1 |
| #42 | feat/gap-closure | Batch 12: gap inventory, P1-6 draft controls, M-16, X-11 tooling |
| #43 | feat/ads-accuracy-notifications | Batch 13: P1-6 controls on campaign detail and Ads table, M-18, scheduled-report notifications |
| #44 | feat/live-data-completion | Batch 14: live Audience, Reports and Instagram account screens (P1-2), live report figures (P2-3a) |
| #45 | feat/live-reporting | Batch 15: saved live reports, stored runs, scheduled delivery (P2-3) |
| #46 | feat/reporting-finalization | Batch 16: XLSX export, report e-mail attachments (P2-3c) |
| (Batch 17) | feat/p1-ads-studio | Batch 17: Ad Studio P1 items (P1-8 CBO, P1-13 edits + PAUSED copies, P1-12 previews, P1-10 detailed targeting); P1-11 not begun |

Unrelated open PRs targeting `main`: #6 (deploy wrapper manifest fetch) and #7 (deployment user manual). They need a
separate decision.

## 4. Migrations in this release (20, from `main` head `f1c3d5e7a9b2` to `d5f7a9c1e3b6`; later batches add theirs below)

What happens to data on a schema downgrade, from each migration's `downgrade()`:

| Revision | Name | Downgrade |
|---|---|---|
| a3e9c7b5d1f2 | meta_webhook_events | drops 1 table (event log lost) |
| d9c2f4e7a1b6 | facebook_business_connection | drops 1 table (business connections lost) |
| c4f8a2d6e0b3 | meta_identity_lifecycle | drops 4 columns |
| e7a1c3b5d9f2 | audit_provenance | drops 3 columns |
| f3b8d1a6c2e4 | notifications_core | **moves personal notifications to holding tables**; needs an approved backup first (OPERATIONS.md) |
| a7c3e9d1f5b2 | credential_lifecycle | **refuses while any Ad Studio draft is `unresolved`**; drops sync jobs and credential health |
| b5d2f8a4c6e1 | ads_safety_reconciliation | **refuses while any ad operation is open**; otherwise renames to holding tables |
| c6e301ae482d | grant_revocation | keeps revocation outcomes in holding tables |
| d7a4f2c9e1b3 | privacy_retention | keeps policies, holds and receipt outcomes in holding tables |
| e8b4a1c7d2f6 | ads_lead_workflow | drops 1 column |
| a3c9e5f7b1d4 | lead_form_discovery | drops 1 column |
| b4d2e6f8a1c3 | workspace_pixel | drops 3 columns |
| c6e8a2d4f9b1 | ads_data_hierarchy | drops 3 tables (ad sets, ads, daily insights) |
| d7f9b3e5a2c8 | ads_lead_meta_ad | drops 1 column |
| e8a1c4f7b2d9 | external_ads_control | drops 1 column |
| f2c4a6b8d0e1 | business_ad_accounts | drops 1 table, 1 column |
| a3d5f7b9c1e2 | messaging_inbox | drops 3 tables (conversations and messages lost) |
| b7e2d4f6a8c1 | deletion_receipt_last_checked | drops 1 column |
| c4e6a8b0d2f5 | live_saved_reports | **refuses while any live saved report exists**; otherwise drops `report_runs` and 2 columns |
| d5f7a9c1e3b6 | report_attachments | drops the figures-immutability trigger and 4 columns (attachment choice, run digests, delivery attachment records) |
| e7b9d1f3a5c8 | ads_edit_copy_operations | Batch 17: allows operations `edit` and `copy` in `ck_ads_operations_operation_values`; downgrade refuses while such rows exist |

**Rollback policy:** a schema downgrade loses whatever was written after the release to the tables and columns it
drops. Roll back the **application image** first. Downgrade the schema only when the old release cannot run on the new
schema, and only after a backup. For a full return, restore the pre-release backup (§5).

## 5. Backup, restore and rollback rehearsal (synthetic data, local only)

Run on 19 Dec 2026 in a disposable local PostgreSQL 17 container (`nadia_relcheck_b11`, dropped afterwards):

1. `alembic upgrade f1c3d5e7a9b2` (the schema on `main`). Then 1 synthetic workspace, user and deletion receipt.
2. `deploy/backup.sh`: dump 292 KB, `.sha256` written, `pg_restore --list` readable.
3. `alembic upgrade head`: 18 migrations in 6 s. Synthetic rows intact, with the new columns `NULL`.
4. `alembic downgrade f1c3d5e7a9b2`: 18 downgrades in 4 s, no refusal (no open ad operations or unresolved drafts).
   Rows intact.
5. `deploy/restore.sh <dump>`: checksum OK. Restored into the separate `nadia_restore_check`:
   `alembic_version=f1c3d5e7a9b2`, workspaces=1, users=1. Restoring over the source database without
   `--overwrite-live` was refused.
6. The restored copy upgraded to head (18 migrations), and `alembic check` reported "No new upgrade operations detected".

**Not yet done (gate 7):** the same rehearsal on a production-like copy, which needs production data volume. It needs
an approved backup of the real database and a tested restore by the operator. Batch 11 cannot do this without
production access. Also needed: the encryption keys (`INSTAGRAM_TOKEN_ENCRYPTION_KEY*`) stored separately from the
backups, and off-host backup storage.

## 6. Switches and their release values

| Switch | Default | Release value until approved | Waits for |
|---|---|---|---|
| `NADIA_INTEGRATION_MODE` | `read_only` | `read_only` | Written release approval; live verification (§7) |
| `MESSAGING_ENABLED` | off | off | Legal messaging policy; Meta Advanced Access for messaging |
| `MESSAGING_HUMAN_AGENT_APPROVED` | off | off | Meta Human Agent permission |
| `META_GRANT_REVOCATION_ENABLED` | off | off | Live verification of grant removal |
| `PRIVACY_PURGE_ENABLED` | off | off | Legal retention approval (D-1) |
| `PRIVACY_HOLD_RELEASE_ENABLED` | off | off | Eko decision on hold release (D-1) |
| `AI_PROVIDER` | `none` | `none` | Eko approval of external AI processing (D-2) |
| `AD_STUDIO_IMAGE_PROVIDER` | `none` | `none` | Third-party service approval |
| `META_ADS_ACCESS_TOKEN` | unset | unset | Legacy credential (X-7). Prefer the business connection |
| Repo vars `PRODUCTION_DEPLOY_ENABLED`, `SERVER_SIDE_BUILD_ENABLED` | unknown | unchanged by Batch 11 | Eko release process |

Settings shown in the UI but not yet applied stay visible and disabled with "Saved, but not applied yet." (D-8). They
are not claimed to take effect.

## 7. Meta App Review and live verification

See `docs/META_LIVE_VERIFICATION_CHECKLIST.md`. **No item is live verified.**

## 8. Blockers to a real production launch (plan §13 gates)

| Gate | State | Blocker |
|---|---|---|
| 1. P0 and P1 done or deferred in writing | **No** | P1-3 and P1-11 remain open. P1-5 and P1-24 Pages are implemented with mocked Meta in Batch 18 but still need live verification. Batch 19 exposed stored P1-2 spend, impressions, clicks, link clicks and paid leads with currency/coverage/provenance and honest unavailable states; this closes only that analytics slice. Demographics/Reels/Stories remain open; live AI overview is unavailable unless evidence-backed output exists. P1-12 (no pre-publish Meta preview), P1-21b (video/Reels) and ADS-DATA-1 (P1-14/15) remain open. See `docs/GAP_INVENTORY.md` §2 |
| 2. No seeded data in non-demo workspaces (crawl evidence) | **No evidence** | P2-16 not started. No automated crawl run yet |
| 3. App Review Advanced Access; Business Verification | **No** | External (Meta, Eko) |
| 4. Business admin grants (Pages, ad accounts, Lead Access, Instagram actor) | **No** | External (Eko Business admin) |
| 5. Legal approval: retention (D-1), privacy/terms, messaging, AI (D-2) | **No** | External (Eko legal). P2-15 legal retention text not started |
| 6. Live verification on staging | **No** | §7 checklist. X-11 signed-callback identity not verified; Batch 19 did not access staging |
| 7. Suites green; migration rehearsed on a production-like copy, with backup and tested restore | **Partly** | Batch 19 PR #49 CI run 50871249016 and release-closure PR #50 CI run 50975651705 passed all 5 jobs; latest backend suite 1,900 passed / 2 skipped. Migration apply, model drift and downgrade/upgrade checks passed. No production-like rehearsal, backup or restore test was performed |
| 8. Monitoring reaches Admins | **Not verified** | Worker heartbeat, webhook backlog and sync-failure notifications exist in code. Delivery to Admins (SMTP) is not configured or verified |
| 9. Security review of new routes | **Partly** | RBAC and isolation tests pass; PR #50 CI dependency/secret scan passed. No independent review (evidence matrix: `docs/BATCH19_RELEASE_EVIDENCE.md`). NPM-1 tooling advisories were resolved on `feat/v1-release-closure`: Vite 6.4.6, Vitest 4.1.12; local `npm audit --audit-level=moderate` reported 0 vulnerabilities. |
| 10. Written release approval | **No** | Eko release process |

Other open items carried forward (not blockers by the plan's definition; recorded so they are not lost):
- I18N-2 review of the machine translations; I18N-SRV-1 (~400 server messages still English).
- METRICS-1 ads M-items; ADS-DATA-1.
- P2-1 remainder; P2-2 notification rules; P2-3 remainder (Batches 15–16 built saved live reports, scheduled delivery, XLSX export and bounded e-mail attachments; open: report kinds other than the performance summary, PDF, and the live verification below).
- P2-3 live verification (needs a staging host with real SMTP and synced data; none of it was done in development):
  1. Set `NOTIFICATIONS_EMAIL_ENABLED=true` and SMTP; one member opts in; save a weekly live report with attachments "CSV and Excel" and that member as recipient.
  2. After the next Monday 00:00 (workspace timezone) plus one 15-minute tick, the member receives one e-mail with two files; the run page shows "1 accepted by the mail server (1 with files)".
  3. Open the XLSX in Excel and LibreOffice: the "Report" sheet equals the CSV cell for cell; no cell is a formula; dates are the run's period.
  4. Compare the figures with Meta Business Suite / Ads Manager for the same dates and currency.
  5. Stop SMTP before a tick: the e-mail retries with backoff, ends `failed` after `NOTIFICATIONS_EMAIL_MAX_ATTEMPTS`, and the run page never shows it as accepted.
  6. Check the provider's limits on attachment size against `REPORT_ATTACHMENT_MAX_BYTES` (default 5 MiB) and its spam handling of `.xlsx`.
- P2-6, P2-12, P2-13, P2-15, P2-16; all P3 items.
- T-1, LEADS-2, AGENTS-T-1.
- NPM-1: resolved in development by upgrading Vite 5→6.4.6 and Vitest 2→4.1.12; PR #50 CI run 50975651705 passed frontend tests, typecheck/build and dependency/secret scanning; local audit reported zero vulnerabilities.
- Tenant isolation: covered by the isolation tests and E2E. No separate review yet.

## 9. Recommended release sequence (each step needs its own approval)

1. Eko decides on each open P1 (do or defer, in writing) and on D-1 / D-2. Legal approves privacy, terms, retention
   and messaging text.
2. Start App Review, Business Verification and the Business admin grants (they take weeks; begin first).
3. Review and approve the PR stack. Rebase it onto current `main` and settle #6 and #7.
4. **Staging first.** Deploy the stack to a staging environment (not via `main`) with `NADIA_INTEGRATION_MODE=read_only`
   and every gated switch off. Run `scripts.release_config_check` there.
5. Rehearse backup, `alembic upgrade head` and restore on a copy of production data on staging (§5, gate 7).
6. Live verification on staging with Meta test assets (checklist), recording date and asset for each item.
   No real spend unless an amount is approved.
7. Run the seeded-data crawl (gate 2) and an independent security review of the new routes (gate 9).
8. Written release approval. Take an off-host backup of production. Then merge to `main`. With the deploy variables on,
   this is the deployment, so it must happen inside an agreed release window.
9. After the deploy: check `/ready`, worker and beat. Keep read-only mode. Switch to `live` and turn on each gated switch
   one at a time, each with its own approval and a check.
10. Rollback: previous image first, then schema downgrade (§4) or the backup restore (§5).

## Final readiness execution update — 22 Dec 2026

The detailed current evidence and blockers are in `docs/FINAL_RELEASE_READINESS_EXECUTION.md`. Synthetic PostgreSQL backup/restore and one-step downgrade/upgrade were exercised with demo data only; they do not replace staging or production-like recovery. PR #50 CI is green on its parent. The Instagram URL patch compiles and passed the isolated URL harness; local pytest collection is blocked by missing `celery`, so exact-head backend CI is pending. `jsdom` 29.1.1 resolves the parse5 advisory; frontend 508 tests, typecheck and build pass, and npm audit reports zero vulnerabilities. Release remains no-go pending exact-head verification and all live/external gates.
