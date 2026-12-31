"""The data-class registry: the only place that says which tables a privacy policy can touch (docs/PRIVACY.md).

Policies, holds, previews and purges accept a class *name* from this registry and nothing else: no table name, column
or SQL ever comes from a request. A class is one of three kinds:

* **mandatory** — removed for the matched identity on every valid Meta deauthorization / data-deletion request
  (R1.2-7 §7). No workspace policy can retain them and a legal hold does not block them. They are never purged by time.
* **configurable** — follows the workspace's approved policy (absent ⇒ ``retain``). Only these accept a policy row.
* **protected** — never deleted or anonymised by a privacy policy (evidence, journals, receipts, staff accounts,
  fixed operational windows). They are listed so the inventory is complete and previews can report what stays.

No retention period lives here: ``RETENTION_FLOORS`` are all ``None`` until Eko legal decides (D-1).
"""

from __future__ import annotations

from dataclasses import dataclass, field

MANDATORY = "mandatory"
CONFIGURABLE = "configurable"
PROTECTED = "protected"


# Anonymise replacement meaning "a value unique to the row" ("anon-" + 24 hex of md5(row id)), for columns under a unique index
# (leads: one handle per workspace), so anonymising many rows never collides.
ROW_TOKEN = "<anonymised-row>"


@dataclass(frozen=True)
class Target:
    """One table a configurable class purges. ``age`` is the SQL timestamp expression used for the cutoff (rows strictly
    older than the cutoff are eligible; a NULL timestamp is never eligible); ``pii`` / ``kept`` partition every column (a test enforces it, so a new column
    must be classified before it ships); ``anonymise`` maps PII columns to their replacement."""

    table: str
    age_columns: tuple[str, ...]  # COALESCE of these, in order
    pii: tuple[str, ...]
    kept: tuple[str, ...]
    anonymise: dict[str, object] = field(default_factory=dict)  # column -> replacement (None, "" or {})
    live_only: bool = False  # DemoMixin table: demonstration rows are never purged by policy
    classification_source: str | None = None  # comment_classifications.source of rows derived from this table
    # Rows of another table written from this row's personal data, as (table, column holding this row's id). They are
    # planned, counted and removed with the row for both actions: anonymising a lead must not leave its AI summary behind.
    derived: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class DataClass:
    name: str
    kind: str
    label: str
    tables: tuple[str, ...]
    actions: tuple[str, ...] = ("retain",)
    purgeable: bool = False  # time-based purge supported (``retain_days``)
    note: str = ""
    targets: tuple[Target, ...] = ()


_LEAD_ADS = Target(
    table="ads_leads", age_columns=("created_at",),
    # Unit 9: staff ``notes`` are free text about the person (PII, cleared); follow-up status, assignee (a staff member,
    # not the prospect), status time, version and Meta attribution ids are kept, like the other qualification fields.
    pii=("name", "phone", "submitted_pincode", "education_answer", "answers", "notes"),
    kept=("id", "meta_lead_id", "ad_id", "form_id", "created_time", "pincode_qualified", "passes_screening", "qualified",
          "pincode_match", "education_level", "education_ok", "can_invest", "esaf_response", "esaf_response_source",
          "qualification_status", "platform", "workspace_id", "created_at", "updated_at",
          "status", "assignee_member_id", "status_changed_at", "workflow_version", "meta_campaign_id", "meta_adset_id", "meta_ad_id",
          "campaign_attribution"),
    anonymise={"name": None, "phone": None, "submitted_pincode": None, "education_answer": None, "answers": {}, "notes": None},
)
_LEAD_SIGNUPS = Target(
    table="ads_website_signups", age_columns=("created_at",),
    pii=("mobile", "name", "shop_address", "extra"),
    kept=("id", "signup_id", "submitted_at", "qualification_verdict", "attribution_tier", "matched_campaign_id",
          "matched_campaign_name", "utm_source", "utm_medium", "utm_campaign", "workspace_id", "created_at", "updated_at"),
    anonymise={"mobile": None, "name": None, "shop_address": None, "extra": {}},
)
_LEAD_WORKSPACE = Target(
    table="leads", age_columns=("created_at",), live_only=True,
    pii=("name", "handle", "location", "first_message", "phone_masked", "notes", "pincode", "education_answer"),
    kept=("id", "campaign_id", "content_id", "score", "status", "source", "last_contact_label", "source_comment_id",
          "position", "pincode_match", "education_level", "education_ok", "can_invest", "esaf_response",
          "qualification_status", "workspace_id", "created_at", "updated_at", "is_demo"),
    anonymise={"name": "", "handle": ROW_TOKEN, "location": "", "first_message": "", "phone_masked": None,
               "notes": None, "pincode": None, "education_answer": None},
    derived=(("lead_ai_summaries", "lead_id"),),
)
_IG_COMMENTS = Target(
    table="instagram_comments", age_columns=("commented_at", "first_seen_at"), classification_source="instagram",
    pii=("text", "username"),
    kept=("id", "connection_id", "media_id", "ig_comment_id", "parent_ig_comment_id", "like_count", "hidden",
          "commented_at", "first_seen_at", "last_seen_at", "workspace_id", "created_at", "updated_at"),
)
_IG_MENTIONS = Target(
    table="instagram_mentions", age_columns=("mentioned_at", "created_at"),
    pii=("caption", "comment_text", "permalink"),
    kept=("id", "workspace_id", "connection_id", "mention_key", "kind", "ig_media_id", "ig_comment_id", "media_type",
          "mentioned_at", "source", "created_at", "updated_at"),
)
_WS_COMMENTS = Target(
    table="comments", age_columns=("received_at", "created_at"), live_only=True, classification_source="workspace",
    pii=("author_name", "handle", "location", "text", "highlights", "suggested_reply"),
    kept=("id", "ref", "account_id", "content_id", "campaign_id", "lead_id", "verified", "received_at", "received_label", "surface",
          "language", "sentiment", "intent", "lead_potential", "intent_score", "status", "flagged", "ai", "position",
          "workspace_id", "created_at", "updated_at", "is_demo"),
)
_FB_COMMENTS = Target(
    table="facebook_comments", age_columns=("created_time", "created_at"), classification_source="facebook",
    pii=("author_name", "message"),
    kept=("id", "page_id", "post_id", "fb_comment_id", "parent_id", "from_page", "created_time", "like_count",
          "is_hidden", "replied_by_page", "our_reply_id", "workspace_id", "created_at", "updated_at"),
)
# P1-1 messaging: the customer's text and identity; a conversation's delete cascades to its messages and attachment types.
_MESSAGES = Target(
    table="messages", age_columns=("sent_at",),
    pii=("text",),
    kept=("id", "conversation_id", "platform", "provider_message_id", "direction", "origin", "status", "sent_at", "idempotency_key",
          "sent_by_member_id", "message_tag", "failure_code", "failure_message", "has_attachments", "workspace_id", "created_at",
          "updated_at"),
)
_CONVERSATIONS = Target(
    table="conversations", age_columns=("last_message_at", "created_at"),
    pii=("participant_id", "participant_name"),
    kept=("id", "platform", "account_ref", "account_external_id", "last_inbound_at", "last_message_at", "unread_count",
          "workspace_id", "created_at", "updated_at"),
)
_MESSAGE_ATTACHMENTS = Target(
    table="message_attachments", age_columns=("created_at",),
    pii=(), kept=("id", "message_id", "attachment_type", "created_at", "workspace_id"),
)
# The DM Responder's own copy of Instagram / Messenger DMs (main, Dec 2026): stored only while that agent is on, and the
# agents' runner also prunes it after DM_KEEP_DAYS (30). thread_id is the other person's page- or app-scoped id.
_DIRECT_MESSAGES = Target(
    table="direct_messages", age_columns=("sent_at",),
    pii=("thread_id", "text"),
    kept=("id", "platform", "account_id", "mid", "direction", "has_attachments", "sent_at", "created_at", "workspace_id"),
)

CLASSES: tuple[DataClass, ...] = (
    # ---- mandatory (R1.2-7 §7)
    DataClass("provider_credentials", MANDATORY, "Meta access tokens",
              ("instagram_tokens", "facebook_pages.token_ciphertext", "facebook_business_connections.token_ciphertext"),
              note="Removed for the matched identity on every valid deauthorization or deletion request."),
    DataClass("provider_identity_links", MANDATORY, "Provider user identifiers",
              ("facebook_pages.provider_user_id", "facebook_business_connections.provider_user_id",
               "instagram_connections.provider_user_id / app_scoped_user_id / ig_user_id"),
              note="Cleared on a deletion request; only a SHA-256 hash stays on the receipt."),
    DataClass("provider_profile", MANDATORY, "Profile data received through the grant",
              ("instagram_connections.username / name / profile_picture_url / counts",),
              note="Instagram account profile fields; a Facebook Page's name belongs to the business Page."),
    DataClass("provider_webhook_payloads", MANDATORY, "Webhook payloads tied to the identity",
              ("meta_webhook_events (Instagram account)",),
              note="Facebook Page webhook payloads are tied to the Page and age out after META_WEBHOOK_RETENTION_DAYS."),
    # ---- configurable
    DataClass("platform_content", CONFIGURABLE, "Content ingested from Meta",
              ("instagram_media", "instagram_media_insights", "instagram_account_insights", "facebook_posts", "facebook_page_daily"),
              actions=("retain", "delete"),
              note="On a deletion request: Instagram content of the deleting account is always removed (existing behaviour; "
                   "only a legal hold keeps it); Facebook Page content follows this policy. Not purged by age."),
    DataClass("audience_content", CONFIGURABLE, "Comments and commenter names",
              ("instagram_comments", "instagram_mentions", "facebook_comments", "comments", "comment_classifications"),
              actions=("retain", "delete"), purgeable=True, targets=(_IG_COMMENTS, _IG_MENTIONS, _FB_COMMENTS, _WS_COMMENTS),
              note="Deleting a comment also deletes its AI classification. Instagram mention text follows this policy; account deletion cascades the rows."),
    DataClass("lead_pii", CONFIGURABLE, "Lead and signup contact details",
              ("ads_leads", "ads_website_signups", "leads", "lead_ai_summaries"),
              actions=("retain", "delete", "anonymise"), purgeable=True, targets=(_LEAD_ADS, _LEAD_SIGNUPS, _LEAD_WORKSPACE),
              note="Submitted by prospects, not by the person who connected Meta: a deletion request does not cover them. "
                   "Anonymise keeps qualification and attribution fields. Deleting a lead deletes its AI summary."),
    DataClass("messages", CONFIGURABLE, "Customer messages (Messenger, Instagram Direct)",
              ("conversations", "messages", "message_attachments", "direct_messages"),
              actions=("retain", "delete"), purgeable=True,
              targets=(_MESSAGES, _MESSAGE_ATTACHMENTS, _CONVERSATIONS, _DIRECT_MESSAGES),
              note="Written by customers, not by the person who connected Meta: a deletion request does not cover them. "
                   "Stored only when MESSAGING_ENABLED is on. Deleting a conversation deletes its messages. The DM "
                   "Responder's copy (direct_messages) is stored only while that agent is on and the inbox is off (with the inbox "
                   "on it uses the inbox copy), and is also removed after 30 days."),
    # ---- protected
    DataClass("advertising_journal", PROTECTED, "Advertising operations and drafts",
              ("ads_operations", "ads_studio_drafts", "ads_studio_ad_images", "ads_studio_media", "ads_studio_media_chunks", "ads_sync_runs",
               "ads_spending_policies"),
              note="Unresolved operations (unknown, reconciliation_required) are the only proof of what Meta may have applied."),
    DataClass("credential_evidence", PROTECTED, "Revocation journal and credential health",
              ("credential_revocations", "credential_health"),
              note="Unknown or open revocations prevent unsafe reconnection; evidence holds no token."),
    DataClass("audit_security", PROTECTED, "Audit trail and sessions",
              ("activity_events", "activity_actors", "auth_sessions"),
              note="Security evidence; sessions keep their fixed operational window."),
    DataClass("account_people", PROTECTED, "Staff accounts and notifications",
              ("users", "team_members", "invitations", "password_reset_tokens", "notifications", "notification_deliveries",
               "notification_preferences"),
              note="Member removal is a separate workflow (not in this unit)."),
    DataClass("operational", PROTECTED, "Operational records and fixed windows",
              ("meta_webhook_events", "instagram_oauth_states", "ai_analysis_cache", "ai_response_cache", "sync_logs",
               "worker_heartbeats", "facebook_sync_jobs", "instagram_sync_runs", "chat_questions",
               "messaging_import_runs"),
              note="Housekeeping keeps its existing fixed windows; they are not personal-data policy."),
    DataClass("business_records", PROTECTED, "Business analytics and catalogue",
              ("workspaces", "workspace_settings", "workspace_documents", "reference_documents", "campaigns", "campaign_metrics",
               "campaign_detail_extras", "campaign_lead_channels", "campaign_lead_funnel_stages", "content_items", "content_analytics",
               "insights", "recommended_actions", "reports", "report_runs", "report_campaigns", "report_content_items", "instagram_accounts",
               "account_daily_metrics", "account_kpis", "account_reporting_periods", "account_telemetry", "audience_breakdowns",
               "audience_snapshots", "comment_period_summaries", "comment_sentiment_daily", "ads_meta_ads", "ads_creatives",
               "ads_creative_images", "ads_creative_labels", "ads_optimization", "ads_targeting_records", "ads_reference_datasets",
               "ads_entities", "ads_insights_daily", "ads_data_sync_states"),
              note="Aggregates and the workspace's own catalogue; no personal data by design."),
    DataClass("agents_and_ai", PROTECTED, "Agent runs and AI jobs",
              ("agents", "agent_runs", "agent_actions", "agent_feedback", "agent_eval_cases", "agent_eval_runs", "ai_jobs", "ai_usage_records",
               "agent_knowledge"),
              note="May hold derived text about leads or comments in outputs; not yet classified for purge (open item)."),
    DataClass("publishing", PROTECTED, "Posts NADIA published",
              ("instagram_publications", "instagram_publish_assets", "post_series", "post_series_items", "post_first_comments",
               "facebook_video_assets"),
              note="The business's own published content and its media (incl. repeating posts, first-comment links and "
                   "Facebook video uploads); retained."),
    DataClass("deletion_receipts", PROTECTED, "Deletion receipts", ("instagram_data_deletion_requests",),
              note="Proof that a request was handled; a hash, counts and codes only."),
    DataClass("privacy_controls", PROTECTED, "Policies and legal holds", ("data_retention_policies", "legal_holds"),
              note="Removing them would silently change what is protected."),
)

BY_NAME = {c.name: c for c in CLASSES}

# Every database table, mapped to the one class that governs its rows (a test keeps this equal to the models). Meta
# connection rows stay as tombstones: their credential and identifier columns are the mandatory classes.
TABLE_CLASS: dict[str, str] = {
    "instagram_tokens": "provider_credentials",
    "facebook_pages": "provider_identity_links", "facebook_business_connections": "provider_identity_links",
    "instagram_connections": "provider_identity_links",
    # P1-24: the workspace's selected ad accounts (Meta business asset ids and a label; no personal data). Kept with the
    # connection row and removed with it (cascade); a reconnect to another business removes them.
    "facebook_business_assets": "business_records",
}
for _cls in CLASSES:
    if _cls.kind != MANDATORY:
        for _table in _cls.tables:
            TABLE_CLASS[_table] = _cls.name
CONFIGURABLE_NAMES = tuple(c.name for c in CLASSES if c.kind == CONFIGURABLE)
MANDATORY_DELETION_CLASSES = tuple(c.name for c in CLASSES if c.kind == MANDATORY)

# R1.2-7: per-class minimum retention in days. Values are an Eko legal decision (D-1); until set they are None (no floor,
# and no purge either, because every policy starts as retain).
RETENTION_FLOORS: dict[str, int | None] = {name: None for name in CONFIGURABLE_NAMES}


def configurable(name: str) -> DataClass | None:
    cls = BY_NAME.get(name)
    return cls if cls is not None and cls.kind == CONFIGURABLE else None
