# Final release readiness execution — 2026-12-22

## Checkpoint and verification boundary

- Local branch: `feat/final-release-readiness`; initial release-readiness commit `f0b34f2`, dependency/evidence commit `adea6f4084e3dcec0d13c4be3d9f99e5d4452dcd`.
- Draft PR #51 is stacked on `feat/v1-release-closure` (PR #50). CI run `51022651812` passed all five jobs on head `adea6f4`: backend (1,900 passed, 2 skipped), dependency/secret scan, Docker/Compose, E2E and frontend. An evidence-only follow-up commit is being prepared and will receive its own exact-head CI run.
- The current patch hardens Instagram media URL validation. It rejects non-global IP literals, URL userinfo, and local/internal host suffixes; regression cases are in `backend/tests/test_instagram_publishing.py`.
- Python compilation passed. Local targeted pytest collection is blocked because local Python lacks `celery` (`ModuleNotFoundError` in `backend/app/worker/queue.py`); no Python dependencies were installed. The exact-head backend test passed in CI run `51022651812`.
- Updated the development-only `jsdom` dependency to 29.1.1, whose dependency range selects patched `parse5` 8.x. `npm install` and `npm audit --audit-level=moderate` reported zero vulnerabilities. Node 20.20.2 satisfies the package engine.
- `frontend/npm test`: 55 files, 508 tests passed after the update. `npm run typecheck` completed without errors. `npm run build` completed with the existing warning that some generated language/chart chunks exceed 500 kB.
- The feature branch was pushed only to `eko`; PR #51 is draft. No staging/production access, live provider operation, deployment or merge occurred.

## Security and operational evidence

See `V1_SECURITY_REVIEW.md` for the structured self-review and precise residual risks. It is not an independent review. See `OPERATIONS.md` for the 2026-12-22 disposable synthetic PostgreSQL backup/restore and migration rehearsal, plus API/worker/beat readiness evidence. Docker Desktop initially denied sandbox access; elevated inspection confirmed six containers carried `nadia.test=final-release-readiness`, and only those containers/anonymous volumes, the empty `nadia-final-readiness-net-20261222` network, and `nadia-final-readiness-api:20261222` image were removed. No unrelated container was removed.

Existing mocked tests cover workspace-scoped routes/background jobs, RBAC, signed webhook intake/replay, sync-job deduplication and worker-loss recovery, ads operation idempotency, and readiness heartbeats. PR #50's backend CI passed these on the parent. They are not fresh results for the local URL validation patch; the next stacked PR's backend CI is the planned exact-head run.

## P0/P1 status and live verification procedure

Use `GAP_INVENTORY.md`, `RELEASE_READINESS.md`, `BATCH19_RELEASE_EVIDENCE.md`, `METRICS.md`, and `META_LIVE_VERIFICATION_CHECKLIST.md` as the requirement-level records. Code/mock evidence does not close live gates. P1-3 remains blocked on exact pinned v26 metric/breakdown/permission confirmation and the Story post-expiry versus AC-P1-3c pre-expiry conflict. P1-11 remains deferred until the pinned v26 audience list/terms contract is established; D-6 forbids customer-list or personal-data uploads and membership mutation. P1-21b remains deferred until D-7 scope and exact v26 video/Reels transfer, resume, scheduling and error contracts are confirmed.

Authorized staging procedure, when separately approved:

1. The staging operator confirms a disposable Meta test app/user, test Page/Instagram account and test ad account; the release owner records app IDs privately. Keep production secrets and customer data out of staging evidence.
2. Deploy only to the authorized staging environment with `NADIA_INTEGRATION_MODE=read_only` and gated writes disabled. Run the staging instance's `scripts.release_config_check`; capture commit, schema head, UTC time and sanitized output.
3. With least-privilege test-user grants, execute each item in `META_LIVE_VERIFICATION_CHECKLIST.md` against test assets. Compare returned values for identical reporting dates/timezone to the provider. P0 write/reconciliation checks require explicit per-operation spend authorization; otherwise keep them read-only.
4. For X-11, separately connect a test identity through each configured Facebook and Instagram app flow. Record a UTC start time, send Meta Dashboard deauthorization and data-deletion test requests, then in the staging API container run `python -m scripts.signed_callback_report --since <UTC-ISO-time> --provider facebook` and repeat with `--provider instagram`. A report result is evidence only when paired with the actual Dashboard request and the expected app identity; preserve sanitized output and the private test-user reference. Do not record raw user IDs or callback secrets in Git. Unmatched callbacks require investigation and are not a pass.
5. Verify `/health`, `/ready`, worker/beat heartbeat, alert delivery, backup/restore and rollback using staging-only resources. Record operator, UTC time, commit, migration head, test asset reference, expected/actual result and evidence location for each case. Any failed or missing item remains open.

## Integration order and migration sequence

Do not merge as part of this execution. The current PR stack must be reviewed base-to-tip: #46, then #47, #48, #49, #50, then any future final-readiness PR based on #50. Verify each PR base/head and CI after the preceding PR is integrated; do not rebase or rewrite an existing stack without owner direction. The latest verified application migration head is `b8d2f4a6c0e1`; no migration is part of this local patch. In an approved staging release, first take and verify a backup, then apply the reviewed stack's migrations once with `alembic upgrade head`, verify `alembic current`, run readiness and acceptance checks, and retain the backup/rollback decision. Do not run downgrade in staging as routine rollback; follow the documented operation-journal safeguards and use restore only under the authorized recovery procedure.

## Go/no-go

**No-go for production release.** This execution's changes need exact-head backend CI. Still required: independent security assessment, authorized staging verification (including P0 and X-11), Meta App Review/Advanced Access, Business verification/admin grants, legal D-1/D-2 decisions, monitoring/alert and rollback evidence, and written release approval. No live or independent evidence is claimed.
