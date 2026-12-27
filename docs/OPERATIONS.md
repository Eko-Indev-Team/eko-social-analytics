# NADIA operations runbook

This covers the production Compose deployment (`docker-compose.yml`). In the standard flow, GitHub Actions transfers the exact merged source release and invokes the restricted Rainbow wrapper; the server builds local Docker images and deploys them. GHCR is not used for production app images. Direct Compose commands are for operator troubleshooting only. For local development, see the root README.

## Architecture

```
                 HTTPS (TLS terminated by your load balancer / ingress / Caddy / nginx)
                                          │
                               ┌──────────▼──────────┐   published port (127.0.0.1:8080 by default)
                               │ web  (nginx, :8080) │   static React build + /api reverse proxy
                               └──────────┬──────────┘
            private network "eko-social-analytics_private" — nothing below is published
          ┌───────────────┬───────────────┼────────────────┬───────────────┐
   ┌──────▼─────┐  ┌──────▼─────┐  ┌──────▼──────┐  ┌──────▼─────┐  ┌──────▼────┐
   │ api (:8000)│  │ worker     │  │ beat (1×)   │  │ db (PG 17) │  │ redis 7.4 │
   │ uvicorn    │  │ celery     │  │ celery beat │  │ volume     │  │ AOF volume│
   └────────────┘  └────────────┘  └─────────────┘  └────────────┘  └───────────┘
        migrate (one-shot: `alembic upgrade head`) runs before api/worker/beat start
```

| Service | Exposed | Notes |
| --- | --- | --- |
| `web` | yes, `${WEB_BIND:-127.0.0.1}:${WEB_PORT:-8080}` | Same-origin SPA and `/api` proxy. Put TLS in front. |
| `api`, `worker`, `beat` | no | One backend image; non-root (UID 10001), read-only filesystem, `no-new-privileges`. |
| `db`, `redis` | no | Never publish them. Redis requires `REDIS_PASSWORD`. |
| `migrate` | no | Exits after migrating; api, worker and beat wait for it to succeed. |

**Compose project names:**

- The production stack is project **`eko-social-analytics`**, and its containers are named `eko-social-analytics-<service>-1`.
- The development `docker-compose.dev.yml` is project `nadia`.
- They must stay distinct: two projects with the same name and service names replace each other's containers.

## First deployment (staging or production)

```bash
cp .env.example .env       # fill in: passwords, SECRET_KEY, FRONTEND_URL, CORS_ORIGINS …
docker compose build
docker compose up -d
docker compose ps
# first owner account + first workspace (prompts for a password):
docker compose exec api python -m scripts.create_owner --email you@eko.co.in --create-workspace "Eko India"
```

### First-time setup on a server (empty production database)

Deploys only run migrations; they never load data. Demo data must never reach production, so a fresh production
database has **no workspace at all**. Create the first, real, empty workspace together with its Owner account:

```bash
docker compose exec api python -m scripts.create_owner --email you@eko.co.in --create-workspace "Eko India"
```

- The command prompts twice for the Owner's password (hidden). For automation, set `NADIA_OWNER_PASSWORD` in the
  container environment instead; the password is never a command-line argument.
- It creates workspace `ws-eko-india` (change the id with `--workspace <id>`) with `is_demo = false`, plan
  "Standard", time zone Asia/Kolkata and currency INR. The reporting period is the current month, the baseline is the
  previous month, and the sync label is "Never synced". It also creates a Settings row with neutral defaults (AI off,
  digest off, no default Instagram account yet) and the Owner membership.
- The output names the workspace the account was attached to, e.g.
  `Owner ready: you@eko.co.in -> workspace 'Eko India' [ws-eko-india] (created now, empty) …`.
- Everything happens in one transaction: if any step fails (for example a weak password), nothing is written.
- Running it again with the same id does not touch the workspace. It only resets that Owner's password.
- Without `--create-workspace`, a missing workspace is an error that prints the command to run.
- Then sign in at `FRONTEND_URL`, connect Instagram and Facebook in Settings, and invite the team from
  Settings → Workspace & Team. Lists and the dashboard stay empty until the first sync.

**Staging only:** to look around with sample data instead, load the demo dataset with
`docker compose exec api python -m scripts.seed_demo_data` (it creates `ws-eko-india` with `is_demo = true`). Then
link an owner with `docker compose exec api python -m scripts.create_owner --email you@eko.co.in` (no
`--create-workspace`). Never run the seed against production.

**Startup refusals.** The API refuses to start in production if any of these hold:

- `SECRET_KEY` is weak or a placeholder;
- `COOKIE_SECURE` is false;
- `CORS_ORIGINS` contains http or localhost origins;
- `ENABLE_DOCS` is true;
- `FRONTEND_URL` is not https;
- `DATABASE_ECHO` is true;
- `LOG_LEVEL` is DEBUG;
- an integration is half-configured.

## Deploy a new version and roll back

1. **Back up first:** run `deploy/backup.sh`, then copy the dump off the host.
2. **Build, then restart:** `… build` and then `… up -d`. Compose re-runs `migrate`, which applies only new migrations, before restarting api, worker and beat. Workers get a warm shutdown (60 s grace), and an interrupted job is recovered by its lease.
3. **Verify:**
   - `… ps` shows healthy containers;
   - `GET /healthz` on web returns ok;
   - `docker compose … exec api python -c "import urllib.request;print(urllib.request.urlopen('http://127.0.0.1:8000/ready').read())"`
4. **Roll back:**
   - **If the new release added no migration:** redeploy the previous image tags (`BACKEND_IMAGE`, `WEB_IMAGE`).
   - **If it added migrations:** run `docker compose … run --rm api alembic downgrade <previous_revision>` *before* starting the old image, or restore the pre-deploy backup. Every migration in this repository ships a tested downgrade, but downgrades can drop columns added by the newer release.
   - **Notifications (`f3b8d1a6c2e4`, P2-2) need an approved backup before any downgrade past it.** The old schema cannot hold personal notifications, so the downgrade never leaves them in the shared `notifications` table (that would show them to the whole workspace) and never deletes them. It moves personal notifications, member notification preferences and e-mail delivery records into three holding tables that the old release never reads: `notification_rollback_personal`, `notification_rollback_preferences` and `notification_rollback_deliveries`.
     - Upgrading again restores them and drops the holding tables.
     - Rows whose member or workspace was deleted in the meantime are discarded, as `ON DELETE CASCADE` would have done.
     - E-mails that were still queued are closed as `failed` (`rolled_back`) and never sent late.
     - Shared rows in the new `security`/`system` categories become `account`. This is the only lossy change.
     - If the rollback becomes permanent, keep the backup and then drop the three holding tables explicitly: they contain private notification text.
   - **Credential lifecycle (`a7c3e9d1f5b2`, P1-20 / X-5 / SYNC-1).** Additive; existing connections keep their encrypted tokens and need no reconnect. **The downgrade refuses to run while any Ad Studio draft is `unresolved`** (Meta never confirmed a write, so the change may have been applied and the ad may be running): it raises before changing anything. Follow "Rolling back past the credential lifecycle migration" below. Otherwise the downgrade drops `facebook_sync_jobs` (queued Facebook syncs are forgotten; the old release's scheduler queues Page syncs again), `credential_health` (re-checked after the next upgrade) and the credential generation / attempt columns; notification tables and the `f3b8d1a6c2e4` holding tables are untouched.

   - **Advertising safety (`b5d2f8a4c6e1`, Unit 5: P0-1 / P0-2 / P0-3 / ADS-R).** Additive: adds the advertising operation journal (`ads_operations`) and the workspace spending limit (`ads_spending_policies`). The upgrade carries every Unit 4 `unresolved` draft into a `reconciliation_required` operation (evidence copied, the draft unchanged) and every Unit 4 manual resolution into a `manually_resolved` one. **The downgrade refuses to run while any advertising operation is open** (`pending`, `in_progress`, `unknown`, `reconciliation_required`) and changes nothing. Otherwise it renames the two tables to holding tables (`ads_operations_rollback_hold`, `ads_spending_policies_rollback_hold`) instead of dropping them; a later upgrade restores them. Follow "Rolling back past the advertising safety migration" below.

   - **External campaign control (`e8a1c4f7b2d9`, Wave 0 B3).** Additive: `workspaces.external_ads_control` (`off` | `pause_only` | `full`, default `off`, check constraint). After the upgrade NADIA changes no campaign created in Ads Manager until the Owner chooses otherwise in Ad Studio. The downgrade drops the column; the setting is lost (and the older release has no such check).

### Rolling back past the advertising safety migration

**A schema rollback is not an operational rollback.** The release before Unit 5 has none of the Unit 5 safeguards: no operation journal (a timed-out write can be retried by hand and sent twice), no workspace spending limit or aggregate check, no account-health eligibility, no execution-time re-checks, no demo-workspace provider gate for agent ad tools, and its ads agent may use the server credential. Its code also has no single switch that turns advertising writes off. So, **before** deploying the older application version:

1. **Freeze advertising mutations and keep them frozen** until a release with the Unit 5 safeguards is back:
   - Deny, at the reverse proxy, every advertising write of the older release: `POST {API_PREFIX}/ads/studio/drafts/*/publish`, `POST {API_PREFIX}/ads/studio/drafts/*/activate` and `PATCH {API_PREFIX}/ads/studio/drafts/*/business-campaign` (`API_PREFIX` is `/api/v1` by default).
   - Disable the `ads_watchdog` agent (Agents settings, or `PATCH {API_PREFIX}/agents/ads_watchdog` with `enabled: false`) and reject its pending proposals, so no `pause_ad` / `resume_ad` / `change_budget` action can be approved or run.
   - Tell every Owner and Admin that changes to NADIA's ads are made only in Meta Ads Manager while the freeze lasts.
2. Record what is running: the list of NADIA ads with their Meta status and daily budget (Ad Studio, or Meta Ads Manager). Lowering or removing the NADIA spending limit never stops an ad that is already running on Meta; if spend must stop, pause the ads in Ads Manager.
3. Then follow the steps below for the schema. Lift the freeze only after a release with the Unit 5 safeguards is deployed again and `alembic current` shows `b5d2f8a4c6e1` (or later).

`alembic downgrade` below `b5d2f8a4c6e1` stops with `OpenAdOperations` and lists the operations while any is open. No SQL is needed to resolve them:

1. **Stay on the current release** and take a backup (`deploy/backup.sh`).
2. In NADIA, open each listed ad (Ad Studio, the draft named by the operation) and press **Check with Meta**: a read-only lookup (status read-back of the objects NADIA knows, or, for an interrupted publish, the object carrying the operation's reference `[N…]` in its name). It never creates, activates, pauses or resends anything.
3. If Meta's answer does not settle it, an **Owner or Admin** checks Meta Ads Manager and uses **Record what Ads Manager shows**: an outcome, a statement of what they saw and an explicit confirmation. It is audited and always shown as "resolved by a person", never as a Meta confirmation.
4. Retry the downgrade. The journal and the spending limit are kept in the holding tables; if the rollback becomes permanent, drop them only after an approved backup.
5. Downgrading further (below `a7c3e9d1f5b2`) still refuses while any draft is `unresolved` (Unit 4 guard). A draft resolved in step 2 or 3 is no longer `unresolved`.

### Rolling back past the credential lifecycle migration

`alembic downgrade` below `a7c3e9d1f5b2` stops with `UnresolvedAdOperations` and lists the drafts while any Ad Studio draft has status `unresolved`. The older release cannot represent an unknown Meta outcome: it would show it as an ordinary failure or as a finished, activatable draft. NADIA never resends, pauses or activates such a draft by itself, and this procedure doesn't either.

1. **Stay on the current release** and take a backup (`deploy/backup.sh`).
2. List the drafts: `SELECT id, workspace_id, status, meta_ids, result->'unresolved' FROM ads_studio_drafts WHERE status = 'unresolved';`
3. For each draft, **a person checks Meta Ads Manager** (the campaign / ad set / ad named in `meta_ids`, or the ad account's recent objects) and decides what actually exists and whether it is paused or running. If something is running and should not be, pause it in Ads Manager: NADIA makes no Meta call here.
4. Record the verified outcome, keeping the evidence (`result.unresolved` stays; the person's statement is added). `<status>` is `built` (objects exist and are paused), `active` (the ad is running) or `failed` (nothing was created):
   ```sql
   UPDATE ads_studio_drafts
      SET status = '<status>',
          result = result || jsonb_build_object('manual_resolution', jsonb_build_object(
                     'outcome', '<status>', 'verified_in', 'Meta Ads Manager', 'verified_by', '<operator>',
                     'verified_at', now()::text, 'statement', '<what was seen>'))
    WHERE id = '<draft id>' AND status = 'unresolved';
   ```
   This records what a person saw; it is not a confirmation from Meta. From `b5d2f8a4c6e1` on, use the interface instead (see the previous section): this SQL is only for a database already rolled back to `a7c3e9d1f5b2`.
5. Retry the downgrade. A draft resolved as `built` can only be activated by an Owner or Admin who confirms the daily budget, as before: nothing is activated automatically.

## Backups and restore

| Command | Purpose |
| --- | --- |
| `deploy/backup.sh` | `pg_dump` custom format → `backups/nadia-<UTC>.dump` plus `.sha256`, with a table-of-contents check. |
| `deploy/restore.sh FILE` | Restores into **`nadia_restore_check`**, a separate database, and prints verification counts. |
| `deploy/restore.sh FILE --target-db nadia --overwrite-live` | Replaces the live database. Asks you to type its name. Stop api, worker and beat first. |

**Verified locally on 2026-10-11:**

- **Dev database:** backup of the dev database, then a restore into an isolated database. The schema was at head and campaign/content counts matched the source.
- **Prod stack:** backup and restore against the freshly deployed production Compose stack. The schema was at head.

**Not verified:** restores against your real production data, and off-host copies.

**Additional isolated synthetic rehearsal (2026-12-22):** A disposable PostgreSQL 17 container with no published host port was upgraded from an empty database to Alembic head `b8d2f4a6c0e1`. `scripts.seed_demo_data` created 573 synthetic demo rows (1 workspace, 7 campaigns, 10 content items; no Meta connections). A custom-format compressed `pg_dump` archive (SHA-256 `9364dcab8f933c1bb36cf233816c38794b0d7588d2a794fa6a8b8c0bb4e70057`) was restored with `pg_restore --no-owner --no-privileges --exit-on-error` into a separate disposable database. Restore verification found the same migration head and counts (1 workspace, 7 campaigns, 10 content items; 1 demo workspace). On the source database, downgrade one revision from `b8d2f4a6c0e1` to `a6c1e9f3b2d4` and upgrade back to head both completed; campaign/content counts stayed 7/10. The synthetic seed had no mention rows, so downgrade preservation for populated mention records was not exercised. API `/health` and `/ready` passed after startup; isolated worker and beat reached readiness, a due synthetic scheduler task was consumed successfully, and worker/scheduler heartbeat checks reported `ok`. No external providers were configured or called. This used equivalent explicit `pg_dump`/`pg_restore` commands, not the repo shell wrappers (which default to the project Compose database). It is local disposable evidence only, not staging, production-like, off-host or independent recovery evidence.

**Recommendations (not guarantees):**

- Daily logical backups kept 14–30 days, plus a pre-deploy backup.
- Encrypted off-host storage.
- A restore test into a scratch database at least monthly.
- Targets of RPO ≤ 24 h and RTO ≤ 2 h for a single-host deployment. Use managed PostgreSQL with point-in-time recovery for a tighter RPO.
- The dump contains encrypted Instagram tokens. Keep `INSTAGRAM_TOKEN_ENCRYPTION_KEY` (and previous keys) backed up **separately**. Without them, restored connections must be reauthorized; nothing else is lost.

## Client IP behind the outer proxy

The audit trail (P0-7) and login rate limits record the client IP. The chain is: client → Eko's outer reverse proxy /
load balancer (TLS) → `web` (nginx) → `api` (uvicorn). Each hop trusts forwarded headers only from the hop before it:

1. **Outer proxy → `web`.** nginx trusts `X-Forwarded-For` only from the addresses in `TRUSTED_PROXY_CIDRS`
   (`frontend/deploy/15-nadia-real-ip.sh` writes the `realip` directives at start-up). With `real_ip_recursive on`,
   `$remote_addr` becomes the right-most address in the header that is not trusted: the address the outer proxy saw,
   even if the client sent its own `X-Forwarded-For`. Empty = nothing trusted; an invalid entry or `0.0.0.0/0` stops
   the container.
2. **`web` → `api`.** nginx **overwrites** `X-Forwarded-For` with `$remote_addr`; the API (`FORWARDED_ALLOW_IPS="*"`,
   reachable only from `web` on the private network) uses it.

Requirements on the outer proxy: it must add the address it received the connection from to `X-Forwarded-For`
(nginx: `$proxy_add_x_forwarded_for`; most load balancers do this by default). `web` must be reachable only through it:
keep `WEB_BIND=127.0.0.1` when the proxy runs on the same host, or firewall `WEB_PORT` to the proxy's addresses.

Which value to set:

* Proxy on the same host, connecting to the published port: the Docker gateway of the compose network, e.g.
  `docker network inspect eko-social-analytics_private -f '{{(index .IPAM.Config 0).Gateway}}'` (often `172.18.0.1`).
  Only safe with `WEB_BIND=127.0.0.1`, because with Docker's userland proxy every published-port connection appears
  to come from that gateway.
* Separate load balancer: its private address range (e.g. the VPC subnet of the balancer), never a public range.

**Deployment verification (staging, then production; record the result in the tracker).**

1. `docker compose logs web | grep nadia-real-ip` shows the trusted list (or "empty").
2. From a machine with a known public IP, sign in and change a setting. In *Activity → entry → Request* (Owner/Admin),
   the IP is that machine's public IP — not the proxy's, not the Docker gateway.
3. Repeat with a forged header: `curl -H 'X-Forwarded-For: 198.51.100.66' …` (a signed-in write). The recorded IP is
   still the real public IP; `198.51.100.66` appears nowhere.
4. `curl http://<server>:<WEB_PORT>/healthz` from outside the proxy fails (port not reachable directly).

If step 2 shows the proxy or gateway address, `TRUSTED_PROXY_CIDRS` is missing that address. If step 3 records the
forged value, the outer proxy forwards client headers without appending, or a catch-all range is trusted: fix before go-live.

## Health, logs and metrics

| Check | Meaning |
| --- | --- |
| `web` → `GET /healthz` | nginx is up (container healthcheck). |
| `api` → `GET /health` | Process liveness, no database access (container healthcheck). |
| `api` → `GET /ready` | Database reachable (503 otherwise), plus `background.worker` / `background.scheduler`: `ok`, `stale` or `never`. |
| `worker` healthcheck | `celery inspect ping` every 60 s. |
| `GET /api/v1/ops/status` | Owner/Admin. Per-workspace job counts by status (24 h), average duration, last sync per account, AI usage, failures and latency, heartbeats, and any app-wide Meta rate-limit pause. |

**Logs:**

- **Format:** one JSON object per line (`LOG_FORMAT=json`): `ts` (UTC), `level`, `logger`, `message`, `request_id`, and `job_id` in worker task logs.
- **Request IDs:** nginx forwards `$request_id` as `X-Request-ID`. The API echoes it in the response header and logs it, so one ID ties together the browser, nginx and API logs.
- **Redaction:** OAuth codes/states, tokens, `password=`, bearer tokens, API keys and session cookies are masked. Database errors are logged without their message, because PostgreSQL can echo submitted values; only the type, SQLSTATE and stack frames are kept.
- **Collecting logs:** `docker compose … logs -f api worker beat`. Ship them with your log driver of choice.

**Error monitoring:** no external error-monitoring service is integrated. Use log-based alerts, for example on `level=ERROR` or on jobs in `failed` status.

## Worker and scheduler

- **Concurrency and replicas:**
  - `INSTAGRAM_WORKER_CONCURRENCY` sets threads/processes per worker container.
  - Scale workers with `--scale worker=N`; the per-account job guarantees hold across workers.
  - Run exactly **one** `beat`. A second one would only cause redundant ticks, because scheduling is protected by an advisory lock and a unique index.
- **Schedule:** periodic syncs every `INSTAGRAM_SYNC_INTERVAL_MINUTES` (default 360). Maintenance runs every 60 s: lease recovery, re-sending lost or due jobs, and housekeeping of expired sessions, OAuth states and the AI cache.
- **Stuck jobs:** a job cannot stay `running` past its lease (15 min for sync, 10 min for AI). Look at `/api/v1/ops/status` and the job's `errorCategory`.
- **Facebook Page syncs (SYNC-1)** are durable jobs (`facebook_sync_jobs`) like Instagram's: one active job per Page (the per-Page button, Sync all, the hourly scheduler, webhooks and the post-connect sync reuse it), retries with backoff, lease recovery, and a fencing token so a lost worker can never write. A job whose Page was disconnected or re-authorized before it ran ends `cancelled` / `stale` without calling Meta, and results fetched with a credential that changed meanwhile are discarded. A sync holds the Page row lock while it runs (CL-1): a member's disconnect of that Page waits at most 10 s, then answers `409 connection_busy` with nothing changed ("try again in a minute"); reconnects, Meta's signed callbacks and credential checks wait for the sync to end (bounded by the HTTP timeouts and Celery's 30-minute task limit). A disconnect never undoes anything Meta already accepted.
- **Advertising operations (P0-2):** `nadia.ads.operations.maintain` every 2 minutes. An operation still `pending` after its 10-minute lease belonged to a request or worker that died: it becomes `unknown` (never a retry), its draft `unresolved`, and Owners/Admins get one `ads.operation_unresolved` notice. Then due `unknown` operations of live workspaces are reconciled read-only (after 60 s, with backoff 2 / 5 / 15 / 30 / 60 min); "the previous value is still there" counts as evidence only 10 minutes after the attempt; after 5 inconclusive checks the operation becomes `reconciliation_required` for a person. Nothing is ever resent.
- **Credential revalidation (P1-20):** `nadia.credentials.check` every `CREDENTIAL_CHECK_TICK_MINUTES`. Results are in `credential_health` (no tokens) and on each connection in the interface. A confirmed invalid or revoked credential marks the connection for reconnection and notifies Owners/Admins once per credential; an expiring one notifies once per expiry date.

## Secrets and rotation

| Secret | Rotation |
| --- | --- |
| `SECRET_KEY` | Signs CSRF tokens. Rotating it invalidates current CSRF tokens; users just reload the app, and sessions survive. |
| `POSTGRES_PASSWORD` | `ALTER USER … PASSWORD …` in the database, update `.env`, then `up -d`. |
| `REDIS_PASSWORD` | Update the env file and `up -d`. Queued messages are re-sent from PostgreSQL. |
| `INSTAGRAM_TOKEN_ENCRYPTION_KEY` | Set the new key with `INSTAGRAM_TOKEN_KEY_VERSION=n+1` and put the old one in `INSTAGRAM_TOKEN_PREVIOUS_KEYS="n:<old>"`. Tokens are re-encrypted when they are next used or refreshed. Remove the old key only after every account has synced. A lost key means accounts must reconnect. |
| `INSTAGRAM_APP_SECRET` | Rotate in the Meta App Dashboard, update the env file, restart. Existing tokens keep working. |
| `AI_API_KEY` | Rotate at the provider, update, restart. |

Keep `.env` out of git (it is ignored) and readable only by the deploy user. Prefer your platform's secret store if it has one.

## Meta release and app setup

Public base URL for Eko is `https://indev.eko.in/eko-social-analytics`. Append the paths below, including the API prefix where shown.

| Dashboard setting | Kiosk_ad_maker (Facebook) | SocialBoard (Instagram) |
| --- | --- | --- |
| App domain | `indev.eko.in` | `indev.eko.in` |
| Website URL | Public base URL with trailing slash | Public base URL with trailing slash |
| OAuth redirect | `/api/v1/integrations/facebook/callback` | `/api/v1/integrations/instagram/callback` |
| Event webhook | `/api/v1/webhooks/facebook` | `/api/v1/webhooks/instagram` |
| Deauthorize | `/api/v1/integrations/facebook/deauthorize` (register only after the identity check below) | `/api/v1/integrations/instagram/deauthorize` |
| Data deletion | `/api/v1/integrations/facebook/data-deletion` (same condition) | `/api/v1/integrations/instagram/data-deletion` |
| Public legal URLs | `/privacy-policy`, `/terms-of-service`, `/data-deletion` | Same paths |

1. Refresh the installed Rainbow wrapper with the reviewed version in `deploy/server`. The wrapper runs from the host, outside the unpacked source release. Its generated Nginx locations suppress access logging for Meta verification and OAuth callback requests. Confirm effective access and error logs at every edge before sending real verification credentials.
2. Configure each app using [the environment reference](ENVIRONMENT.md). Run the migrations up to the release head (`b7e2d4f6a8c1` as of Batch 11; `alembic heads` is authoritative, see docs/RELEASE_READINESS.md) with the release and confirm API readiness, Redis, worker and beat. Both receivers remain disabled until their verify token and signing secret are set.
3. Verify anonymous direct loads and reloads of the three legal pages. Use the exact redirect paths and the configuration ID for the respective app when its login mode uses a Dashboard configuration.
4. In Facebook Webhooks, configure the Page object. Start with `leadgen` and `feed`, verify Page app installation, and confirm Page and Lead Access with Meta. In Instagram Webhooks, start with `comments`, verify the account subscription and add other fields only when they apply to the selected Instagram use case.
5. Use each Dashboard's test delivery to verify challenge, signature, worker processing and duplicate handling. Confirm API and proxy logs omit verification credentials and OAuth query values. Leave additional fields and external AI processing disabled until their data handling has been reviewed.

Signed Facebook callbacks match only identities NADIA recorded from Meta: the legacy login's app-scoped user ID, or the `user_id` debug_token reports for a Business Integration credential. Before registering the Facebook deauthorize and data-deletion URLs, send one Dashboard test request per flow and confirm its `user_id` matches the stored value; an unmatched request gets a pending receipt, never a guessed deletion. A deletion removes credentials and the identifier linking them to the person; Page, Ads and lead records stay with the workspace until Eko legal confirms the retention policy.

### Facebook Business Integration System User rollout

Create **NADIA - Facebook Business Integration** in **Kiosk_ad_maker**, using **General**, **System-user access token**, **Products: None**, and required **Pages** and **Ad accounts**. Select **ADVERTISE**, **ANALYZE**, and **DRAFT** for the ad account. A Page-only configuration (no ad account, no `ads_read`) is also accepted: posts, comments, insights and Page webhooks work, and Ads stay unavailable until an ad account is authorized. Kiosk Instagram ads run as the Instagram account linked to the selected Page, chosen in Settings and re-checked when a draft is published. Select `ads_management`, `ads_read`, `business_management`, `leads_retrieval`, `pages_manage_ads`, `pages_manage_engagement`, `pages_manage_metadata`, `pages_manage_posts`, `pages_read_engagement`, `pages_read_user_content`, `pages_show_list`, and `read_insights`.

Register `https://indev.eko.in/eko-social-analytics/api/v1/integrations/facebook/callback` and set the same value in `FACEBOOK_REDIRECT_URI`. Configure `FACEBOOK_APP_ID`, `FACEBOOK_APP_SECRET`, `FACEBOOK_CONFIG_ID`, and `FACEBOOK_AUTH_TOKEN_TYPE=system_user`. Preserve the current `INSTAGRAM_TOKEN_ENCRYPTION_KEY` on upgrades. Keep the separate SocialBoard Instagram configuration. With the default `user` strategy, existing Facebook User-token installations retain their current path.

Apply Alembic revision `d9c2f4e7a1b6` after the webhook migration, then start the API, worker and beat on that schema. In Accounts, connect as a workspace admin and select an authorized Page and ad account. The business owner must grant the required Page tasks and Lead Access. Share assets via Meta partner access when supported, then explicitly delegate those assets through login. NADIA supports one active Business Portfolio and one selected Page/ad account pair per workspace. It neither claims nor transfers assets.

On staging, compare discoveries against the actual authorized assets, test a cross-portfolio grant with test assets, and verify missing/revoked permissions fail closed. Use the explicit **Subscribe Page to webhooks** action only after the app callback is configured. Verify Page publishing and comments with test assets, then check paused ad creation, campaign controls, analytics, synchronization, and synthetic lead retrieval. Confirm credential/session details do not reach frontend responses or logs.

NADIA records available token expiry and data-access expiry. Use **Check Facebook authorization** to revalidate or **Reauthorize Facebook business** to replace the encrypted credential through Meta and rediscover assets. A disconnected OAuth record blocks the legacy server-token fallback for its workspace. Meta may revoke an authorization before expiry. Removing the connected app in Meta revokes the external grant. Disconnecting within NADIA clears local tokens and stops future use. Test token rotation and revocation on staging before enabling scheduled operations.

## Read-only integration mode (Wave 0 B5)

`NADIA_INTEGRATION_MODE` defaults to `read_only`, and an unset or unreadable value also means read-only. In this mode NADIA
reads from Meta (syncs, insights, leads, webhooks received) and completes OAuth (the code-for-token exchange), but the server
refuses every change at Meta, for every workspace and every caller (a person, an agent, a worker, a scheduled task or a
direct client call), with `409 integration_read_only`:

- ads: create, activate, pause, resume, budgets and edits, on any Meta ID, including one typed in by hand;
- organic posts, comment replies, hiding and deleting comments, and Instagram messages;
- webhook subscription and unsubscription (connecting never subscribes; disconnecting leaves an existing subscription at Meta as it is);
- provider-side grant revocation (reported as `not_sent`, reason `integration_read_only`).

Local work (drafts, plans, disconnecting inside NADIA) is unaffected; approving or editing an agent action that would change
Meta is refused (it stays proposed). The API and the worker read the value once, at start-up. Signed-in people see a notice
on every page of a live workspace, and `/auth/me` reports `integrationMode`. Switch to `live` only after an explicit release
decision. The mode cannot be changed by any API request; the switch used by the browser tests lives in `backend/e2e`, which
the production image does not contain.

What happens to work that was waiting when the mode changes:

| Item | In read-only mode | After a switch to live |
| --- | --- | --- |
| Instagram post that becomes due | marked `failed`, code `integration_read_only`, shown as "Blocked — Read-only mode"; caption, media and schedule kept | never published by itself; a person with `instagram:publish` schedules it again |
| Instagram post scheduled (while live) for a later time | stays `scheduled` | published at its time, as scheduled; review the list before the switch (query below) |
| New Instagram post | refused (409) | allowed |
| Agent proposal that would change Meta | waits in the inbox even at L2/L3; approving or editing it is refused and nothing is stored | still `proposed`; runs only after a person approves it again |
| Approved agent action executed by the worker | `failed`, reason `integration_read_only` | never retried |
| Ads change | refused (409); nothing is sent, and an operation already journalled ends `rejected` (`not_sent`); open operations keep reconciling with read-only lookups | a refused change is never resent; a person asks again |
| Provider-side grant revocation | `not_sent`, reason `integration_read_only`; the local disconnect completes | never sent by itself; an Owner/Admin can retry it |
| Facebook post scheduled at Meta earlier | Meta publishes it (it is held by Meta, not by NADIA) | — |

### Switching modes (procedure)

The whole stack must run one mode. `api`, `worker` and `beat` share one `env_file` (`x-backend` in `docker-compose.yml`);
`beat` only enqueues tasks, and the API and worker enforce the mode. `docker compose restart` keeps the old environment:
**recreate** the containers.

Read-only → live (only with the release decision recorded):

1. Note who approved the switch and when (change log of the deployment).
2. Lower agent autonomy first, for every agent with a Meta-changing tool: `PATCH /api/v1/agents/{key}` with
   `{"autonomyLevel": 1}` (approval required) or `{"enabled": false}`; raise it again one agent at a time after the switch.
3. Review what could run after the switch (read-only queries; `docker compose exec db psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"`):

   ```sql
   SELECT id, workspace_id, status, scheduled_at FROM instagram_publications WHERE status IN ('scheduled','queued','publishing') ORDER BY scheduled_at;
   SELECT id, workspace_id, agent_key, kind, status FROM agent_actions WHERE status IN ('proposed','approved','modified','executing');
   SELECT workspace_id, key, enabled, autonomy_level FROM agents WHERE enabled AND autonomy_level >= 2;
   SELECT id, workspace_id, operation, state FROM ads_operations WHERE state IN ('pending','in_progress','unknown','reconciliation_required');
   ```

   Cancel any scheduled post nobody wants published (Publishing page, or `POST /api/v1/integrations/instagram/publications/{id}/cancel`).
4. Set `NADIA_INTEGRATION_MODE=live` in the server `.env`, then `docker compose up -d --force-recreate api worker beat`.
5. Check that every process runs the new mode:
   `for s in api worker beat; do docker compose exec -T $s printenv NADIA_INTEGRATION_MODE; done` (all `live`), and
   `/auth/me` returns `"integrationMode": "live"` (the banner disappears).

Live → read-only: set `NADIA_INTEGRATION_MODE=read_only` (or remove the line), recreate the same three containers, and check
as in step 5. Anything that becomes due meanwhile is blocked as described in the table, and nothing blocked runs later by itself.

## Lead-form discovery (ADS-OAUTH-3)

NADIA reads the selected Page's Instant Forms again with `GET /{page-id}/leadgen_forms`, using the Page token. This is a read only and is allowed in read-only mode. Pages are read 50 at a time, up to 2,000 forms. It happens:

- at the start of every ads sync;
- when a lead webhook names a form NADIA does not know (at most once per 10 minutes per workspace);
- from **Accounts → Facebook business → Check for new forms** (Admin and Owner only, at most once a minute; never in a demonstration workspace).

Rules:

- **Forms are never removed.** A form Meta stops listing is shown as "no longer listed" and keeps its leads.
- **Requires** `leads_retrieval`, both on the business connection and on the selected Page.
- **The card shows** the form count, the last check, the last error and the lead counts (stored, not linked to an ad, waiting).
- **Last-error codes:** `permission_missing` (reconnect and grant `leads_retrieval`), `page_token_unavailable` (reconnect the Page), `token_expired`, `meta_error` (temporary; the next sync retries) and `pagination_incomplete` (more than 2,000 forms; what was read is kept).

**Lead webhooks for unknown forms.** The event is not dropped:

1. It waits as `retrying` with result `lead_form_pending_check`, and Meta is not asked for the lead's answers.
2. After `META_WEBHOOK_MAX_RETRIES` it stays as `failed` with the same code, and the card counts it as waiting.
3. When a later check finds the form, exactly those events go back to the queue. The beat's dispatcher sends them within minutes.
4. An event for a Page other than the selected one is still ignored (`page_not_selected`).

**Retention.** Finished events are purged after `META_WEBHOOK_RETENTION_DAYS`.

**To inspect waiting events (read-only):**

```sql
SELECT count(*) FROM meta_webhook_events WHERE field = 'leadgen' AND result_code = 'lead_form_pending_check';
```

## Meta (Instagram) operations

- **Setup and redirect URI:** setup is in `backend/README.md → Instagram integration`. In production the redirect URI is `https://<your-domain>/api/v1/integrations/instagram/callback`. The deauthorize and data-deletion callbacks are under the same prefix.
- **Needs reauthorization:** shown for expired, revoked or permission-removed tokens. The user clicks **Reconnect**; nothing is retried automatically.
- **Rate limits:** jobs back off and honour Meta's usage headers. An app-level limit (code 4) pauses all syncs until the hinted time.

## AI provider operations

- **Disabled by default.** Set `AI_PROVIDER`, `AI_MODEL` and `AI_API_KEY` in the env file to enable it.
- **Usage limits:** `AI_MONTHLY_TOKEN_LIMIT` and `AI_DAILY_REQUEST_LIMIT` are **NADIA-side** checks, not provider spending caps. Also set a hard budget in the provider console.
- **Provider outages:** they surface as `retrying` or `failed` AI jobs with categories such as `rate_limited`, `provider_unavailable` or `provider_auth`. Deterministic analytics keep working.

## Incident troubleshooting

| Symptom | Likely cause and action |
| --- | --- |
| `migrate` exits 1 | Read `docker compose … logs migrate`. A settings refusal names the bad variable; a database error usually means a wrong `POSTGRES_*` value. |
| API unhealthy, `/ready` 503 | Database down or credentials wrong. Check `db` logs and the `DATABASE_URL` composition. |
| 403 `csrf_failed` after a deploy | `SECRET_KEY` changed. Reload the page. |
| 403 "Request origin is not allowed" | `CORS_ORIGINS` doesn't contain the exact browser origin, including the scheme. |
| Logins rate-limited for everyone | Behind another proxy, the client IP is the proxy's. Make sure only `web` reaches `api` (it overwrites `X-Forwarded-For` with the address it sees), keep `FORWARDED_ALLOW_IPS` scoped, and behind an outer load balancer enable nginx `realip` trusting only that balancer (see `frontend/deploy/nginx.conf`). Audit-trail IPs follow the same rule. |
| Jobs stay `queued` | The worker is down, or Redis is unreachable or has the wrong password. See `/ready` → `background.worker`. |
| No scheduled syncs | `beat` isn't running, `SYNC_SCHEDULER_ENABLED=false`, the account *Needs reauthorization*, or a Meta app rate-limit pause is active (`/ops/status`). |
| 413 `payload_too_large` | The request body is above `MAX_REQUEST_BYTES` (and nginx `client_max_body_size`). |
