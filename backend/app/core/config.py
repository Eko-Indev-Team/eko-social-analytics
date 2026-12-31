"""Application settings loaded from environment variables (and backend/.env in development)."""

from __future__ import annotations

import logging
import re
import secrets
from functools import cached_property, lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import AliasChoices, Field, PostgresDsn, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]
# claude_cli default model (Haiku: cheapest on the shared subscription; `--model haiku` resolves to it). AI_MODEL overrides.
DEFAULT_CLI_MODEL = "claude-haiku-5-5"
logger = logging.getLogger("nadia.config")

INSTAGRAM_REQUIRED_ENV = (
    "INSTAGRAM_APP_ID",
    "INSTAGRAM_APP_SECRET",
    "INSTAGRAM_REDIRECT_URI",
    "INSTAGRAM_GRAPH_API_VERSION",
    "INSTAGRAM_TOKEN_ENCRYPTION_KEY",
)
# Read-only Instagram Login scopes this phase may request (publishing / messaging need separate reviews).
INSTAGRAM_READ_SCOPES = frozenset({"instagram_business_basic", "instagram_business_manage_insights", "instagram_business_manage_comments"})
# Optional Instagram Login permission for the messaging inbox (docs/MESSAGING.md): requested by default, but connecting works
# without it (sending is then refused with scope_missing, and it is never reported as a missing permission).
INSTAGRAM_OPTIONAL_SCOPES = frozenset({"instagram_business_manage_messages"})
# Unified login: permissions are chosen in the dashboard configuration (not requested in the URL). These are the
# read permissions NADIA uses; Meta's configuration may add more. instagram_manage_messages (messaging inbox) is optional
# and must be added to the dashboard configuration by hand (docs/MESSAGING.md).
INSTAGRAM_UNIFIED_READ_SCOPES = ("instagram_basic", "instagram_manage_insights", "instagram_manage_comments")

# Facebook Page permissions requested at login (Facebook Login for Business). pages_show_list + pages_read_engagement are
# the minimum to connect; the others enable posting, comment moderation, insights and (optional) the messaging inbox.
FACEBOOK_DEFAULT_SCOPES = ("pages_show_list", "pages_read_engagement", "pages_manage_posts", "pages_manage_engagement", "read_insights",
                           "pages_read_user_content", "pages_messaging")
FACEBOOK_REQUIRED_SCOPES = ("pages_show_list", "pages_read_engagement")
# Requested, but never reported missing: a Page connected without pages_messaging is still "connected" (the inbox
# refuses to send with scope_missing). With a Login for Business config_id, add it to the configuration in Meta's dashboard.
FACEBOOK_OPTIONAL_SCOPES = ("pages_messaging",)

# Values that must never be used as a real signing secret.
_PLACEHOLDER_MARKERS = ("change-me", "changeme", "placeholder", "example", "secret", "password")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=BACKEND_DIR / ".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "Eko NADIA API"
    app_env: Literal["development", "test", "production"] = "development"

    # Required — there is deliberately no default connection string.
    database_url: PostgresDsn
    database_echo: bool = False
    # Per-process pool; total connections ≈ processes × (pool_size + max_overflow). Keep below Postgres max_connections.
    db_pool_size: int = Field(default=5, ge=1, le=50)
    db_max_overflow: int = Field(default=5, ge=0, le=50)

    api_prefix: str = "/api/v1"
    cors_origins: Annotated[list[str], NoDecode] = Field(default_factory=lambda: ["http://localhost:5173", "http://127.0.0.1:5173"])
    enable_docs: bool = True
    # Phase 8 operational settings.
    max_request_bytes: int = Field(default=1_048_576, ge=1024, le=50 * 1_048_576)  # 413 above this
    log_format: Literal["text", "json"] = "text"  # use json in production (one JSON object per line)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    # --- authentication / sessions ---------------------------------------------------------
    # HMAC key for CSRF tokens and invitation tokens. REQUIRED in production (>= 32 random chars).
    # In development/test an ephemeral random key is generated when unset (sessions then end on restart).
    secret_key: SecretStr | None = None
    session_cookie_name: str = "nadia_session"
    # Sliding inactivity timeout, renewed on every authenticated request…
    session_idle_minutes: int = Field(default=120, ge=5, le=24 * 60)
    # …up to this absolute lifetime, after which the user must log in again.
    session_max_age_hours: int = Field(default=24, ge=1, le=24 * 30)
    # Secure must be true whenever the app is served over HTTPS (enforced in production).
    cookie_secure: bool = False
    cookie_samesite: Literal["lax", "strict"] = "lax"
    cookie_domain: str | None = None
    invitation_ttl_hours: int = Field(default=72, ge=1, le=24 * 14)
    # Where invitation links point (the web app's origin).
    frontend_url: str = "http://localhost:5173"
    # Rate limits (per process — see README for multi-instance deployments).
    login_attempts_per_window: int = Field(default=5, ge=1)
    login_window_seconds: int = Field(default=900, ge=10)
    auth_requests_per_minute_per_ip: int = Field(default=30, ge=1)
    min_password_length: int = Field(default=12, ge=8, le=128)
    # Only these email domains may sign up, sign in or be invited (comma-separated; empty = any domain).
    allowed_email_domains: Annotated[list[str], NoDecode] = Field(default_factory=lambda: ["eko.co.in"])
    # Public self sign-up. New accounts wait as "pending" until a workspace Owner/Admin approves them, because
    # there is no email verification: anyone could otherwise claim any address on an allowed domain.
    signup_enabled: bool = True
    # Workspace that sign-ups request access to. Unset = the only workspace, if exactly one exists.
    signup_workspace_id: str | None = None
    # First-run bootstrap without a server shell: while the database has NO workspace at all, a Google sign-in by one
    # of these (verified, allowed-domain) emails creates the first workspace and makes that person its Owner. Once any
    # workspace exists this does nothing. Comma-separated; empty = off (use scripts/create_owner instead).
    bootstrap_owner_emails: Annotated[list[str], NoDecode] = Field(default_factory=list)
    bootstrap_workspace_id: str = "ws-eko-india"
    bootstrap_workspace_name: str = "Eko India"

    # --- Google sign-in (OAuth 2.0 / OpenID Connect, authorization code + PKCE) --------------
    # Enabled when the client ID and secret are set (Google Cloud Console > APIs & Services > Credentials > OAuth client
    # ID, type "Web application"). GOOGLE_REDIRECT_URI is optional: unset = <API_PUBLIC_URL><API_PREFIX>/auth/google/callback,
    # which must be registered as an authorized redirect URI on that client.
    google_client_id: str | None = None
    google_client_secret: SecretStr | None = None
    google_redirect_uri: str | None = None
    # Public origin of the API (for OAuth redirect URIs). Unset = http://localhost:8100 outside production and
    # FRONTEND_URL in production (the API is served on the web app's origin under /api).
    api_public_url: str | None = None
    google_http_timeout_seconds: float = Field(default=10.0, gt=0, le=60)

    # --- Password reset + outgoing email -------------------------------------------------------
    password_reset_ttl_minutes: int = Field(default=30, ge=5, le=24 * 60)
    password_reset_per_email_per_hour: int = Field(default=3, ge=1, le=100)
    password_reset_per_ip_per_hour: int = Field(default=20, ge=1, le=1000)
    # SMTP for transactional email (password reset). Unset SMTP_HOST = email is not sent: in development the reset
    # link is logged (DEV ONLY); elsewhere only the fact that sending is not configured is logged.
    smtp_host: str | None = None
    smtp_port: int = Field(default=587, ge=1, le=65535)  # 587 = STARTTLS, 465 = implicit TLS
    # Read from SMTP_USER (SMTP_USERNAME is accepted as an alias).
    smtp_username: str | None = Field(default=None, validation_alias=AliasChoices("smtp_user", "smtp_username"))
    smtp_password: SecretStr | None = None
    smtp_from: str | None = None  # e.g. "NADIA <no-reply@eko.co.in>"; defaults to SMTP_USER
    smtp_starttls: bool | None = None  # unset = STARTTLS on every port except 465 (implicit TLS)
    smtp_timeout_seconds: float = Field(default=15.0, gt=0, le=120)
    # Notification e-mail (P2-2). Off by default: in-app notifications never depend on it. When on, a member gets an
    # e-mail only if SMTP is configured AND they switched e-mail on in their own notification preferences.
    notifications_email_enabled: bool = False
    notifications_email_max_attempts: int = Field(default=5, ge=1, le=20)
    # P2-3: largest total size of the files one report e-mail may attach; above it the e-mail goes with the link only
    report_attachment_max_bytes: int = Field(default=5 * 1024 * 1024, ge=64 * 1024, le=20 * 1024 * 1024)

    # --- Reporter agent: team tracker Google Sheet (optional) ---------------------------------
    # Path to a Google service-account key file (JSON) and the tracker sheet id. Both optional; without them the
    # ``update_tracker_sheet`` tool is not_configured. The sheet id can also be set in the reporter agent settings.
    google_sheets_service_account_json: str | None = None
    google_sheets_spreadsheet_id: str | None = None

    # --- Instagram integration (Phase 5) -----------------------------------------------------
    # The integration is enabled only when every required value below is set; with none of them set it
    # is cleanly disabled (demo data keeps working). A partial configuration is a startup error.
    #
    # Two Meta login setups are supported:
    # * "Unified login" (Instagram API with Unified login) — the only setup Meta offers to apps created since
    #   late 2026. Selected by setting INSTAGRAM_CONFIG_ID. INSTAGRAM_APP_ID / INSTAGRAM_APP_SECRET are then the
    #   *Meta* app ID/secret (App settings > Basic) and the config ID comes from Use cases > Manage messaging &
    #   content on Instagram > Customize > API setup with Unified login. Calls go to graph.facebook.com.
    # * "Instagram login" (legacy, older apps only) — INSTAGRAM_CONFIG_ID unset; the *Instagram* app ID/secret from
    #   API setup with Instagram login > Business login settings. Calls go to graph.instagram.com.
    instagram_app_id: str | None = None
    instagram_app_secret: SecretStr | None = None
    # Facebook Login for Business configuration ID (digits). Set = Unified login.
    instagram_config_id: str | None = None
    # Must exactly match the redirect URL saved in the dashboard; points at this API:
    #   https://<api-host>/api/v1/integrations/instagram/callback  (Meta requires https; localhost only for the legacy setup)
    instagram_redirect_uri: str | None = None
    # Graph API version for Graph calls, e.g. "v26.0". Deliberately no default (verify in Meta's changelog).
    instagram_graph_api_version: str | None = None
    # Legacy Instagram-login setup only: read-only scopes requested at login. instagram_business_basic is mandatory.
    # (Unified login ignores this — permissions are part of the dashboard configuration.)
    instagram_oauth_scopes: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["instagram_business_basic", "instagram_business_manage_insights", "instagram_business_manage_messages"]
    )
    # Fernet key (urlsafe base64, 32 bytes) used to encrypt access tokens at rest, and its version number.
    # Generate: python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
    instagram_token_encryption_key: SecretStr | None = None
    instagram_token_key_version: int = Field(default=1, ge=1, le=10_000)
    # Retired keys still needed to decrypt older tokens during rotation: "1:<key>,2:<key>".
    instagram_token_previous_keys: SecretStr | None = None
    # HTTP behaviour and bounded manual sync.
    instagram_http_timeout_seconds: float = Field(default=10.0, gt=0, le=60)
    instagram_http_max_retries: int = Field(default=2, ge=0, le=5)
    instagram_retry_backoff_seconds: float = Field(default=0.5, ge=0, le=10)
    instagram_oauth_state_ttl_seconds: int = Field(default=600, ge=60, le=3600)
    instagram_sync_max_media: int = Field(default=50, ge=1, le=500)
    instagram_sync_max_media_insights: int = Field(default=25, ge=0, le=200)
    instagram_sync_max_comment_media: int = Field(default=10, ge=0, le=100)
    instagram_sync_cooldown_seconds: int = Field(default=60, ge=0, le=3600)

    # --- Background synchronization (Phase 6) ------------------------------------------------
    # Redis is only the Celery broker ("doorbell"); PostgreSQL job rows are the source of truth.
    # Without REDIS_URL manual syncs cannot be queued (the API answers 503) and nothing is scheduled.
    redis_url: str | None = None
    sync_scheduler_enabled: bool = True
    # Wave 0 B5: server-enforced integration mode. ``read_only`` (the default, and what a missing or unreadable value means)
    # lets NADIA read from Meta and complete OAuth but refuses every change at Meta: ads, organic posts, comments, messages,
    # webhook (un)subscription and provider-side credential revocation, from people, agents, workers and schedulers alike
    # (services/demo_policy.py). ``live`` allows the changes the other safeguards permit.
    nadia_integration_mode: Literal["read_only", "live"] = "read_only"
    # Conservative default: each connected account is synced at most every 6 hours (see README on Meta limits).
    instagram_sync_interval_minutes: int = Field(default=360, ge=15, le=7 * 24 * 60)
    instagram_scheduler_tick_seconds: int = Field(default=300, ge=30, le=3600)
    instagram_scheduler_batch_size: int = Field(default=20, ge=1, le=500)
    instagram_job_max_retries: int = Field(default=3, ge=0, le=10)
    instagram_job_retry_base_seconds: int = Field(default=60, ge=1, le=3600)
    instagram_job_retry_max_seconds: int = Field(default=3600, ge=1, le=24 * 3600)
    # A running job whose lease expires (worker crashed / was killed) is recovered by the maintenance task.
    instagram_job_lease_seconds: int = Field(default=900, ge=60, le=6 * 3600)
    instagram_worker_concurrency: int = Field(default=2, ge=1, le=32)
    # Incremental sync shape (per job).
    instagram_backfill_batch_size: int = Field(default=100, ge=0, le=1000)
    instagram_recent_media_days: int = Field(default=30, ge=1, le=365)
    instagram_recent_insights_refresh_hours: int = Field(default=24, ge=1, le=24 * 30)
    instagram_older_insights_refresh_days: int = Field(default=7, ge=1, le=365)
    # Meta keeps media insights for up to 2 years; older media are not queried.
    instagram_insights_max_age_days: int = Field(default=730, ge=1, le=730)
    instagram_comment_pages_per_media: int = Field(default=2, ge=1, le=20)

    # --- Facebook Page (Facebook Login for Business; Part B of the unified plan) -------------
    # Configured when app id, app secret, redirect URI and the shared token key (INSTAGRAM_TOKEN_ENCRYPTION_KEY) are set.
    facebook_app_id: str | None = None
    facebook_app_secret: SecretStr | None = None
    # https://<api-host>/api/v1/integrations/facebook/callback (also registered as a Valid OAuth Redirect URI in Meta)
    facebook_redirect_uri: str | None = None
    facebook_graph_api_version: str = "v26.0"
    # Optional Facebook Login for Business configuration ID. When set, the dialog uses config_id (permissions come from the
    # configuration) instead of the scope list below.
    facebook_config_id: str | None = None
    facebook_auth_token_type: Literal["user", "system_user"] = "user"
    facebook_oauth_scopes: Annotated[list[str], NoDecode] = Field(default_factory=lambda: list(FACEBOOK_DEFAULT_SCOPES))
    facebook_http_timeout_seconds: float = Field(default=15.0, gt=0, le=60)
    facebook_http_max_retries: int = Field(default=2, ge=0, le=5)
    facebook_retry_backoff_seconds: float = Field(default=0.5, ge=0, le=10)
    facebook_sync_interval_minutes: int = Field(default=60, ge=5, le=7 * 24 * 60)  # posts + comments; insights once a day
    facebook_sync_max_posts: int = Field(default=1000, ge=1, le=10000)  # read 50 per call, newest first
    facebook_sync_max_post_insights: int = Field(default=25, ge=0, le=100)
    # Post calendar: largest Facebook video NADIA accepts for a Page video post (MB). Videos are kept in PostgreSQL until
    # Facebook accepted them, so the cap stays small; Meta documents no lower limit for /{page-id}/videos.
    facebook_video_max_mb: int = Field(default=50, ge=1, le=200)
    # Post calendar: the website the "first comment" link opens (source tags are added per post).
    post_first_comment_url: str = Field(default="https://kiosk.eko.in/", max_length=300)
    facebook_sync_comment_posts: int = Field(default=15, ge=0, le=100)
    # SYNC-1: durable Facebook Page sync jobs (one active job per Page, leases, bounded retries).
    facebook_job_max_retries: int = Field(default=3, ge=0, le=10)
    facebook_job_lease_seconds: int = Field(default=900, ge=60, le=3600)
    # P1-20: scheduled revalidation of stored Meta credentials (debug_token / Instagram-Login probe), bounded per tick.
    credential_check_enabled: bool = True
    credential_check_interval_hours: int = Field(default=24, ge=1, le=168)
    credential_check_tick_minutes: int = Field(default=15, ge=5, le=1440)
    credential_check_batch_size: int = Field(default=25, ge=1, le=200)
    # P1-19: on disconnect, remove NADIA's Facebook Login grant at Meta (DELETE /{app-scoped-user-id}/permissions with the
    # app access token) when no other active connection uses it. Off by default: the contract is documented by Meta but
    # not yet verified live (ADS-L1). When off, disconnect is local and the person gets the manual removal steps.
    meta_grant_revocation_enabled: bool = False
    meta_grant_revocation_timeout_seconds: float = Field(default=20.0, gt=0, le=60)
    facebook_insights_days: int = Field(default=30, ge=1, le=90)

    # --- Meta webhooks (Facebook Page / Instagram event notifications) ------------------------
    # Two Meta apps, two independent endpoints. Each endpoint is enabled only when its verify token AND its app secret are
    # set; otherwise it answers 403 (GET) / 503 (POST) and nothing is accepted.
    #   POST/GET <API>/webhooks/facebook   — signed with FACEBOOK_APP_SECRET (the Facebook app, e.g. Kiosk_ad_maker)
    #   POST/GET <API>/webhooks/instagram  — signed with INSTAGRAM_WEBHOOK_APP_SECRET, else INSTAGRAM_APP_SECRET (the Instagram app)
    # The verify tokens are random strings WE choose (not Meta secrets); use a different one per app.
    facebook_webhook_verify_token: SecretStr | None = None
    instagram_webhook_verify_token: SecretStr | None = None
    # Only needed when Meta signs the Instagram webhooks with a different secret than INSTAGRAM_APP_SECRET (legacy
    # "Instagram login" setup: INSTAGRAM_APP_SECRET is the Instagram app secret, webhooks may be signed with the Meta app secret).
    instagram_webhook_app_secret: SecretStr | None = None
    meta_webhook_max_retries: int = Field(default=5, ge=0, le=20)
    meta_webhook_retry_base_seconds: int = Field(default=30, ge=1, le=3600)
    meta_webhook_retry_max_seconds: int = Field(default=3600, ge=1, le=24 * 3600)
    # Finished webhook events (processed / ignored / failed) are deleted after this many days (they may hold comment text).
    meta_webhook_retention_days: int = Field(default=30, ge=1, le=365)

    # --- Messaging inbox (P1-1; docs/MESSAGING.md) ----------------------------------------------
    # Off by default. When off, messaging webhooks are only recorded (no text is fetched or stored) and nothing can be
    # sent. When on, the worker fetches each new message by its id from Meta (the webhook log never holds message text)
    # and staff can reply by hand inside Meta's 24-hour window.
    messaging_enabled: bool = False
    # Messenger's HUMAN_AGENT tag (replies up to 7 days after the person's last message) needs Meta's Human Agent
    # permission for the app. Off until Eko confirms that approval; when off the window is 24 hours.
    messaging_human_agent_approved: bool = False
    # Import of old conversations (POST /messaging/import): Meta's Conversations API returns details of only the 20 most
    # recent messages of a conversation, so 20 is the ceiling per conversation. Bounded per run; reruns store nothing twice.
    messaging_import_max_conversations: int = Field(default=100, ge=1, le=1000)
    messaging_import_max_messages: int = Field(default=20, ge=1, le=20)

    # --- Privacy retention (P0-5, P0-6; docs/PRIVACY.md) -----------------------------------------
    # Global switch for destructive retention purges (time-based delete / anonymise). Off by default: with it off only
    # previews (dry runs) work, by schedule or by API. Even when on, a purge also needs an Owner-approved workspace policy
    # with a period; no period is set by the code (D-1, Eko legal).
    privacy_purge_enabled: bool = False
    # A planned purge larger than this (rows per workspace and class) is not executed; Owners are notified instead.
    privacy_purge_max_rows: int = Field(default=1000, ge=1, le=10000)
    # Who may release a legal hold is an Eko decision (D-1). Until it is made, releasing is switched off: holds can be
    # placed (protective) but not lifted from the application.
    privacy_hold_release_enabled: bool = False

    # --- AI intelligence (Phase 7) ----------------------------------------------------------
    # Provider-independent: "none" (default — AI features off, deterministic analytics still work),
    # "anthropic" (Messages API), "openai_compatible" (any /chat/completions endpoint with JSON-schema output) or
    # "claude_cli" (the owner's Claude subscription through the Claude Code CLI, or a host bridge to it; no API key).
    ai_provider: Literal["none", "anthropic", "openai_compatible", "claude_cli"] = "none"
    # Model name is deliberately not defaulted (availability differs per account/provider).
    ai_model: str | None = None
    ai_api_key: SecretStr | None = None
    # Required for openai_compatible (e.g. https://api.openai.com/v1); optional override for anthropic.
    ai_base_url: str | None = None
    ai_timeout_seconds: float = Field(default=45.0, gt=0, le=300)
    ai_max_retries: int = Field(default=2, ge=0, le=5)
    ai_retry_backoff_seconds: float = Field(default=2.0, ge=0, le=60)
    ai_max_input_chars: int = Field(default=24_000, ge=1_000, le=400_000)
    ai_max_output_tokens: int = Field(default=2_000, ge=128, le=16_000)
    # App-enforced budget: new AI requests are refused once a workspace used this many tokens (provider-reported)
    # in the current UTC month. 0 = no limit. This is NOT a provider-side spending cap.
    ai_monthly_token_limit: int = Field(default=500_000, ge=0)
    ai_daily_request_limit: int = Field(default=500, ge=0)
    ai_comment_batch_size: int = Field(default=20, ge=1, le=50)
    ai_comment_job_limit: int = Field(default=200, ge=1, le=2_000)
    ai_insight_cache_hours: int = Field(default=24, ge=1, le=24 * 30)
    ai_insight_ttl_days: int = Field(default=14, ge=1, le=90)
    ai_max_insights_per_run: int = Field(default=6, ge=1, le=12)
    ai_analysis_max_days: int = Field(default=366, ge=7, le=3 * 366)
    # Daily scheduled insight generation per workspace (only when AI is enabled and the worker/beat run).
    ai_scheduled_insights_enabled: bool = False
    # Customer data (comments, messages, lead data) is sent to an external AI provider only when Eko has explicitly
    # approved the provider and the processing policy. Off by default. Even when approved, text is PII-masked first
    # (app/ai/privacy.py). No provider is exempt: a localhost endpoint may forward to an external service.
    ai_customer_data_approved: bool = False
    # --- claude_cli provider (one Claude subscription shared with other apps: NADIA must stay frugal) ---------
    # Explicit path to the `claude` executable. Empty = discover it (desktop app's bundled CLI on Windows, PATH, ~/.local/bin).
    ai_cli_path: str | None = None
    # Bridge mode (server: NADIA in Docker, the CLI on the host): POST {url}/v1/structured with a Bearer token.
    ai_cli_bridge_url: str | None = None
    ai_cli_bridge_token: SecretStr | None = None
    ai_cli_timeout_seconds: float = Field(default=120.0, gt=0, le=600)
    # One call at a time (Redis lock with REDIS_URL, else a process semaphore).
    ai_cli_max_concurrency: int = Field(default=1, ge=1, le=4)
    # Provider calls per workspace per IST day / per IST clock hour (cache hits are free). 0 = no limit.
    ai_daily_call_limit: int = Field(default=200, ge=0)
    ai_hourly_call_limit: int = Field(default=20, ge=0)

    # --- Chat with NADIA (floating chat; Claude tier via the host bridge backend/scripts/nadia_chat_bridge.sh) ----------
    # Questions the instant tier cannot answer wait in chat_questions for the bridge, which runs the owner's Claude CLI
    # once per question. The same Claude login serves other apps on that server, so the caps are deliberately small and
    # count every question sent to Claude (all workspaces together). 0 = no Claude calls at all.
    chat_claude_enabled: bool = True
    chat_claude_model: str = "claude-haiku-5-5"
    chat_claude_daily_calls: int = Field(default=20, ge=0, le=1000)
    chat_claude_5h_calls: int = Field(default=8, ge=0, le=1000)
    chat_claude_daily_tokens: int = Field(default=60_000, ge=0)
    chat_claude_5h_tokens: int = Field(default=25_000, ge=0)
    # A question still waiting after this long is answered "Claude is not reachable" (bridge not running).
    chat_claude_wait_seconds: int = Field(default=150, ge=30, le=900)

    # --- Ads module (Meta Marketing API; port of AdMarketer) ---------------------------------
    # Without META_ADS_ACCESS_TOKEN the module is cleanly "not configured": empty lists, configured:false, sync refused.
    # System User token recommended: ads_read + leads_retrieval (ads_management only for Ad Studio live publishing).
    meta_ads_access_token: SecretStr | None = None
    meta_ads_api_version: str = "v26.0"
    # Limit the pull to these ad accounts (act_… ids, comma-separated). Empty = every account the token can read.
    meta_ads_account_ids: Annotated[list[str], NoDecode] = Field(default_factory=list)
    meta_ads_publish_account_id: str | None = None   # act_… used by Ad Studio for new ads
    meta_ads_page_id: str | None = None              # Page that publishes Ad Studio ads
    meta_ads_pixel_id: str | None = None
    # P1-12: origins whose ad-preview iframes NADIA shows (comma-separated https origins). Keep the web server's CSP
    # frame-src (frontend/deploy/security-headers.conf) in step with this list.
    meta_ads_preview_origins: Annotated[list[str], NoDecode] = Field(default_factory=lambda: ["https://www.facebook.com"])
    # Privacy-policy link shown on Ad Studio lead forms (Instant Forms) when the draft does not give one. Meta requires one.
    meta_ads_lead_form_privacy_url: str | None = None
    # Workspace that owns the ads data. Unset = the only workspace, if exactly one exists (else sync refuses).
    meta_ads_workspace_id: str | None = None
    meta_ads_sync_interval_minutes: int = Field(default=60, ge=5, le=7 * 24 * 60)
    meta_ads_http_timeout_seconds: float = Field(default=20.0, gt=0, le=120)
    meta_ads_max_concurrency: int = Field(default=6, ge=1, le=32)
    # GST NADIA adds to Meta's ad-account bill on the Ads dashboard ("Outstanding balance" card). 18% is an assumption
    # (Indian GST on Meta ads, not verified): the figure is labelled an estimate to check against the Meta invoice.
    ads_gst_percent: float = Field(default=18.0, ge=0, le=100)
    # Lead-form screening questions are found by these (lower-case) substrings of the question label.
    ads_investment_question_marker: str = "invest minimum"
    ads_franchise_question_marker: str = "franchise background"  # display only (not part of qualification)
    # Qualification rules of 2026-11-18: highest-education question ("qualification" also matches) and ESAF question.
    ads_education_question_marker: str = "education"
    ads_esaf_question_marker: str = "esaf"
    # Eko signup admin API (website signups). No default address on purpose.
    eko_signup_admin_base_url: str | None = None
    eko_signup_admin_user: str | None = None
    eko_signup_admin_password: SecretStr | None = None
    # Kiosk KAI (Eko's read-only MCP server over the Kiosk application form, TARA and AUTOGMAP), used by the funnel_roi agent.
    # Without KIOSK_KAI_TOKEN that source is "not configured" (CSV upload still works).
    kiosk_kai_url: str = "https://indev.eko.in/kiosk-kai/mcp"
    kiosk_kai_token: SecretStr | None = None
    kiosk_kai_timeout_seconds: float = Field(default=20.0, gt=0, le=120)
    eko_signup_admin_verify_tls: bool = True
    # Ad Studio background pictures: "none" (default) or "pollinations" (free third-party service; off unless enabled).
    ad_studio_image_provider: Literal["none", "pollinations"] = "none"

    @field_validator("meta_ads_access_token", "meta_ads_publish_account_id", "meta_ads_page_id", "meta_ads_pixel_id", "meta_ads_workspace_id",
                     "eko_signup_admin_base_url", "eko_signup_admin_user", "eko_signup_admin_password", mode="before")
    @classmethod
    def _ads_blank_is_unset(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value.strip() if isinstance(value, str) else value

    @field_validator("meta_ads_account_ids", mode="before")
    @classmethod
    def _split_ad_accounts(cls, value: object) -> object:
        if isinstance(value, str):
            value = value.split(",")
        if isinstance(value, list):
            ids = [str(v).strip() for v in value if str(v).strip()]
            return [i if i.startswith("act_") else f"act_{i}" for i in ids]
        return value

    @field_validator("meta_ads_preview_origins", mode="before")
    @classmethod
    def _split_preview_origins(cls, value: object) -> object:
        if isinstance(value, str):
            value = value.split(",")
        if isinstance(value, list):
            out = [str(v).strip().rstrip("/") for v in value if str(v).strip()]
            bad = [o for o in out if not re.fullmatch(r"https://[a-z0-9.-]+", o.lower())]
            if bad:
                raise ValueError(f"META_ADS_PREVIEW_ORIGINS must be https origins without a path: {bad}")
            return out
        return value

    @field_validator("meta_ads_api_version")
    @classmethod
    def _ads_api_version(cls, value: str) -> str:
        if not re.fullmatch(r"v\d{1,3}\.\d", value):
            raise ValueError("META_ADS_API_VERSION must look like v26.0")
        return value

    @field_validator("ads_investment_question_marker", "ads_franchise_question_marker", "ads_education_question_marker", "ads_esaf_question_marker")
    @classmethod
    def _marker_lower(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("ADS_*_QUESTION_MARKER must not be empty")
        return value.strip().lower()

    @property
    def meta_ads_configured(self) -> bool:
        return self.meta_ads_access_token is not None

    @property
    def ads_signups_configured(self) -> bool:
        return bool(self.eko_signup_admin_base_url and self.eko_signup_admin_user and self.eko_signup_admin_password)

    @property
    def ad_studio_publish_configured(self) -> bool:
        """Live publishing needs the token, the ad account and the Page (AdMarketer's META_CONNECTED)."""
        return bool(self.meta_ads_access_token and self.meta_ads_publish_account_id and self.meta_ads_page_id)

    @field_validator("secret_key", "cookie_domain", "redis_url", "ai_model", "ai_api_key", "ai_base_url", "ai_cli_path", "ai_cli_bridge_url",
                     "ai_cli_bridge_token", "instagram_app_id", "instagram_app_secret", "instagram_config_id", "instagram_redirect_uri",
                     "instagram_graph_api_version", "instagram_token_encryption_key", "instagram_token_previous_keys", mode="before")
    @classmethod
    def _blank_is_unset(cls, value: object) -> object:
        # `SECRET_KEY=` in .env must mean "not set", never an empty signing key.
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, value: object) -> object:
        if isinstance(value, str):
            return [origin.strip() for origin in value.split(",") if origin.strip()]
        return value

    @field_validator("bootstrap_owner_emails", mode="before")
    @classmethod
    def _split_bootstrap_emails(cls, value: object) -> object:
        if isinstance(value, str):
            value = value.split(",")
        if isinstance(value, list):
            return [str(e).strip().lower() for e in value if str(e).strip()]
        return value

    @field_validator("allowed_email_domains", mode="before")
    @classmethod
    def _split_domains(cls, value: object) -> object:
        if isinstance(value, str):
            value = value.split(",")
        if isinstance(value, list):
            return [str(d).strip().lower().lstrip("@") for d in value if str(d).strip()]
        return value

    def email_domain_allowed(self, email: str) -> bool:
        if not self.allowed_email_domains:
            return True
        domain = email.strip().lower().rpartition("@")[2]
        return domain in self.allowed_email_domains

    @field_validator("instagram_oauth_scopes", mode="before")
    @classmethod
    def _split_scopes(cls, value: object) -> object:
        if isinstance(value, str):
            return [scope.strip() for scope in value.replace(" ", ",").split(",") if scope.strip()]
        return value

    @field_validator("instagram_oauth_scopes")
    @classmethod
    def _read_only_scopes(cls, value: list[str]) -> list[str]:
        allowed = INSTAGRAM_READ_SCOPES | INSTAGRAM_OPTIONAL_SCOPES
        unknown = [scope for scope in value if scope not in allowed]
        if unknown:
            raise ValueError(
                f"INSTAGRAM_OAUTH_SCOPES may only contain {', '.join(sorted(allowed))} "
                f"(publishing is out of scope); got: {', '.join(unknown)}"
            )
        if "instagram_business_basic" not in value:
            raise ValueError("INSTAGRAM_OAUTH_SCOPES must include instagram_business_basic")
        return list(dict.fromkeys(value))

    @field_validator("instagram_config_id")
    @classmethod
    def _config_id(cls, value: str | None) -> str | None:
        if value is not None and not re.fullmatch(r"\d{5,25}", value.strip()):
            raise ValueError("INSTAGRAM_CONFIG_ID must be the numeric configuration ID from API setup with Unified login")
        return value.strip() if value is not None else None

    @field_validator("instagram_graph_api_version")
    @classmethod
    def _api_version(cls, value: str | None) -> str | None:
        if value is not None and not re.fullmatch(r"v\d{1,3}\.\d", value):
            raise ValueError("INSTAGRAM_GRAPH_API_VERSION must look like v26.0")
        return value

    @field_validator("cors_origins")
    @classmethod
    def _no_wildcard_with_credentials(cls, value: list[str]) -> list[str]:
        if "*" in value:
            raise ValueError("CORS_ORIGINS must list explicit origins; '*' is not allowed because credentials are enabled")
        return value

    @field_validator("database_url")
    @classmethod
    def _psycopg_driver(cls, value: PostgresDsn) -> PostgresDsn:
        if not str(value).startswith("postgresql+psycopg://"):
            raise ValueError("DATABASE_URL must use the psycopg 3 driver: postgresql+psycopg://user:password@host:port/db")
        return value

    @model_validator(mode="after")
    def _instagram_config_complete(self) -> Settings:
        """All-or-nothing: a half-configured integration fails loudly instead of misbehaving later."""
        missing = self.instagram_missing_config
        if missing and len(missing) < len(INSTAGRAM_REQUIRED_ENV):
            raise ValueError("Incomplete Instagram integration configuration; also set: " + ", ".join(missing))
        if self.instagram_token_encryption_key is not None:
            from cryptography.fernet import Fernet

            try:
                Fernet(self.instagram_token_encryption_key.get_secret_value().encode())
            except (ValueError, TypeError):
                raise ValueError("INSTAGRAM_TOKEN_ENCRYPTION_KEY must be a Fernet key (urlsafe base64 of 32 bytes)") from None
        if self.instagram_redirect_uri is not None:
            uri = self.instagram_redirect_uri
            local = uri.startswith(("http://localhost", "http://127.0.0.1"))
            if not (uri.startswith("https://") or (local and self.app_env != "production")):
                raise ValueError("INSTAGRAM_REDIRECT_URI must use https:// (http://localhost is allowed outside production)")
            if not uri.rstrip("/").endswith("/integrations/instagram/callback"):
                raise ValueError("INSTAGRAM_REDIRECT_URI must point at <API>/integrations/instagram/callback")
        return self

    @model_validator(mode="after")
    def _ai_config_complete(self) -> Settings:
        if self.ai_provider == "none":
            return self
        if self.ai_provider == "claude_cli":
            if self.ai_model is None:
                self.ai_model = DEFAULT_CLI_MODEL
            if bool(self.ai_cli_bridge_url) != bool(self.ai_cli_bridge_token):
                raise ValueError("AI_CLI_BRIDGE_URL and AI_CLI_BRIDGE_TOKEN must be set together")
            if self.ai_cli_bridge_url and not self.ai_cli_bridge_url.startswith(("http://", "https://")):
                raise ValueError("AI_CLI_BRIDGE_URL must start with http:// or https://")
            return self
        missing = [name for name, value in (("AI_MODEL", self.ai_model), ("AI_API_KEY", self.ai_api_key)) if value is None]
        if self.ai_provider == "openai_compatible" and not self.ai_base_url:
            missing.append("AI_BASE_URL")
        if missing:
            raise ValueError(f"AI_PROVIDER={self.ai_provider} also needs: " + ", ".join(missing))
        if self.ai_base_url and not (self.ai_base_url.startswith("https://") or
                                     (self.app_env != "production" and self.ai_base_url.startswith(("http://localhost", "http://127.0.0.1")))):
            raise ValueError("AI_BASE_URL must use https:// (http://localhost is allowed outside production)")
        return self

    @property
    def ai_enabled(self) -> bool:
        """AI configured. For claude_cli: a bridge is set or the CLI executable is found (never a model call)."""
        if self.ai_provider == "claude_cli":
            if self.ai_cli_bridge_url and self.ai_cli_bridge_token:
                return True
            from app.ai.claude_cli import find_claude_cli

            return find_claude_cli(self.ai_cli_path, discover=self.app_env != "test") is not None
        return self.ai_provider != "none"

    @property
    def instagram_missing_config(self) -> list[str]:
        """Names (never values) of required Instagram settings that are not set."""
        values = {
            "INSTAGRAM_APP_ID": self.instagram_app_id,
            "INSTAGRAM_APP_SECRET": self.instagram_app_secret,
            "INSTAGRAM_REDIRECT_URI": self.instagram_redirect_uri,
            "INSTAGRAM_GRAPH_API_VERSION": self.instagram_graph_api_version,
            "INSTAGRAM_TOKEN_ENCRYPTION_KEY": self.instagram_token_encryption_key,
        }
        return [name for name in INSTAGRAM_REQUIRED_ENV if values[name] is None]

    @field_validator("facebook_app_id", "facebook_app_secret", "facebook_redirect_uri", "facebook_config_id", "facebook_webhook_verify_token",
                     "instagram_webhook_verify_token", "instagram_webhook_app_secret", mode="before")
    @classmethod
    def _facebook_blank_is_unset(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value.strip() if isinstance(value, str) else value

    @field_validator("facebook_oauth_scopes", mode="before")
    @classmethod
    def _facebook_split_scopes(cls, value: object) -> object:
        if isinstance(value, str):
            value = [scope.strip() for scope in value.replace(" ", ",").split(",") if scope.strip()]
            return value or list(FACEBOOK_DEFAULT_SCOPES)
        return value

    @field_validator("facebook_graph_api_version", mode="before")
    @classmethod
    def _facebook_api_version_default(cls, value: object) -> object:
        return "v26.0" if value is None or (isinstance(value, str) and not value.strip()) else value

    @field_validator("facebook_graph_api_version")
    @classmethod
    def _facebook_api_version(cls, value: str) -> str:
        if not re.fullmatch(r"v\d{1,3}\.\d", value):
            raise ValueError("FACEBOOK_GRAPH_API_VERSION must look like v26.0")
        return value

    @model_validator(mode="after")
    def _facebook_redirect(self) -> Settings:
        uri = self.facebook_redirect_uri
        if uri is not None:
            local = uri.startswith(("http://localhost", "http://127.0.0.1"))
            if not (uri.startswith("https://") or (local and self.app_env != "production")):
                raise ValueError("FACEBOOK_REDIRECT_URI must use https:// (http://localhost is allowed outside production)")
            if not uri.rstrip("/").endswith("/integrations/facebook/callback"):
                raise ValueError("FACEBOOK_REDIRECT_URI must point at <API>/integrations/facebook/callback")
        return self

    @model_validator(mode="after")
    def _webhook_tokens(self) -> Settings:
        for name, token in (("FACEBOOK_WEBHOOK_VERIFY_TOKEN", self.facebook_webhook_verify_token),
                            ("INSTAGRAM_WEBHOOK_VERIFY_TOKEN", self.instagram_webhook_verify_token)):
            if token is not None and len(token.get_secret_value()) < 16:
                raise ValueError(f"{name} must be at least 16 characters (generate one with secrets.token_urlsafe(48))")
        fb, ig = self.facebook_webhook_verify_token, self.instagram_webhook_verify_token
        if fb is not None and ig is not None and fb.get_secret_value() == ig.get_secret_value():
            raise ValueError("FACEBOOK_WEBHOOK_VERIFY_TOKEN and INSTAGRAM_WEBHOOK_VERIFY_TOKEN must be different values")
        return self

    def webhook_credentials(self, source: str) -> tuple[str, str] | None:
        """(verify token, app secret) for the ``facebook`` / ``instagram`` webhook endpoint; None = endpoint disabled.
        Each endpoint uses only its own app's secret — never the other app's."""
        if source == "facebook":
            token, secret = self.facebook_webhook_verify_token, self.facebook_app_secret
        elif source == "instagram":
            token, secret = self.instagram_webhook_verify_token, self.instagram_webhook_app_secret or self.instagram_app_secret
        else:
            return None
        if token is None or secret is None:
            return None
        return token.get_secret_value(), secret.get_secret_value()

    @property
    def facebook_missing_config(self) -> list[str]:
        """Names (never values) of settings the Facebook Page integration still needs."""
        values = {
            "FACEBOOK_APP_ID": self.facebook_app_id,
            "FACEBOOK_APP_SECRET": self.facebook_app_secret,
            "FACEBOOK_REDIRECT_URI": self.facebook_redirect_uri,
            **({"FACEBOOK_CONFIG_ID": self.facebook_config_id} if self.facebook_auth_token_type == "system_user" else {}),
            "INSTAGRAM_TOKEN_ENCRYPTION_KEY": self.instagram_token_encryption_key,  # shared Fernet keyring
        }
        return [name for name, value in values.items() if value is None]

    @field_validator("google_client_id", "google_client_secret", "google_redirect_uri", "smtp_host", "smtp_username", "smtp_password",
                     "smtp_from", "api_public_url", "smtp_starttls", mode="before")
    @classmethod
    def _google_smtp_blank_is_unset(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value.strip() if isinstance(value, str) else value

    @model_validator(mode="after")
    def _google_redirect(self) -> Settings:
        uri = self.google_redirect_uri
        if uri is not None:
            local = uri.startswith(("http://localhost", "http://127.0.0.1"))
            if not (uri.startswith("https://") or (local and self.app_env != "production")):
                raise ValueError("GOOGLE_REDIRECT_URI must use https:// (http://localhost is allowed outside production)")
            if not uri.rstrip("/").endswith("/auth/google/callback"):
                raise ValueError("GOOGLE_REDIRECT_URI must point at <API>/auth/google/callback")
        if bool(self.google_client_id) != bool(self.google_client_secret):
            logger.warning("Google sign-in is disabled: set both GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET.")
        return self

    @property
    def google_callback_url(self) -> str:
        """The redirect URI sent to Google (explicit GOOGLE_REDIRECT_URI, else derived from the API's public origin)."""
        if self.google_redirect_uri:
            return self.google_redirect_uri
        origin = self.api_public_url or (self.frontend_url if self.app_env == "production" else "http://localhost:8100")
        return f"{origin.rstrip('/')}/{self.api_prefix.strip('/')}/auth/google/callback"

    @property
    def google_configured(self) -> bool:
        return bool(self.google_client_id and self.google_client_secret)

    @property
    def notification_email_available(self) -> bool:
        return self.notifications_email_enabled and self.smtp_configured

    @property
    def smtp_use_starttls(self) -> bool:
        return self.smtp_port != 465 if self.smtp_starttls is None else (self.smtp_starttls and self.smtp_port != 465)

    @property
    def smtp_configured(self) -> bool:
        return bool(self.smtp_host and (self.smtp_from or self.smtp_username))

    @property
    def facebook_configured(self) -> bool:
        return not self.facebook_missing_config

    @property
    def instagram_enabled(self) -> bool:
        return not self.instagram_missing_config

    @property
    def instagram_login_flow(self) -> Literal["unified", "instagram"]:
        """"unified" (Meta's Unified login, new apps) when INSTAGRAM_CONFIG_ID is set, else the legacy Instagram login."""
        return "unified" if self.instagram_config_id else "instagram"

    @property
    def instagram_requested_scopes(self) -> list[str]:
        if self.instagram_login_flow == "unified":
            return list(INSTAGRAM_UNIFIED_READ_SCOPES)
        return list(self.instagram_oauth_scopes)

    @model_validator(mode="after")
    def _production_guards(self) -> Settings:
        """Refuse to start a production deployment with missing or weak security settings."""
        if self.app_env != "production":
            return self
        problems: list[str] = []
        key = self.secret_key.get_secret_value() if self.secret_key else ""
        if len(key) < 32:
            problems.append("SECRET_KEY must be set to at least 32 random characters")
        elif any(marker in key.lower() for marker in _PLACEHOLDER_MARKERS):
            problems.append("SECRET_KEY looks like a placeholder; generate one with `python -c \"import secrets; print(secrets.token_urlsafe(48))\"`")
        if not self.cookie_secure:
            problems.append("COOKIE_SECURE must be true in production (serve the API over HTTPS)")
        if any(o.startswith("http://") and "localhost" not in o and "127.0.0.1" not in o for o in self.cors_origins):
            problems.append("CORS_ORIGINS must use https:// origins in production")
        if any("localhost" in o or "127.0.0.1" in o for o in self.cors_origins):
            problems.append("CORS_ORIGINS must not include localhost in production")
        if self.enable_docs:
            problems.append("ENABLE_DOCS must be false in production (the OpenAPI schema and docs UI are for development)")
        if not self.frontend_url.startswith("https://"):
            problems.append("FRONTEND_URL must be the https:// address of the web app in production (invitation links, OAuth return)")
        if self.database_echo:
            problems.append("DATABASE_ECHO must be false in production (it logs SQL with parameters)")
        if self.log_level == "DEBUG":
            problems.append("LOG_LEVEL=DEBUG is not allowed in production")
        if problems:
            raise ValueError("Unsafe production configuration: " + "; ".join(problems))
        return self

    @cached_property
    def signing_key(self) -> bytes:
        """Key for HMAC-derived tokens. Ephemeral (per process) only outside production."""
        if self.secret_key:
            return self.secret_key.get_secret_value().encode()
        logger.warning("SECRET_KEY is not set — using an ephemeral development key (sessions end when the server restarts).")
        return secrets.token_bytes(48)


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # values come from the environment
