# Environment variable reference

Generated from `backend/app/core/config.py` (2026-10-11; completed 2026-12-19, ENV-DOC-1). `backend/tests/test_environment_docs.py` fails when a setting is missing here. Variables are case-insensitive. **Secret** = server-side only, never commit or log.
Production startup refuses unsafe values (see docs/OPERATIONS.md). Compose-only variables: `POSTGRES_USER/PASSWORD/DB`, `REDIS_PASSWORD`, `WEB_PORT`, `WEB_BIND`, `BACKEND_IMAGE`, `WEB_IMAGE`, `WEB_CONCURRENCY`, `FORWARDED_ALLOW_IPS`, `TRUSTED_PROXY_CIDRS` (addresses of the outer reverse proxy whose `X-Forwarded-For` nginx trusts; empty = none, see docs/OPERATIONS.md "Client IP behind the outer proxy").

Frontend build-time variables: `VITE_DATA_SOURCE` (`demo` | `api`) and `VITE_API_BASE_URL` (`/api/v1` in the Docker image). Neither is secret.

## Core

| Variable | Default | Notes |
| --- | --- | --- |
| `APP_ENV` | `development` |  |
| `DATABASE_URL` | **required** | Secret. |
| `DATABASE_ECHO` | `False` |  |
| `DB_POOL_SIZE` | `5` |  |
| `DB_MAX_OVERFLOW` | `5` |  |
| `API_PREFIX` | `/api/v1` |  |
| `CORS_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` |  |
| `ENABLE_DOCS` | `True` |  |
| `MAX_REQUEST_BYTES` | `1048576` |  |
| `LOG_FORMAT` | `text` |  |
| `LOG_LEVEL` | `INFO` |  |
| `FRONTEND_URL` | `http://localhost:5173` |  |

## Sessions & security

| Variable | Default | Notes |
| --- | --- | --- |
| `SECRET_KEY` | — | Secret. |
| `SESSION_COOKIE_NAME` | `nadia_session` |  |
| `SESSION_IDLE_MINUTES` | `120` |  |
| `SESSION_MAX_AGE_HOURS` | `24` |  |
| `COOKIE_SECURE` | `False` |  |
| `COOKIE_SAMESITE` | `lax` |  |
| `COOKIE_DOMAIN` | — |  |
| `INVITATION_TTL_HOURS` | `72` |  |
| `LOGIN_ATTEMPTS_PER_WINDOW` | `5` |  |
| `LOGIN_WINDOW_SECONDS` | `900` |  |
| `AUTH_REQUESTS_PER_MINUTE_PER_IP` | `30` |  |
| `MIN_PASSWORD_LENGTH` | `12` |  |

## Instagram (Meta)

| Variable | Default | Notes |
| --- | --- | --- |
| `INSTAGRAM_APP_ID` | — |  |
| `INSTAGRAM_APP_SECRET` | — | Secret. |
| `INSTAGRAM_CONFIG_ID` | — | Unified login configuration ID (new Meta apps). Set = Unified login; then `INSTAGRAM_APP_ID`/`_SECRET` are the Meta app ID/secret. |
| `INSTAGRAM_REDIRECT_URI` | — |  |
| `INSTAGRAM_GRAPH_API_VERSION` | — |  |
| `INSTAGRAM_OAUTH_SCOPES` | `instagram_business_basic,instagram_business_manage_insights` |  |
| `INSTAGRAM_TOKEN_ENCRYPTION_KEY` | — | Secret. |
| `INSTAGRAM_TOKEN_KEY_VERSION` | `1` |  |
| `INSTAGRAM_TOKEN_PREVIOUS_KEYS` | — | Secret. |
| `INSTAGRAM_HTTP_TIMEOUT_SECONDS` | `10.0` |  |
| `INSTAGRAM_HTTP_MAX_RETRIES` | `2` |  |
| `INSTAGRAM_RETRY_BACKOFF_SECONDS` | `0.5` |  |
| `INSTAGRAM_OAUTH_STATE_TTL_SECONDS` | `600` |  |

## Facebook and Meta webhooks

| Variable | Default | Notes |
| --- | --- | --- |
| `FACEBOOK_APP_ID`, `FACEBOOK_APP_SECRET`, `FACEBOOK_REDIRECT_URI` | Unset | Facebook OAuth settings. `FACEBOOK_APP_SECRET`: Secret. The app secret also verifies Page event signatures. |
| `FACEBOOK_AUTH_TOKEN_TYPE` | `user` | Set to `system_user` for Business Integration System User OAuth. |
| `FACEBOOK_CONFIG_ID` | Unset | Facebook Login for Business configuration ID. If unset, OAuth uses `FACEBOOK_OAUTH_SCOPES`. |
| `FACEBOOK_WEBHOOK_VERIFY_TOKEN`, `INSTAGRAM_WEBHOOK_VERIFY_TOKEN` | Unset | Secret. Use different random values, each at least 16 characters. Leave unset to disable that receiver. |
| `INSTAGRAM_WEBHOOK_APP_SECRET` | Unset | Secret. Optional event webhook signing secret. Defaults to `INSTAGRAM_APP_SECRET`. |
| `FACEBOOK_SYNC_MAX_POSTS` | `200` | Page posts stored per sync (1–2000). The sync follows Meta's paging cursor, 100 posts per request (P1-21a). |
| `FACEBOOK_VIDEO_MAX_MB` | `50` | Largest video (1–200 MB) accepted for a Facebook Page video post from the Post calendar. The file is kept in PostgreSQL until Facebook accepted it, then removed. |
| `POST_FIRST_COMMENT_URL` | `https://kiosk.eko.in/` | The website the optional "first comment" on new Facebook and Instagram posts links to. NADIA adds `utm_source`, `utm_medium=organic`, `utm_campaign=nadia_post`, `utm_content` (the post) and `placement` (`facebook_organic` / `instagram_organic`). |
| `META_WEBHOOK_MAX_RETRIES` | `5` | Retries after the initial attempt. |
| `META_WEBHOOK_RETRY_BASE_SECONDS`, `META_WEBHOOK_RETRY_MAX_SECONDS` | `30`, `3600` | Exponential retry delay and cap. |
| `META_WEBHOOK_RETENTION_DAYS` | `30` | Retention for finished events, measured from receipt. |

## Background sync

| Variable | Default | Notes |
| --- | --- | --- |
| `REDIS_URL` | — | Secret. |
| `SYNC_SCHEDULER_ENABLED` | `True` | Also gates the Facebook Page scheduler (Wave 0 B5). |
| `NADIA_INTEGRATION_MODE` | `read_only` | `read_only` or `live`. Read-only: reads and OAuth work; every change at Meta is refused by the server (409 `integration_read_only`). Unset or unreadable means read-only. |
| `INSTAGRAM_SYNC_MAX_MEDIA` | `50` |  |
| `INSTAGRAM_SYNC_MAX_MEDIA_INSIGHTS` | `25` |  |
| `INSTAGRAM_SYNC_MAX_COMMENT_MEDIA` | `10` |  |
| `INSTAGRAM_SYNC_COOLDOWN_SECONDS` | `60` |  |
| `INSTAGRAM_SYNC_INTERVAL_MINUTES` | `360` |  |
| `INSTAGRAM_SCHEDULER_TICK_SECONDS` | `300` |  |
| `INSTAGRAM_SCHEDULER_BATCH_SIZE` | `20` |  |
| `INSTAGRAM_JOB_MAX_RETRIES` | `3` |  |
| `INSTAGRAM_JOB_RETRY_BASE_SECONDS` | `60` |  |
| `INSTAGRAM_JOB_RETRY_MAX_SECONDS` | `3600` |  |
| `INSTAGRAM_JOB_LEASE_SECONDS` | `900` |  |
| `INSTAGRAM_WORKER_CONCURRENCY` | `2` |  |
| `INSTAGRAM_BACKFILL_BATCH_SIZE` | `100` |  |
| `INSTAGRAM_RECENT_MEDIA_DAYS` | `30` |  |
| `INSTAGRAM_RECENT_INSIGHTS_REFRESH_HOURS` | `24` |  |
| `INSTAGRAM_OLDER_INSIGHTS_REFRESH_DAYS` | `7` |  |
| `INSTAGRAM_INSIGHTS_MAX_AGE_DAYS` | `730` |  |
| `INSTAGRAM_COMMENT_PAGES_PER_MEDIA` | `2` |  |

## Notifications (P2-2)

In-app notifications always work and need no configuration. E-mail is an optional second channel.

| Variable | Default | Notes |
| --- | --- | --- |
| `NOTIFICATIONS_EMAIL_ENABLED` | `False` | E-mail a notification only when this is true, SMTP is configured (`SMTP_HOST` + `SMTP_FROM` or `SMTP_USER`) and the member switched e-mail on in their own notification settings. The worker's beat task sends due e-mails once a minute; while this is false, queued e-mails are closed as `failed` with reason `disabled` (never sent, never reported as sent). |
| `NOTIFICATIONS_EMAIL_MAX_ATTEMPTS` | `5` | Failed sends are retried with backoff (1, 2, 4 … min, at most 1 h) until this many attempts, then marked `failed` with the error class. |
| `REPORT_ATTACHMENT_MAX_BYTES` | `5242880` | Largest total size of the CSV/XLSX files one saved live report e-mail may attach (64 KiB to 20 MiB). Above it the e-mail is sent with the link only and the outbox records `attachment_note = too_large`. Attachments are chosen per report and need everything e-mail needs (switch, SMTP, live workspace, opt-in). |

The same switch governs every notification-style e-mail NADIA sends: core notifications, agent alerts and lead hand-overs (queued through the core service), and the reporter agent's report e-mails (sent only to active members of the workspace who switched e-mail on, and never from a demo workspace). Delivery is at-least-once: if a worker dies after the SMTP server accepted a message but before it recorded `sent`, that member can get the e-mail twice. The password-reset e-mail is a transactional message to the person who asked for it, so it does not depend on this switch.

## Advertising safety (Unit 5)

No new environment variable. New beat entry `nadia.ads.operations.maintain` (every 120 s): operation lease recovery and read-only reconciliation. Run exactly one beat (unchanged).

- **Spending limit (D-11)** is a per-workspace setting, not an environment variable: an Owner or Admin sets the daily limit in Ad Studio (`PUT /api/v1/ads/studio/spending-policy`). **Unset ⇒ nothing can start spending.** No amount is chosen by NADIA.
- `META_ADS_PIXEL_ID` now also decides whether a Leads campaign can send people to a website: Leads → website is offered only with a pixel (OUTCOME_LEADS + OFFSITE_CONVERSIONS on the Lead event). Without one, use a Meta lead form or the Traffic objective (see docs/ADS.md).
- ADS-OAUTH-2: a workspace with a Facebook business connection never uses `META_ADS_PIXEL_ID`. An Admin chooses its Pixel in Facebook settings among those its selected ad account can use (read with `GET act_<id>/adspixels`); the choice is re-checked with Meta before each publish that uses it and cleared when the ad account changes. Lead-form ads need no Pixel. The legacy variable applies only to the workspace that owns the legacy server credential.
- X-7: when `META_ADS_ACCESS_TOKEN` and the Facebook app are both configured, the API logs a startup warning. The legacy token is used only for its bound workspace and never for a workspace that has a business connection (even a disconnected one).
- The legacy server credential (`META_ADS_ACCESS_TOKEN` …) is used only by the workspace it is bound to (`META_ADS_WORKSPACE_ID`, or the only workspace); agents use exactly the same credential as the interface (P1-16), never another workspace's.

## Credential lifecycle and Facebook sync jobs (P1-20, SYNC-1)

| Variable | Default | Notes |
| --- | --- | --- |
| `CREDENTIAL_CHECK_ENABLED` | `True` | Scheduled revalidation of every stored Meta credential (Facebook business / Meta Ads credential and Page tokens via `debug_token`, Instagram via `debug_token` or the Instagram Login `/me` probe). A failed check (timeout, rate limit, 5xx, inspection refused) is recorded as `unavailable` and retried with backoff: it never disconnects anything. |
| `CREDENTIAL_CHECK_INTERVAL_HOURS` | `24` | How often each credential is checked after a definite answer (1–168). A reconnected credential is checked on the next tick. |
| `CREDENTIAL_CHECK_TICK_MINUTES` | `15` | Beat task `nadia.credentials.check` period (5–1440). One tick at a time (advisory lock); each credential is claimed before it is checked. |
| `CREDENTIAL_CHECK_BATCH_SIZE` | `25` | Most credentials checked per tick (1–200). |
| `FACEBOOK_JOB_MAX_RETRIES` | `3` | Retries of a Facebook Page sync job after a rate limit, outage or lost worker (0–10), with backoff; then the job ends `failed` and Owners/Admins get a `sync.failed` notification. |
| `FACEBOOK_JOB_LEASE_SECONDS` | `900` | A running Facebook sync job whose lease expires (worker lost) is recovered by the maintenance task; the lost worker's results are discarded (fencing token). |

"Expiring" uses the workspace's own `thresholds.tokenExpiryDays` (Settings → Notifications, default 7). No expiry is invented: when Meta reports none, the interface says so.

## AI

| Variable | Default | Notes |
| --- | --- | --- |
| `AI_PROVIDER` | `none` |  |
| `AI_MODEL` | — |  |
| `AI_API_KEY` | — | Secret. |
| `AI_BASE_URL` | — |  |
| `AI_TIMEOUT_SECONDS` | `45.0` |  |
| `AI_MAX_RETRIES` | `2` |  |
| `AI_RETRY_BACKOFF_SECONDS` | `2.0` |  |
| `AI_MAX_INPUT_CHARS` | `24000` |  |
| `AI_MAX_OUTPUT_TOKENS` | `2000` |  |
| `AI_MONTHLY_TOKEN_LIMIT` | `500000` |  |
| `AI_DAILY_REQUEST_LIMIT` | `500` |  |
| `AI_COMMENT_BATCH_SIZE` | `20` |  |
| `AI_COMMENT_JOB_LIMIT` | `200` |  |
| `AI_INSIGHT_CACHE_HOURS` | `24` |  |
| `AI_INSIGHT_TTL_DAYS` | `14` |  |
| `AI_MAX_INSIGHTS_PER_RUN` | `6` |  |
| `AI_ANALYSIS_MAX_DAYS` | `366` |  |
| `AI_SCHEDULED_INSIGHTS_ENABLED` | `False` |  |
| `AI_CUSTOMER_DATA_APPROVED` | `False` | Customer comments, messages and lead data reach an external AI provider only when Eko has approved it. Text is always PII-masked (`app/ai/privacy.py`). No provider is exempt, a localhost endpoint included. |

## Chat with NADIA

The floating chat answers from NADIA's own data at once. A question it cannot answer waits in `chat_questions` for the host
bridge (`backend/scripts/nadia_chat_bridge.sh`), which runs the owner's Claude CLI once per question. The same Claude login
serves other apps on that server, so the caps are small and count every question sent to Claude, all workspaces together.

| Variable | Default | Notes |
| --- | --- | --- |
| `CHAT_CLAUDE_ENABLED` | `True` | Off = no question goes to Claude. |
| `CHAT_CLAUDE_MODEL` | `claude-haiku-5-5` | The model the bridge asks. |
| `CHAT_CLAUDE_DAILY_CALLS` | `20` | Questions sent to Claude in the last 24 hours (0–1000). 0 = no Claude calls at all. |
| `CHAT_CLAUDE_5H_CALLS` | `8` | Questions sent to Claude in the last 5 hours (0–1000). 0 = no Claude calls at all. |
| `CHAT_CLAUDE_DAILY_TOKENS` | `60000` | Claude tokens in the last 24 hours. 0 = no token cap. |
| `CHAT_CLAUDE_5H_TOKENS` | `25000` | Claude tokens in the last 5 hours. 0 = no token cap. |
| `CHAT_CLAUDE_WAIT_SECONDS` | `150` | A question still waiting after this long (30–900) is answered "Claude is not reachable": the bridge is not running. |

## Further settings (ENV-DOC-1, 19 Dec 2026)

These settings existed in `config.py` but were not listed above. Defaults and notes are taken from the code (its comments,
shortened); **Secret** = server-side only. Settings marked off by default (`MESSAGING_ENABLED`, `META_GRANT_REVOCATION_ENABLED`,
`PRIVACY_PURGE_ENABLED`, `PRIVACY_HOLD_RELEASE_ENABLED`, `MESSAGING_HUMAN_AGENT_APPROVED`) need an Eko decision or Meta approval
before they are turned on; see the release-readiness document `docs/RELEASE_READINESS.md`.

| Variable | Default | Notes |
| --- | --- | --- |
| `APP_NAME` | `Eko NADIA API` |  |
| `ALLOWED_EMAIL_DOMAINS` | `eko.co.in` | Only these email domains may sign up, sign in or be invited (comma-separated; empty = any domain). |
| `SIGNUP_ENABLED` | `True` | Public self sign-up. New accounts wait as "pending" until a workspace Owner/Admin approves them, because there is no email verification: anyone could otherwise claim any address on an allowed domain. |
| `SIGNUP_WORKSPACE_ID` | unset | Workspace that sign-ups request access to. Unset = the only workspace, if exactly one exists. |
| `BOOTSTRAP_OWNER_EMAILS` | empty | First-run bootstrap without a server shell: while the database has NO workspace at all, a Google sign-in by one of these (verified, allowed-domain) emails creates the first workspace and makes that person its Owner.… |
| `BOOTSTRAP_WORKSPACE_ID` | `ws-eko-india` |  |
| `BOOTSTRAP_WORKSPACE_NAME` | `Eko India` |  |
| `GOOGLE_CLIENT_ID` | unset | Enabled when the client ID and secret are set (Google Cloud Console > APIs & Services > Credentials > OAuth client ID, type "Web application"). GOOGLE_REDIRECT_URI is optional: unset =… |
| `GOOGLE_CLIENT_SECRET` | unset | Secret.  |
| `GOOGLE_REDIRECT_URI` | unset |  |
| `API_PUBLIC_URL` | unset | Public origin of the API (for OAuth redirect URIs). Unset = http://localhost:8100 outside production and FRONTEND_URL in production (the API is served on the web app's origin under /api). |
| `GOOGLE_HTTP_TIMEOUT_SECONDS` | `10.0` |  |
| `PASSWORD_RESET_TTL_MINUTES` | `30` |  |
| `PASSWORD_RESET_PER_EMAIL_PER_HOUR` | `3` |  |
| `PASSWORD_RESET_PER_IP_PER_HOUR` | `20` |  |
| `SMTP_PORT` | `587` | 587 = STARTTLS, 465 = implicit TLS |
| `SMTP_USERNAME` | unset | Read from SMTP_USER (SMTP_USERNAME is accepted as an alias). |
| `SMTP_PASSWORD` | unset | Secret.  |
| `SMTP_STARTTLS` | unset | unset = STARTTLS on every port except 465 (implicit TLS) |
| `SMTP_TIMEOUT_SECONDS` | `15.0` |  |
| `GOOGLE_SHEETS_SERVICE_ACCOUNT_JSON` | unset | Path to a Google service-account key file (JSON) and the tracker sheet id. Both optional; without them the ``update_tracker_sheet`` tool is not_configured. The sheet id can also be set in the reporter agent settings. |
| `GOOGLE_SHEETS_SPREADSHEET_ID` | unset |  |
| `FACEBOOK_GRAPH_API_VERSION` | `v26.0` |  |
| `FACEBOOK_HTTP_TIMEOUT_SECONDS` | `15.0` |  |
| `FACEBOOK_HTTP_MAX_RETRIES` | `2` |  |
| `FACEBOOK_RETRY_BACKOFF_SECONDS` | `0.5` |  |
| `FACEBOOK_SYNC_INTERVAL_MINUTES` | `60` | posts + comments; insights once a day |
| `FACEBOOK_SYNC_MAX_POST_INSIGHTS` | `25` |  |
| `FACEBOOK_SYNC_COMMENT_POSTS` | `15` |  |
| `META_GRANT_REVOCATION_ENABLED` | `False` | P1-19: on disconnect, remove NADIA's Facebook Login grant at Meta (DELETE /{app-scoped-user-id}/permissions with the app access token) when no other active connection uses it. Off by default: the contract is… |
| `META_GRANT_REVOCATION_TIMEOUT_SECONDS` | `20.0` |  |
| `FACEBOOK_INSIGHTS_DAYS` | `30` |  |
| `MESSAGING_ENABLED` | `False` | Off by default. When off, messaging webhooks are only recorded (no text is fetched or stored) and nothing can be sent. When on, the worker fetches each new message by its id from Meta (the webhook log never holds… |
| `MESSAGING_HUMAN_AGENT_APPROVED` | `False` | Messenger's HUMAN_AGENT tag (replies up to 7 days after the person's last message) needs Meta's Human Agent permission for the app. Off until Eko confirms that approval; when off the window is 24 hours. |
| `MESSAGING_IMPORT_MAX_CONVERSATIONS` | `100` | Import of old conversations (docs/MESSAGING.md): conversations read per run over all accounts (1–1000). |
| `MESSAGING_IMPORT_MAX_MESSAGES` | `20` | Import of old conversations: newest messages read per conversation (1–20; Meta serves only the 20 most recent). |
| `PRIVACY_PURGE_ENABLED` | `False` | Global switch for destructive retention purges (time-based delete / anonymise). Off by default: with it off only previews (dry runs) work, by schedule or by API. Even when on, a purge also needs an Owner-approved… |
| `PRIVACY_PURGE_MAX_ROWS` | `1000` | A planned purge larger than this (rows per workspace and class) is not executed; Owners are notified instead. |
| `PRIVACY_HOLD_RELEASE_ENABLED` | `False` | Who may release a legal hold is an Eko decision (D-1). Until it is made, releasing is switched off: holds can be placed (protective) but not lifted from the application. |
| `AI_CLI_PATH` | unset | Explicit path to the `claude` executable. Empty = discover it (desktop app's bundled CLI on Windows, PATH, ~/.local/bin). |
| `AI_CLI_BRIDGE_URL` | unset | Bridge mode (server: NADIA in Docker, the CLI on the host): POST {url}/v1/structured with a Bearer token. |
| `AI_CLI_BRIDGE_TOKEN` | unset | Secret.  |
| `AI_CLI_TIMEOUT_SECONDS` | `120.0` |  |
| `AI_CLI_MAX_CONCURRENCY` | `1` | One call at a time (Redis lock with REDIS_URL, else a process semaphore). |
| `AI_DAILY_CALL_LIMIT` | `200` | Provider calls per workspace per IST day / per IST clock hour (cache hits are free). 0 = no limit. |
| `AI_HOURLY_CALL_LIMIT` | `20` |  |
| `META_ADS_API_VERSION` | `v26.0` |  |
| `META_ADS_ACCOUNT_IDS` | empty | Limit the pull to these ad accounts (act_… ids, comma-separated). Empty = every account the token can read. |
| `META_ADS_PUBLISH_ACCOUNT_ID` | unset | act_… used by Ad Studio for new ads |
| `META_ADS_PAGE_ID` | unset | Page that publishes Ad Studio ads |
| `META_ADS_LEAD_FORM_PRIVACY_URL` | unset | Privacy-policy link shown on Ad Studio lead forms (Instant Forms) when the draft does not give one. Meta requires one. |
| `META_ADS_SYNC_INTERVAL_MINUTES` | `60` |  |
| `META_ADS_HTTP_TIMEOUT_SECONDS` | `20.0` |  |
| `META_ADS_PREVIEW_ORIGINS` | `https://www.facebook.com` | Comma-separated https origins a Meta ad-preview iframe may come from (P1-12). Keep `frame-src` in `frontend/deploy/security-headers.conf` in step. |
| `META_ADS_MAX_CONCURRENCY` | `6` |  |
| `ADS_GST_PERCENT` | `18` | GST NADIA adds to the Meta ad account's outstanding balance on the Ads dashboard (0–100). 18% is an unverified assumption for Indian GST on Meta ads; the card labels the GST and total as an estimate to check against the Meta invoice. Applied only when the ad account's currency is INR. |
| `ADS_INVESTMENT_QUESTION_MARKER` | `invest minimum` | Lead-form screening questions are found by these (lower-case) substrings of the question label. |
| `ADS_FRANCHISE_QUESTION_MARKER` | `franchise background` | display only (not part of qualification) |
| `ADS_EDUCATION_QUESTION_MARKER` | `education` | Qualification rules of 2026-11-18: highest-education question ("qualification" also matches) and ESAF question. |
| `ADS_ESAF_QUESTION_MARKER` | `esaf` |  |
| `EKO_SIGNUP_ADMIN_BASE_URL` | unset | Eko signup admin API (website signups). No default address on purpose. |
| `EKO_SIGNUP_ADMIN_USER` | unset |  |
| `EKO_SIGNUP_ADMIN_PASSWORD` | unset | Secret.  |
| `KIOSK_KAI_URL` | `https://indev.eko.in/kiosk-kai/mcp` | Kiosk KAI (Eko's read-only MCP server over the Kiosk application form, TARA and AUTOGMAP), used by the funnel_roi agent. Without KIOSK_KAI_TOKEN that source is "not configured" (CSV upload still works). |
| `KIOSK_KAI_TOKEN` | unset | Secret.  |
| `KIOSK_KAI_TIMEOUT_SECONDS` | `20.0` |  |
| `EKO_SIGNUP_ADMIN_VERIFY_TLS` | `True` |  |
| `AD_STUDIO_IMAGE_PROVIDER` | `none` | Ad Studio background pictures: "none" (default) or "pollinations" (free third-party service; off unless enabled). |
| `META_ADS_ACCESS_TOKEN` | unset | Secret. Legacy server ad credential (X-7), used only by its bound workspace (`META_ADS_WORKSPACE_ID`); prefer the per-workspace business connection. |
